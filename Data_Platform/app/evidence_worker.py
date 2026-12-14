"""Local evidence worker. Only jobs explicitly created through the version API are eligible."""

import time
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg2.extras import Json

from . import video_cache
from .analysis_config import AnalysisSettings
from .analysis_manifest import Manifest, coverage
from .auth import Actor
from .db import database
from .evidence_ocr import RECIPE, local_ocr
from .evidence_store import bind, cached, load_manifest, store_ocr
from .video_pipeline import process_video
from .video_probe import archived_video


def _claim(job_id: str | None) -> dict | None:
    settings = AnalysisSettings.from_env()
    scopes = [x.strip() for x in settings.scope.split(",")]
    if settings.mode != "manual_allowlist":
        return None
    recipes = [RECIPE]
    if video_cache.enabled():
        recipes.append(video_cache.video_recipe())
    with database() as db:
        db.execute(
            """SELECT t.*,m.content_id,m.version FROM data.analysis_tasks t
             JOIN data.analysis_manifests m ON t.manifest_id=m.id
             WHERE t.recipe_sha256=ANY(%s::text[]) AND (%s::uuid IS NULL OR t.id=%s)
             AND concat_ws('/',m.source_id,m.content_id,m.version)=ANY(%s)
             AND (t.state='queued' OR (t.state='running' AND t.lease_until<=now()))
             AND NOT EXISTS (SELECT 1 FROM data.analysis_tasks other WHERE other.source_id=t.source_id
                  AND other.state='running' AND other.lease_until>now())
             ORDER BY t.created_at LIMIT 1 FOR UPDATE OF t SKIP LOCKED""",
            (recipes, job_id, job_id, scopes),
        )
        job = db.fetchone()
        if not job:
            return None
        # Serialize claims per source, releasing all database locks before downloading bytes.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,731036))", (job["source_id"],))
        db.execute(
            """SELECT 1 FROM data.analysis_tasks WHERE source_id=%s
            AND state='running' AND lease_until>now()""",
            (job["source_id"],),
        )
        if db.fetchone():
            return None
        if job["attempts"] >= 3:
            db.execute(
                """UPDATE data.analysis_tasks SET state='failed',lease_id=NULL,lease_until=NULL,
                error_code='lease_exhausted',finished_at=now() WHERE id=%s""",
                (job["id"],),
            )
            return None
        job["lease_id"] = str(uuid4())
        db.execute(
            """UPDATE data.analysis_tasks SET state='running',attempts=attempts+1,
            lease_id=%s,lease_until=now()+interval '5 minutes' WHERE id=%s""",
            (job["lease_id"], job["id"]),
        )
        return job


def _verify(db, job: dict) -> Manifest:
    db.execute(
        """SELECT role FROM identity.memberships m WHERE org_id=%s AND user_id=%s
       AND coalesce(to_jsonb(m)->>'status','active') IN ('legacy','active')
       AND (coalesce(to_jsonb(m)->>'status','active')<>'legacy'
            OR (to_jsonb(m)->>'legacy_until')::timestamptz>now())""",
        (job["org_id"], job["user_id"]),
    )
    member = db.fetchone()
    if not member:
        raise HTTPException(403, "membership_changed")
    actor = Actor(job["org_id"], job["user_id"], member["role"])
    video = job["recipe_sha256"] != RECIPE
    manifest = load_manifest(
        db, actor, UUID(str(job["content_id"])), job["version"], write=True, video=video
    )
    if manifest.plan(video_cache.video_recipe() if video else RECIPE) != job["plan_sha256"]:
        raise HTTPException(409, "plan_changed")
    db.execute(
        """UPDATE data.analysis_tasks SET lease_until=now()+interval '5 minutes'
        WHERE id=%s AND lease_id=%s AND state='running' AND lease_until>now()""",
        (job["id"], job["lease_id"]),
    )
    if not db.rowcount:
        raise HTTPException(409, "lease_lost")
    return manifest


def _finish(
    db, job: dict, state: str, code: str | None = None, checkpoint: dict | None = None
) -> None:
    db.execute(
        """UPDATE data.analysis_tasks SET state=%s,lease_id=NULL,lease_until=NULL,
        finished_at=now(),error_code=%s,checkpoint=coalesce(%s,checkpoint)
        WHERE id=%s AND lease_id=%s AND lease_until>now()""",
        (
            state,
            code,
            Json(checkpoint) if checkpoint is not None else None,
            job["id"],
            job["lease_id"],
        ),
    )


