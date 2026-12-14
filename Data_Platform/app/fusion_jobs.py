"""D4 manual simulation controls. The production summary reader never selects these previews."""

import os
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, Response
from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import fusion_ledger as ledger
from . import fusion_store as store
from .analysis_manifest import digest
from .auth import Actor
from .fusion_engine import MODEL, plan_hash
from .fusion_inputs import Material, material

Action = Literal["generate", "refresh_summary", "retry_failed"]


class FusionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Literal["summary"] = "summary"
    profile: Literal["balanced"] = "balanced"
    action: Action
    operation_id: UUID
    expected_plan_hash: str = Field(pattern="^[a-f0-9]{64}$")
    allow_partial: StrictBool = True
    execution: Literal["local_only"] = "local_only"
    max_cost_cny: Literal["0.00"] = "0.00"


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID


class EvidencePage(BaseModel):
    revision_id: UUID
    claim_id: str
    items: list[dict]
    next_after: int | None


class JobView(BaseModel):
    job_id: UUID
    state: str
    stage: Literal["fusion_preview"] = "fusion_preview"
    attempts: int
    generation_no: int
    error_code: str | None
    retry_at: str | None
    checkpoint: dict
    usage: dict
    revision_id: str | None
    origin: Literal["simulation"] = "simulation"


def enabled() -> bool:
    """Never enable a cloud implementation, even if provider keys exist."""
    return os.getenv("DP_ENV") == "local" and os.getenv("DP_MM_FUSION") == "simulation"


def require_preview() -> None:
    """Refuse an unconfigured local summary; no online fallback."""
    if not enabled():
        raise HTTPException(503, "local_summary_unavailable")


def plan(source: Material, partial: bool) -> str:
    """Tie a manual estimate to the material, price schedule, caps and model contract."""
    return digest([plan_hash(source, partial), ledger.TARIFF, ledger.limits()])


def _scope(source: Material) -> tuple:
    m = source.manifest
    return m.source_id, m.content_id, m.version


def _jobs(db, source: Material, jid: str | None = None, *, lock: bool = False) -> dict | None:
    db.execute(
        """SELECT t.*,g.generation_no,g.retry_at,g.operation,g.allow_partial FROM data.summary_generations g
         JOIN data.analysis_tasks t ON g.task_id=t.id
         WHERE (g.source_id,g.content_id,g.version)=(%s,%s,%s)
            AND (%s::uuid IS NULL OR t.id=%s)
         ORDER BY g.generation_no DESC LIMIT 1"""
        + (" FOR UPDATE OF t" if lock else ""),
        (*_scope(source), jid, jid),
    )
    return db.fetchone()


def view(db, row: dict) -> dict:
    """Return only safe progress, simulation totals and retry state."""
    state = row["state"]
    if row["error_code"] == "cancelled":
        state = "cancelled"
    elif row["retry_at"] and state == "queued":
        state = "retry_wait"
    return JobView(
        job_id=row["id"],
        state=state,
        attempts=row["attempts"],
        generation_no=row["generation_no"],
        error_code=row["error_code"],
        retry_at=row["retry_at"].isoformat() if row["retry_at"] else None,
        checkpoint=row["checkpoint"],
        usage=ledger.receipt(db, row["id"]),
        revision_id=row["checkpoint"].get("revision_id"),
    ).model_dump(mode="json")


def _prepare(db, actor, source, action, key, latest):
    """Choose an existing job or the minimal replayable checkpoint, without writing."""
    if latest and latest["state"] in ("queued", "running"):
        if latest["plan_sha256"] == key and latest["operation"] == action:
            return latest, {}, None
        return None, {}, "generation_active"
    db.execute(
        """SELECT 1 FROM data.analysis_usage WHERE org_id=%s AND source_id=%s
       AND content_id=%s AND version=%s AND state='unknown_charge'""",
        (actor.org_id, *_scope(source)),
    )
    if db.fetchone():
        return None, {}, "unknown_charge"
    if action == "retry_failed":
        if (
            not latest
            or latest["state"] != "failed"
            or latest["plan_sha256"] != key
            or latest["error_code"] == "cancelled"
        ):
            return None, {}, "nothing_to_retry"
        db.execute("SELECT steps FROM data.summary_generations WHERE task_id=%s", (latest["id"],))
        return None, db.fetchone()["steps"], None
    published = store.revision(db, source)
    if published:
        active = _jobs(db, source, published["job_id"])
        if active and active["plan_sha256"] == key:
            if action == "generate":
                return active, {}, None
            return None, {"from_revision": published["revision_id"]}, None
    return None, {}, None


