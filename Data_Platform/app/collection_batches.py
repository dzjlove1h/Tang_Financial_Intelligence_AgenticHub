"""One manual pass over a member's followed accounts, with durable per-source outcomes."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, ConfigDict

from .auth import Actor, CurrentActor
from .collector_queue import BATCH_WORKER_ONLINE, Platform, WechatCollector
from .collectors import Trigger, _collector_type, enqueue, retry_job
from .db import database
from .follow_storage import check_follow_storage

router = APIRouter(prefix="/v1", tags=["platform collection"])


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    collector_type: WechatCollector | None = None


def _lock(cur: RealDictCursor, actor: Actor) -> None:
    # Serialize a member's button clicks, including simultaneous retries from another tab.
    cur.execute(
        "SELECT pg_advisory_xact_lock(731021,hashtext(%s))", (f"{actor.org_id}/{actor.user_id}",)
    )


def _available(
    cur: RealDictCursor, actor: Actor, platform: Platform, choice: WechatCollector | None
) -> WechatCollector | None:
    cur.execute(
        """SELECT enabled,collector_type FROM data.collector_platform_settings
           WHERE org_id=%s AND platform=%s FOR SHARE""",
        (actor.org_id, platform),
    )
    config = cur.fetchone()
    if not config or not config["enabled"]:
        raise HTTPException(409, "platform_disabled")
    selected = _collector_type(platform, choice or config["collector_type"])
    cur.execute(
        f"SELECT 1 FROM data.collector_batch_workers w WHERE capability=%s AND {BATCH_WORKER_ONLINE}",
        (selected or platform,),
    )
    if not cur.fetchone():
        raise HTTPException(503, "collection_worker_offline")
    cur.execute(
        """SELECT b.id FROM data.collector_batches b
           JOIN data.collector_batch_items i ON i.batch_id=b.id
           JOIN data.collector_jobs j ON j.id=i.job_id
           WHERE b.org_id=%s AND b.user_id=%s AND b.platform=%s
           AND j.status IN ('queued','running','retrying') LIMIT 1""",
        (actor.org_id, actor.user_id, platform),
    )
    if busy := cur.fetchone():
        raise HTTPException(409, {"reason": "batch_in_progress", "batch_id": busy["id"]})
    return selected


def _summaries(
    cur: RealDictCursor,
    actor: Actor,
    *,
    batch_id: str | None = None,
    platform: Platform | None = None,
    limit: int = 1,
) -> list[dict]:
    cur.execute(
        f"""WITH recent AS (
            SELECT * FROM data.collector_batches b WHERE org_id=%s AND user_id=%s
              AND (%s::uuid IS NULL OR id=%s) AND (%s::text IS NULL OR platform=%s)
            ORDER BY created_at DESC,id DESC LIMIT %s
        )
        SELECT b.id AS batch_id,b.platform,b.operation_id,b.collector_type,b.created_at,
            coalesce(p.enabled,false) AS enabled,coalesce({BATCH_WORKER_ONLINE},false) AS worker_online,
            stats.*,
            greatest(0,extract(epoch FROM
                (CASE WHEN stats.pending>0 THEN clock_timestamp()
                      ELSE coalesce(stats.last_finish,b.created_at) END - b.created_at))*1000)::bigint AS elapsed_ms
        FROM recent b
        LEFT JOIN data.collector_platform_settings p ON p.org_id=b.org_id AND p.platform=b.platform
        LEFT JOIN data.collector_batch_workers w ON w.capability=coalesce(b.collector_type,b.platform)
        CROSS JOIN LATERAL (
            SELECT count(*) AS total,count(i.skip_reason) AS skipped,
                count(*) FILTER (WHERE j.status='queued') AS queued,
                count(*) FILTER (WHERE j.status='retrying') AS retrying,
                count(*) FILTER (WHERE j.status='running') AS running,
                count(*) FILTER (WHERE j.status='succeeded') AS succeeded,
                count(*) FILTER (WHERE j.status='failed') AS failed,
                count(*) FILTER (WHERE j.status='succeeded' AND j.result_state='stored') AS stored,
                count(*) FILTER (WHERE j.status='succeeded' AND j.result_state='unchanged') AS unchanged,
                count(*) FILTER (WHERE j.status IN ('queued','retrying','running')) AS pending,
                min(j.ready_at) FILTER (WHERE j.status IN ('queued','retrying')) AS next_ready_at,
                max(j.finished_at) AS last_finish
            FROM data.collector_batch_items i LEFT JOIN data.collector_jobs j ON j.id=i.job_id
            WHERE i.batch_id=b.id
        ) stats ORDER BY b.created_at DESC,b.id DESC""",
        (actor.org_id, actor.user_id, batch_id, batch_id, platform, platform, limit),
    )
    rows = cur.fetchall()
    for row in rows:
        last = row.pop("last_finish")
        row["finished_at"] = None if row["pending"] else last or row["created_at"]
        row["status"] = _state(row)
    return rows


def _state(row: dict) -> str:
    if row["pending"]:
        if not row["enabled"]:
            return "paused"
        if not row["worker_online"]:
            return "worker_offline"
        if row["retrying"] == row["pending"]:
            return "retrying"
        if row["running"] or row["succeeded"] or row["failed"]:
            return "running"
        return "queued"
    if not row["total"]:
        return "empty"
    if row["total"] == row["skipped"]:
        return "skipped"
    if row["failed"] and not row["succeeded"]:
        return "failed"
    return "partial" if row["failed"] or row["skipped"] else "succeeded"


def _detail(cur: RealDictCursor, actor: Actor, batch_id: str) -> dict:
    rows = _summaries(cur, actor, batch_id=batch_id)
    if not rows:
        raise HTTPException(404, "batch_not_found")
    cur.execute(
        """SELECT source_id,skip_reason AS reason FROM data.collector_batch_items
           WHERE batch_id=%s AND skip_reason IS NOT NULL ORDER BY source_id""",
        (batch_id,),
    )
    return {**rows[0], "skipped_sources": cur.fetchall()}


@router.get("/collection-batches")
def list_batches(
    actor: CurrentActor,
    platform: Platform | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    """List the current member's latest manual passes, newest first."""
    with database() as cur:
        return {"items": _summaries(cur, actor, platform=platform, limit=limit)}


