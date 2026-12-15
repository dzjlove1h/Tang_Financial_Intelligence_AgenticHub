"""Member-only community HTTP contract."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response

from app.knowledge_access import MAX_INT, article
from app.login import Account

from .discussion import comment, first, listing, note_locations, post, root, scope, sources, view
from .publication import Draft, Publish, Reply, prepare, publish, remove

router = APIRouter(prefix="/v1/community", tags=["community"])
Limit = Annotated[int, Query(ge=1, le=50)]
Target = Literal["posts", "comments"]


@router.get("/articles/{content_id}/permissions")
def permissions(content_id: UUID, member: Account) -> dict:
    """Read the policies relevant to this member and article or raise 404."""
    cid = str(content_id)
    article(member, cid)
    with scope(member) as (db, _):
        return {"items": sources(db, member, cid)}


@router.post("/publication-previews")
def preview(body: Draft, member: Account) -> dict:
    """Preview a public action under current permissions, without issuing a grant."""
    with scope(member, write=True) as (db, private):
        return prepare(db, private, member, body)[0]


@router.post("/posts", status_code=201)
def new_post(body: Publish, member: Account) -> dict:
    """Confirm a preview or reject a modified payload with 409."""
    with scope(member, write=True) as (db, private):
        return publish(db, private, member, body)


@router.get("/posts")
def feed(
    member: Account, mine: bool = False, cursor: UUID | None = None, limit: Limit = 30
) -> dict:
    """List recent organization posts, optionally only the caller's posts."""
    with scope(member) as (db, _):
        return listing(
            db,
            member,
            "posts",
            "(NOT %s OR p.author_id=%s)",
            [mine, member["user_id"]],
            cursor and str(cursor),
            limit,
        )


@router.get("/articles/{content_id}/related-posts")
def related(
    content_id: UUID, member: Account, cursor: UUID | None = None, limit: Limit = 30
) -> dict:
    """List only currently authorized references to this article."""
    cid = str(content_id)
    article(member, cid)
    with scope(member) as (db, _):
        result = listing(
            db,
            member,
            "posts",
            """EXISTS(SELECT 1 FROM community.citations a
                WHERE a.org_id=p.org_id AND a.post_id=p.id AND a.content_id=%s AND a.detached_at IS NULL)""",
            [cid],
            cursor and str(cursor),
            limit,
        )
        result["items"] = [p for p in result["items"] if p["citation"].get("content_id") == cid]
        return result


@router.get("/posts/{post_id}/image")
def image(post_id: UUID, member: Account) -> Response:
    """Serve one sanitized JPEG for an accessible publication, or raise 404."""
    with scope(member) as (db, _):
        post(db, str(post_id), lock=True)
        db.execute("SELECT image FROM community.media WHERE post_id=%s", (str(post_id),))
        return Response(
            bytes(first(db)["image"]),
            media_type="image/jpeg",
            headers={"X-Content-Type-Options": "nosniff"},
        )


@router.get("/articles/{content_id}/notes")
def article_notes(
    content_id: UUID, member: Account, version: Annotated[int, Query(ge=1, le=MAX_INT)]
) -> dict:
    """Read up to 300 public notes in this member's version, or raise 404 for an unreadable article."""
    cid = str(content_id)
    target = article(member, cid, version, text=True)
    with scope(member) as (db, _):
        db.execute(
            """SELECT r.id,r.nickname AS author,r.author_id=%s AS mine,r.created_at,r.edited_at,
                      r.body,r.content_version,r.kind,r.status,r.segments,t.content_id
               FROM community.threads t JOIN community.comments r
                 ON (r.org_id,r.thread_id)=(t.org_id,t.id)
               WHERE t.content_id=%s AND r.kind='note' AND r.status='published'
               ORDER BY r.created_at DESC,r.id DESC LIMIT 300""",
            (member["user_id"], cid),
        )
        rows = db.fetchall()
    locations = note_locations(member, rows, target)
    fields = ("id", "author", "mine", "created_at", "edited_at", "body", "content_version")
    return {"items": [{**{f: r[f] for f in fields}, **locations[r["id"]]} for r in rows]}


@router.get("/articles/{content_id}/comments")
def article_comments(
    content_id: UUID,
    member: Account,
    cursor: UUID | None = None,
    limit: Limit = 30,
    version: Annotated[int | None, Query(ge=1, le=MAX_INT)] = None,
) -> dict:
    """Read article comments only, optionally for one historical version."""
    with scope(member) as (db, _):
        thread = root(db, member, cid=str(content_id))
        if not thread:
            return dict(items=[], next_cursor=None)
        return listing(
            db,
            member,
            "comments",
            """r.thread_id=%s AND (%s::int IS NULL OR r.content_version=%s)
               AND (r.kind<>'note' OR r.status='published' OR EXISTS (
                   SELECT 1 FROM community.comments reply
                   WHERE (reply.org_id,reply.thread_id,reply.parent_id)=(r.org_id,r.thread_id,r.id)
                     AND reply.status='published'))""",
            [thread["id"], version, version],
            cursor and str(cursor),
            limit,
            recent=False,
        )


