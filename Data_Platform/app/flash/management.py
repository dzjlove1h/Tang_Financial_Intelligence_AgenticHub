"""Organization-scoped flash controls shared by the platform management API."""

import os
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from psycopg2.extras import Json, RealDictCursor
from pydantic import AwareDatetime, BaseModel, ConfigDict, model_validator

from ..auth import Actor, CurrentActor
from ..db import database
from .models import PLATFORMS, FlashPlatform, Options, options_for, utc
from .routing import EQN

router = APIRouter(prefix="/v1/collectors", tags=["platform collection"])


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "start", "stop", "pause", "resume", "restart", "sync", "backfill", "retry", "close"
    ]
    operation_id: UUID | None = None
    failure_id: UUID | None = None
    start_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_command(self) -> "Command":
        """Validate action-specific keys and require an idempotency key for jobs."""
        if (self.action in ("sync", "backfill")) != bool(self.operation_id):
            raise ValueError("operation_id required only for sync or backfill")
        if (self.action in ("retry", "close")) != bool(self.failure_id):
            raise ValueError("failure_id required only for retry or close")
        if self.action == "backfill":
            if not self.start_time or not self.end_time or self.start_time >= self.end_time:
                raise ValueError("backfill requires start_time < end_time")
        elif self.start_time or self.end_time:
            raise ValueError("range applies only to backfill")
        return self


def _admin(actor):
    if actor.role != "admin" or os.getenv("DP_FLASH_ORG_ID", "").lower() != actor.org_id:
        raise HTTPException(403, "Flash operator organization required")


def _eqn_status(row, expected):
    checkpoint = row.get("checkpoint") or {}
    limited = checkpoint.get("limited_until")
    now = utc()
    if limited and datetime.fromisoformat(limited) <= now:
        limited = None
    channels = {}
    for key, (name, category) in EQN.items():
        channel = checkpoint.get("channels", {}).get(key, {})
        success = channel.get("last_success_at")
        since = datetime.fromisoformat(success) if success else row.get("connected_at")
        missed = since and (now - since).total_seconds() > 60
        health = "running" if success else "connecting"
        if not expected:
            health = row["state"]
        elif limited:
            health = "rate_limited"
        elif channel.get("failures", 0) >= 3 or missed or channel.get("gap"):
            health = "degraded"
        elif channel.get("failures"):
            health = "retrying"
        channels[key] = {
            "name": name,
            "category": category,
            "health": health,
            "recovering": bool(channel.get("pending")),
            "gap": channel.get("gap"),
            **{k: v for k, v in channel.items() if k not in ("pending", "recent", "gap")},
        }
    return {"since": checkpoint.get("since"), "limited_until": limited, "channels": channels}


def settings(db: RealDictCursor, actor: Actor, platform: FlashPlatform) -> dict:
    """Read only the actor's runtime and non-secret configuration."""
    db.execute(
        """SELECT f.*,p.enabled FROM data.flash_sources f
               JOIN data.collector_platform_settings p USING(org_id,platform)
               WHERE org_id=%s AND platform=%s""",
        (actor.org_id, platform),
    )
    row = db.fetchone() or {"enabled": False, "state": "stopped", "desired": "stopped"}
    options = options_for(platform, row.get("options", {}))
    last = row.get("heartbeat_at")
    age = (utc() - last).total_seconds() if last else None
    expected = row["enabled"] and options.collector_enabled and row["desired"] == "running"
    tolerance = options.heartbeat_seconds * 3
    if row["state"] == "connecting":
        tolerance += options.timeout_seconds * 2 + options.connect_seconds
    stale = expected and (age is None or age > tolerance)
    uptime = (
        (utc() - row["worker_started_at"]).total_seconds()
        if row.get("worker_started_at") and not stale
        else None
    )
    rest = platform == "eqn"
    health = "heartbeat_timeout" if stale else row["state"]
    if rest:
        row["checkpoint"] = _eqn_status(row, expected)
        statuses = {s["health"] for s in row["checkpoint"]["channels"].values()}
        if health == "running" and "degraded" in statuses:
            health = "degraded"
        if health == "running" and row["checkpoint"]["limited_until"]:
            health = "rate_limited"
    return {
        "platform": platform,
        "kind": "flash",
        "options": options.model_dump(
            exclude={"poll_ms", "jin10_categories", "category_interval_seconds", "connect_seconds"}
            if rest
            else {"poll_seconds"}
        ),
        "manageable": actor.role == "admin"
        and os.getenv("DP_FLASH_ORG_ID", "").lower() == actor.org_id,
        "health": health,
        "uptime_seconds": max(0, int(uptime)) if uptime is not None else None,
        "restart_required": [
            *([] if rest else ["DP_FLASH_BROWSER"]),
            "DP_FLASH_CA_FILE",
            "DP_FLASH_LOG_LEVEL",
            "DP_FLASH_SPOOL",
            "DP_FLASH_ORG_ID",
            "PG*",
        ],
        **{k: v for k, v in row.items() if k not in ("org_id", "options", "platform")},
    }


