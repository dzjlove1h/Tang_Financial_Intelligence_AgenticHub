"""D3: version-scoped preview revisions. Never write legacy publications or TTS inputs."""

import hashlib
from uuid import uuid4

from fastapi import HTTPException
from psycopg2.extras import Json, execute_values

from .analysis_manifest import digest
from .auth import Actor
from .evidence_store import save_manifest
from .fusion_inputs import Material


def new_job(db, source: Material, actor: Actor, plan: str, action: str, partial: bool) -> dict:
    """Create a distinct generation using the locked manifest. Caller serializes submissions."""
    m = source.manifest
    mid = save_manifest(db, m)
    tid = str(uuid4())
    db.execute(
        """INSERT INTO data.analysis_tasks
       (id,manifest_id,source_id,org_id,user_id,recipe_sha256,plan_sha256)
       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (tid, mid, m.source_id, actor.org_id, actor.user_id, digest(["fusion", tid, plan]), plan),
    )
    row = db.fetchone()
    db.execute(
        """INSERT INTO data.summary_generations
       (task_id,manifest_id,source_id,content_id,version,operation,input_sha256,allow_partial)
       VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING generation_no""",
        (tid, mid, m.source_id, m.content_id, m.version, action, source.fingerprint, partial),
    )
    return {
        **row,
        **db.fetchone(),
        "content_id": m.content_id,
        "version": m.version,
        "allow_partial": partial,
    }


def publish(db, job: dict, source: Material, output: dict) -> str:
    """Atomically store a checked preview, all inputs and its pointer; reject stale writers."""
    m = source.manifest
    scope = (m.source_id, m.content_id, m.version)
    db.execute(
        """SELECT g.generation_no FROM data.summary_generations g JOIN data.analysis_tasks t ON t.id=g.task_id
        WHERE g.task_id=%s AND (g.source_id,g.content_id,g.version)=(%s,%s,%s) AND g.input_sha256=%s
        AND t.state='running' AND t.lease_id=%s AND t.lease_until>now()
        AND NOT EXISTS(SELECT 1 FROM data.summary_generations newer
            WHERE (newer.source_id,newer.content_id,newer.version)=(g.source_id,g.content_id,g.version)
            AND newer.generation_no>g.generation_no)
        AND NOT EXISTS(SELECT 1 FROM data.analysis_usage u WHERE u.task_id=g.task_id
                       AND u.state NOT IN ('settled','released'))
        FOR UPDATE OF t""",
        (job["id"], *scope, source.fingerprint, job["lease_id"]),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(409, "stale_or_unsettled")
    generation = row["generation_no"]
    refs = {u["id"]: [] for u in source.units}
    for claim in output["claims"]:
        for eid in claim["evidence_ids"]:
            if eid not in refs:
                raise HTTPException(409, "foreign_evidence")
            refs[eid].append(claim["claim_id"])
    db.execute(
        """INSERT INTO data.summary_revisions
        (task_id,source_id,content_id,version,generation_no,summary,spoken_text_sha256,model_revision,
         prompt_version,output_schema,sections,coverage_detail)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            job["id"],
            *scope,
            generation,
            output["summary"],
            hashlib.sha256(output["summary"].encode()).hexdigest(),
            output["model_revision"],
            output["prompt_version"],
            output["output_schema"],
            Json(output),
            Json(output["coverage_detail"]),
        ),
    )
    revision = str(db.fetchone()["id"])
    execute_values(
        db,
        """INSERT INTO data.summary_evidence(revision_id,evidence_id,kind,location,claim_ids)
            VALUES %s""",
        [(revision, u["id"], u["kind"], Json(u["location"]), refs[u["id"]]) for u in source.units],
    )
    db.execute(
        """INSERT INTO data.summary_publications(source_id,content_id,version,revision_id,generation_no)
        VALUES(%s,%s,%s,%s,%s) ON CONFLICT(source_id,content_id,version)
        DO UPDATE SET revision_id=excluded.revision_id,generation_no=excluded.generation_no,updated_at=now()
        WHERE data.summary_publications.generation_no<excluded.generation_no""",
        (*scope, revision, generation),
    )
    if not db.rowcount:
        raise HTTPException(409, "superseded")
    db.execute(
        "UPDATE data.summary_generations SET steps='{}',retry_at=NULL WHERE task_id=%s",
        (job["id"],),
    )
    db.execute(
        """UPDATE data.analysis_tasks SET state='succeeded',finished_at=now(),error_code=NULL,
        lease_id=NULL,lease_until=NULL,checkpoint=%s WHERE id=%s""",
        (Json({"revision_id": revision}), job["id"]),
    )
    return revision


def revision(db, source: Material, rid: str | None = None) -> dict | None:
    """Return a preview only if every original input is still authorized and unchanged."""
    m = source.manifest
    db.execute(
        """SELECT r.id,r.task_id,r.sections,r.generation_no,r.published_at
        FROM data.summary_revisions r LEFT JOIN data.summary_publications p ON p.revision_id=r.id
        JOIN data.summary_generations g ON g.task_id=r.task_id
        JOIN data.analysis_manifests m ON m.id=g.manifest_id
        WHERE (r.source_id,r.content_id,r.version)=(%s,%s,%s) AND m.policy_revision=%s
        AND (m.expires_at IS NULL OR m.expires_at>now())
        AND ((%s::uuid IS NULL AND p.revision_id IS NOT NULL) OR r.id=%s)""",
        (m.source_id, m.content_id, m.version, m.policy_revision, rid, rid),
    )
    row = db.fetchone()
    if not row:
        return None
    db.execute("SELECT evidence_id FROM data.summary_evidence WHERE revision_id=%s", (row["id"],))
    required = {r["evidence_id"] for r in db.fetchall()}
    available = {u["id"] for u in source.units}
    if not required or not required <= available:
        return None
    return {
        **row["sections"],
        "revision_id": str(row["id"]),
        "job_id": str(row["task_id"]),
        "generation_no": row["generation_no"],
        "published_at": row["published_at"],
        "upgrade_available": required != available,
    }


def citations(db, source: Material, rid: str, claim_id: str, after: int, limit: int) -> dict:
    """Page live source excerpts for exactly one approved claim. Reject unrelated lookups."""
    current = revision(db, source, rid)
    if not current or not any(c["claim_id"] == claim_id for c in current["claims"]):
        raise HTTPException(404, "claim_unavailable")
    db.execute(
        """SELECT evidence_id FROM data.summary_evidence
           WHERE revision_id=%s AND %s=ANY(claim_ids)""",
        (rid, claim_id),
    )
    refs = {r["evidence_id"] for r in db.fetchall()}
    items = [u for u in source.units if u["id"] in refs]
    return {
        "revision_id": rid,
        "claim_id": claim_id,
        "items": items[after : after + limit],
        "next_after": after + limit if len(items) > after + limit else None,
    }