def estimate(db, actor: Actor, cid: UUID, version: int, partial: bool, action: Action) -> dict:
    """Read local evidence and the current grant only. No reservation, job or network side effect."""
    require_preview()
    source = material(db, actor, cid, version)
    key = plan(source, partial)
    reuse, steps, reason = _prepare(db, actor, source, action, key, _jobs(db, source))
    blocked = [reason] if reason else []
    if not source.units:
        blocked.append("insufficient_material")
    if not partial and source.coverage["gaps"]:
        blocked.append("partial_not_allowed")
    quote = ledger.quote(source, steps)
    if not reuse and not blocked:
        cap = ledger.budget_block(
            db,
            actor.org_id,
            source.manifest.source_id,
            source.manifest.content_id,
            quote["calls_estimate"],
        )
        if cap:
            blocked.append(cap)
    if reuse or blocked:
        quote.update(calls_estimate=0, simulation_ceiling_cny="0", route=[])
    return {
        "target": "summary",
        "origin": "simulation",
        "model": MODEL,
        "plan_hash": digest([key, action]),
        "action": action,
        "allow_partial": partial,
        "cached": bool(reuse and reuse["state"] == "succeeded"),
        "shared": bool(reuse and reuse["state"] in ("queued", "running")),
        "reuses_claims": "from_revision" in steps,
        "blocked": blocked,
        "expected": source.coverage,
        "input_units": len(source.units),
        **quote,
    }


def status(db, actor: Actor, cid: UUID, version: int) -> dict:
    """Separate last preview from the latest attempt. Never present it as the v1 result."""
    from .fusion_voice import available

    require_preview()
    source = material(db, actor, cid, version)
    published = store.revision(db, source)
    latest = _jobs(db, source)
    active = latest and latest["state"] in ("queued", "running")
    operation = None
    if active:
        db.execute(
            """SELECT operation_id FROM data.analysis_requests WHERE task_id=%s
            AND org_id=%s AND user_id=%s AND cancelled_at IS NULL ORDER BY operation_id LIMIT 1""",
            (latest["id"], actor.org_id, actor.user_id),
        )
        row = db.fetchone()
        if row:
            operation = str(row["operation_id"])
    db.execute(
        """SELECT 1 FROM data.analysis_usage WHERE org_id=%s AND source_id=%s
       AND content_id=%s AND version=%s AND state='unknown_charge'""",
        (actor.org_id, *_scope(source)),
    )
    pending = bool(db.fetchone())
    allowed = bool(source.units) and not active and not pending
    voice = False
    if published and available():
        db.execute(
            """SELECT 1 FROM data.retention_policies p LEFT JOIN data.speech_model_settings s ON s.org_id=%s
           WHERE p.source_id=%s AND p.kind='audio' AND p.storage_allowed AND coalesce(s.enabled,true)""",
            (actor.org_id, source.manifest.source_id),
        )
        voice = bool(db.fetchone())
    return {
        "target": "summary",
        "origin": "simulation",
        "version": version,
        "published": published,
        "generation": view(db, latest) if latest else None,
        "coverage_detail": published["coverage_detail"] if published else source.coverage,
        "capabilities": {
            "generate": allowed,
            "refresh_summary": allowed and bool(published),
            "retry_failed": bool(
                allowed
                and latest
                and latest["state"] == "failed"
                and latest["error_code"] != "cancelled"
                and latest["plan_sha256"] == plan(source, latest["allow_partial"])
            ),
            "retry_allow_partial": latest["allow_partial"] if latest else True,
            "cancel_operation_id": operation,
            "unknown_charge": pending,
            "preview_speech": voice,
            "cloud": False,
            "can_publish_to_reader": False,
        },
        "stale_reason": "new_evidence" if published and published["upgrade_available"] else None,
    }


def job_status(db, actor: Actor, cid: UUID, version: int, jid: UUID) -> dict:
    """Check the version and actor before revealing job metadata."""
    require_preview()
    source = material(db, actor, cid, version)
    row = _jobs(db, source, str(jid))
    if not row:
        raise HTTPException(404, "job_unavailable")
    return view(db, row)


