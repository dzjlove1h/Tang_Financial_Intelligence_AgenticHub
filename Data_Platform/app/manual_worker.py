"""Run only the task ID passed by a manual POST. There is no poller or automatic retry."""

import time
from contextlib import contextmanager
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg2.extras import Json

from . import manual_budget as budget
from . import (
    manual_call,
    manual_evidence,
    manual_image,
    manual_jobs,
    manual_plan,
    manual_summary,
    manual_video,
)
from .ai_media import Answer, ImageRef, get_asset, require_manual
from .auth import Actor
from .db import database


class Stop(Exception):
    """Safe terminal code. Never propagate a provider or decoder exception to the user."""


class Work:
    def __init__(self, actor: Actor, content: UUID, version: int, job: str):
        self.actor = actor
        self.content = content
        self.version = version
        self.job = job
        self.lease = str(uuid4())
        self.cp = {}
        self.started = time.monotonic()

    @contextmanager
    def guard(self, *, claim=False):
        """Keep transactions short and check the lease both before dispatch and publication."""
        with database() as db:
            scope = manual_jobs.locked_scope(db, self.actor, self.content, self.version)
            row = manual_jobs.find(db, scope, self.job, lock=True)
            if not row or str(row["user_id"]) != str(self.actor.user_id):
                raise Stop("job_unavailable")
            if claim:
                if manual_jobs.state(row) != "queued":
                    raise Stop("already_claimed")
                self.cp = row["checkpoint"]
                self.mid = row["manifest_id"]
                db.execute(
                    """UPDATE data.analysis_tasks SET state='running',lease_id=%s,attempts=attempts+1,
                    lease_until=now()+interval '5 minutes' WHERE id=%s""",
                    (self.lease, self.job),
                )
            elif manual_jobs.state(row) != "running" or str(row["lease_id"]) != self.lease:
                raise Stop("lease_changed")
            if self.cp["stamp"] != scope.stamp or self.cp["recipe"] != manual_plan.recipes():
                raise Stop("material_changed")
            if time.monotonic() - self.started > 900:
                raise Stop("manual_timeout")
            yield db, scope
            db.execute(
                """UPDATE data.analysis_tasks SET checkpoint=%s,lease_until=now()+interval '5 minutes'
                WHERE id=%s AND lease_id=%s AND state='running'""",
                (Json(self.cp), self.job, self.lease),
            )

    def dispatch(self, call: manual_call.Call) -> Answer:
        """Validate one stage, commit the hold, release locks, then settle even after revocation."""
        require_manual(call.kind == "video")
        step = call.purpose
        with self.guard() as (db, scope):
            if sum(item["step"] == step for item in self.cp["calls"]) >= self.cp["actions"].count(
                step
            ):
                raise Stop("estimate_changed")
            if len(self.cp["calls"]) >= budget.policy()["calls"]:
                raise Stop("manual_call_limit")
            spent = sum(Decimal(item["cny"]) for item in self.cp["calls"])
            if spent + Decimal(budget.HOLDS[step]) > Decimal(self.cp["limit"]):
                raise Stop("confirmation_exhausted")
            self.cp["step"] = step
            attempt = budget.reserve(db, scope.manifest, self.job, step, call.model)
        started = time.monotonic()
        status = "unconfirmed"
        amount = None
        try:
            answer = manual_call.send(call)
            amount = budget.price(call.model, answer.usage)
            status = "estimated"
        except HTTPException as exc:
            if exc.status_code in (400, 402, 422, 429):
                status = "rejected"
                amount = Decimal(0)
            raise Stop(
                "rate_limited"
                if exc.status_code == 429
                else "settlement_pending"
                if amount is None
                else "upstream_rejected"
            ) from None
        finally:
            latency = round((time.monotonic() - started) * 1000)
            with database() as db:
                budget.settle(db, attempt, status, latency, amount)
        with self.guard():
            self.cp["calls"].append(
                {
                    "step": step,
                    "model": call.model,
                    "latency_ms": latency,
                    "cny": str(amount),
                    "tokens": answer.usage.model_dump(),
                }
            )
        if amount > Decimal(budget.HOLDS[step]):
            raise Stop("usage_above_estimate")
        return answer

    def missing(self, reason: str, ref, allow_partial: bool) -> None:
        if not allow_partial:
            raise Stop(reason)
        with self.guard():
            self.cp["failures"].append({"code": reason, "object_id": str(ref.object_id)})

    def checkpoint(self, key: str, points: list[dict]) -> None:
        """Retain validated source numbers only, never video inputs or intermediate text."""
        with self.guard():
            self.cp["extracts"][key] = points

    def execute(self) -> None:
        with self.guard(claim=True):
            self.cp["step"] = "prepare"
        options = manual_plan.Options.model_validate(self.cp["options"])
        for saved in self.cp["images"]:
            ref = ImageRef.model_validate(saved)
            with self.guard() as (db, scope):
                if not scope.allow_images:
                    raise Stop("image_export_denied")
                found = manual_evidence.hits(db, scope)
                if ref.sha256 in found:
                    manual_evidence.attach(db, scope, self.mid, found)
                    continue
                asset = get_asset(db, scope.manifest, ref)
            try:
                result = manual_image.analyze(asset, self.dispatch)
            except (Stop, HTTPException):
                raise
            except Exception:
                self.missing("image_unreadable", ref, options.allow_partial)
                continue
            with self.guard() as (db, scope):
                manual_evidence.store(db, scope, self.mid, ref, result)
        visual = []
        for ref in options.clips:
            with self.guard() as (db, scope):
                if not scope.allow_native:
                    raise Stop("video_export_denied")
                asset = get_asset(db, scope.manifest, ref)
            try:
                events = manual_video.inspect_clip(asset, ref, self.dispatch)
            except (Stop, HTTPException):
                raise
            except Exception:
                events = []
            if events:
                visual.append((ref, events))
            else:
                self.missing("video_unreadable", ref, options.allow_partial)
        with self.guard() as (db, scope):
            source = manual_evidence.collect(db, scope, visual)
            before = manual_plan.base_hash(db, scope)
        try:
            result = manual_summary.summarize(
                source,
                self.dispatch,
                allow_partial=options.allow_partial,
                checkpoints=self.cp["extracts"],
                save=self.checkpoint,
            )
        except ValueError as exc:
            code = str(exc)
            raise Stop(
                code
                if code
                in (
                    "partial_not_allowed",
                    "insufficient_material",
                    "no_verified_claims",
                    "foreign_claim",
                    "summary_input_limit",
                    "summary_combination_limit",
                )
                else "invalid_summary"
            ) from None
        with self.guard() as (db, scope):
            if manual_plan.base_hash(db, scope) != before:
                raise Stop("material_changed")
            self.cp.update(step="complete", result=result, result_base=before)
            final = "succeeded" if result["coverage_detail"]["state"] == "complete" else "partial"
            db.execute(
                """UPDATE data.analysis_tasks SET state=%s,checkpoint=%s,lease_id=NULL,lease_until=NULL,
                finished_at=now() WHERE id=%s AND lease_id=%s AND lease_until>now()""",
                (final, Json(self.cp), self.job, self.lease),
            )
            if db.rowcount != 1:
                raise Stop("lease_changed")

    def fail(self, code: str) -> None:
        with database() as db:
            db.execute(
                """UPDATE data.analysis_tasks SET state='failed',error_code=%s,
              finished_at=now(),lease_id=NULL,lease_until=NULL
              WHERE id=%s AND ((lease_id=%s AND state='running') OR
                (state='queued' AND user_id=%s AND checkpoint->>'kind'='manual_v1'
                 AND %s NOT IN ('already_claimed','job_unavailable')))""",
                (code, self.job, self.lease, self.actor.user_id, code),
            )


def run(actor: Actor, content: UUID, version: int, job: str) -> None:
    """Background callback for one approved request. A stale or cancelled lease can never publish."""
    task = Work(actor, content, version, job)
    try:
        task.execute()
    except Stop as exc:
        task.fail(str(exc))
    except HTTPException as exc:
        task.fail(
            exc.detail
            if exc.detail
            in (
                "settlement_pending",
                "manual_budget_exceeded",
                "membership_changed",
                "manual_cloud_disabled",
            )
            else "authorization_changed"
        )
    except Exception:
        task.fail("manual_step_failed")
