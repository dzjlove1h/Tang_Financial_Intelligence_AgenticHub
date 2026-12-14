"""Authorized Data Platform tools. Each call uses the requesting member's identity."""

from contextlib import contextmanager
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .auth import Actor, CurrentActor
from .contents import read, search
from .db import database
from .enrichment import enqueue, result
from .evidence_search import EvidenceReference, EvidenceSearch, resolve_unit, search_units
from .http_errors import request_id

router = APIRouter(prefix="/v1/tools", tags=["agent tools"])


@contextmanager
def audited(actor: Actor, tool: str, content_id: UUID | None = None):
    status = 500
    try:
        yield
        status = 200
    except HTTPException as exc:
        status = exc.status_code
        raise
    finally:
        with database() as cursor:
            cursor.execute(
                """INSERT INTO data.agent_tool_calls(id,org_id,user_id,tool,content_id,status)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (
                    request_id.get() or str(uuid4()),
                    actor.org_id,
                    actor.user_id,
                    tool,
                    str(content_id) if content_id else None,
                    status,
                ),
            )


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    platform: str | None = None
    cursor: UUID | None = None
    limit: int = Field(default=20, ge=1, le=100)


class ContentRequest(BaseModel):
    content_id: UUID
    version: int | None = Field(default=None, ge=1)


@router.post("/search_contents")
def search_contents(request: SearchRequest, actor: CurrentActor) -> dict:
    with audited(actor, "search_contents"):
        return search(actor, request.query, request.platform, request.cursor, request.limit)


def _evidence_member(actor: CurrentActor, request: Request) -> Actor:
    if getattr(request.state, "actor_kind", None) == "local":
        raise HTTPException(403, "member_login_required")
    return actor


EvidenceMember = Annotated[Actor, Depends(_evidence_member)]


@router.post("/search_evidence")
def search_evidence(request: EvidenceSearch, actor: EvidenceMember, response: Response) -> dict:
    """Return short authorized excerpts. Disabled scopes raise 403. No jobs are submitted."""
    response.headers["Cache-Control"] = "private, no-store"
    with audited(actor, "search_evidence", request.content_id):
        return search_units(actor, request)


@router.post("/search_bot_evidence")
def search_bot_evidence(request: EvidenceSearch, actor: EvidenceMember, response: Response) -> dict:
    """Find only Bot-authorized evidence. Disabled scopes raise 403."""
    response.headers["Cache-Control"] = "private, no-store"
    with audited(actor, "search_bot_evidence", request.content_id):
        return search_units(actor, request, purpose="bot")


@router.post("/get_evidence")
def get_evidence(request: EvidenceReference, actor: EvidenceMember, response: Response) -> dict:
    """Resolve a Bot citation under current authority, or return 404 if unavailable."""
    response.headers["Cache-Control"] = "private, no-store"
    with audited(actor, "get_evidence", request.content_id):
        return resolve_unit(actor, request)


@router.post("/get_content")
def get_content(request: ContentRequest, actor: CurrentActor) -> dict:
    with audited(actor, "get_content", request.content_id):
        doc = read(request.content_id, actor, request.version)
        doc["citations"] = [
            {
                "content_id": doc["id"],
                "version": doc["version"],
                "paragraph_id": p["id"],
                "source_url": doc["source_url"],
                "author": doc["author_name"],
                "platform": doc["platform"],
            }
            for p in doc["paragraphs"]
        ]
        return doc


@router.post("/generate_content_summary")
def generate_content_summary(request: ContentRequest, actor: CurrentActor) -> dict:
    with audited(actor, "generate_content_summary", request.content_id):
        doc = read(request.content_id, actor, request.version)
        enqueue(request.content_id, doc["version"], actor)
        return result(request.content_id, doc["version"], actor)


@router.get("/index-health")
def index_health(actor: CurrentActor) -> dict:
    with database() as cursor:
        cursor.execute("""SELECT indisvalid AND indisready AS ready FROM pg_index
                          WHERE indexrelid=to_regclass('data.contents_fulltext')""")
        row = cursor.fetchone()
    return {"engine": "postgresql-full-text", "ready": bool(row and row["ready"])}
