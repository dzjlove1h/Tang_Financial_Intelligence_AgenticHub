"""One-way link from a private note to a text-only article comment with optional coordinates."""

import hashlib
import json
from uuid import UUID, uuid5

from fastapi import HTTPException
from psycopg2.extras import Json

from app.knowledge_access import article, positions

from .discussion import event, first, root, scope
from .store import check, clean, one, owner


def _statuses(db, member, ids, *, lock=False):
    if not ids:
        return {}
    db.execute(
        """SELECT id,status FROM community.comments
           WHERE author_id=%s AND kind='note' AND id=ANY(%s::uuid[])"""
        + (" FOR UPDATE" if lock else ""),
        (member["user_id"], ids),
    )
    return {r["id"]: r["status"] for r in db.fetchall()}


def _visibility(status):
    return {"published": "public", "hidden": "hidden"}.get(status, "private")


def visible_notes(member: dict, rows: list) -> list:
    """Expose visibility from live author-owned comments in one batch, never the private link."""
    ids = [r["public_id"] for r in rows if r["public_id"]]
    statuses = {}
    if ids:
        with scope(member) as (db, _):
            statuses = _statuses(db, member, ids)
    return [dict(**clean(r), visibility=_visibility(statuses.get(r["public_id"]))) for r in rows]


def _limit(body):
    if len(body) > 5000:
        raise HTTPException(422, "公开笔记最多 5000 字")


def _publish(db, private, member, note):
    cid, version, parts = note["content_id"], note["content_version"], None
    if note["highlight_id"]:
        private.execute(
            """SELECT a.version,a.segments FROM knowledge.highlights h
               JOIN knowledge.anchors a ON (a.org_id,a.user_id,a.content_id,a.highlight_id,a.anchor_no)
                 =(h.org_id,h.user_id,h.content_id,h.id,h.anchor_no)
               WHERE h.id=%s AND h.content_id=%s""",
            (note["highlight_id"], cid),
        )
        anchor = first(private)
        version, parts = anchor["version"], positions(anchor["segments"])
    article(member, cid, version)
    _limit(note["body"])
    # The community commit may have succeeded even if the private commit failed.
    operation = str(uuid5(UUID(note["id"]), f"publish/{note['revision']}"))
    key = (*owner(member), operation)
    fingerprint = hashlib.sha256(
        json.dumps([cid, version, parts, note["body"]], sort_keys=True).encode()
    ).digest()
    db.execute(
        """SELECT result_id,fingerprint FROM community.operations
           WHERE org_id=%s AND author_id=%s AND operation_id=%s""",
        key,
    )
    previous = db.fetchone()
    if previous:
        uid = previous["result_id"]
        status = _statuses(db, member, [uid], lock=True).get(uid)
        if status == "hidden":
            raise HTTPException(403, "这条笔记已下架")
        if status != "published" or bytes(previous["fingerprint"]) != fingerprint:
            raise HTTPException(409, "Publication changed")
        return uid
    thread = root(db, member, cid=cid, create=True)
    db.execute(
        """INSERT INTO community.comments
           (org_id,author_id,nickname,thread_id,kind,content_version,segments,body)
           VALUES(%s,%s,%s,%s,'note',%s,%s,%s) RETURNING id""",
        (
            *owner(member),
            member["nickname"],
            thread["id"],
            version,
            Json(parts) if parts else None,
            note["body"],
        ),
    )
    uid = db.fetchone()["id"]
    db.execute(
        """INSERT INTO community.operations(org_id,author_id,operation_id,fingerprint,result_id)
           VALUES(%s,%s,%s,%s,%s)""",
        (*key, fingerprint, uid),
    )
    event(db, member, "comments", uid, "published")
    return uid


def set_visibility(db, private, member: dict, uid: str, public: bool, tag: str | None) -> dict:
    """Change the target state once. Reject stale changes, oversized notes and hidden re-posts."""
    note = one(private, "notes", uid, lock=True)
    if tag is None:
        check(note, tag)
    linked = note["public_id"]
    status = _statuses(db, member, [linked], lock=True).get(linked) if linked else None
    if public and status in ("published", "hidden"):
        article(member, note["content_id"])
        if status == "hidden":
            raise HTTPException(403, "这条笔记已下架")
    # Preserve a hidden link even on a private request, so it cannot bypass moderation.
    if (public and status == "published") or (not public and (not linked or status == "hidden")):
        return dict(id=uid, revision=note["revision"], visibility=_visibility(status))
    check(note, tag)
    if public:
        linked = _publish(db, private, member, note)
    else:
        remove_copies(db, member, [linked], "withdrawn")
        linked = None
    private.execute(
        """UPDATE knowledge.notes SET public_id=%s,revision=revision+1,updated_at=now()
           WHERE id=%s RETURNING id,revision""",
        (linked, uid),
    )
    return dict(**private.fetchone(), visibility="public" if public else "private")


def edit_copy(db, member: dict, note: dict, body: str) -> str:
    """Sync only a published copy. A hidden or withdrawn note retains the private length limit."""
    uid = note["public_id"]
    status = _statuses(db, member, [uid], lock=True).get(uid) if uid else None
    if status == "published":
        _limit(body)
        db.execute(
            """UPDATE community.comments SET body=%s,edited_at=now()
               WHERE id=%s AND author_id=%s AND kind='note' AND status='published'""",
            (body, uid, member["user_id"]),
        )
    return _visibility(status)


def linked_ids(private, highlight_id: str) -> list:
    """Find copies of all the caller's notes on this highlight under the member write lock."""
    private.execute(
        "SELECT public_id FROM knowledge.notes WHERE highlight_id=%s AND public_id IS NOT NULL",
        (highlight_id,),
    )
    return [r["public_id"] for r in private.fetchall()]


def move_copies(db, member: dict, ids: list, version: int | None = None, parts=None) -> None:
    """Follow a new anchor, or keep the last version and detach the selection."""
    if ids:
        db.execute(
            """UPDATE community.comments SET content_version=coalesce(%s,content_version),segments=%s
               WHERE id=ANY(%s::uuid[]) AND author_id=%s AND kind='note' AND status='published'""",
            (version, Json(parts) if parts else None, ids, member["user_id"]),
        )


def remove_copies(db, member: dict, ids: list, action: str = "deleted") -> None:
    """Clear public data even after losing article access, recording only real transitions."""
    if not ids:
        return
    db.execute(
        """UPDATE community.comments SET body=NULL,segments=NULL,status=%s,removed_at=now()
           WHERE id=ANY(%s::uuid[]) AND author_id=%s AND kind='note' AND status='published'
           RETURNING id""",
        (action, ids, member["user_id"]),
    )
    for row in db.fetchall():
        event(db, member, "comments", row["id"], action)
