"""G6 manual API. Read operations cannot cause model, object-store or scheduling traffic."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response

from . import manual_evidence, manual_jobs, manual_plan, manual_worker
from .auth import CurrentActor
from .db import database
from .evidence_api import Version


def _private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(
    prefix="/v2/contents/{content_id}/versions/{version}/analysis/manual",
    tags=["manual multimodal"],
    dependencies=[Depends(_private)],
)


@router.get("")
def read_status(content_id: UUID, version: Version, actor: CurrentActor) -> dict:
    """Read only the latest matching, active preview and last job for this version."""
    with database() as db:
        scope = manual_evidence.capture(db, actor, content_id, version)
        return manual_jobs.status(db, scope)


@router.post("/estimate")
def estimate(
    content_id: UUID, version: Version, options: manual_plan.Options, actor: CurrentActor
) -> dict:
    """Obtain a costed plan. Invalid sources fail before any external IO."""
    with database() as db:
        scope = manual_jobs.locked_scope(db, actor, content_id, version)
        return manual_plan.estimate(db, scope, options).data


@router.post("/jobs")
def start(
    content_id: UUID,
    version: Version,
    body: manual_plan.Submit,
    actor: CurrentActor,
    background: BackgroundTasks,
    response: Response,
) -> dict:
    """Run one version only after confirmation. Replays return the same job with no background work."""
    job, created = manual_jobs.submit(actor, content_id, version, body)
    if created:
        background.add_task(manual_worker.run, actor, content_id, version, job["job_id"])
    response.status_code = 202 if created else 200
    return job


@router.get("/jobs/{job_id}")
def read_job(content_id: UUID, version: Version, job_id: UUID, actor: CurrentActor) -> dict:
    """Reauthorize every status lookup, including a request for a historical attempt."""
    with database() as db:
        scope = manual_evidence.capture(db, actor, content_id, version)
        row = manual_jobs.find(db, scope, str(job_id))
        if not row:
            raise HTTPException(404, "manual_job_missing")
        return manual_jobs.view(db, scope, row)


@router.post("/jobs/{job_id}/cancel")
def cancel(content_id: UUID, version: Version, job_id: UUID, actor: CurrentActor) -> dict:
    """Stop future work for the caller's own job. There is no automatic restart."""
    return manual_jobs.cancel(actor, content_id, version, job_id)
