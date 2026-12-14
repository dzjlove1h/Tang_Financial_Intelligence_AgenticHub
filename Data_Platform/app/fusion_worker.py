"""D4: one explicitly submitted simulation at a time. Never enumerate article versions."""

import json
import random
import time
from collections.abc import Callable
from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg2.extras import Json

from . import fusion_jobs as jobs
from . import fusion_ledger as ledger
from . import fusion_store as store
from .analysis_config import AnalysisSettings
from .auth import Actor
from .db import database
from .fusion_engine import FusionError, fuse, simulate, synthesize
from .fusion_inputs import Material, material


class Rejected(Exception):
    """A definite rejection, not an ambiguous timeout."""

    def __init__(self, status: int, retry_after: int = 0):
        self.status = status
        self.retry_after = retry_after


def _stop(db, job, code, delay=0):
    db.execute(
        """UPDATE data.analysis_tasks SET state=%s,lease_id=NULL,lease_until=NULL,
        error_code=%s,finished_at=CASE WHEN %s THEN NULL ELSE now() END WHERE id=%s""",
        ("queued" if delay else "failed", code, bool(delay), job["id"]),
    )
    db.execute(
        """UPDATE data.summary_generations SET retry_at=CASE WHEN %s THEN now()+make_interval(secs=>%s) END,
        steps=CASE WHEN %s THEN steps ELSE '{}'::jsonb END WHERE task_id=%s""",
        (
            bool(delay),
            delay,
            bool(delay)
            or code.startswith("rejected_")
            or code in ("unknown_charge", "lease_exhausted", "budget_blocked"),
            job["id"],
        ),
    )


def _claim(job_id: str | None) -> dict | None:
    settings = AnalysisSettings.from_env()
    if not jobs.enabled() or settings.mode != "manual_allowlist":
        return None
    with database() as db:
        db.execute(
            """SELECT t.*,g.version,g.content_id,g.allow_partial,g.steps FROM data.analysis_tasks t
            JOIN data.summary_generations g ON g.task_id=t.id
            WHERE (%s::uuid IS NULL OR t.id=%s) AND concat_ws('/',g.source_id,g.content_id,g.version)=ANY(%s)
            AND (t.state='queued' OR (t.state='running' AND t.lease_until<=now()))
            AND (g.retry_at IS NULL OR g.retry_at<=now())
            ORDER BY t.created_at LIMIT 1 FOR UPDATE OF t SKIP LOCKED""",
            (job_id, job_id, [s.strip() for s in settings.scope.split(",")]),
        )
        job = db.fetchone()
        if not job:
            return None
        db.execute("SELECT pg_advisory_xact_lock(731042)")
        db.execute("""SELECT 1 FROM data.analysis_tasks t JOIN data.summary_generations g ON g.task_id=t.id
                        WHERE t.state='running' AND t.lease_until>now() LIMIT 1""")
        if db.fetchone():
            return None
        if job["state"] == "running" and ledger.release(db, job["id"], "expired_lease"):
            _stop(db, job, "unknown_charge")
            return None
        if job["attempts"] >= 3:
            ledger.release(db, job["id"], "lease_exhausted")
            _stop(db, job, "lease_exhausted")
            return None
        job.update(lease_id=str(uuid4()), attempts=job["attempts"] + 1)
        db.execute(
            """UPDATE data.analysis_tasks SET state='running',attempts=%s,lease_id=%s,
            lease_until=now()+interval '5 minutes',error_code=NULL WHERE id=%s""",
            (job["attempts"], job["lease_id"], job["id"]),
        )
        db.execute(
            "UPDATE data.summary_generations SET retry_at=NULL WHERE task_id=%s", (job["id"],)
        )
        return job


