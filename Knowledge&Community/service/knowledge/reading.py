"""Explicit article opens and independent, optimistic cross-device reading positions."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import Field

from app.knowledge_access import MAX_INT, article, documents
from app.login import Account

from .engagement import Cursor, Input, Limit
from .store import check, clean, owner, reserve, transaction

router = APIRouter(prefix="/v1/knowledge", tags=["reading history"])


class Open(Input):
    operation_id: UUID
    version: int = Field(gt=0, le=MAX_INT)


class Position(Input):
    version: int = Field(gt=0, le=MAX_INT)
    paragraph_id: str | None = Field(default=None, pattern=r"^p[1-9][0-9]{0,8}$")
    fraction: int = Field(0, ge=0, le=10000)
    progress: int = Field(ge=0, le=10000)


class Through(Input):
    through: int = Field(gt=0, le=9223372036854775807)


def _record(db, cid):
    db.execute("SELECT * FROM knowledge.reading WHERE content_id=%s", (cid,))
    return db.fetchone()


@router.post("/articles/{content_id}/opens")
def opened(content_id: UUID, body: Open, member: Account) -> dict:
    """Register one actual reader open. Retries cannot resurrect erased history."""
    cid = str(content_id)
    with transaction(member, write=True) as db:
        article(member, cid, body.version)
        # A cleared visit must not leave its article ID in the idempotency ledger.
        _, duplicate = reserve(db, member, body.operation_id, "open:" + cid, body)
        if not duplicate:
            db.execute(
                """INSERT INTO knowledge.reading(org_id,user_id,content_id,opened_version,opened_at)
                 VALUES(%s,%s,%s,%s,now()) ON CONFLICT(org_id,user_id,content_id) DO UPDATE
                 SET opened_at=now(),opened_version=excluded.opened_version,visit=excluded.visit,
                     visits=knowledge.reading.visits+1""",
                (*owner(member), cid, body.version),
            )
        row = _record(db, cid)
        if not row or not row["opened_at"]:
            raise HTTPException(409, "Cleared visit")
        return clean(row)


@router.get("/articles/{content_id}/progress")
def progress(content_id: UUID, member: Account) -> dict:
    """Return the saved version and position for the current reader."""
    cid = str(content_id)
    article(member, cid)
    with transaction(member) as db:
        row = _record(db, cid)
        return clean(row) if row else {"content_id": cid, "revision": 0, "progress": 0}


def _check(db, cid, tag):
    row = _record(db, cid)
    if not row:
        raise HTTPException(412, "Visit no longer exists")
    check(row, tag)


@router.put("/articles/{content_id}/progress")
def save_position(
    content_id: UUID,
    body: Position,
    member: Account,
    if_match: Annotated[str | None, Header()] = None,
) -> dict:
    """Persist the last explicit user location, rejecting stale tabs with 412."""
    cid = str(content_id)
    with transaction(member, write=True) as db:
        _check(db, cid, if_match)
        doc = article(member, cid, body.version, text=bool(body.paragraph_id))
        if body.paragraph_id and body.paragraph_id not in doc["paragraphs"]:
            raise HTTPException(422, "Unknown paragraph")
        db.execute(
            """UPDATE knowledge.reading SET version=%s,paragraph_id=%s,fraction=%s,progress=%s,
               saved_at=clock_timestamp(),revision=nextval('knowledge.reading_seq')
               WHERE content_id=%s RETURNING *""",
            (body.version, body.paragraph_id, body.fraction, body.progress, cid),
        )
        return clean(db.fetchone())


@router.delete("/articles/{content_id}/progress", status_code=204)
def reset(
    content_id: UUID, member: Account, if_match: Annotated[str | None, Header()] = None
) -> None:
    """Reset progress without deleting any open event."""
    cid = str(content_id)
    with transaction(member, write=True) as db:
        _check(db, cid, if_match)
        db.execute(
            """UPDATE knowledge.reading SET version=NULL,paragraph_id=NULL,fraction=0,progress=0,
            saved_at=NULL,revision=nextval('knowledge.reading_seq') WHERE content_id=%s""",
            (cid,),
        )
        db.execute(
            "DELETE FROM knowledge.reading WHERE opened_at IS NULL AND content_id=%s", (cid,)
        )


@router.get("/history")
def history(member: Account, cursor: Cursor | None = None, limit: Limit = 30) -> dict:
    """List last visits in server order, filtering previously visible articles again."""
    with transaction(member) as db:
        db.execute(
            """SELECT * FROM knowledge.reading WHERE opened_at IS NOT NULL
          AND (%s::bigint IS NULL OR visit<%s) ORDER BY visit DESC LIMIT %s""",
            (cursor, cursor, limit + 1),
        )
        rows = db.fetchall()
    docs = documents(member, {(r["content_id"], 0) for r in rows[:limit]}, text=False)
    items = [
        dict(**clean(r), title=doc["title"], author=doc["author_name"], latest=doc["latest"])
        for r in rows[:limit]
        if (doc := docs.get((r["content_id"], 0)))
    ]
    return dict(
        items=items,
        next_cursor=rows[limit - 1]["visit"] if len(rows) > limit else None,
        through=rows[0]["visit"] if rows else None,
    )


def _clear(member, cid, through):
    with transaction(member, write=True) as db:
        db.execute(
            """UPDATE knowledge.reading SET opened_at=NULL,visits=0,revision=nextval('knowledge.reading_seq')
             WHERE opened_at IS NOT NULL AND (%s::uuid IS NULL OR content_id=%s) AND visit<=%s""",
            (cid, cid, through),
        )
        changed = db.rowcount
        db.execute("DELETE FROM knowledge.reading WHERE opened_at IS NULL AND saved_at IS NULL")
        return {"changed": changed}


@router.delete("/history/{content_id}")
def forget(content_id: UUID, member: Account, through: Cursor) -> dict:
    """Remove only the observed visit. Concurrent reopens stay in the list."""
    return _clear(member, str(content_id), through)


@router.post("/history/clear")
def clear(body: Through, member: Account) -> dict:
    """Clear through the client-observed watermark, preserving saved progress."""
    return _clear(member, None, body.through)
