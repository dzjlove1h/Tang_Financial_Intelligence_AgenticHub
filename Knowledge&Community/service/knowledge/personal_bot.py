"""Member-controlled, read-only search boundary. No public or unattended bot credentials."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import Field

from app.login import Account

from . import community, engagement, reading, reads
from .engagement import Input
from .store import owner, transaction

router = APIRouter(prefix="/v1/knowledge/bot", tags=["personal search"])
Resource = Literal[
    "bookmarks", "notes", "highlights", "history", "likes", "saves", "posts", "comments"
]


class Access(Input):
    scopes: list[Resource] = Field(max_length=8)
    hours: int = Field(24, ge=1, le=168)


class Search(Input):
    resource: Resource
    query: str = Field(min_length=1, max_length=100)
    cursor: str | None = Field(None, max_length=40)


def _access(db):
    db.execute(
        "SELECT scopes,expires_at FROM knowledge.bot_access WHERE expires_at>clock_timestamp()"
    )
    return db.fetchone() or {"scopes": [], "expires_at": None}


def _audit(db, member, action, scopes, count=0):
    db.execute(
        """INSERT INTO knowledge.bot_audit(org_id,user_id,action,scopes,result_count)
        VALUES(%s,%s,%s,%s,%s)""",
        (*owner(member), action, scopes, count),
    )


@router.get("/permissions")
def permissions(member: Account) -> dict:
    """Read effective, unexpired grants. Default to no access."""
    with transaction(member) as db:
        return _access(db)


@router.put("/permissions")
def grant(body: Access, member: Account) -> dict:
    """Replace the caller's permitted resources. Empty scope revokes immediately."""
    scopes = sorted(set(body.scopes))
    with transaction(member, write=True) as db:
        db.execute("DELETE FROM knowledge.bot_access")
        if scopes:
            db.execute(
                """INSERT INTO knowledge.bot_access(org_id,user_id,scopes,expires_at)
                VALUES(%s,%s,%s,clock_timestamp()+%s*interval '1 hour')""",
                (*owner(member), scopes, body.hours),
            )
        _audit(db, member, "allow" if scopes else "revoke", scopes)
        return _access(db)


def _batch(member, resource, cursor):
    seq = resource in ("likes", "saves", "history")
    try:
        point = (int(cursor) if seq else UUID(cursor)) if cursor else None
        if seq and point is not None and not 0 < point < 2**63:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "Invalid cursor") from exc
    if resource in ("likes", "saves"):
        return engagement.mine(resource, member, point, 30)
    if resource == "history":
        return reading.history(member, point, 30)
    if resource == "posts":
        return community.feed(member, True, point, 30)
    if resource == "comments":
        return community.my_comments(member, point, 30)
    return reads.library(resource, member, cursor=point, limit=30)


@router.post("/search")
def search(body: Search, member: Account) -> dict:
    """Return a bounded filtered page, never a delegated session or nested citation."""
    resource = body.resource
    with transaction(member, write=True) as db:
        if resource in _access(db)["scopes"]:
            batch = _batch(member, resource, body.cursor)
            items = []
            for row in batch["items"]:
                # Restrict projection before matching, including for title-only bookmark searches.
                plain = " ".join(
                    str(row.get(k) or "") for k in ("title", "author", "body", "excerpt", "quote")
                )
                idx = plain.lower().find(body.query.lower())
                if idx < 0:
                    continue
                result = {
                    k: row[k]
                    for k in (
                        "id",
                        "target",
                        "target_id",
                        "content_id",
                        "post_id",
                        "version",
                        "content_version",
                        "latest",
                    )
                    if row.get(k) is not None
                }
                result["snippet"] = plain[max(0, idx - 40) : idx + 160].strip()
                items.append(result)
            _audit(db, member, "search", [resource], len(items))
            next_id = batch.get("next_cursor")
            return dict(items=items, next_cursor=str(next_id) if next_id else None)
        _audit(db, member, "deny", [resource])
    raise HTTPException(403, "Resource not authorized")