def _check(db, job: dict) -> Material:
    jobs.require_preview()
    db.execute(
        """SELECT role FROM identity.memberships
        WHERE org_id=%s AND user_id=%s AND (status='active' OR (status='legacy' AND legacy_until>now()))""",
        (job["org_id"], job["user_id"]),
    )
    member = db.fetchone()
    if not member:
        raise HTTPException(403, "membership_changed")
    actor = Actor(job["org_id"], job["user_id"], member["role"])
    source = material(db, actor, UUID(str(job["content_id"])), job["version"], write=True)
    if jobs.plan(source, job["allow_partial"]) != job["plan_sha256"]:
        raise HTTPException(409, "plan_changed")
    db.execute(
        """UPDATE data.analysis_tasks SET lease_until=now()+interval '5 minutes' WHERE id=%s
            AND lease_id=%s AND state='running' AND lease_until>now()""",
        (job["id"], job["lease_id"]),
    )
    if not db.rowcount:
        raise HTTPException(409, "lease_lost")
    return source


def _failure(job, code, *, rejected=False, delay=0):
    with database() as db:
        db.execute(
            """SELECT 1 FROM data.analysis_tasks WHERE id=%s AND lease_id=%s
               AND state='running' AND lease_until>now() FOR UPDATE""",
            (job["id"], job["lease_id"]),
        )
        if not db.fetchone():
            return
        if ledger.release(db, job["id"], code, rejected=rejected):
            code, delay = "unknown_charge", 0
        _stop(db, job, code, delay)


def _bytes(value: dict) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


def work_once(
    job_id: str | None = None, *, upstream: Callable[[str, dict], dict] = simulate
) -> bool:
    """Process one allowed local preview. Database errors propagate for lease-based recovery."""
    job = _claim(job_id)
    if not job:
        return False
    number = 0

    def invoke(stage: str, request: dict) -> dict:
        nonlocal number
        number += 1
        key = str(number)
        if key in job["steps"]:
            return job["steps"][key]
        with database() as db:
            _check(db, job)
            uid = ledger.dispatch(db, job, number)
        start = time.monotonic()
        response = upstream(stage, request)
        latency = int((time.monotonic() - start) * 1000)
        with database() as db:
            _check(db, job)
            ledger.settle(db, uid, "sim-" + uid, _bytes(request), _bytes(response), latency)
            db.execute(
                """UPDATE data.summary_generations SET steps=steps||%s::jsonb WHERE task_id=%s""",
                (Json({key: response}), job["id"]),
            )
            db.execute(
                "UPDATE data.analysis_tasks SET checkpoint=%s WHERE id=%s",
                (Json({"completed_calls": number, "stage": stage}), job["id"]),
            )
        return response

    try:
        with database() as db:
            source = _check(db, job)
            previous = None
            if "from_revision" in job["steps"]:
                previous = store.revision(db, source, job["steps"]["from_revision"])
                if not previous or previous["upgrade_available"]:
                    raise HTTPException(409, "stale_revision")
            if job["attempts"] > 1:
                ledger.reserve(db, job, ledger.pending(source, job["steps"]))
        if previous:
            result = synthesize(
                source,
                invoke,
                job["allow_partial"],
                previous["claims"],
                previous["coverage_detail"]["dropped_claims"],
            )
        else:
            result = fuse(source, invoke, job["allow_partial"])
        with database() as db:
            source = _check(db, job)
            store.publish(db, job, source, result)
    except Rejected as exc:
        delay = 0
        if exc.status in (429, 500, 502, 503, 504) and job["attempts"] < 3:
            delay = max(exc.retry_after, 5 * 4 ** (job["attempts"] - 1) + random.randint(0, 2))
        _failure(job, f"rejected_{exc.status}", rejected=True, delay=delay)
    except HTTPException as exc:
        code = "budget_blocked" if exc.status_code == 429 else "scope_or_plan_changed"
        _failure(job, code)
    except FusionError as exc:
        _failure(job, str(exc))
    except (TimeoutError, OSError, ValueError, TypeError, RuntimeError):
        _failure(job, "upstream_indeterminate")
    return True


if __name__ == "__main__":
    jobs.require_preview()
    while True:
        if not work_once():
            time.sleep(3)
