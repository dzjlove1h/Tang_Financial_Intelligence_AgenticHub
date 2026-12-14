"""Authenticated community activity, discovery and report review."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from app.knowledge_access import article
from app.login import Account

from .activity import DELIVERED, SUMMARY, VISIBLE, collection, feedback, flags, notice, page
from .discussion import POSTS, comment, first, post, render, scope
from .groups import audience
from .publication import remove
from .store import owner

router = APIRouter(prefix="/v1/community", tags=["interaction"])
Target = Literal["posts", "comments", "articles"]
Limit = Annotated[int, Query(ge=1, le=50)]
Cursor = Annotated[int, Query(ge=1, le=9223372036854775807)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _target(db, member, target, uid):
    if target == "articles":
        article(member, uid)
        return None
    row = post(db, uid, lock=True) if target == "posts" else comment(db, member, uid, write=True)
    if row["status"] != "published":
        raise HTTPException(404, "Unavailable target")
    return row["author_id"]


@router.get("/articles/{content_id}/reactions")
def article_flags(content_id: UUID, member: Account) -> dict:
    """Get the article's aggregate and own flag, or 404 for a non-reader."""
    uid = str(content_id)
    article(member, uid)
    with scope(member) as (db, _):
        return flags(feedback(db, member, "articles", [uid]), uid)