def _videos(job: dict) -> None:
    from botocore.exceptions import BotoCoreError, ClientError

    from .video_pipeline import MEDIA_ERRORS

    errors = {}
    with database() as db:
        manifest = _verify(db, job)
        hits = video_cache.reuse(db, manifest, job["manifest_id"])
    for sha, oid in manifest.videos.items():
        if hits.get(sha, {}).get("state") == "succeeded":
            continue
        with database() as db:
            _verify(db, job)
            db.execute(
                """SELECT object_key,media_type FROM data.content_objects
               WHERE id=%s AND sha256=%s AND kind='video' AND status='ready'""",
                (oid, sha),
            )
            obj = db.fetchone()
        if not obj:
            raise HTTPException(409, "object_changed")
        cache = video_cache.Checkpoints(job, manifest, sha, _verify)
        try:
            mime = obj["media_type"]
            with archived_video(obj["object_key"], sha, mime) as path:
                hits[sha] = process_video(path, mime, cache)
        except (*MEDIA_ERRORS, BotoCoreError, ClientError, OverflowError) as exc:
            errors[sha] = "checksum_mismatch" if str(exc) == "Checksum mismatch" else "video_failed"
    with database() as db:
        manifest = _verify(db, job)
        final = video_cache.progress(manifest, hits, errors)
        _finish(db, job, final["coverage"], "video_failed" if errors else None, final)


def work_once(job_id: str | None = None) -> bool:
    """Process a single submitted version. Inference runs outside transactions. DB errors propagate."""
    job = _claim(job_id)
    if not job:
        return False
    errors = {}
    try:
        if job["recipe_sha256"] != RECIPE:
            _videos(job)
            return True
        with database() as db:
            manifest = _verify(db, job)
        for sha, oid in manifest.images.items():
            with database() as db:
                manifest = _verify(db, job)
                hit = cached(db, manifest).get(sha)
                if hit:
                    bind(db, job["manifest_id"], sha, hit["id"])
                    continue
                db.execute(
                    """SELECT object_key FROM data.content_objects
                       WHERE id=%s AND sha256=%s AND status='ready'""",
                    (oid, sha),
                )
                key = db.fetchone()["object_key"]
            try:
                meta, words = local_ocr(key, sha)
            except Exception as exc:
                safe = {
                    "local_ocr_removed",
                    "image_too_large",
                    "checksum_mismatch",
                    "engine_changed",
                    "invalid_box",
                    "unsupported_image",
                    "invalid_tsv",
                    "too_many_words",
                }
                errors[sha] = (
                    str(exc) if isinstance(exc, ValueError) and str(exc) in safe else "ocr_failed"
                )
                continue
            with database() as db:
                manifest = _verify(db, job)
                store_ocr(db, job["source_id"], job["manifest_id"], sha, meta, words)
                progress = coverage(manifest, cached(db, manifest), errors)
                db.execute(
                    "UPDATE data.analysis_tasks SET checkpoint=%s WHERE id=%s AND lease_id=%s",
                    (Json(progress), job["id"], job["lease_id"]),
                )
        with database() as db:
            manifest = _verify(db, job)
            final = coverage(manifest, cached(db, manifest), errors)
            _finish(db, job, final["coverage"], "page_failed" if errors else None, final)
    except HTTPException as exc:
        with database() as db:
            _finish(
                db,
                job,
                "revoked" if exc.status_code in {403, 404} else "failed",
                "scope_or_plan_changed",
            )
    return True


def purge_expired() -> int:
    """Remove at most 50 expired evidence manifests, cascading orphaned word boxes."""
    with database() as db:
        db.execute("""DELETE FROM data.analysis_manifests WHERE id IN (
            SELECT id FROM data.analysis_manifests WHERE expires_at<=now()
            ORDER BY expires_at LIMIT 50 FOR UPDATE SKIP LOCKED)""")
        return db.rowcount


if __name__ == "__main__":
    while True:
        purge_expired()
        if not work_once():
            time.sleep(3)
