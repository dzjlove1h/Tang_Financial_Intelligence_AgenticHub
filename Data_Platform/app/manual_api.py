"""G6 manual API. Read operations cannot cause model, object-store or scheduling traffic."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response

from . import fusion_voice, manual_evidence, manual_jobs, manual_plan, manual_worker
from .ai_media import require_member
from .auth import CurrentActor
from .db import database
from .evidence_api import Version


def _private(response: Response):
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(
    prefix="/v2/contents/{content_id}/versions/{version}/analysis/manual",
    tags=["manual multimodal"],
    dependencies=[Depends(_private), Depends(require_member)],
)


@router.get("")
def read_status(content_id: UUID, version: Version, actor: CurrentActor) -> dict:
    """Read only the latest matching, active preview and last job for this version."""
    with database() as db:
        scope = manual_evidence.capture(db, actor, content_id, version)
        info = manual_jobs.status(db, scope)
        db.execute(
            """SELECT 1 FROM data.retention_policies p
            LEFT JOIN data.speech_model_settings s ON s.org_id=%s
            WHERE p.source_id=%s AND p.kind='audio' AND p.storage_allowed AND coalesce(s.enabled,true)""",
            (actor.org_id, scope.manifest.source_id),
        )
        info["speech_available"] = bool(db.fetchone()) and fusion_voice.available(manual=True)
        return info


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


@router.post("/revisions/{revision_id}/speech")
def voice(
    content_id: UUID,
    version: Version,
    revision_id: UUID,
    request: fusion_voice.PreviewSpeech,
    actor: CurrentActor,
    background: BackgroundTasks,
    response: Response,
) -> dict:
    """Speak only the selected, currently authorized manual preview through local Qwen."""
    scope = fusion_voice.Scope(actor, content_id, version, revision_id, request.voice, "manual")
    return fusion_voice.submit_scoped(scope, request, background, response)


@router.get("/revisions/{revision_id}/speech/{job_id}", response_class=Response)
def play(
    content_id: UUID, version: Version, revision_id: UUID, job_id: UUID, actor: CurrentActor
) -> Response:
    """A clip is usable for five minutes, subject to a fresh revision and permission check."""
    return fusion_voice.play_scoped(content_id, version, revision_id, job_id, actor, "manual")


@router.get("/revisions/{revision_id}/evidence")
def citation(
    content_id: UUID, version: Version, revision_id: UUID, number: int, actor: CurrentActor
) -> dict:
    """Resolve one current claim to read-only excerpts and original source positions."""
    with database() as db:
        scope = manual_evidence.capture(db, actor, content_id, version)
        rev = manual_jobs.revision(db, scope)
        if not rev or rev["revision_id"] != str(revision_id):
            raise HTTPException(409, "revision_changed")
        point = next((c for c in rev["citations"] if c["number"] == number), None)
        if not point:
            raise HTTPException(404, "claim_missing")
        material = manual_evidence.collect(db, scope)
        units = {u["id"]: u for u in material.units}
        items = []
        for anchor in point["sources"]:
            unit = units.get(anchor["evidence_id"])
            if not unit and anchor.get("origin") in ("legacy", "local_timeline"):
                # Visual supplements can change group IDs. Resolve only the same preserved time range.
                unit = next(
                    (
                        u
                        for u in material.units
                        if u["kind"] == anchor["kind"]
                        and all(
                            u["location"].get(k) == anchor.get(k)
                            for k in ("ordinal", "origin", "start_ms", "end_ms", "offset")
                        )
                    ),
                    None,
                )
            if not unit and anchor.get("origin") != "glm_visual":
                raise HTTPException(409, "citation_changed")
            items.append(
                {
                    "location": anchor,
                    "excerpt": unit["text"] if unit else None,
                    "original_video_only": unit is None,
                }
            )
        return {"number": number, "revision_id": str(revision_id), "items": items}
