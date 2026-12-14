import logging
import time
from datetime import datetime
from uuid import UUID, uuid4

from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator

from .auth import Actor, CurrentActor
from .body_retention import erase_due_text
from .db import database
from .enrichment import purge_revoked
from .ingestion import SyncInput, sync
from .media import purge_media_text
from .references import purge_expired_references
from .sources import visible_source
from .storage import collect_one

log = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/sources", tags=["scheduling"])


class LocalSchedule(BaseModel):
    enabled: bool
    min_seconds: int = Field(ge=5, le=604800)
    max_seconds: int = Field(ge=5, le=604800)
    priority: int = Field(default=1, ge=1, le=10)

    @model_validator(mode="after")
    def validate_interval(self):
        if self.min_seconds > self.max_seconds:
            raise ValueError("Minimum interval exceeds maximum")
        return self


@router.put("/{source_id}/local-schedule")
def configure(source_id: UUID, plan: LocalSchedule, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """INSERT INTO data.local_schedules(config_id,enabled,min_seconds,max_seconds,priority)
               SELECT id,%s,%s,%s,%s FROM data.collection_configs WHERE source_id=%s
               ON CONFLICT(config_id) DO UPDATE SET enabled=excluded.enabled,min_seconds=excluded.min_seconds,
               max_seconds=excluded.max_seconds,priority=excluded.priority,next_run_at=now()
               RETURNING enabled,next_run_at""",
            (plan.enabled, plan.min_seconds, plan.max_seconds, plan.priority, str(source_id)),
        )
        return dict(cursor.fetchone())


class Window(BaseModel):
    start: datetime
    end: datetime

    @model_validator(mode="after")
    def require_range(self):
        if not self.start.tzinfo or not self.end.tzinfo or self.start >= self.end:
            raise ValueError("Specify an ordered time range with timezone")
        return self


@router.post("/{source_id}/reconciliations")
def reconcile(source_id: UUID, window: Window, actor: CurrentActor) -> dict:
    """Check locally received inputs in the half-open interval against successful details."""
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """SELECT i.id,d.state FROM data.manual_inputs i
               JOIN data.collection_configs c ON c.source_id=%s
               LEFT JOIN data.discovered_contents d ON d.config_id=c.id AND d.input_id=i.id
               WHERE i.payload->>'source_ref'=%s AND i.imported_at >= %s AND i.imported_at < %s
               ORDER BY i.imported_at,i.id""",
            (str(source_id), str(source_id), window.start, window.end),
        )
        items = cursor.fetchall()
        gaps = [r["id"] for r in items if r["state"] != "succeeded"]
        reason = "local detail pending or absent" if gaps else "local inputs accounted for"
        cursor.execute(
            """INSERT INTO data.reconciliations(source_id,range_start,range_end,sample_count,missing_count,reason)
               VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
            (str(source_id), window.start, window.end, len(items), len(gaps), reason),
        )
        return {
            "id": cursor.fetchone()["id"],
            "checked": len(items),
            "missing": gaps,
            "reason": reason,
        }


def claim() -> dict | None:
    """Lease a due config; after a crash reuse its operation ID."""
    with database() as cursor:
        cursor.execute(
            """SELECT q.*,s.id AS source_id,s.org_id,s.created_by,m.role FROM data.local_schedules q
               JOIN data.collection_configs c ON c.id=q.config_id JOIN data.sources s ON s.id=c.source_id
               JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=s.created_by
               WHERE q.enabled AND s.business_status='active' AND q.next_run_at<=now()
                 AND (q.lease_until IS NULL OR q.lease_until<=now())
               ORDER BY q.next_run_at,q.priority DESC LIMIT 1 FOR UPDATE OF q SKIP LOCKED"""
        )
        row = cursor.fetchone()
        if row:
            row["operation_id"] = row["operation_id"] or str(uuid4())
            cursor.execute(
                "UPDATE data.local_schedules SET operation_id=%s, lease_until=now()+interval '2 minutes' "
                "WHERE config_id=%s",
                (row["operation_id"], row["config_id"]),
            )
        return row


def resume_due_run() -> bool:
    with database() as cursor:
        cursor.execute(
            """SELECT r.operation_id,s.id,s.org_id,s.created_by,m.role FROM data.collection_runs r
               JOIN data.collection_configs c ON c.id=r.config_id JOIN data.sources s ON s.id=c.source_id
               JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=s.created_by
               WHERE s.business_status='active' AND ((r.status='retrying' AND r.retry_at<=now())
               OR (r.status='running' AND r.heartbeat_at < now()-interval '2 minutes'))
               ORDER BY r.started_at LIMIT 1"""
        )
        item = cursor.fetchone()
    if item:
        actor = Actor(item["org_id"], item["created_by"], item["role"])
        sync(UUID(item["id"]), SyncInput(operation_id=item["operation_id"]), actor)
    return bool(item)


def run_once() -> bool:
    if (
        collect_one()
        or erase_due_text()
        or purge_revoked()
        or purge_media_text()
        or purge_expired_references()
        or resume_due_run()
    ):
        return True
    row = claim()
    if not row:
        # No idle backfill. Media work is selected explicitly by source and version.
        return False
    error = None
    try:
        actor = Actor(row["org_id"], row["created_by"], row["role"])
        result = sync(UUID(row["source_id"]), SyncInput(operation_id=row["operation_id"]), actor)
        if result["status"] != "succeeded":
            error = result.get("error_reason") or result["status"]
            if result["status"] == "dead_letter":
                with database() as cursor:
                    cursor.execute(
                        "UPDATE data.local_schedules SET enabled=false WHERE config_id=%s",
                        (row["config_id"],),
                    )
    except Exception as exc:
        log.exception("Scheduled local sync failed for config %s", row["config_id"])
        error = type(exc).__name__
    with database() as cursor:
        cursor.execute(
            """SELECT coalesce(ss.consecutive_empty_runs,0) AS empty_runs,
                      extract(epoch FROM (max(i.imported_at)-min(i.imported_at))) /
                         nullif(count(i.id)-1,0) AS avg_interval
                 FROM data.collection_configs c LEFT JOIN data.source_sync_states ss ON ss.config_id=c.id
                 LEFT JOIN data.manual_inputs i ON i.payload->>'source_ref'=c.source_id::text
                WHERE c.id=%s GROUP BY ss.consecutive_empty_runs""",
            (row["config_id"],),
        )
        stats = cursor.fetchone()
        failures = row["consecutive_failures"] + 1 if error else 0
        base = float(stats["avg_interval"] or row["min_seconds"]) / row["priority"]
        interval = min(
            row["max_seconds"],
            max(row["min_seconds"], base) * 2 ** min(12, max(stats["empty_runs"], failures)),
        )
        cursor.execute(
            """UPDATE data.local_schedules SET next_run_at=now()+make_interval(secs=>%s),operation_id=%s,
               lease_until=NULL,consecutive_failures=%s,last_error=%s,last_result_at=now()
               WHERE config_id=%s AND operation_id=%s""",
            (
                interval,
                row["operation_id"] if error else None,
                failures,
                error,
                row["config_id"],
                row["operation_id"],
            ),
        )
    return True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            worked = run_once()
        except Exception:
            log.exception("Scheduler check failed")
            worked = False
        if not worked:
            time.sleep(2)