def _react(member, target, uid, action, active):
    if target == "articles" and action == "save":
        raise HTTPException(422, "Use article bookmarks")
    with scope(member, write=True) as (db, _):
        recipient = _target(db, member, target, uid)
        values = (*owner(member), target, uid, action)
        if active:
            db.execute(
                """INSERT INTO community.reactions(org_id,user_id,target,target_id,action)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                values,
            )
            if db.rowcount and action == "like":
                notice(db, member, recipient, "like", target, uid)
        else:
            db.execute(
                """DELETE FROM community.reactions WHERE org_id=%s AND user_id=%s
                AND target=%s AND target_id=%s AND action=%s""",
                values,
            )
        return flags(feedback(db, member, target, [uid]), uid)


@router.put("/{target}/{uid}/like")
def like(target: Target, uid: UUID, member: Account) -> dict:
    """Set the caller's like or reject an inaccessible resource."""
    return _react(member, target, str(uid), "like", True)


@router.delete("/{target}/{uid}/like")
def undo_like(target: Target, uid: UUID, member: Account) -> dict:
    """Remove the caller's like or reject an inaccessible resource."""
    return _react(member, target, str(uid), "like", False)


@router.put("/{target}/{uid}/save")
def save(target: Target, uid: UUID, member: Account) -> dict:
    """Set the caller's save or reject an inaccessible resource."""
    return _react(member, target, str(uid), "save", True)


@router.delete("/{target}/{uid}/save")
def undo_save(target: Target, uid: UUID, member: Account) -> dict:
    """Remove the caller's save or reject an inaccessible resource."""
    return _react(member, target, str(uid), "save", False)


@router.get("/me/{kind}")
def mine(
    kind: Literal["likes", "saves"],
    member: Account,
    cursor: Cursor | None = None,
    limit: Limit = 30,
) -> dict:
    """Return a page of the caller's live targets."""
    with scope(member) as (db, _):
        return collection(db, member, kind[:-1], cursor, limit)


@router.get("/notifications/unread-count")
def unread(member: Account) -> dict:
    """Count only available notifications for this recipient."""
    with scope(member) as (db, _):
        db.execute(
            VISIBLE
            + " SELECT count(*) AS unread,count(*) FILTER (WHERE n.kind='reply') AS replies"
            + DELIVERED
            + " AND n.read_at IS NULL",
            owner(member) * 2,
        )
        return db.fetchone()


@router.get("/notifications")
def inbox(
    member: Account,
    unread_only: bool = False,
    replies_only: bool = False,
    cursor: Cursor | None = None,
    limit: Limit = 30,
) -> dict:
    """List live events without embedding quoted snapshots."""
    with scope(member) as (db, _):
        db.execute(
            VISIBLE
            + f" SELECT {SUMMARY},n.seq,n.actor_name,n.kind,n.created_at,n.read_at"
            + DELIVERED
            + """ AND (NOT %s OR n.read_at IS NULL) AND (NOT %s OR n.kind='reply')
            AND (%s::bigint IS NULL OR n.seq<%s) ORDER BY n.seq DESC LIMIT %s""",
            (*owner(member) * 2, unread_only, replies_only, cursor, cursor, limit + 1),
        )
        return page(db, limit)


class Batch(Input):
    ids: list[Annotated[int, Field(gt=0, le=9223372036854775807)]] = Field(
        min_length=1, max_length=100
    )


def _read(member, ids):
    with scope(member, write=True) as (db, _):
        db.execute(
            VISIBLE + " SELECT n.seq " + DELIVERED + " AND n.seq=ANY(%s::bigint[])",
            (*owner(member) * 2, ids),
        )
        if {r["seq"] for r in db.fetchall()} != set(ids):
            raise HTTPException(404, "Unavailable notification")
        db.execute(
            "UPDATE community.notifications SET read_at=now() WHERE seq=ANY(%s::bigint[]) AND read_at IS NULL",
            (ids,),
        )
        return dict(changed=db.rowcount)


@router.put("/notifications/{seq}/read")
def read_one(seq: Annotated[int, Path(ge=1, le=9223372036854775807)], member: Account) -> dict:
    """Mark one visible event read or return 404."""
    return _read(member, [seq])


@router.post("/notifications/read-through")
def read_page(body: Batch, member: Account) -> dict:
    """Mark exactly the displayed items. A concurrently arriving item stays unread."""
    return _read(member, body.ids)


class Search(Input):
    group_id: UUID | None = None
    organization_only: bool = False
    query: str = Field(default="", max_length=120)
    order: Literal["recent", "hot"] = "recent"
    cursor: UUID | None = None
    limit: int = Field(30, ge=1, le=50)


@router.post("/search")
def discover(body: Search, member: Account) -> dict:
    """Search original post text and author; rank by distinct recent contributors."""
    with scope(member) as (db, _):
        gid = str(body.group_id) if body.group_id else None
        if gid and body.organization_only:
            raise HTTPException(422, "Ambiguous audience")
        audience(db, member, gid)
        rank = (
            """WITH contributions AS (
          SELECT target_id AS id,user_id AS contributor,1 AS weight FROM community.reactions
            WHERE target='posts' AND action='like' AND created_at>now()-interval '7 days'
          UNION ALL SELECT t.post_id,r.author_id,2 FROM community.comments r JOIN community.threads t
            ON r.org_id=t.org_id AND r.thread_id=t.id WHERE t.post_id IS NOT NULL
            AND r.status='published' AND r.created_at>now()-interval '7 days'
          UNION ALL SELECT a.quoted_post_id,p.author_id,3 FROM community.citations a
            JOIN community.posts p ON p.org_id=a.org_id AND p.id=a.post_id WHERE a.quoted_post_id IS NOT NULL
            AND p.status='published' AND a.detached_at IS NULL AND p.created_at>now()-interval '7 days'
        ), scores AS (SELECT id,contributor,max(weight) weight FROM contributions GROUP BY id,contributor),
        matches AS ("""
            + POSTS
            + """ AND (%s::uuid IS NULL OR p.group_id=%s)
                AND (NOT %s OR p.group_id IS NULL)
                AND (strpos(lower(p.body),lower(%s))>0 OR strpos(lower(p.nickname),lower(%s))>0
                OR EXISTS (SELECT 1 FROM community.comments z WHERE z.org_id=p.org_id
                  AND z.thread_id=t.id AND z.status='published' AND strpos(lower(z.body),lower(%s))>0))),
        rated AS (SELECT m.*,coalesce((SELECT sum(weight) FROM scores s WHERE s.id=m.id AND s.contributor<>m.author_id),0) score FROM matches m),
        ordered AS (SELECT *,row_number() OVER(ORDER BY CASE WHEN %s THEN score END DESC,created_at DESC,id DESC) position FROM rated)
        SELECT * FROM ordered WHERE (%s::uuid IS NULL OR position>(SELECT position FROM ordered WHERE id=%s))
        ORDER BY position LIMIT %s"""
        )
        cur = str(body.cursor) if body.cursor else None
        db.execute(
            rank,
            (
                gid,
                gid,
                body.organization_only,
                body.query,
                body.query,
                body.query,
                body.order == "hot",
                cur,
                cur,
                body.limit + 1,
            ),
        )
        rows = db.fetchall()
        return dict(
            items=render(db, member, rows[: body.limit], "posts"),
            next_cursor=rows[body.limit - 1]["id"] if len(rows) > body.limit else None,
        )


class Report(Input):
    target: Literal["posts", "comments"]
    target_id: UUID
    reason: str = Field(min_length=1, max_length=500)


class Decision(Input):
    action: Literal["dismiss", "hide"]
    reason: str = Field(min_length=1, max_length=500)


@router.post("/reports", status_code=201)
def report(body: Report, member: Account) -> dict:
    """Submit at most one open report per member and target."""
    uid = str(body.target_id)
    with scope(member, write=True) as (db, _):
        if _target(db, member, body.target, uid) == member["user_id"]:
            raise HTTPException(422, "Use withdrawal")
        key = (*owner(member), body.target, uid)
        db.execute(
            """INSERT INTO community.reports(org_id,reporter,target,target_id,reason)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (*key, body.reason),
        )
        db.execute(
            """SELECT id,status FROM community.reports WHERE org_id=%s AND reporter=%s
            AND target=%s AND target_id=%s AND status='pending'""",
            key,
        )
        return first(db)


def _admin(member):
    if member["role"] != "admin":
        raise HTTPException(403, "Admin required")


@router.get("/reports")
def reports(
    member: Account, closed: bool = False, limit: Limit = 30, cursor: UUID | None = None
) -> dict:
    """Show the admin queue and decisions without releasing inaccessible targets."""
    _admin(member)
    with scope(member) as (db, _):
        cur = cursor and str(cursor)
        db.execute(
            VISIBLE
            + f""" SELECT a.id,a.reason,a.created_at,a.status,a.reviewed_at,a.reviewer,a.decision,{SUMMARY}
              FROM community.reports a LEFT JOIN visible v USING(target,target_id)
              WHERE ((a.status<>'pending')=%s)
              AND (%s::uuid IS NULL OR (a.created_at,a.id)<(SELECT created_at,id FROM community.reports WHERE id=%s))
              ORDER BY a.created_at DESC,a.id DESC LIMIT %s""",
            (*owner(member) * 2, closed, cur, cur, limit + 1),
        )
        rows = db.fetchall()
        return dict(
            items=rows[:limit], next_cursor=rows[limit - 1]["id"] if len(rows) > limit else None
        )


@router.post("/reports/{report_id}/resolve")
def resolve(report_id: UUID, body: Decision, member: Account) -> dict:
    """Record a reason and resolve once. Any hide cascades through the existing withdrawal path."""
    _admin(member)
    with scope(member, write=True) as (db, _):
        db.execute("SELECT * FROM community.reports WHERE id=%s FOR UPDATE", (str(report_id),))
        item = first(db)
        if item["status"] != "pending":
            raise HTTPException(409, "Already reviewed")
        target, uid = item["target"], item["target_id"]
        db.execute(
            VISIBLE + " SELECT 1 FROM visible WHERE target=%s AND target_id=%s",
            (*owner(member) * 2, target, uid),
        )
        if not db.fetchone():
            status = "unavailable"
        elif body.action == "hide":
            remove(db, member, target, uid, "hidden")
            status = "hidden"
        else:
            status = "dismissed"
        db.execute(
            """UPDATE community.reports SET status=%s,reviewer=%s,decision=%s,reviewed_at=now() WHERE id=%s""",
            (status, member["user_id"], body.reason, str(report_id)),
        )
        return dict(status=status)