def _reserve_new(db, actor, source, request, key, latest):
    reuse, steps, reason = _prepare(db, actor, source, request.action, key, latest)
    if reason:
        raise HTTPException(409, reason)
    if reuse:
        return reuse
    task = store.new_job(db, source, actor, key, request.action, request.allow_partial)
    if steps:
        db.execute(
            "UPDATE data.summary_generations SET steps=%s WHERE task_id=%s",
            (Json(steps), task["id"]),
        )
        if request.action == "retry_failed":
            db.execute(
                "UPDATE data.summary_generations SET steps='{}' WHERE task_id=%s", (latest["id"],)
            )
    ledger.reserve(db, {**task, "attempts": 1}, ledger.pending(source, steps))
    return _jobs(db, source, str(task["id"]))


def submit(
    db, actor: Actor, cid: UUID, version: int, request: FusionRequest, response: Response
) -> dict:
    """Serialize by article and operation, then reuse or reserve an exact plan."""
    require_preview()
    source = material(db, actor, cid, version, write=True)
    key = plan(source, request.allow_partial)
    if request.expected_plan_hash != digest([key, request.action]):
        raise HTTPException(409, "plan_changed")
    if not source.units:
        raise HTTPException(409, "insufficient_material")
    if not request.allow_partial and source.coverage["gaps"]:
        raise HTTPException(409, "partial_not_allowed")
    operation = (actor.org_id, actor.user_id, str(request.operation_id))
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,731035))", (operation[-1],))
    request_hash = digest(["summary", key, request.action, request.allow_partial])
    db.execute(
        """SELECT task_id,request_sha256,cancelled_at FROM data.analysis_requests
       WHERE (org_id,user_id,operation_id)=(%s,%s,%s)""",
        operation,
    )
    existing = db.fetchone()
    if existing:
        if existing["request_sha256"] != request_hash:
            raise HTTPException(409, "operation_reused")
        job = _jobs(db, source, str(existing["task_id"]))
        if not job:
            raise HTTPException(409, "operation_reused")
        return {**view(db, job), "subscription_cancelled": bool(existing["cancelled_at"])}
    latest = _jobs(db, source, lock=True)
    job = _reserve_new(db, actor, source, request, key, latest)
    db.execute(
        """INSERT INTO data.analysis_requests(org_id,user_id,operation_id,task_id,request_sha256)
                VALUES(%s,%s,%s,%s,%s)""",
        (*operation, job["id"], request_hash),
    )
    if job["state"] in ("queued", "running"):
        response.status_code = 202
        response.headers["Location"] = (
            f"/v2/contents/{cid}/versions/{version}/analysis/jobs/{job['id']}"
        )
        response.headers["Retry-After"] = "3"
    return view(db, job)


def cancel(db, actor: Actor, cid: UUID, version: int, jid: UUID, request: CancelRequest) -> dict:
    """Cancel one subscription. Stop unsent work only after the final subscription closes."""
    require_preview()
    source = material(db, actor, cid, version, write=True)
    row = _jobs(db, source, str(jid), lock=True)
    if not row:
        raise HTTPException(404, "job_unavailable")
    db.execute(
        """UPDATE data.analysis_requests SET cancelled_at=coalesce(cancelled_at,now())
           WHERE task_id=%s AND org_id=%s AND user_id=%s AND operation_id=%s""",
        (str(jid), actor.org_id, actor.user_id, str(request.operation_id)),
    )
    if not db.rowcount:
        raise HTTPException(404, "operation_unavailable")
    db.execute(
        "SELECT 1 FROM data.analysis_requests WHERE task_id=%s AND cancelled_at IS NULL",
        (str(jid),),
    )
    if not db.fetchone() and row["state"] in ("queued", "running"):
        ledger.release(db, str(jid), "cancelled")
        db.execute(
            """UPDATE data.analysis_tasks SET state='failed',lease_id=NULL,lease_until=NULL,
                     error_code='cancelled',finished_at=now() WHERE id=%s""",
            (str(jid),),
        )
        db.execute(
            "UPDATE data.summary_generations SET steps='{}',retry_at=NULL WHERE task_id=%s",
            (str(jid),),
        )
    return view(db, _jobs(db, source, str(jid)))
