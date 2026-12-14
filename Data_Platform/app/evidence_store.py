"""Read and persist source-authorized evidence without modifying original content."""

import os
from uuid import UUID

from fastapi import HTTPException
from psycopg2.extras import Json, execute_values

from .analysis_config import AnalysisSettings
from .analysis_manifest import Manifest, build_manifest, digest
from .auth import Actor
from .evidence_ocr import ENGINE, RECIPE
from .sources import visible_source


def load_manifest(
    db,
    actor: Actor,
    content_id: UUID,
    version: int,
    *,
    write: bool = False,
    video: bool = False,
    realtime: bool = False,
) -> Manifest:
    """Recheck original source, version, policy and object lifetimes. Raise 404/403 when unavailable."""
    db.execute(
        """SELECT c.id,c.source_id,c.author_name,c.platform,v.version,v.content_hash,
          v.snapshot,v.created_at,i.imported_at,s.scope,s.business_status,s.access_status,
          (v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)) AS visible
        FROM data.contents c JOIN data.content_versions v ON c.id=v.content_id
        JOIN data.manual_inputs i ON i.id=v.input_id
        JOIN data.source_contents l ON (l.source_id,l.content_id)=(c.source_id,c.id)
        JOIN data.sources s ON s.id=c.source_id
        WHERE c.id=%s AND v.version=%s AND c.status='active' AND s.org_id=%s
          AND (s.scope='organization' OR s.owner_id=%s)"""
        + (" FOR SHARE OF c,v" if write else ""),
        (str(content_id), version, actor.org_id, actor.user_id),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(404, "Version not found")
    source = row["source_id"]
    if write:
        visible_source(db, actor, UUID(str(source)), write=True)
    if realtime:
        # The live reader can only inspect the selected version. It cannot grant a G job.
        if write or not video or os.getenv("DP_LIVE_SUMMARY") != "manual":
            raise HTTPException(403, "live_disabled")
        db.execute(
            """SELECT 1 FROM identity.memberships
               WHERE org_id=%s AND user_id=%s AND role=%s AND status='active'""",
            (actor.org_id, actor.user_id, actor.role),
        )
        if not db.fetchone():
            raise HTTPException(403, "member_login_required")
    elif not AnalysisSettings.from_env().permits(source, content_id, version):
        raise HTTPException(403, "outside_manual_scope")
    db.execute(
        """SELECT kind,storage_allowed,changed_at,retention_days,
            (CASE WHEN kind='body' THEN %s ELSE %s END)+make_interval(days=>retention_days) AS until_at,
            retention_days IS NULL OR %s+make_interval(days=>retention_days)>now() AS active
        FROM data.retention_policies
        WHERE source_id=%s AND (kind IN ('body','image','summary','transcript') OR (%s AND kind='video'))
        ORDER BY kind"""
        + (" FOR SHARE" if write else ""),
        (row["imported_at"], row["created_at"], row["created_at"], source, video),
    )
    policies = db.fetchall()
    allowed = {p["kind"] for p in policies if p["storage_allowed"] and p["active"]}
    if row["business_status"] == "archived" or not row["visible"] or "body" not in allowed:
        raise HTTPException(403, "retention_not_allowed")
    # Only source managers can be offered an ephemeral grant. A policy that exists,
    # including one that is denied or expired, always wins. No other caller can opt in.
    present = {p["kind"] for p in policies}
    offer = (
        realtime
        and row["platform"] == "x"
        and "summary" not in present
        and os.getenv("DP_LIVE_X_ONCE") in {"deepseek", "deepseek_glm"}
        and row["business_status"] == "active"
        and row["access_status"] not in ("restricted", "unavailable")
        and (row["scope"] == "personal" or actor.role == "admin")
    )
    if "summary" not in allowed and not offer:
        raise HTTPException(403, "retention_not_allowed")
    originals_only = offer and "transcript" not in present
    row["image_allowed"] = "image" in allowed and (originals_only or "transcript" in allowed)
    row["video_mode"] = video
    row["video_allowed"] = (
        video and "video" in allowed and (originals_only or "transcript" in allowed)
    )
    row["policy_revision"] = digest(
        [(p["kind"], p["storage_allowed"], p["retention_days"], p["changed_at"]) for p in policies]
    )
    expiries = [p["until_at"] for p in policies if p["kind"] in allowed and p["until_at"]]
    objects = []
    if row["image_allowed"] or row["video_allowed"]:
        db.execute(
            """SELECT o.id,o.kind,o.source_url,o.status,o.sha256,o.presentation->>'ref' AS ref,
              coalesce(o.presentation->>'role',o.kind) AS role,
              o.object_key IS NOT NULL AND o.status='ready' AS usable,
              least(o.expires_at,o.created_at+make_interval(days=>p.retention_days),
                     o.created_at+make_interval(days=>t.retention_days)) AS until_at
          FROM data.content_objects o
          JOIN data.retention_policies p ON p.source_id=%s AND p.kind=o.kind AND p.storage_allowed
          LEFT JOIN data.retention_policies t ON t.source_id=p.source_id AND t.kind='transcript'
          WHERE o.content_id=%s AND o.version=%s AND o.kind IN ('image','video')
            AND (t.storage_allowed OR (%s AND t.kind IS NULL))
            AND o.status IN ('reference','pending','ready')
            AND (o.expires_at IS NULL OR o.expires_at>now())
            AND (p.retention_days IS NULL OR o.created_at+make_interval(days=>p.retention_days)>now())
            AND (t.retention_days IS NULL OR o.created_at+make_interval(days=>t.retention_days)>now())
          ORDER BY (o.presentation->>'position')::int NULLS LAST,o.created_at,o.id"""
            # The policy query above already locks all participating policies for writes.
            + (" FOR SHARE OF o,p" if write else ""),
            (source, str(content_id), version, originals_only),
        )
        objects = db.fetchall()
        expiries.extend(o["until_at"] for o in objects if o["until_at"])
    row["expires_at"] = min(expiries, default=None)
    manifest = build_manifest(row, objects)
    if offer:
        manifest.metadata["x_once"] = {
            "reuse": "transcript" in allowed,
            "visual": os.getenv("DP_LIVE_X_ONCE") == "deepseek_glm"
            and os.getenv("DP_LIVE_VIDEO") == "true",
        }
    return manifest


def cached(db, manifest: Manifest) -> dict[str, dict]:
    """Find file results with a live, same-source binding. Matching text alone is insufficient."""
    db.execute(
        """SELECT a.id,a.media_sha256,a.result_meta FROM data.media_analyses a
        WHERE a.source_id=%s AND a.media_sha256=ANY(%s::text[])
        AND stage='ocr' AND input_sha256=media_sha256 AND recipe_sha256=%s
        AND EXISTS (SELECT 1 FROM data.analysis_bindings x JOIN data.analysis_blocks b ON b.id=x.block_id
          JOIN data.analysis_manifests m ON m.id=b.manifest_id
          WHERE x.analysis_id=a.id AND m.policy_revision=%s AND (m.expires_at IS NULL OR m.expires_at>now()))""",
        (manifest.source_id, list(manifest.images), RECIPE, manifest.policy_revision),
    )
    return {r["media_sha256"]: r for r in db.fetchall()}


def save_manifest(db, manifest: Manifest) -> str:
    """Persist immutable order once. Must be called with the source locked."""
    args = (
        manifest.source_id,
        manifest.content_id,
        manifest.version,
        manifest.fingerprint,
        manifest.policy_revision,
    )
    db.execute(
        """SELECT id FROM data.analysis_manifests WHERE
        (source_id,content_id,version,manifest_sha256,policy_revision)=(%s,%s,%s,%s,%s)""",
        args,
    )
    existing = db.fetchone()
    if existing:
        return existing["id"]
    db.execute(
        """INSERT INTO data.analysis_manifests
        (source_id,content_id,version,manifest_sha256,policy_revision,layout_source,expected,expires_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (*args, manifest.layout, Json(manifest.metadata), manifest.expires_at),
    )
    mid = db.fetchone()["id"]
    execute_values(
        db,
        """INSERT INTO data.analysis_blocks
        (manifest_id,source_id,content_id,version,ordinal,block_kind,role,paragraph_id,object_id,
         declared_ref,page_no,text_sha256,media_sha256,availability,metadata) VALUES %s""",
        [
            (
                mid,
                *args[:3],
                b["ordinal"],
                b["block_kind"],
                b["role"],
                b["paragraph_id"],
                b["object_id"],
                b["declared_ref"],
                b["page_no"],
                b["text_sha256"],
                b["media_sha256"],
                b["availability"],
                Json(b["metadata"]),
            )
            for b in manifest.blocks
        ],
    )
    return mid


def bind(db, mid: str, sha: str, aid: str) -> None:
    """Bind a file to every occurrence of the corresponding hash in this approved version."""
    db.execute(
        """INSERT INTO data.analysis_bindings (block_id,analysis_id,source_id,media_sha256)
        SELECT id,%s,source_id,media_sha256 FROM data.analysis_blocks
        WHERE manifest_id=%s AND media_sha256=%s AND availability='ready' ON CONFLICT DO NOTHING""",
        (aid, mid, sha),
    )


def store_ocr(db, source: str, mid: str, sha: str, meta: dict, words: list[dict]) -> None:
    """Publish a complete file checkpoint, segments and bindings atomically."""
    db.execute(
        """INSERT INTO data.media_analyses
        (source_id,media_sha256,stage,input_sha256,recipe_sha256,model_name,model_revision,result_sha256,result_meta)
        VALUES (%s,%s,'ocr',%s,%s,'tesseract',%s,%s,%s)
        RETURNING id""",
        (source, sha, sha, RECIPE, ENGINE, digest(words), Json(meta)),
    )
    aid = db.fetchone()["id"]
    execute_values(
        db,
        """INSERT INTO data.analysis_segments
        (analysis_id,seq,kind,text,bbox,confidence,quality,structured) VALUES %s""",
        [
            (
                aid,
                i,
                "ocr_word",
                w["text"],
                Json(w["bbox"]),
                w["confidence"],
                w["quality"],
                Json(w["structured"]),
            )
            for i, w in enumerate(words, 1)
        ],
        page_size=500,
    )
    bind(db, mid, sha, aid)
