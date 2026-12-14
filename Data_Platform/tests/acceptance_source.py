"""026: read only the eight release-review versions via the existing API container.
The stream is private. Use the bounded local runner, never print it or redirect to disk.
"""

import hashlib
import json
import os
import sys
from time import perf_counter
from uuid import UUID

from app import object_store
from app.article_detail import article_detail
from app.auth import Actor
from app.db import database
from app.enrichment import result

SAMPLES = {
    "faf33966": 1,
    "981a3072": 1,
    "faf45c42": 3,
    "7b8a193b": 1,
    "3ac75d9a": 1,
    "ba0699a5": 1,
    "d5d61ab4": 2,
    "d844a85f": 1,
}


def _reference(url):
    return hashlib.sha256(url.encode()).hexdigest() if url else None


def _send(data):
    sys.stdout.buffer.write(json.dumps(data, default=str).encode() + b"\n")
    sys.stdout.buffer.flush()


def _sample(prefix, version):
    with database() as db:
        db.execute("SHOW transaction_read_only")
        if db.fetchone()["transaction_read_only"] != "on":
            raise RuntimeError("read only required")
        db.execute(
            """SELECT c.id,c.platform,c.source_id,c.author_name,v.version,v.content_hash,
                     v.snapshot,s.org_id,coalesce(s.owner_id,s.created_by) user_id,m.role
                FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                JOIN data.sources s ON s.id=c.source_id JOIN data.source_contents sc
                ON sc.content_id=c.id AND sc.source_id=s.id
                JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=coalesce(s.owner_id,s.created_by)
                WHERE left(c.id::text,8)=%s AND v.version=%s AND v.body_erased_at IS NULL
                AND data.body_visible(c.source_id,c.id,v.version) AND c.status='active'
                AND s.business_status='active' AND m.status='active'""",
            (prefix, version),
        )
        rows = db.fetchall()
        if len(rows) != 1:
            raise RuntimeError("ambiguous or unavailable release sample")
        r = rows[0]
        actor = Actor(r.pop("org_id"), r.pop("user_id"), r.pop("role"))
        cid = UUID(str(r["id"]))
        detail = article_detail(cid, actor, version)
        if detail.body_text != r["snapshot"]["body_text"]:
            raise RuntimeError("version mismatch")
        # Probe the same authorized read handler without HTTP or a queued job.
        ms = []
        for _ in range(5):
            t = perf_counter()
            state = result(cid, version, actor)
            ms.append(round((perf_counter() - t) * 1000, 1))
        report = {
            "id": prefix,
            "platform": r["platform"],
            "version": version,
            "chars": detail.body_chars,
            "images": detail.image_count,
            "videos": detail.video_count,
            "summary": len(state.get("summary") or ""),
            "read_ms": ms,
        }
        db.execute(
            """SELECT kind FROM data.retention_policies p JOIN data.content_versions v
          ON v.content_id=%s AND v.version=%s WHERE p.source_id=%s AND p.storage_allowed
          AND (p.retention_days IS NULL OR v.created_at+make_interval(days=>p.retention_days)>now())""",
            (str(cid), version, r["source_id"]),
        )
        rights = {i["kind"] for i in db.fetchall()}
        if r["platform"] == "x":
            if "summary" in rights or "transcript" in rights or state["can_generate"]:
                raise RuntimeError("review X rights again")
            _send({"report": report, "blocked": True})
            return
        if not {"body", "summary"} <= rights:
            raise RuntimeError("no permission")
        r.update(
            image_allowed={"image", "transcript"} <= rights,
            video_mode=True,
            video_allowed={"video", "transcript"} <= rights,
            expires_at=None,
            policy_revision="review",
        )
        db.execute(
            """SELECT o.id,o.kind,o.media_type,o.sha256,o.status,o.object_key,o.source_url,
          coalesce(o.presentation->>'role',o.kind) AS role, o.presentation->>'ref' AS ref,
          true AS usable FROM data.summary_objects(%s,%s) o
          JOIN data.retention_policies p ON p.source_id=%s AND p.kind='transcript'
          WHERE p.storage_allowed AND (p.retention_days IS NULL OR
          o.created_at+make_interval(days=>p.retention_days)>now())
          ORDER BY (o.presentation->>'position')::int NULLS LAST,o.created_at,o.id""",
            (str(cid), version, r["source_id"]),
        )
        assets = db.fetchall()
        if len(assets) > 20:
            raise RuntimeError("scope limit")
        segments = []
        media = []
        for obj in assets:
            if not r[obj["kind"] + "_allowed"]:
                raise RuntimeError("media denied")
            if obj["kind"] == "video":
                if prefix != "d844a85f":
                    raise RuntimeError("unexpected video")
                db.execute(
                    """SELECT s.kind,s.start_ms,s.end_ms,s.text
                   FROM data.content_transcripts t JOIN data.content_transcript_segments s ON s.transcript_id=t.id
                   WHERE t.object_id=%s AND t.input_content_version=%s AND t.processing_status='succeeded'
                   AND t.model_name='paraformer-zh-onnx-v2.0.4-segmented-v1'
                   ORDER BY s.start_ms,s.kind""",
                    (obj["id"], version),
                )
                segments = db.fetchall()
                if not segments or len(segments) > 50000:
                    raise RuntimeError("no reusable transcript")
            obj["source_url"] = _reference(obj.get("source_url"))
            media.append(obj.pop("object_key"))
        snap = {
            k: v
            for k, v in r["snapshot"].items()
            if k
            in {
                "title",
                "body_text",
                "reading_layout",
                "published_at",
                "published_precision",
                "author_name",
                "xiaohongshu_media",
                "wechat_media",
                "douyin_media",
            }
        }
        r["snapshot"] = snap
        if r["platform"] == "xiaohongshu":
            snap["xiaohongshu_media"] = {"images": [{}] * len(snap["xiaohongshu_media"]["images"])}
        for entry in (snap.get("wechat_media") or []) + (snap.get("douyin_media") or []):
            if r["platform"] == "wechat" and not entry.get("ref"):
                raw = json.dumps(
                    [entry.get("role", "image"), entry.get("url"), entry.get("marker")],
                    ensure_ascii=False,
                )
                entry["ref"] = hashlib.sha256(raw.encode()).hexdigest()
            entry["url"] = _reference(entry.get("url"))
        r["source_id"] = prefix
        _send({"report": report, "row": r, "assets": assets, "segments": segments})
        for key, obj in zip(media, assets, strict=True):
            reply = object_store.client().get_object(Bucket=object_store.BUCKET, Key=key)
            size = reply["ContentLength"]
            if not 0 < size <= (512 if obj["kind"] == "video" else 20) * 1024**2:
                raise RuntimeError("size limit")
            _send(size)
            try:
                for chunk in reply["Body"].iter_chunks(chunk_size=1024**2):
                    sys.stdout.buffer.write(chunk)
            finally:
                reply["Body"].close()
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    if os.getenv("DP_REVIEW_PIPE") != "026-local-only" or sys.stdout.isatty():
        raise SystemExit("Use the 026 runner only")
    for key, value in SAMPLES.items():
        _sample(key, value)