@router.post("/articles/{content_id}/comments", status_code=201)
def new_article_comment(content_id: UUID, body: Publish, member: Account) -> dict:
    """Create a text or approved selection comment for the specified article."""
    with scope(member, write=True) as (db, private):
        return publish(db, private, member, body, cid=str(content_id))


@router.get("/posts/{post_id}/comments")
def post_comments(
    post_id: UUID, member: Account, cursor: UUID | None = None, limit: Limit = 30
) -> dict:
    """Read just this publication's discussion, rejecting withdrawn roots."""
    with scope(member) as (db, _):
        thread = root(db, member, pid=str(post_id))
        if not thread:
            raise HTTPException(404)
        return listing(
            db,
            member,
            "comments",
            "r.thread_id=%s",
            [thread["id"]],
            cursor and str(cursor),
            limit,
            recent=False,
        )


@router.post("/posts/{post_id}/comments", status_code=201)
def new_post_comment(post_id: UUID, body: Reply, member: Account) -> dict:
    """Attach a comment to a published post. Caller cannot assign another parent."""
    with scope(member, write=True) as (db, private):
        return publish(db, private, member, body, pid=str(post_id))


@router.get("/comments")
def my_comments(member: Account, cursor: UUID | None = None, limit: Limit = 30) -> dict:
    """Return the caller's published comments only under still accessible roots."""
    from app.contents import VISIBILITY

    with scope(member) as (db, _):
        return listing(
            db,
            member,
            "comments",
            f"""r.author_id=%s AND r.status='published' AND (
            EXISTS(SELECT 1 FROM community.posts p WHERE p.id=t.post_id AND p.org_id=t.org_id AND p.status='published')
            OR EXISTS(SELECT 1 FROM data.contents c WHERE c.id=t.content_id AND c.status='active' AND {VISIBILITY}))""",
            [member["user_id"], member["org_id"], member["user_id"]],
            cursor and str(cursor),
            limit,
        )


@router.get("/comments/{comment_id}/replies")
def replies(
    comment_id: UUID, member: Account, cursor: UUID | None = None, limit: Limit = 30
) -> dict:
    """List replies, including surviving replies to a removed comment."""
    with scope(member) as (db, _):
        parent = comment(db, member, str(comment_id))
        return listing(
            db,
            member,
            "comments",
            "r.thread_id=%s AND r.parent_id=%s",
            [parent["thread_id"], parent["id"]],
            cursor and str(cursor),
            limit,
            recent=False,
        )


@router.post("/comments/{comment_id}/replies", status_code=201)
def reply(comment_id: UUID, body: Reply, member: Account) -> dict:
    """Inherit the parent discussion and version, rejecting removed comments with 409."""
    with scope(member, write=True) as (db, private):
        return publish(db, private, member, body, parent=str(comment_id))


@router.get("/{target}/{item_id}")
def detail(target: Target, item_id: UUID, member: Account) -> dict:
    """Read one accessible item or raise 404."""
    with scope(member) as (db, _):
        return view(db, member, target, str(item_id))


@router.delete("/{target}/{item_id}/citation", status_code=204)
def detach(target: Target, item_id: UUID, member: Account) -> None:
    """Revoke only the caller's citation, preserving the independent public text."""
    with scope(member, write=True) as (db, _):
        remove(db, member, target, str(item_id), "detached")


def _remove_own(member, target, item_id, action):
    with scope(member, write=True) as (db, private):
        remove(db, member, target, str(item_id), action)
        if target == "comments":
            # The author may withdraw a note from the discussion rather than the notebook.
            # Never sever a moderation link, even when a stale UI sends another withdrawal.
            db.execute(
                """SELECT 1 FROM community.comments WHERE id=%s AND author_id=%s
                   AND kind='note' AND status IN ('withdrawn','deleted')""",
                (str(item_id), member["user_id"]),
            )
            if db.fetchone():
                private.execute(
                    """UPDATE knowledge.notes SET public_id=NULL,revision=revision+1,updated_at=now()
                       WHERE public_id=%s""",
                    (str(item_id),),
                )


@router.delete("/{target}/{item_id}", status_code=204)
def delete(target: Target, item_id: UUID, member: Account) -> None:
    """Erase the caller's publication, preserving only a structural tombstone."""
    _remove_own(member, target, item_id, "deleted")


@router.post("/{target}/{item_id}/withdraw", status_code=204)
def withdraw(target: Target, item_id: UUID, member: Account) -> None:
    """Withdraw public text and references. A repeated request has no further effect."""
    _remove_own(member, target, item_id, "withdrawn")


@router.post("/{target}/{item_id}/hide", status_code=204)
def hide(target: Target, item_id: UUID, member: Account) -> None:
    """Administrator-only irreversible removal, with an audit event."""
    with scope(member, write=True) as (db, _):
        remove(db, member, target, str(item_id), "hidden")
