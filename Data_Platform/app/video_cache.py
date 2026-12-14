"""Source-scoped video evidence over the existing 035/036 schema. No new queue."""

import os
from collections.abc import Callable

from fastapi import HTTPException
from psycopg2.extras import Json, execute_values

from .analysis_manifest import Manifest, digest
from .db import database
from .evidence_ocr import RECIPE as OCR
from .video_audio import ASR_REVISION
from .video_frames import FRAME_REVISION, WINDOW_MS
from .video_text import TEXT_REVISION
from .video_timeline import FUSION_REVISION


def enabled() -> bool:
    """An explicit server switch is required in addition to the exact manual scope."""
    return os.getenv("DP_MM_LOCAL_VIDEO") == "true"


def recipes() -> dict[str, str]:
    """Keep independent stage identities so a downstream change can reuse upstream evidence."""
    revision = os.getenv("DP_MM_VIDEO_REVISION", "local-1")
    base = digest(["probe-v1", revision])
    keys = {
        "probe": base,
        "speech": digest([base, ASR_REVISION, WINDOW_MS]),
        "scan": digest([base, FRAME_REVISION, WINDOW_MS]),
        "subtitles": digest([base, TEXT_REVISION]),
        "frame_ocr": digest([base, TEXT_REVISION, OCR]),
    }
    keys["frame"] = digest([keys["scan"], keys["frame_ocr"]])
    keys["timeline"] = digest([keys, FUSION_REVISION])
    return keys


def video_recipe() -> str:
    """Return the active local recipe, rejecting accidental opt-in."""
    if not enabled():
        raise HTTPException(403, "local_video_disabled")
    return recipes()["timeline"]


def reuse(db, manifest: Manifest, mid: str | None = None) -> dict:
    """Find live, version-authorized results. On POST bind every matching checkpoint atomically."""
    if not manifest.videos:
        return {}
    shared = """ FROM data.media_analyses a
       WHERE a.source_id=%s AND a.media_sha256=ANY(%s::text[]) AND a.recipe_sha256=ANY(%s::text[])
       AND EXISTS(SELECT 1 FROM data.analysis_bindings x JOIN data.analysis_blocks b ON b.id=x.block_id
           JOIN data.analysis_manifests m ON m.id=b.manifest_id
           WHERE x.analysis_id=a.id AND m.policy_revision=%s AND (m.expires_at IS NULL OR m.expires_at>now()))"""
    args = (
        manifest.source_id,
        list(manifest.videos),
        list(recipes().values()),
        manifest.policy_revision,
    )
    if mid:
        db.execute(
            """WITH live AS (SELECT a.id,a.media_sha256,a.source_id"""
            + shared
            + """)
          INSERT INTO data.analysis_bindings (block_id,analysis_id,source_id,media_sha256,use_kind)
          SELECT b.id,a.id,b.source_id,b.media_sha256,'local_video'
          FROM data.analysis_blocks b JOIN live a USING(source_id,media_sha256)
          WHERE b.manifest_id=%s AND b.block_kind='video' AND b.availability='ready'
          ON CONFLICT DO NOTHING""",
            (*args, mid),
        )
    db.execute(
        "SELECT a.media_sha256,a.result_meta->'coverage' AS coverage"
        + shared
        + " AND a.stage='video_timeline'",
        args,
    )
    return {row["media_sha256"]: row["coverage"] for row in db.fetchall()}


def progress(manifest: Manifest, hits: dict, errors: dict) -> dict:
    """Report only per-occurrence coverage and safe error codes, never object keys."""
    items = []
    for b in manifest.blocks:
        if b["block_kind"] != "video" or b["availability"] == "excluded":
            continue
        sha = b["media_sha256"]
        reason = errors.get(sha)
        coverage = hits.get(sha)
        state = b["availability"]
        if state == "ready":
            state = "failed" if reason else "pending" if not coverage else coverage["state"]
        items.append(
            {"ordinal": b["ordinal"], "state": state, "error_code": reason, "coverage": coverage}
        )
    states = {item["state"] for item in items}
    return {
        "videos": items,
        "local_only": True,
        "verified_financial_data": False,
        "coverage": "succeeded"
        if states == {"succeeded"}
        else "failed"
        if states == {"failed"}
        else "partial",
    }