def configure(
    db: RealDictCursor,
    actor: Actor,
    platform: FlashPlatform,
    enabled: bool,
    options: Options | None,
) -> dict:
    """Update a platform and merge supplied options. Invalid merged limits raise 422."""
    _admin(actor)
    scope = (actor.org_id, platform)
    db.execute(
        """INSERT INTO data.collector_platform_settings(org_id,platform,enabled)
        VALUES (%s,%s,%s) ON CONFLICT(org_id,platform) DO UPDATE SET enabled=excluded.enabled""",
        (*scope, enabled),
    )
    db.execute(
        """INSERT INTO data.flash_sources(org_id,platform,options) VALUES (%s,%s,%s)
        ON CONFLICT(org_id,platform) DO UPDATE SET options=flash_sources.options || excluded.options
        RETURNING options""",
        (*scope, Json(options.model_dump(exclude_unset=True) if options else {})),
    )
    try:
        options_for(platform, db.fetchone()["options"])
    except ValueError as exc:
        raise HTTPException(422, "Invalid combined flash options") from exc
    return settings(db, actor, platform)


def _failure(db, scope, command):
    db.execute(
        """SELECT f.*,r.trigger,r.status AS run_status FROM data.flash_failures f
               JOIN data.flash_runs r ON r.id=f.run_id WHERE r.org_id=%s AND r.platform=%s AND f.id=%s
               FOR UPDATE OF f,r""",
        (*scope, str(command.failure_id)),
    )
    error = db.fetchone()
    if not error:
        raise HTTPException(404, "Unknown failure")
    if error["status"] not in ("open", "retrying"):
        raise HTTPException(409, "Failure already resolved")
    if command.action == "close":
        db.execute(
            """UPDATE data.flash_failures SET status='closed',resolved_at=clock_timestamp(),
                   next_retry_at=NULL WHERE id=%s""",
            (error["id"],),
        )
        return
    if not error["retryable"] or error["status"] == "retrying":
        raise HTTPException(409, "Manual review required or retry already pending")
    if error["trigger"] == "stream":
        if error["stage"] == "recovery":
            db.execute(
                """INSERT INTO data.flash_runs(org_id,platform,trigger,operation_id,start_time,end_time)
                VALUES (%s,%s,'backfill',%s,%s,%s) ON CONFLICT DO NOTHING""",
                (*scope, error["id"], error["range_start"], error["range_end"]),
            )
        else:
            db.execute(
                """UPDATE data.flash_sources SET last_error=NULL,failures=0,next_retry_at=NULL,
                    generation=generation+1 WHERE org_id=%s AND platform=%s""",
                scope,
            )
    else:
        if error["run_status"] != "failed":
            raise HTTPException(409, "Run not failed")
        db.execute(
            "UPDATE data.flash_runs SET status='retrying',finished_at=NULL WHERE id=%s",
            (error["run_id"],),
        )
    db.execute(
        "UPDATE data.flash_failures SET status='retrying',next_retry_at=now() WHERE id=%s",
        (error["id"],),
    )


