"""Prepare authorized media articles for a three-second summary transition."""

from .auth import Actor
from .db import database
from .deepseek import DEFAULT_MODEL
from .enrichment import CLOUD_PROMPT, queue_summary
from .media import MODELS
from .qwen_tts import MODEL, VOICES
from .speech import SpeechRequest, enqueue

BACKGROUND_LIMIT = 4


def queue_transcripts(cursor) -> bool:
    """Queue bounded OCR and ASR work using the existing media worker."""
    cursor.execute(
        """INSERT INTO data.content_transcripts(object_id,model_name,input_content_version)
           SELECT o.id, model.name, o.version FROM data.contents c
           JOIN data.retention_policies summary ON summary.source_id=c.source_id
                AND summary.kind='summary' AND summary.storage_allowed
           JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version AND NOT v.reading_repair
           JOIN data.retention_policies transcript ON transcript.source_id=c.source_id
                AND transcript.kind='transcript' AND transcript.storage_allowed
           CROSS JOIN LATERAL data.summary_objects(c.id,c.version) o
           CROSS JOIN LATERAL (SELECT CASE o.kind WHEN 'video' THEN %s ELSE %s END AS name) model
           WHERE c.status='active' AND (transcript.retention_days IS NULL OR
                o.created_at+make_interval(days=>transcript.retention_days)>now())
             AND (summary.retention_days IS NULL OR v.created_at+make_interval(days=>summary.retention_days)>now())
             AND NOT EXISTS (SELECT 1 FROM data.content_transcripts t WHERE t.object_id=o.id AND t.model_name=model.name)
           ORDER BY c.collected_at DESC,o.id
           LIMIT greatest(0, 8-(SELECT count(*) FROM data.content_transcripts
               WHERE processing_status IN ('queued','running'))) ON CONFLICT(object_id,model_name) DO NOTHING""",
        (MODELS["video"], MODELS["image"]),
    )
    return cursor.rowcount > 0


def queue_media_summary(cursor) -> bool:
    """Backfill eligible articles and refresh results when their media becomes available."""
    cursor.execute(
        """SELECT c.id,c.version,origin.digest FROM data.contents c
           JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version AND NOT v.reading_repair
           JOIN data.retention_policies summary ON summary.source_id=c.source_id
                AND summary.kind='summary' AND summary.storage_allowed
           CROSS JOIN LATERAL data.summary_candidate(c.id,c.version) origin
           LEFT JOIN data.content_processing_runs r ON (r.content_id,r.input_content_version,r.model_name,r.prompt_version)
                =(c.id,c.version,%s,%s)
           WHERE c.status='active' AND (r.id IS NULL OR (
                r.processing_status NOT IN ('queued','running') AND r.input_sha256 IS DISTINCT FROM origin.digest))
             AND (origin.stage IS NULL OR (origin.stage='waiting_media' AND c.collected_at<now()-interval '10 minutes'))
             AND (SELECT count(*) FROM data.content_processing_runs WHERE processing_status IN ('queued','running'))<16
           ORDER BY c.collected_at DESC,c.id LIMIT 1""",
        (DEFAULT_MODEL, CLOUD_PROMPT),
    )
    row = cursor.fetchone()
    if not row:
        return False
    queue_summary(
        cursor,
        row["id"],
        row["version"],
        row["digest"],
        retry=False,
    )
    return True


def queue_summary_speech(cursor) -> bool:
    """Fill only missing voices, leaving capacity for interactive requests."""
    cursor.execute(
        "SELECT count(*) AS total FROM data.speech_jobs WHERE background AND status IN ('queued','running')"
    )
    capacity = BACKGROUND_LIMIT - cursor.fetchone()["total"]
    if capacity <= 0:
        return False
    cursor.execute(
        """SELECT c.id,c.version,s.org_id,m.user_id,m.role, requested.voice FROM data.contents c
           JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version AND NOT v.reading_repair
           JOIN data.sources s ON s.id=c.source_id
           JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=coalesce(s.owner_id,s.created_by)
           JOIN data.retention_policies p ON p.source_id=s.id AND p.kind='audio' AND p.storage_allowed
           LEFT JOIN data.speech_model_settings cfg ON cfg.org_id=s.org_id
           CROSS JOIN unnest(%s::text[]) requested(voice)
           CROSS JOIN LATERAL (SELECT encode(sha256(convert_to(
               data.speech_narration(c.id,c.version,'summary','with_intro','zh-CN'),'UTF8')),'hex') AS digest) origin
           WHERE c.status='active' AND coalesce(cfg.enabled,true) AND origin.digest IS NOT NULL
             AND data.listen_media_kind(c.id,c.version) IS NOT NULL
             AND NOT EXISTS (
                 SELECT 1 FROM data.speech_assets a JOIN data.content_objects o ON o.id=a.object_id
                 WHERE (a.content_id,a.version,a.model,a.voice,a.language,a.text_source,a.narration_format,a.input_sha256)
                   =(c.id,c.version,%s,requested.voice,'zh-CN','summary','with_intro',origin.digest)
                   AND o.status='ready' AND (o.expires_at IS NULL OR o.expires_at>now())
             )
             AND NOT EXISTS (
                 SELECT 1 FROM data.speech_jobs j
                 WHERE (j.org_id,j.content_id,j.version,j.model,j.voice,j.language,j.text_source,j.narration_format,j.input_sha256)
                   =(s.org_id,c.id,c.version,%s,requested.voice,'zh-CN','summary','with_intro',origin.digest)
                   AND (j.status IN ('queued','running') OR
                        j.status='failed' AND j.finished_at>now()-interval '1 minute')
             )
           ORDER BY c.collected_at DESC,c.id,requested.voice LIMIT %s""",
        (list(VOICES), MODEL, MODEL, capacity),
    )
    jobs = cursor.fetchall()
    for job in jobs:
        actor = Actor(job["org_id"], job["user_id"], job["role"])
        request = SpeechRequest(text_source="summary", format="with_intro")
        enqueue(cursor, job["id"], job["version"], request, job["voice"], actor, background=True)
    return bool(jobs)


def prepare_once() -> bool:
    """Schedule a bounded batch, serializing concurrent schedulers."""
    with database() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(731022) AS ready")
        if not cursor.fetchone()["ready"]:
            return False
        return (
            queue_transcripts(cursor) or queue_media_summary(cursor) or queue_summary_speech(cursor)
        )
