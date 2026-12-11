"""Generate, lease and archive Qwen speech jobs outside the HTTP request."""

import hashlib
import logging
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from uuid import uuid4

from fastapi import HTTPException

from . import object_store, qwen_tts
from .auth import Actor
from .db import database
from .speech import allowed
from .storage import audit

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


def claim() -> dict | None:
    """Take an available job and recover leases abandoned by a stopped worker."""
    with database() as cursor:
        cursor.execute(
            """UPDATE data.speech_jobs SET status='failed',error_code='lease_expired',
                       finished_at=now(),lease_id=NULL,lease_until=NULL
               WHERE status='running' AND lease_until<=now() AND attempts>=%s""",
            (MAX_ATTEMPTS,),
        )
        cursor.execute(
            """SELECT j.*,m.role FROM data.speech_jobs j
               JOIN identity.memberships m ON m.org_id=j.org_id AND m.user_id=j.user_id
               LEFT JOIN data.speech_model_settings cfg ON cfg.org_id=j.org_id
               WHERE coalesce(cfg.enabled,true) AND j.attempts<%s AND
                     ((j.status='queued' AND j.ready_at<=now()) OR
                      (j.status='running' AND j.lease_until<=now()))
               ORDER BY j.background,NOT EXISTS (
                   SELECT 1 FROM data.speech_provider_tasks t WHERE t.job_id=j.id AND t.cleaned_at IS NULL
               ),j.ready_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED""",
            (MAX_ATTEMPTS,),
        )
        job = cursor.fetchone()
        if job is None:
            return None
        job["lease_id"] = str(uuid4())
        job["attempts"] += 1
        cursor.execute(
            """UPDATE data.speech_jobs SET status='running',attempts=%s,lease_id=%s,
                       lease_until=now()+interval '15 minutes',error_code=NULL WHERE id=%s""",
            (job["attempts"], job["lease_id"], job["id"]),
        )
        return job


def current_input(cursor, job: dict) -> dict:
    actor = Actor(job["org_id"], job["user_id"], job["role"])
    policy = allowed(
        cursor,
        job["content_id"],
        job["version"],
        actor,
        job["text_source"],
        job["narration_format"],
        job["language"],
    )
    if hashlib.sha256(policy["body"].encode()).hexdigest() != job["input_sha256"]:
        raise HTTPException(409, "Speech input changed")
    return policy


def keep_lease(job: dict) -> None:
    with database() as cursor:
        cursor.execute(
            """UPDATE data.speech_jobs SET lease_until=now()+interval '15 minutes'
               WHERE id=%s AND lease_id=%s AND status='running' AND lease_until>now()""",
            (job["id"], job["lease_id"]),
        )
        if cursor.rowcount != 1:
            raise HTTPException(409, "Speech job lease was lost")
        current_input(cursor, job)


def track_provider_task(job: dict, provider_url: str, task_id: str) -> None:
    """Persist a Qwen task ID before polling, so cleanup survives a worker restart."""
    with database() as cursor:
        cursor.execute(
            """INSERT INTO data.speech_provider_tasks(provider_url,task_id,job_id,lease_id)
               VALUES (%s,%s,%s,%s)""",
            (provider_url, task_id, job["id"], job["lease_id"]),
        )


def clean_provider_task() -> bool:
    """Remove a Qwen artifact when its generation attempt is over."""
    with database() as cursor:
        cursor.execute(
            """SELECT t.* FROM data.speech_provider_tasks t
               JOIN data.speech_jobs j ON j.id=t.job_id
               WHERE t.cleaned_at IS NULL AND t.next_cleanup_at<=now()
                 AND j.status IN ('succeeded','failed','revoked')
               ORDER BY t.next_cleanup_at LIMIT 1 FOR UPDATE OF t SKIP LOCKED"""
        )
        task = cursor.fetchone()
        if task is None:
            return False
        key = (task["provider_url"], task["task_id"])
        try:
            qwen_tts.delete_task(*key)
        except OSError as error:
            reason = (
                f"tts_http_{error.code}" if isinstance(error, HTTPError) else type(error).__name__
            )
            delay = min(3600, 15 * 2 ** min(task["cleanup_attempts"], 8))
            cursor.execute(
                """UPDATE data.speech_provider_tasks SET cleanup_attempts=cleanup_attempts+1,
                       next_cleanup_at=now()+make_interval(secs=>%s),cleanup_error=%s
                   WHERE provider_url=%s AND task_id=%s""",
                (delay, reason, *key),
            )
            log.warning(
                "Qwen cleanup for speech job %s will retry after %s", task["job_id"], reason
            )
        else:
            cursor.execute(
                """UPDATE data.speech_provider_tasks SET cleaned_at=now(),cleanup_error=NULL
                   WHERE provider_url=%s AND task_id=%s""",
                key,
            )
        return True