@router.get("/collection-batches/{batch_id}")
def get_batch(batch_id: UUID, actor: CurrentActor) -> dict:
    """Return current progress and exclusions, or 404 for an inaccessible batch."""
    with database() as cur:
        return _detail(cur, actor, str(batch_id))


def _reason(error: HTTPException) -> str:
    if error.status_code not in (403, 404, 409):
        raise error
    code = str(error.detail)
    if code.isascii() and code.isidentifier() and code.islower() and len(code) <= 64:
        return code
    if code == "A collection job is already active for this source":
        return "already_active"
    return "source_ineligible"


@router.post("/collectors/{platform}/batches", status_code=202)
def create_batch(platform: Platform, request: BatchRequest, actor: CurrentActor) -> dict:
    """Queue one incremental pass, or reject conflicts, disabled platforms and offline workers."""
    _collector_type(platform, request.collector_type)
    with database() as cur:
        _lock(cur, actor)
        key = actor.org_id, actor.user_id, str(request.operation_id)
        cur.execute(
            """SELECT id,platform,collector_type FROM data.collector_batches
               WHERE org_id=%s AND user_id=%s AND operation_id=%s""",
            key,
        )
        if saved := cur.fetchone():
            if (
                saved["platform"] != platform
                or request.collector_type
                and request.collector_type != saved["collector_type"]
            ):
                raise HTTPException(409, "batch_operation_conflict")
            return _detail(cur, actor, saved["id"])
        choice = _available(cur, actor, platform, request.collector_type)
        cur.execute(
            """INSERT INTO data.collector_batches(org_id,user_id,operation_id,platform,collector_type)
               VALUES (%s,%s,%s,%s,%s) RETURNING id""",
            (*key, platform, choice),
        )
        batch_id = cur.fetchone()["id"]
        cur.execute(
            """SELECT s.id,s.business_status,s.scope FROM data.source_subscriptions sub
               JOIN data.sources s ON s.id=sub.source_id AND s.org_id=sub.org_id
               JOIN data.source_accounts a ON a.id=s.account_id
               WHERE sub.org_id=%s AND sub.user_id=%s AND sub.is_following AND a.platform=%s
                 AND (s.scope='organization' OR s.owner_id=sub.user_id)
               ORDER BY s.id FOR UPDATE OF s,sub""",
            (actor.org_id, actor.user_id, platform),
        )
        for source in cur.fetchall():
            sid = source["id"]
            reason = job_id = None
            if source["business_status"] != "active":
                reason = "source_" + source["business_status"]
            elif source["scope"] == "organization" and actor.role != "admin":
                reason = "admin_required"
            else:
                try:
                    check_follow_storage(cur, actor, sid)
                    trigger = Trigger(operation_id=uuid4(), collector_type=choice)
                    job_id = enqueue(cur, UUID(sid), trigger)["id"]
                except HTTPException as exc:
                    reason = _reason(exc)
            cur.execute(
                """INSERT INTO data.collector_batch_items(batch_id,source_id,job_id,skip_reason)
                   VALUES (%s,%s,%s,%s)""",
                (batch_id, sid, job_id, reason),
            )
        return _detail(cur, actor, batch_id)


@router.post("/collection-batches/{batch_id}/retry", status_code=202)
def retry_batch(batch_id: UUID, actor: CurrentActor) -> dict:
    """Requeue only still-eligible failed jobs of a finished pass. Keep attempt history."""
    with database() as cur:
        _lock(cur, actor)
        batch = _detail(cur, actor, str(batch_id))
        _available(cur, actor, batch["platform"], batch["collector_type"])
        cur.execute(
            """SELECT i.source_id,i.job_id FROM data.collector_batch_items i
               JOIN data.collector_jobs j ON j.id=i.job_id
               JOIN data.source_subscriptions sub ON sub.source_id=i.source_id
               WHERE i.batch_id=%s AND j.status='failed' AND NOT j.stop_requested
               AND sub.user_id=%s AND sub.org_id=%s AND sub.is_following ORDER BY i.source_id""",
            (str(batch_id), actor.user_id, actor.org_id),
        )
        jobs = cur.fetchall()
        if not jobs:
            raise HTTPException(409, "no_retryable_jobs")
        blocked = []
        for job in jobs:
            cur.execute("SAVEPOINT retry_source")
            try:
                retry_job(cur, UUID(job["source_id"]), UUID(job["job_id"]), actor)
            except HTTPException as exc:
                cur.execute("ROLLBACK TO SAVEPOINT retry_source")
                blocked.append({"source_id": job["source_id"], "reason": _reason(exc)})
            cur.execute("RELEASE SAVEPOINT retry_source")
        return {
            **_detail(cur, actor, str(batch_id)),
            "requeued": len(jobs) - len(blocked),
            "retry_skipped": blocked,
        }
