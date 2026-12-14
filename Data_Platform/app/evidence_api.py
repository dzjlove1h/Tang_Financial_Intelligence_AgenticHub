"""Manual, version-specific local evidence contracts. No model, network or task side effects on GET."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, Field

from .analysis_manifest import Manifest, coverage, digest
from .auth import CurrentActor
from .db import database
from .evidence_ocr import RECIPE
from .evidence_store import bind, cached, load_manifest, save_manifest


def _private(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(
    prefix="/v2/contents/{content_id}/versions/{version}/analysis",
    tags=["local evidence"],
    dependencies=[Depends(_private)],
)
Version = Annotated[int, Path(ge=1, le=2147483647)]


class EvidenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    expected_plan_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["prepare_evidence", "retry_failed"] = "prepare_evidence"
    execution: Literal["local_only"] = "local_only"
    max_cost_cny: Literal["0.00"] = "0.00"


def _describe(db, manifest: Manifest) -> dict:
    hits = cached(db, manifest)
    total = len(manifest.images)
    return {
        "plan_hash": manifest.plan(RECIPE),
        "version": manifest.version,
        "layout_source": manifest.layout,
        "paragraphs": manifest.metadata["paragraphs"],
        "pages": manifest.metadata["pages"],
        "ready_files": total,
        "cached_files": len(hits),
        "ocr_files": total - len(hits),
        "cost_ceiling_cny": "0.00",
        "external_calls": 0,
        "stage": "local_evidence",
        "blocks": [
            {
                "ordinal": b["ordinal"],
                "kind": b["block_kind"],
                "paragraph_id": b["paragraph_id"],
                "role": b["role"],
                "page_no": b["page_no"],
                "object_id": b["object_id"],
                "availability": b["availability"],
                "ocr_cached": b["media_sha256"] in hits,
            }
            for b in manifest.blocks
        ],
    }


def _public(row: dict) -> dict:
    return {
        "job_id": row["id"],
        "state": row["state"],
        "attempts": row["attempts"],
        "checkpoint": row["checkpoint"],
        "error_code": row["error_code"],
        "stage": "local_evidence",
    }


@router.get("/estimate")
def estimate(content_id: UUID, version: Version, actor: CurrentActor) -> dict:
    """Describe selected local work only. Return 403 outside scope or 404 if invisible."""
    with database() as db:
        return _describe(db, load_manifest(db, actor, content_id, version))


@router.get("")
def status(content_id: UUID, version: Version, actor: CurrentActor) -> dict:
    """Return the current evidence plan and job, never imply a new summary was published."""
    with database() as db:
        manifest = load_manifest(db, actor, content_id, version)
        result = _describe(db, manifest)
        db.execute(
            "SELECT * FROM data.analysis_tasks WHERE source_id=%s AND plan_sha256=%s",
            (manifest.source_id, result["plan_hash"]),
        )
        row = db.fetchone()
        return {**result, "job": _public(row) if row else None}


@router.post("/jobs", responses={202: {"description": "Local evidence preparation queued"}})
def submit(
    content_id: UUID,
    version: Version,
    request: EvidenceRequest,
    actor: CurrentActor,
    response: Response,
) -> dict:
    """Queue an exact, approved plan. Changed inputs or conflicting operation IDs raise 409."""
    with database() as db:
        manifest = load_manifest(db, actor, content_id, version, write=True)
        plan = manifest.plan(RECIPE)
        if plan != request.expected_plan_hash:
            raise HTTPException(409, "plan_changed")
        key = (actor.org_id, actor.user_id, str(request.operation_id))
        body_hash = digest([plan, request.action])
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,731035))",
            (str(request.operation_id),),
        )
        db.execute(
            """SELECT t.*,r.request_sha256 FROM data.analysis_requests r
            JOIN data.analysis_tasks t ON t.id=r.task_id
            WHERE (r.org_id,r.user_id,r.operation_id)=(%s,%s,%s)""",
            key,
        )
        prior = db.fetchone()
        if prior:
            if prior["request_sha256"] != body_hash:
                raise HTTPException(409, "operation_reused")
            return _public(prior)
        db.execute(
            "DELETE FROM data.analysis_manifests WHERE source_id=%s AND expires_at<=now()",
            (manifest.source_id,),
        )
        mid = save_manifest(db, manifest)
        db.execute(
            "SELECT * FROM data.analysis_tasks WHERE manifest_id=%s AND recipe_sha256=%s FOR UPDATE",
            (mid, RECIPE),
        )
        row = db.fetchone()
        if request.action == "retry_failed" and (
            not row or row["state"] not in {"failed", "partial", "revoked"}
        ):
            raise HTTPException(409, "nothing_to_retry")
        if not row or request.action == "retry_failed":
            hits = cached(db, manifest)
            for sha, a in hits.items():
                bind(db, mid, sha, a["id"])
            checkpoint = coverage(manifest, hits, {})
            state = "queued" if len(hits) < len(manifest.images) else checkpoint["coverage"]
            db.execute(
                """INSERT INTO data.analysis_tasks
                (manifest_id,source_id,org_id,user_id,recipe_sha256,plan_sha256,state,checkpoint,finished_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s='queued' THEN NULL ELSE now() END)
                ON CONFLICT (manifest_id,recipe_sha256) DO UPDATE SET state=excluded.state,
                  checkpoint=excluded.checkpoint,user_id=excluded.user_id,org_id=excluded.org_id,
                  attempts=0,finished_at=excluded.finished_at,error_code=NULL RETURNING *""",
                (
                    mid,
                    manifest.source_id,
                    actor.org_id,
                    actor.user_id,
                    RECIPE,
                    plan,
                    state,
                    Json(checkpoint),
                    state,
                ),
            )
            row = db.fetchone()
        db.execute(
            """INSERT INTO data.analysis_requests (org_id,user_id,operation_id,task_id,request_sha256)
                  VALUES (%s,%s,%s,%s,%s)""",
            (*key, row["id"], body_hash),
        )
        if row["state"] in {"queued", "running"}:
            response.status_code = 202
            response.headers["Location"] = (
                f"/v2/contents/{content_id}/versions/{version}/analysis/jobs/{row['id']}"
            )
        return _public(row)


@router.get("/jobs/{job_id}")
def job_status(content_id: UUID, version: Version, job_id: UUID, actor: CurrentActor) -> dict:
    """Read a matching job. A changed version or withdrawn binding hides the job."""
    with database() as db:
        manifest = load_manifest(db, actor, content_id, version)
        db.execute(
            "SELECT * FROM data.analysis_tasks WHERE id=%s AND plan_sha256=%s",
            (str(job_id), manifest.plan(RECIPE)),
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(404, "job_unavailable")
        return _public(row)


@router.get("/evidence/{ordinal}")
def evidence(
    content_id: UUID,
    version: Version,
    ordinal: Annotated[int, Path(ge=1)],
    actor: CurrentActor,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict:
    """Resolve one paragraph or image occurrence. Return 404 without a current binding."""
    with database() as db:
        manifest = load_manifest(db, actor, content_id, version)
        db.execute(
            """SELECT b.id,b.paragraph_id,b.metadata,
               substring(v.snapshot->>'body_text' FROM (b.metadata->>'start')::int+1
                  FOR (b.metadata->>'end')::int-(b.metadata->>'start')::int) AS text
             FROM data.analysis_manifests m JOIN data.analysis_blocks b ON b.manifest_id=m.id
             JOIN data.content_versions v ON (v.content_id,v.version)=(m.content_id,m.version)
             WHERE m.source_id=%s AND m.content_id=%s AND m.version=%s AND m.manifest_sha256=%s
               AND m.policy_revision=%s AND (m.expires_at IS NULL OR m.expires_at>now())
               AND b.ordinal=%s AND b.block_kind='paragraph' AND v.body_erased_at IS NULL
               AND data.body_visible(m.source_id,m.content_id,m.version)""",
            (
                manifest.source_id,
                str(content_id),
                version,
                manifest.fingerprint,
                manifest.policy_revision,
                ordinal,
            ),
        )
        paragraph = db.fetchone()
        if paragraph:
            return {
                "kind": "paragraph",
                "block_id": paragraph["id"],
                "paragraph_id": paragraph["paragraph_id"],
                "text": paragraph["text"],
                "offsets": paragraph["metadata"],
            }
        db.execute(
            """SELECT b.id,b.page_no,b.object_id,a.id AS aid,a.result_meta
             FROM data.analysis_manifests m JOIN data.analysis_blocks b ON b.manifest_id=m.id
             JOIN data.analysis_bindings x ON x.block_id=b.id
             JOIN data.media_analyses a ON a.id=x.analysis_id
             WHERE m.source_id=%s AND m.content_id=%s AND m.version=%s AND m.manifest_sha256=%s
             AND m.policy_revision=%s AND (m.expires_at IS NULL OR m.expires_at>now())
             AND b.ordinal=%s AND a.recipe_sha256=%s AND a.stage='ocr'""",
            (
                manifest.source_id,
                str(content_id),
                version,
                manifest.fingerprint,
                manifest.policy_revision,
                ordinal,
                RECIPE,
            ),
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(404, "evidence_unavailable")
        db.execute(
            """SELECT seq,text,bbox,confidence,quality,structured FROM data.analysis_segments
            WHERE analysis_id=%s AND seq>%s ORDER BY seq LIMIT %s""",
            (row["aid"], after, limit + 1),
        )
        words = db.fetchall()
        return {
            "kind": "image",
            "block_id": row["id"],
            "page_no": row["page_no"],
            "object_id": row["object_id"],
            "ocr": row["result_meta"],
            "verification": "unverified",
            "words": words[:limit],
            "next_after": words[limit - 1]["seq"] if len(words) > limit else None,
        }