def _save(
    db,
    job: dict,
    sha: str,
    stage: str,
    token: str,
    recipe: str,
    payload: dict,
    groups: list[dict] | None = None,
) -> str:
    db.execute(
        """INSERT INTO data.media_analyses
        (source_id,media_sha256,stage,input_sha256,recipe_sha256,model_name,model_revision,result_sha256,result_meta)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(source_id,media_sha256,stage,input_sha256,recipe_sha256)
        DO UPDATE SET result_meta=excluded.result_meta,result_sha256=excluded.result_sha256
        RETURNING id""",
        (
            job["source_id"],
            sha,
            "video_" + stage,
            token,
            recipe,
            {
                "speech": "paraformer",
                "frame_ocr": "tesseract",
                "probe": "ffprobe",
                "timeline": "local-align",
            }.get(stage, "ffmpeg"),
            recipe,
            digest([payload, groups]),
            Json(payload),
        ),
    )
    aid = db.fetchone()["id"]
    db.execute(
        """INSERT INTO data.analysis_bindings(block_id,analysis_id,source_id,media_sha256,use_kind)
        SELECT id,%s,source_id,media_sha256,'local_video' FROM data.analysis_blocks
        WHERE manifest_id=%s AND block_kind='video' AND media_sha256=%s AND availability='ready'
        ON CONFLICT DO NOTHING""",
        (aid, job["manifest_id"], sha),
    )
    if groups is not None:
        db.execute("DELETE FROM data.analysis_segments WHERE analysis_id=%s", (aid,))
        execute_values(
            db,
            """INSERT INTO data.analysis_segments
            (analysis_id,seq,kind,text,bbox,quality,structured) VALUES %s""",
            [
                (aid, i, "timeline", g["text"], Json([]), g["quality"], Json(g))
                for i, g in enumerate(groups, 1)
            ],
        )
    return str(aid)


class Checkpoints:
    """Only decode cache misses. Membership, object plan and lease are rechecked on both sides."""

    def __init__(self, job: dict, manifest: Manifest, sha: str, verify: Callable):
        self.job = job
        self.sha = sha
        self.policy = manifest.policy_revision
        self.recipes = recipes()
        self.verify = verify
        self.reused = 0
        self.written = 0
        self.done = 0

    def step(self, stage: str, identity: object, produce: Callable[[], dict]) -> dict:
        """Run a unit outside transactions. Failed work never becomes a successful checkpoint."""
        token = digest([self.policy, identity])
        recipe = self.recipes[stage]
        with database() as db:
            self.verify(db, self.job)
            db.execute(
                """SELECT a.result_meta FROM data.media_analyses a
              JOIN data.analysis_bindings x ON x.analysis_id=a.id JOIN data.analysis_blocks b ON b.id=x.block_id
              WHERE b.manifest_id=%s AND a.media_sha256=%s AND a.stage=%s
              AND a.input_sha256=%s AND a.recipe_sha256=%s LIMIT 1""",
                (self.job["manifest_id"], self.sha, "video_" + stage, token, recipe),
            )
            row = db.fetchone()
        if row:
            self.reused += 1
            return row["result_meta"]
        payload = produce()
        if payload.get("quality") in ("audio_gap", "frame_gap", "unrecognized", "ocr_disabled"):
            return payload
        with database() as db:
            self.verify(db, self.job)
            _save(db, self.job, self.sha, stage, token, recipe, payload)
            self.written += 1
            db.execute(
                """UPDATE data.analysis_tasks SET checkpoint=checkpoint || %s::jsonb
               WHERE id=%s AND lease_id=%s""",
                (
                    Json(
                        {
                            "stage": stage,
                            "completed_windows": self.done,
                            "new_units": self.written,
                            "reused_units": self.reused,
                        }
                    ),
                    self.job["id"],
                    self.job["lease_id"],
                ),
            )
        return payload

    def publish(self, details: dict, groups: list[dict]) -> None:
        """Commit references, complete coverage and time groups in one authorized transaction."""
        with database() as db:
            self.verify(db, self.job)
            _save(
                db,
                self.job,
                self.sha,
                "timeline",
                digest([self.policy, "timeline"]),
                self.recipes["timeline"],
                details,
                groups,
            )


def timeline(db, manifest: Manifest, ordinal: int, after: int, limit: int) -> dict:
    """Resolve an approved occurrence only. Old recipes, revoked and expired links yield 404."""
    db.execute(
        """SELECT b.id,b.object_id,a.id AS aid,a.result_meta
        FROM data.analysis_manifests m JOIN data.analysis_blocks b ON b.manifest_id=m.id
        JOIN data.analysis_bindings x ON x.block_id=b.id JOIN data.media_analyses a ON a.id=x.analysis_id
        WHERE m.source_id=%s AND m.content_id=%s AND m.version=%s AND m.manifest_sha256=%s
        AND m.policy_revision=%s AND (m.expires_at IS NULL OR m.expires_at>now())
        AND b.ordinal=%s AND b.block_kind='video' AND a.recipe_sha256=%s AND a.stage='video_timeline'""",
        (
            manifest.source_id,
            manifest.content_id,
            manifest.version,
            manifest.fingerprint,
            manifest.policy_revision,
            ordinal,
            video_recipe(),
        ),
    )
    item = db.fetchone()
    if not item:
        raise HTTPException(404, "evidence_unavailable")
    db.execute(
        """SELECT seq,structured FROM data.analysis_segments
        WHERE analysis_id=%s AND seq>%s ORDER BY seq LIMIT %s""",
        (item["aid"], after, limit + 1),
    )
    rows = db.fetchall()
    return {
        "kind": "video",
        "object_id": item["object_id"],
        "block_id": item["id"],
        "verification": "unverified",
        **item["result_meta"],
        "items": [{"seq": r["seq"], **r["structured"]} for r in rows[:limit]],
        "next_after": rows[limit - 1]["seq"] if len(rows) > limit else None,
    }
