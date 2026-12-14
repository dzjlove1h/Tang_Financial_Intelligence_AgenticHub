"""Platform switches, source schedules, collection jobs and failed attempts."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from psycopg2.errors import UniqueViolation
from psycopg2.extras import RealDictCursor
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from .auth import Actor, CurrentActor
from .collector_queue import (
    ATTEMPT_LIMIT,
    BATCH_WORKER_ONLINE,
    DEFAULT_WECHAT_COLLECTOR,
    ELIGIBLE,
    Platform,
    WechatCollector,
)
from .db import database
from .flash import management as flash
from .flash.models import PLATFORMS as FLASH_PLATFORMS
from .flash.models import FlashPlatform, Options
from .follow_storage import check_follow_storage
from .sources import visible_source

router = APIRouter(prefix="/v1", tags=["platform collection"])
Limit = Annotated[int, Query(ge=1, le=200)]
JobStatus = Literal["queued", "running", "retrying", "succeeded", "failed"]
ManagedPlatform = Platform | FlashPlatform
JOB_SOURCE = """FROM data.collector_jobs j JOIN data.sources s ON s.id=j.source_id
    JOIN data.source_accounts a ON a.id=s.account_id"""
SOURCE_VISIBILITY = "s.org_id=%s AND (s.scope='organization' OR s.owner_id=%s)"
JOB_TIMING = """j.*,
    greatest(0,extract(epoch FROM (coalesce(j.finished_at,now())-j.created_at))*1000)::bigint AS elapsed_ms,
    (SELECT sum(a.execution_ms)::bigint FROM data.collector_attempts a WHERE a.job_id=j.id) AS execution_ms,
    (SELECT t.quality FROM data.collector_attempts t WHERE t.job_id=j.id AND t.attempt=j.attempts) AS quality"""


class Switch(BaseModel):
    enabled: bool


class PlatformSettings(Switch):
    collector_type: WechatCollector | None = None
    options: Options | None = None


class CollectionSchedule(Switch):
    interval_seconds: int = Field(ge=60, le=604800)


class Trigger(BaseModel):
    operation_id: UUID
    storage_days: int | None = Field(default=None, ge=1, le=36500)
    collector_type: WechatCollector | None = None


class JobFilters(BaseModel):
    batch_id: UUID | None = None
    platform: ManagedPlatform | None = None
    collector_type: WechatCollector | None = None
    source_id: UUID | None = None
    status: JobStatus | None = None
    created_from: AwareDatetime | None = None
    created_to: AwareDatetime | None = None
    cursor: UUID | None = None
    limit: int = Field(default=50, ge=1, le=200)

    @model_validator(mode="after")
    def validate_window(self) -> "JobFilters":
        if self.created_from and self.created_to and self.created_from >= self.created_to:
            raise ValueError("created_from must precede created_to")
        return self


def _collector_type(
    platform: ManagedPlatform, value: WechatCollector | None
) -> WechatCollector | None:
    if platform == "wechat":
        return value or DEFAULT_WECHAT_COLLECTOR
    if value is not None:
        raise HTTPException(422, "collector_type is only supported for WeChat")
    return None


def _settings(platform: Platform, row: dict | None) -> dict:
    result = {"platform": platform, "enabled": bool(row and row["enabled"])}
    if platform == "wechat":
        result["collector_type"] = _collector_type(platform, row and row["collector_type"])
    return result


@router.get("/collectors/{platform}/settings")
def get_settings(platform: ManagedPlatform, actor: CurrentActor) -> dict:
    with database() as cursor:
        if platform in FLASH_PLATFORMS:
            return flash.settings(cursor, actor, platform)
        cursor.execute(
            """SELECT enabled,collector_type FROM data.collector_platform_settings
               WHERE org_id=%s AND platform=%s""",
            (actor.org_id, platform),
        )
        row = cursor.fetchone()
    return _settings(platform, row)


@router.put("/collectors/{platform}/settings")
def configure_platform(
    platform: ManagedPlatform, settings: PlatformSettings, actor: CurrentActor
) -> dict:
    if actor.role != "admin":
        raise HTTPException(403, "Administrator required")
    selected = _collector_type(platform, settings.collector_type)
    if platform in FLASH_PLATFORMS:
        with database() as cursor:
            return flash.configure(cursor, actor, platform, settings.enabled, settings.options)
    if settings.options is not None:
        raise HTTPException(422, "Flash options require a flash platform")
    with database() as cursor:
        cursor.execute(
            """INSERT INTO data.collector_platform_settings AS p
                   (org_id,platform,enabled,collector_type) VALUES (%s,%s,%s,%s)
               ON CONFLICT(org_id,platform) DO UPDATE SET enabled=excluded.enabled,
                   collector_type=coalesce(%s,p.collector_type,excluded.collector_type)
               RETURNING enabled,collector_type""",
            (actor.org_id, platform, settings.enabled, selected, settings.collector_type),
        )
        return _settings(platform, cursor.fetchone())


@router.get("/sources/{source_id}/collection-schedule")
def get_schedule(source_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            "SELECT * FROM data.collector_schedules WHERE source_id=%s", (str(source_id),)
        )
        return cursor.fetchone() or {
            "source_id": source_id,
            "enabled": False,
            "interval_seconds": None,
            "next_run_at": None,
        }


@router.put("/sources/{source_id}/collection-schedule")
def configure_schedule(source_id: UUID, schedule: CollectionSchedule, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        if schedule.enabled:
            check_follow_storage(cursor, actor, str(source_id))
        return save_schedule(cursor, source_id, schedule)


def save_schedule(cursor: RealDictCursor, source_id: UUID, schedule: CollectionSchedule) -> dict:
    """Persist an authorized schedule or raise HTTP 422 for manual-only platforms."""
    if schedule.enabled:
        cursor.execute(
            """SELECT a.platform FROM data.sources s JOIN data.source_accounts a
                       ON a.id=s.account_id WHERE s.id=%s""",
            (str(source_id),),
        )
        if cursor.fetchone()["platform"] == "douyin":
            raise HTTPException(422, "douyin_manual_only")
    cursor.execute(
        """INSERT INTO data.collector_schedules(source_id,enabled,interval_seconds,next_run_at)
               VALUES (%s,%s,%s,now()+make_interval(secs=>%s))
               ON CONFLICT(source_id) DO UPDATE SET enabled=excluded.enabled,
               interval_seconds=excluded.interval_seconds,
               next_run_at=CASE WHEN (collector_schedules.enabled,collector_schedules.interval_seconds)
                                    IS DISTINCT FROM (excluded.enabled,excluded.interval_seconds)
                                THEN excluded.next_run_at ELSE collector_schedules.next_run_at END
               RETURNING *""",
        (
            str(source_id),
            schedule.enabled,
            schedule.interval_seconds,
            schedule.interval_seconds,
        ),
    )
    return cursor.fetchone()


def require_eligible(cursor: RealDictCursor, source_id: UUID) -> dict:
    """Return the eligible platform and its default collector, or raise HTTP 409."""
    cursor.execute(
        f"""SELECT a.platform,p.collector_type FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
            JOIN data.collector_platform_settings p ON p.org_id=s.org_id AND p.platform=a.platform
            WHERE s.id=%s AND {ELIGIBLE}""",
        (str(source_id),),
    )
    row = cursor.fetchone()
    if not row:
        raise HTTPException(
            409, "Collection requires an enabled platform and an active followed source"
        )
    return row


@router.post("/sources/{source_id}/collection-jobs", status_code=202)
def trigger_collection(source_id: UUID, request: Trigger, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        check_follow_storage(cursor, actor, str(source_id), request.storage_days)
        return enqueue(cursor, source_id, request)


def enqueue(cursor: RealDictCursor, source_id: UUID, request: Trigger) -> dict:
    """Queue one authorized source inside the caller's transaction, or raise HTTP 409."""
    key = (str(source_id), str(request.operation_id))
    cursor.execute("SELECT * FROM data.collector_jobs WHERE source_id=%s AND operation_id=%s", key)
    existing = cursor.fetchone()
    if existing:
        if request.collector_type and request.collector_type != existing["collector_type"]:
            raise HTTPException(409, "Operation already submitted with another collector")
        return existing
    settings = require_eligible(cursor, source_id)
    selected = _collector_type(
        settings["platform"], request.collector_type or settings["collector_type"]
    )
    if selected == "weixinmp_v1":
        cursor.execute("SELECT 1 FROM data.follow_operations WHERE source_id=%s LIMIT 1", (key[0],))
        if cursor.fetchone():
            raise HTTPException(409, "background_only")
    attempts = 1 if settings["platform"] == "douyin" else ATTEMPT_LIMIT
    cursor.execute(
        """INSERT INTO data.collector_jobs(source_id,operation_id,trigger,attempt_limit,collector_type)
           VALUES (%s,%s,'manual',%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
        (*key, attempts, selected),
    )
    job = cursor.fetchone()
    if not job:
        raise HTTPException(409, "A collection job is already active for this source")
    return job


def _batch_filter(actor: Actor, batch_id: UUID | None) -> tuple[str, tuple]:
    if batch_id is None:
        return "", ()
    return (
        """AND EXISTS (SELECT 1 FROM data.collector_batch_items i
            JOIN data.collector_batches b ON b.id=i.batch_id
            WHERE i.job_id=j.id AND b.id=%s AND b.org_id=%s AND b.user_id=%s)""",
        (str(batch_id), actor.org_id, actor.user_id),
    )


def query_jobs(cursor: RealDictCursor, actor: Actor, filters: JobFilters) -> list[dict]:
    """Read one page of visible jobs and one extra row to detect a following page."""
    if filters.platform in FLASH_PLATFORMS:
        if filters.batch_id:
            raise HTTPException(422, "Article filters do not apply to flash")
        return flash.jobs(cursor, actor, filters)
    scope, params = _batch_filter(actor, filters.batch_id)
    anchor: datetime | None = None
    after = str(filters.cursor) if filters.cursor else None
    if after:
        cursor.execute(
            f"SELECT j.created_at {JOB_SOURCE} WHERE {SOURCE_VISIBILITY} {scope} AND j.id=%s",
            (actor.org_id, actor.user_id, *params, after),
        )
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(422, "Cursor does not identify a visible collection job")
        anchor = row["created_at"]
    source_id = str(filters.source_id) if filters.source_id else None
    cursor.execute(
        f"""SELECT {JOB_TIMING}, a.platform,
                   coalesce(s.display_label,a.display_name) AS display_name {JOB_SOURCE}
            WHERE {SOURCE_VISIBILITY} {scope}
              AND (%s::uuid IS NULL OR j.source_id=%s)
              AND (%s::text IS NULL OR a.platform=%s)
              AND (%s::text IS NULL OR j.collector_type=%s)
              AND (%s::text IS NULL OR j.status=%s)
              AND (%s::timestamptz IS NULL OR j.created_at >= %s)
              AND (%s::timestamptz IS NULL OR j.created_at < %s)
              AND (%s::timestamptz IS NULL OR (j.created_at,j.id) < (%s,%s::uuid))
            ORDER BY j.created_at DESC,j.id DESC LIMIT %s""",
        (
            actor.org_id,
            actor.user_id,
            *params,
            source_id,
            source_id,
            filters.platform,
            filters.platform,
            filters.collector_type,
            filters.collector_type,
            filters.status,
            filters.status,
            filters.created_from,
            filters.created_from,
            filters.created_to,
            filters.created_to,
            anchor,
            anchor,
            after,
            filters.limit + 1,
        ),
    )
    return cursor.fetchall()


@router.get("/collection-jobs")
def list_collection_jobs(actor: CurrentActor, filters: Annotated[JobFilters, Query()]) -> dict:
    """List collection jobs across visible sources, including job-level durations."""
    with database() as cursor:
        rows = query_jobs(cursor, actor, filters)
    return {
        "items": rows[: filters.limit],
        "next_cursor": rows[filters.limit - 1]["id"] if len(rows) > filters.limit else None,
    }


@router.get("/sources/{source_id}/collection-jobs")
def list_jobs(
    source_id: UUID,
    actor: CurrentActor,
    limit: Limit = 50,
    collector_type: WechatCollector | None = None,
) -> list[dict]:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        filters = JobFilters(source_id=source_id, limit=limit, collector_type=collector_type)
        return query_jobs(cursor, actor, filters)[:limit]


@router.get("/sources/{source_id}/collection-jobs/{job_id}")
def job_details(source_id: UUID, job_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            f"""SELECT {JOB_TIMING},
                coalesce((SELECT jsonb_agg(to_jsonb(a) ORDER BY a.attempt)
                          FROM data.collector_attempts a WHERE a.job_id=j.id), '[]') AS attempt_history
                FROM data.collector_jobs j WHERE j.source_id=%s AND j.id=%s""",
            (str(source_id), str(job_id)),
        )
        job = cursor.fetchone()
        if not job:
            raise HTTPException(404, "Collection job not found")
        return job


@router.post("/sources/{source_id}/collection-jobs/{job_id}/retry", status_code=202)
def redrive(source_id: UUID, job_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        return retry_job(cursor, source_id, job_id, actor)


def retry_job(cursor: RealDictCursor, source_id: UUID, job_id: UUID, actor: Actor) -> dict:
    """Renew one failed job in this transaction or raise HTTP 409 for an unsafe retry."""
    visible_source(cursor, actor, source_id, write=True)
    cursor.execute(
        "SELECT * FROM data.collector_jobs WHERE source_id=%s AND id=%s",
        (str(source_id), str(job_id)),
    )
    previous = cursor.fetchone()
    if not previous:
        raise HTTPException(404, "Collection job not found")
    if previous["status"] != "failed":
        raise HTTPException(409, "Only a failed collection job can be retried")
    settings = require_eligible(cursor, source_id)
    if previous["stop_requested"]:
        raise HTTPException(409, "job_cancelled")
    # A shared source can have multiple subscribers. Only the batch owner may revive its job.
    cursor.execute(
        f"""SELECT b.user_id,sub.is_following,coalesce({BATCH_WORKER_ONLINE},false) AS online
            FROM data.collector_batch_items i JOIN data.collector_batches b ON b.id=i.batch_id
            LEFT JOIN data.source_subscriptions sub ON sub.source_id=i.source_id AND sub.user_id=b.user_id
            LEFT JOIN data.collector_batch_workers w ON w.capability=coalesce(b.collector_type,b.platform)
            WHERE i.job_id=%s""",
        (str(job_id),),
    )
    if batch := cursor.fetchone():
        if batch["user_id"] != str(actor.user_id):
            raise HTTPException(404, "Collection job not found")
        if not batch["is_following"]:
            raise HTTPException(409, "job_cancelled")
        if not batch["online"]:
            raise HTTPException(503, "collection_worker_offline")
    check_follow_storage(cursor, actor, str(source_id))
    if previous["collector_type"] == "weixinmp_v1":
        cursor.execute(
            "SELECT 1 FROM data.follow_operations WHERE source_id=%s LIMIT 1",
            (str(source_id),),
        )
        if cursor.fetchone():
            raise HTTPException(409, "background_only")
    if settings["platform"] == "douyin" and previous["trigger"] != "manual":
        raise HTTPException(409, "douyin_manual_only")
    try:
        cursor.execute(
            """UPDATE data.collector_jobs SET status='retrying',ready_at=now(),finished_at=NULL,
           attempt_limit=attempts+%s WHERE id=%s AND status='failed' RETURNING *""",
            (1 if settings["platform"] == "douyin" else ATTEMPT_LIMIT, str(job_id)),
        )
    except UniqueViolation as error:
        raise HTTPException(409, "A collection job is already active for this source") from error
    job = cursor.fetchone()
    if not job:
        raise HTTPException(409, "Collection job is no longer failed")
    return job


@router.get("/collection-failures")
def failures(
    actor: CurrentActor,
    platform: ManagedPlatform | None = None,
    collector_type: WechatCollector | None = None,
    source_id: UUID | None = None,
    batch_id: UUID | None = None,
    unresolved_only: bool = False,
    limit: Limit = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[dict]:
    """List failed attempts, including failures later resolved by another attempt."""
    with database() as cursor:
        if platform in FLASH_PLATFORMS:
            if source_id or collector_type or batch_id:
                raise HTTPException(422, "Article filters do not apply to flash")
            return flash.failures(cursor, actor, platform, unresolved_only, limit, offset)
        scope, params = _batch_filter(actor, batch_id)
        cursor.execute(
            f"""SELECT f.*,j.source_id,j.collector_type,j.status AS job_status,
                      CASE WHEN j.status='retrying' THEN j.ready_at END AS next_retry_at,
                      a.platform,coalesce(s.display_label,a.display_name) AS display_name
               FROM data.collector_attempts f JOIN data.collector_jobs j ON j.id=f.job_id
               JOIN data.sources s ON s.id=j.source_id JOIN data.source_accounts a ON a.id=s.account_id
               WHERE f.status='failed' AND {SOURCE_VISIBILITY} {scope}
                 AND (%s::text IS NULL OR a.platform=%s) AND (%s::uuid IS NULL OR s.id=%s)
                 AND (%s::text IS NULL OR j.collector_type=%s)
                 AND (NOT %s OR j.status<>'succeeded')
               ORDER BY f.finished_at DESC,f.job_id,f.attempt DESC LIMIT %s OFFSET %s""",
            (
                actor.org_id,
                actor.user_id,
                *params,
                platform,
                platform,
                str(source_id) if source_id else None,
                str(source_id) if source_id else None,
                collector_type,
                collector_type,
                unresolved_only,
                limit,
                offset,
            ),
        )
        return cursor.fetchall()
