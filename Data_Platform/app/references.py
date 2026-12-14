"""Prepare the explicitly shared portion of a version; posts belong to Community."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from psycopg2.extras import Json
from pydantic import BaseModel, Field, model_validator

from .auth import CurrentActor
from .contents import read
from .db import database
from .sources import visible_source

router = APIRouter(prefix="/v1", tags=["references"])


class QuotePermission(BaseModel):
    allow_article: bool
    max_excerpt: int = Field(ge=0, le=12000)
    basis: str = Field(min_length=1, max_length=500)


@router.put("/sources/{source_id}/quote-permission")
def permission(source_id: UUID, policy: QuotePermission, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """INSERT INTO data.quote_permissions(source_id,allow_article,max_excerpt,basis,changed_by)
                       VALUES (%s,%s,%s,%s,%s) ON CONFLICT(source_id) DO UPDATE SET allow_article=excluded.allow_article,
                       max_excerpt=excluded.max_excerpt,basis=excluded.basis,changed_by=excluded.changed_by,updated_at=now()""",
            (str(source_id), policy.allow_article, policy.max_excerpt, policy.basis, actor.user_id),
        )
        cursor.execute(
            """UPDATE data.reference_grants SET revoked_at=now(),snapshot='{}'::jsonb
                       WHERE source_id=%s AND revoked_at IS NULL AND
                        ((reference_type='article' AND NOT %s) OR (reference_type='highlight' AND
                         end_offset-start_offset>%s))""",
            (str(source_id), policy.allow_article, policy.max_excerpt),
        )
    return {"status": "saved"}


class QuoteRequest(BaseModel):
    operation_id: UUID
    version: int = Field(ge=1)
    reference_type: Literal["article", "highlight"]
    paragraph_id: str | None = None
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_selection(self):
        if self.reference_type == "highlight":
            if (
                not self.paragraph_id
                or self.start is None
                or self.end is None
                or self.start >= self.end
            ):
                raise ValueError("Supply a paragraph and an ordered selection")
        elif any(v is not None for v in (self.paragraph_id, self.start, self.end)):
            raise ValueError("Article references do not accept a selection")
        return self


@router.post("/sources/{source_id}/contents/{content_id}/references")
def prepare(source_id: UUID, content_id: UUID, request: QuoteRequest, actor: CurrentActor) -> dict:
    with database() as cursor:
        snapshot, _ = authorized_snapshot(cursor, actor, source_id, content_id, request)
        return issue_reference(cursor, actor, source_id, content_id, request, snapshot)


def authorized_snapshot(
    cursor, actor, source_id, content_id, request: QuoteRequest, *, parts=None
) -> tuple[dict, dict]:
    """Verify source, policy, version and offsets. Multi-paragraph callers supply canonical V2 parts."""
    visible_source(cursor, actor, source_id)
    cursor.execute(
        """SELECT p.* FROM data.quote_permissions p JOIN data.source_contents l ON l.source_id=p.source_id
                   WHERE p.source_id=%s AND l.content_id=%s FOR SHARE OF p""",
        (str(source_id), str(content_id)),
    )
    policy = cursor.fetchone()
    if not policy:
        raise HTTPException(403, "No permission to quote this source")
    doc = read(content_id, actor, request.version)
    snapshot = {
        "content_id": str(content_id),
        "version": request.version,
        "title": doc["title"],
        "author": doc["author_name"],
        "source_url": doc["source_url"],
    }
    if request.reference_type == "article":
        if not policy["allow_article"]:
            raise HTTPException(403, "Article citation is unavailable")
    elif parts:
        lines = {p["id"]: p["text"] for p in doc["paragraphs"]}
        for part in parts:
            text = lines.get(part["paragraph_id"])
            if not text or text[part["start"] : part["end"]] != part["selected_text"]:
                raise HTTPException(422, "Selection outside the content version")
        excerpt = "\n".join(p["selected_text"] for p in parts)
        if len(excerpt) > policy["max_excerpt"]:
            raise HTTPException(403, "Selection exceeds the permitted excerpt")
        snapshot.update(
            quoted_text=excerpt,
            segments=[{k: p[k] for k in ("paragraph_id", "start", "end")} for p in parts],
        )
    else:
        text = next((p["text"] for p in doc["paragraphs"] if p["id"] == request.paragraph_id), None)
        if text is None or request.end > len(text):
            raise HTTPException(422, "Selection outside the content version")
        if request.end - request.start > policy["max_excerpt"]:
            raise HTTPException(403, "Selection exceeds the permitted excerpt")
        snapshot.update(
            quoted_text=text[request.start : request.end],
            paragraph_id=request.paragraph_id,
            start=request.start,
            end=request.end,
        )
    return snapshot, policy


def issue_reference(
    cursor, actor, source_id, content_id, request: QuoteRequest, snapshot: dict
) -> dict:
    """Save a server-authorized snapshot inside the caller's transaction or raise 409."""
    cursor.execute(
        """INSERT INTO data.reference_grants(source_id,issued_by,content_id,version,operation_id,
                   reference_type,paragraph_id,start_offset,end_offset,snapshot)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(issued_by,operation_id) DO UPDATE SET operation_id=excluded.operation_id
                   RETURNING id,snapshot,source_id,revoked_at""",
        (
            str(source_id),
            actor.user_id,
            str(content_id),
            request.version,
            str(request.operation_id),
            request.reference_type,
            request.paragraph_id,
            request.start,
            request.end,
            Json(snapshot),
        ),
    )
    row = cursor.fetchone()
    if row["revoked_at"] or row["snapshot"] != snapshot or row["source_id"] != str(source_id):
        raise HTTPException(409, "Reference operation was withdrawn or already used")
    return {"reference_id": row["id"], "snapshot": snapshot}