def archive(job: dict, path: Path, duration: float) -> None:
    """Reserve the object and only publish it after upload and authorization checks."""
    with path.open("rb") as audio:
        digest = hashlib.file_digest(audio, "sha256").hexdigest()
    dimensions = tuple(
        job[name]
        for name in (
            "content_id",
            "version",
            "model",
            "voice",
            "language",
            "text_source",
            "narration_format",
        )
    )
    object_id = str(uuid4())
    key = f"media/audio/{object_id}.flac"
    with database() as cursor:
        policy = current_input(cursor, job)
        cursor.execute(
            """INSERT INTO data.content_objects(id,content_id,version,kind,object_key,sha256,
                                media_type,status,expires_at)
               VALUES (%s,%s,%s,'audio',%s,%s,'audio/flac','pending',now()+make_interval(days=>%s))""",
            (object_id, job["content_id"], job["version"], key, digest, policy["retention_days"]),
        )
    try:
        object_store.ensure_bucket()
        object_store.client().upload_file(
            str(path), object_store.BUCKET, key, ExtraArgs={"ContentType": "audio/flac"}
        )
        with database() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                ("|".join(map(str, dimensions)),),
            )
            cursor.execute(
                """SELECT 1 FROM data.speech_jobs WHERE id=%s AND lease_id=%s
                   AND status='running' AND lease_until>now() FOR UPDATE""",
                (job["id"], job["lease_id"]),
            )
            if not cursor.fetchone():
                raise HTTPException(409, "Speech job lease was lost")
            policy = current_input(cursor, job)
            cursor.execute(
                """UPDATE data.content_objects SET status='ready',expires_at=now()+make_interval(days=>%s)
                   WHERE id=%s AND status='pending' RETURNING id""",
                (policy["retention_days"], object_id),
            )
            if not cursor.fetchone():
                raise HTTPException(409, "Audio storage permission changed")
            cursor.execute(
                """SELECT object_id FROM data.speech_assets
                   WHERE (content_id,version,model,voice,language,text_source,narration_format)=(%s,%s,%s,%s,%s,%s,%s)
                   FOR UPDATE""",
                dimensions,
            )
            old = cursor.fetchone()
            cursor.execute(
                """INSERT INTO data.speech_assets(content_id,version,model,voice,language,text_source,
                                                     narration_format,input_sha256,object_id,duration_seconds)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT ON CONSTRAINT speech_asset_dimensions
                   DO UPDATE SET input_sha256=excluded.input_sha256,object_id=excluded.object_id,
                                 duration_seconds=excluded.duration_seconds,generated_at=now()
                   RETURNING id""",
                (*dimensions, job["input_sha256"], object_id, duration),
            )
            asset_id = cursor.fetchone()["id"]
            if old:
                cursor.execute(
                    "UPDATE data.content_objects SET status='deleting' WHERE id=%s AND status='ready'",
                    (old["object_id"],),
                )
            cursor.execute(
                """UPDATE data.speech_jobs SET status='succeeded',asset_id=%s,finished_at=now(),
                           lease_id=NULL,lease_until=NULL WHERE id=%s""",
                (asset_id, job["id"]),
            )
            audit(
                cursor,
                policy["source_id"],
                object_id,
                job["user_id"],
                "speech_generated",
                policy["basis"],
            )
    except Exception:
        with database() as cursor:
            cursor.execute(
                "UPDATE data.content_objects SET status='deleting',object_key=%s WHERE id=%s AND status<>'ready'",
                (key, object_id),
            )
        raise


def record_failure(job: dict, error: Exception) -> None:
    revoked = isinstance(error, HTTPException)
    interrupted = isinstance(error, qwen_tts.SpeechInterrupted)
    retryable = (
        not revoked
        and not interrupted
        and (not isinstance(error, HTTPError) or error.code >= 500 or error.code in (408, 429))
    )
    retry = retryable and job["attempts"] < MAX_ATTEMPTS
    status = "revoked" if revoked else "queued" if retry else "failed"
    if revoked:
        reason = "input_or_permission_changed"
    elif interrupted:
        reason = "speech_interrupted"
    elif isinstance(error, HTTPError):
        reason = f"tts_http_{error.code}"
    elif isinstance(error, URLError):
        reason = "tts_unreachable"
    elif isinstance(error, TimeoutError):
        reason = "tts_timeout"
    else:
        reason = type(error).__name__
    log.warning("Speech job %s %s with %s", job["id"], status, reason)
    with database() as cursor:
        cursor.execute(
            """UPDATE data.speech_jobs SET status=%s,error_code=%s,lease_id=NULL,lease_until=NULL,
                       ready_at=now()+make_interval(secs=>%s),
                       finished_at=CASE WHEN %s THEN NULL ELSE now() END
               WHERE id=%s AND lease_id=%s""",
            (status, reason, 10 * job["attempts"], retry, job["id"], job["lease_id"]),
        )


def process_one() -> bool:
    """Run a single eligible job, returning whether one was claimed."""
    job = claim()
    if job is None:
        return False
    try:
        with database() as cursor:
            text = current_input(cursor, job)["body"]
            cursor.execute(
                """SELECT provider_url,task_id FROM data.speech_provider_tasks
                   WHERE job_id=%s AND cleaned_at IS NULL ORDER BY next_cleanup_at""",
                (job["id"],),
            )
            previous_tasks = [(row["provider_url"], row["task_id"]) for row in cursor.fetchall()]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "speech.flac"
            duration = qwen_tts.render(
                text,
                job["language"],
                job["voice"],
                path,
                lambda: keep_lease(job),
                lambda provider_url, task_id: track_provider_task(job, provider_url, task_id),
                previous_tasks,
                stream=True,
            )
            archive(job, path, duration)
    except Exception as error:
        record_failure(job, error)
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            cleaned = clean_provider_task()
            if process_one() or cleaned:
                continue
        except Exception:
            log.exception("Speech queue is unavailable")
        time.sleep(2)