@router.post("/{platform}/commands", status_code=202)
def control(platform: FlashPlatform, command: Command, actor: CurrentActor) -> dict:
    """Request a state change, reconcile a window, or retry/close a specific failure."""
    _admin(actor)
    scope = (actor.org_id, platform)
    action = command.action
    with database() as db:
        db.execute(
            """SELECT f.*,p.enabled FROM data.flash_sources f JOIN data.collector_platform_settings p
            USING(org_id,platform) WHERE org_id=%s AND platform=%s FOR UPDATE OF f""",
            scope,
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(409, "Configure the platform first")
        options = options_for(platform, row["options"])
        if action not in ("stop", "pause", "close") and not (
            row["enabled"] and options.collector_enabled
        ):
            raise HTTPException(409, "Collector disabled")
        if action in ("start", "resume", "restart", "stop", "pause"):
            desired = {"pause": "paused", "stop": "stopped"}.get(action, "running")
            db.execute(
                """UPDATE data.flash_sources SET desired=%s,generation=generation+%s,
               last_error=CASE WHEN %s THEN NULL ELSE last_error END,
               failures=CASE WHEN %s THEN 0 ELSE failures END,
               next_retry_at=CASE WHEN %s THEN NULL ELSE next_retry_at END
               WHERE org_id=%s AND platform=%s""",
                (
                    desired,
                    int(action == "restart"),
                    action == "restart",
                    action == "restart",
                    action == "restart",
                    *scope,
                ),
            )
        elif action == "close":
            _failure(db, scope, command)
        elif row["desired"] != "running":
            raise HTTPException(409, "Resume the collector first")
        elif action == "retry":
            _failure(db, scope, command)
        else:
            if action == "backfill" and (
                command.end_time - command.start_time > timedelta(seconds=options.recovery_seconds)
                or command.end_time > utc()
            ):
                raise HTTPException(422, "Invalid recovery window")
            key = (*scope, str(command.operation_id))
            db.execute(
                """INSERT INTO data.flash_runs(org_id,platform,operation_id,trigger,start_time,end_time)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (*key, action, command.start_time, command.end_time),
            )
            db.execute(
                """SELECT * FROM data.flash_runs WHERE org_id=%s AND platform=%s AND operation_id=%s""",
                key,
            )
            job = db.fetchone()
            if (job["trigger"], job["start_time"], job["end_time"]) != (
                action,
                command.start_time,
                command.end_time,
            ):
                raise HTTPException(409, "operation_id reused")
            return {k: v for k, v in job.items() if k != "org_id"}
        return settings(db, actor, platform)


def jobs(db: RealDictCursor, actor: Actor, filters: BaseModel) -> list[dict]:
    """Use the existing opaque run cursor and organization visibility for a flash channel."""
    if filters.source_id or filters.collector_type:
        raise HTTPException(422, "Article filters do not apply to flash")
    scope = (actor.org_id, filters.platform)
    anchor = None
    after = str(filters.cursor) if filters.cursor else None
    if after:
        db.execute(
            "SELECT created_at FROM data.flash_runs WHERE org_id=%s AND platform=%s AND id=%s",
            (*scope, after),
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(422, "Unknown run cursor")
        anchor = row["created_at"]
    db.execute(
        """SELECT r.*,extract(epoch FROM coalesce(finished_at,now())-created_at)*1000 elapsed_ms
       FROM data.flash_runs r WHERE org_id=%s AND platform=%s
       AND (%s::text IS NULL OR status=%s) AND (%s::timestamptz IS NULL OR created_at>=%s)
       AND (%s::timestamptz IS NULL OR created_at<%s)
       AND (%s::timestamptz IS NULL OR (created_at,id)<(%s,%s::uuid))
       ORDER BY created_at DESC,id DESC LIMIT %s""",
        (
            *scope,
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
    return [dict((k, v) for k, v in row.items() if k != "org_id") for row in db.fetchall()]


def failures(
    db: RealDictCursor,
    actor: Actor,
    platform: FlashPlatform,
    unresolved: bool,
    limit: int,
    offset: int,
) -> list[dict]:
    """Read redacted failure history for one visible platform."""
    db.execute(
        """SELECT f.*,r.platform,r.status AS job_status FROM data.flash_failures f
         JOIN data.flash_runs r ON r.id=f.run_id WHERE org_id=%s AND platform=%s
         AND (NOT %s OR f.status IN ('open','retrying'))
         ORDER BY occurred_at DESC,f.id LIMIT %s OFFSET %s""",
        (actor.org_id, platform, unresolved, limit, offset),
    )
    return db.fetchall()


def monitoring(db: RealDictCursor, actor: Actor) -> list[dict]:
    """Read current health independently of the age of the latest message."""
    return [settings(db, actor, platform) for platform in PLATFORMS]
