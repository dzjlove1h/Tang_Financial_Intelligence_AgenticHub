"""Version-level handoff, idempotency, and an atomic guard on top of the 035 task model."""

import hashlib
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg2.extras import Json

from . import manual_budget as budget
from . import manual_evidence as evidence
from . import manual_plan as plan
from .ai_gateway import charge_member
from .analysis_manifest import digest
from .auth import Actor
from .db import database
from .evidence_store import save_manifest

KIND = "manual_v1"
TERMINAL = ("succeeded", "partial", "failed", "revoked")


def locked_scope(db, actor: Actor, content: UUID, version: int) -> evidence.Scope:
    """Re-evaluate membership and source permissions on every mutating or external step."""
    db.execute(
        """SELECT 1 FROM identity.memberships WHERE org_id=%s AND user_id=%s AND role=%s
        AND (status='active' OR (status='legacy' AND legacy_until>now()))""",
        (actor.org_id, actor.user_id, actor.role),
    )
    if not db.fetchone():
        raise HTTPException(403, "membership_changed")
    return evidence.capture(db, actor, content, version, write=True)


def find(
    db,
    scope: evidence.Scope,
    job: str | None = None,
    *,
    completed: bool = False,
    lock: bool = False,
) -> dict | None:
    """Scope even direct job lookups to the same content version, never to an arbitrary task ID."""
    m = scope.manifest
    db.execute(
        """SELECT t.*,t.lease_until<=now() AS expired,
        (t.state='queued' AND t.created_at<now()-interval '5 minutes') AS abandoned
        FROM data.analysis_tasks t JOIN data.analysis_manifests am ON am.id=t.manifest_id
        WHERE (am.source_id,am.content_id,am.version)=(%s,%s,%s) AND t.checkpoint->>'kind'=%s
        AND (%s::uuid IS NULL OR t.id=%s)
        AND (NOT %s OR t.state IN ('succeeded','partial'))
        ORDER BY t.created_at DESC,t.id DESC LIMIT 1"""
        + (" FOR UPDATE OF t" if lock else ""),
        (m.source_id, m.content_id, m.version, KIND, job, job, completed),
    )
    return db.fetchone()


def state(row: dict) -> str:
    return (
        "failed"
        if (row["state"] == "running" and row["expired"]) or row["abandoned"]
        else row["state"]
    )


def view(db, scope: evidence.Scope, row: dict) -> dict:
    """Only report safe job metadata. Never return raw provider bodies, credentials or prompts."""
    cp = row["checkpoint"]
    current = state(row)
    usage = budget.usage(db, scope.manifest, str(row["id"]))
    unknown = Decimal(usage["pending_cny"]) > 0
    return {
        "job_id": str(row["id"]),
        "state": current,
        "step": cp["step"],
        "attempts": row["attempts"],
        "error_code": "lease_expired" if current != row["state"] else row["error_code"],
        "can_retry": current in ("failed", "partial") and not unknown,
        "completed_calls": len(cp["calls"]),
        "estimated_calls": len(cp["actions"]),
        "failures": cp["failures"],
        "calls": cp["calls"],
        "usage": usage,
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
    }


def revision(db, scope: evidence.Scope) -> dict | None:
    """Keep the last successful preview visible during refresh. Invalidate on source changes."""
    row = find(db, scope, completed=True)
    if not row:
        return None
    cp = row["checkpoint"]
    if cp["result_base"] != plan.base_hash(db, scope):
        return None
    output = cp["result"]
    return {
        **output,
        "revision_id": str(row["id"]),
        "created_at": row["finished_at"],
        "summary_sha256": hashlib.sha256(output["summary"].encode()).hexdigest(),
        "official": False,
    }


def status(db, scope: evidence.Scope) -> dict:
    m = scope.manifest
    row = find(db, scope)
    cached = evidence.hits(db, scope)
    return {
        "version": m.version,
        "mode": "manual",
        "automatic": False,
        "revision": revision(db, scope),
        "job": view(db, scope, row) if row else None,
        "images": [
            {
                "page_no": b["page_no"],
                "ordinal": b["ordinal"],
                "status": b["availability"],
                "object_id": b["object_id"] if b["availability"] == "ready" else None,
                "cached": b["media_sha256"] in cached,
            }
            for b in m.blocks
            if b["block_kind"] == "image" and b["availability"] != "excluded"
        ],
        "videos": [
            {
                "ordinal": b["ordinal"],
                "status": b["availability"],
                "object_id": b["object_id"],
                "sha256": b["media_sha256"],
                "reused": b["media_sha256"] in scope.prior,
            }
            for b in m.blocks
            if b["block_kind"] == "video" and b["availability"] != "excluded"
        ],
        "image_export": scope.allow_images,
        "video_export": scope.allow_native,
    }


def _link(db, actor: Actor, submit: plan.Submit, job: str, key: str) -> None:
    db.execute(
        """INSERT INTO data.analysis_requests(org_id,user_id,operation_id,task_id,request_sha256)
        VALUES (%s,%s,%s,%s,%s)""",
        (actor.org_id, actor.user_id, str(submit.operation_id), job, key),
    )