AVAILABLE_SQL = """g.revoked_at IS NULL AND c.status='active' AND
                       (g.reference_type='article' OR (v.body_erased_at IS NULL AND
                        data.body_visible(c.source_id,c.id,g.version)))"""


@router.get("/references/{reference_id}/status")
def status(reference_id: UUID, actor: CurrentActor) -> dict:
    # A reference identifier can travel inside Community. This endpoint exposes no source text.
    with database() as cursor:
        cursor.execute(
            f"""SELECT {AVAILABLE_SQL} AS available
                       FROM data.reference_grants g JOIN data.sources s ON s.id=g.source_id
                       JOIN data.contents c ON c.id=g.content_id JOIN data.content_versions v ON v.content_id=c.id
                       AND v.version=g.version WHERE g.id=%s AND s.org_id=%s""",
            (str(reference_id), actor.org_id),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(404, "Reference not found")
        return {"reference_id": str(reference_id), "available": row["available"]}


def purge_expired_references() -> bool:
    """Remove retained excerpts when source content expires or its text is withdrawn."""
    with database() as cursor:
        cursor.execute("""UPDATE data.reference_grants g SET snapshot='{}'::jsonb,revoked_at=now()
                          FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                          WHERE c.id=g.content_id AND v.version=g.version AND g.revoked_at IS NULL
                          AND (c.status<>'active' OR (g.reference_type='highlight' AND
                              (v.body_erased_at IS NOT NULL OR NOT data.body_visible(c.source_id,c.id,g.version))))""")
        return bool(cursor.rowcount)


@router.delete("/references/{reference_id}")
def withdraw(reference_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        revoke_reference(cursor, actor, reference_id)
    return {"available": False}


def revoke_reference(cursor, actor, reference_id) -> None:
    """Erase a grant in the publishing transaction or raise 404 when inaccessible."""
    cursor.execute(
        """UPDATE data.reference_grants g SET revoked_at=coalesce(revoked_at,now()),snapshot='{}'::jsonb
                   FROM data.sources s WHERE g.source_id=s.id AND s.org_id=%s AND g.id=%s AND
                   (g.issued_by=%s OR (s.scope='organization' AND %s='admin')) RETURNING g.id""",
        (actor.org_id, str(reference_id), actor.user_id, actor.role),
    )
    if not cursor.fetchone():
        raise HTTPException(404, "Reference not found")