def submit(actor: Actor, content: UUID, version: int, request: plan.Submit) -> tuple[dict, bool]:
    """Request one job explicitly. Fresh approvals must match an exact estimate and action."""
    if not request.confirm_paid:
        raise HTTPException(403, "confirmation_required")
    options = request.options
    with database() as db:
        scope = locked_scope(db, actor, content, version)
        m = scope.manifest
        op = str(request.operation_id)
        key = digest([KIND, str(content), version, request.model_dump(mode="json")])
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,731020))", (op,))
        db.execute(
            """SELECT task_id,request_sha256 FROM data.analysis_requests
            WHERE org_id=%s AND user_id=%s AND operation_id=%s""",
            (actor.org_id, actor.user_id, op),
        )
        previous = db.fetchone()
        if previous:
            if previous["request_sha256"] != key:
                raise HTTPException(409, "operation_conflict")
            row = find(db, scope, str(previous["task_id"]))
            if not row:
                raise HTTPException(409, "operation_expired")
            return view(db, scope, row), False
        old = find(db, scope, lock=True)
        if old and state(old) in ("queued", "running"):
            if old["plan_sha256"] != request.expected_plan_hash:
                raise HTTPException(409, "manual_job_active")
            if old["checkpoint"]["options"] != options.model_dump(mode="json") or Decimal(
                old["checkpoint"]["limit"]
            ) > Decimal(request.max_cost_cny):
                raise HTTPException(409, "operation_conflict")
            _link(db, actor, request, str(old["id"]), key)
            return view(db, scope, old), False
        if options.action == "retry_failed" and (
            not old or state(old) not in ("partial", "failed")
        ):
            raise HTTPException(409, "nothing_to_retry")
        if old and state(old) != old["state"]:
            db.execute(
                """UPDATE data.analysis_tasks SET state='failed',error_code='lease_expired',
                lease_id=NULL,lease_until=NULL,finished_at=now() WHERE id=%s""",
                (old["id"],),
            )
        estimated = plan.estimate(db, scope, options)
        data = estimated.data
        if data["plan_hash"] != request.expected_plan_hash:
            raise HTTPException(409, "estimate_changed")
        if data["blocked"]:
            error = data["blocked"]
            raise HTTPException(
                402
                if error in ("manual_call_limit", "manual_budget_exceeded")
                else 409
                if error == "settlement_pending"
                else 403,
                error,
            )
        ceiling = Decimal(data["cost_ceiling_cny"])
        if ceiling > Decimal(request.max_cost_cny):
            raise HTTPException(402, "confirmation_too_low")
        if options.action == "generate" and not estimated.images and not options.clips:
            current = revision(db, scope)
            if current and (
                options.allow_partial or current["coverage_detail"]["state"] == "complete"
            ):
                row = find(db, scope, current["revision_id"])
                _link(db, actor, request, str(row["id"]), key)
                return view(db, scope, row), False
        db.execute("SELECT pg_advisory_xact_lock(731020,611)")
        db.execute(
            """SELECT count(*) AS n,bool_or(source_id=%s) AS busy FROM data.analysis_tasks
           WHERE checkpoint->>'kind'=%s AND ((state='queued' AND created_at>=now()-interval '5 minutes')
             OR (state='running' AND lease_until>now()))""",
            (m.source_id, KIND),
        )
        parallel = db.fetchone()
        if parallel["busy"] or parallel["n"] >= 2:
            raise HTTPException(429, "manual_busy")
        budget.check(db, m, ceiling, lock=True)
        charge_member(actor)
        mid = save_manifest(db, m)
        evidence.attach(db, scope, mid, estimated.cached)
        tid = str(uuid4())
        cp = {
            "kind": KIND,
            "step": "queued",
            "options": options.model_dump(mode="json"),
            "stamp": scope.stamp,
            "recipe": plan.recipes(),
            "extracts": estimated.checkpoints,
            "images": [r.model_dump(mode="json") for r in estimated.images],
            "actions": data["actions"],
            "calls": [],
            "limit": str(ceiling),
            "failures": [],
        }
        db.execute(
            """INSERT INTO data.analysis_tasks
            (id,manifest_id,source_id,org_id,user_id,recipe_sha256,plan_sha256,checkpoint)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                tid,
                mid,
                m.source_id,
                actor.org_id,
                actor.user_id,
                digest([KIND, tid, key]),
                data["plan_hash"],
                Json(cp),
            ),
        )
        _link(db, actor, request, tid, key)
        return view(db, scope, find(db, scope, tid)), True


def cancel(actor: Actor, content: UUID, version: int, job: UUID) -> dict:
    """Stop pending steps. An already dispatched call still receives an accounting entry."""
    with database() as db:
        scope = locked_scope(db, actor, content, version)
        row = find(db, scope, str(job), lock=True)
        if not row or str(row["user_id"]) != actor.user_id:
            raise HTTPException(404, "manual_job_missing")
        db.execute(
            """UPDATE data.analysis_tasks SET state='revoked',error_code='cancelled',
           lease_id=NULL,lease_until=NULL,finished_at=now()
           WHERE id=%s AND state IN ('queued','running')""",
            (str(job),),
        )
        return view(db, scope, find(db, scope, str(job)))
