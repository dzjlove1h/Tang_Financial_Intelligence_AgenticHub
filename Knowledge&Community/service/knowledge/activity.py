"""Per-member collections and notifications derived from currently visible resources."""

from app.contents import VISIBILITY

from .store import owner

# This projection never includes quoted text, raw URLs, private selections or hidden discussions.
VISIBLE = f"""WITH visible AS NOT MATERIALIZED (
 SELECT 'posts' AS target,p.id target_id,p.id post_id,NULL::uuid content_id,NULL::integer version,
        p.nickname author,p.author_id,p.body,NULL::uuid parent_id
   FROM community.posts p WHERE p.status='published'
 UNION ALL
 SELECT 'comments',r.id,t.post_id,t.content_id,r.content_version,r.nickname,r.author_id,r.body,r.parent_id
   FROM community.comments r JOIN community.threads t ON (t.org_id,t.id)=(r.org_id,r.thread_id)
   LEFT JOIN community.posts p ON p.id=t.post_id AND p.org_id=t.org_id
   LEFT JOIN data.contents c ON c.id=t.content_id
   WHERE r.status='published' AND (p.status='published' OR (c.status='active' AND {VISIBILITY}))
 UNION ALL
 SELECT 'articles',c.id,NULL,c.id,c.version,c.author_name,NULL,c.title,NULL
   FROM data.contents c WHERE c.status='active' AND {VISIBILITY}
)"""
SUMMARY = (
    """v.target,v.target_id,v.post_id,v.content_id,v.version,v.author,left(v.body,240) AS excerpt"""
)
DELIVERED = """ FROM community.notifications n JOIN visible v USING(target,target_id)
 WHERE (n.kind<>'like' OR EXISTS (SELECT 1 FROM community.reactions k WHERE k.org_id=n.org_id
        AND k.user_id=n.actor_id AND k.target=n.target AND k.target_id=n.target_id AND k.action='like'))
 AND (n.kind<>'reply' OR EXISTS (SELECT 1 FROM community.comments o WHERE o.org_id=n.org_id
        AND o.id=v.parent_id AND o.status='published'))
 AND (n.kind<>'quote' OR EXISTS (SELECT 1 FROM community.citations a JOIN community.posts p
        ON p.org_id=a.org_id AND p.id=a.quoted_post_id WHERE a.org_id=n.org_id AND a.post_id=v.post_id
        AND a.detached_at IS NULL AND p.status='published'))"""


def notice(db, member: dict, recipient: str, kind: str, target: str, uid: str) -> None:
    """Append one deduplicated notice in the original mutation transaction."""
    if recipient and member["user_id"] != recipient:
        db.execute(
            """INSERT INTO community.notifications(org_id,actor_id,actor_name,recipient,kind,target,target_id)
               VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (*owner(member), member["nickname"], recipient, kind, target, uid),
        )


def published(db, member: dict, target: str, uid: str, parent, pid, ref) -> None:
    """Notify the immediate parent or the quoted author, never the entire thread."""
    if parent:
        db.execute("SELECT author_id FROM community.comments WHERE id=%s", (parent,))
        kind = "reply"
    elif pid or (ref and ref["quoted_post_id"]):
        db.execute(
            "SELECT author_id FROM community.posts WHERE id=%s", (pid or ref["quoted_post_id"],)
        )
        kind = "comment" if pid else "quote"
    else:
        return
    notice(db, member, db.fetchone()["author_id"], kind, target, uid)


def feedback(db, member: dict, target: str, ids: list) -> dict:
    """Batch count likes and return only this caller's flags."""
    if not ids:
        return {}
    db.execute(
        """SELECT target_id,count(*) FILTER (WHERE action='like') AS like_count,
      bool_or(action='like' AND user_id=%s) AS liked,bool_or(action='save' AND user_id=%s) AS saved
      FROM community.reactions WHERE target=%s AND target_id=ANY(%s::uuid[]) GROUP BY target_id""",
        (member["user_id"], member["user_id"], target, ids),
    )
    return {r.pop("target_id"): r for r in db.fetchall()}


def flags(values: dict, uid: str) -> dict:
    """Use the same representation for a new target with no reactions."""
    return values.get(uid, dict(liked=False, saved=False, like_count=0))


def page(db, limit: int) -> dict:
    """Encode a descending sequence cursor without exposing other members' items."""
    rows = db.fetchall()
    return dict(
        items=rows[:limit], next_cursor=rows[limit - 1]["seq"] if len(rows) > limit else None
    )


def collection(db, member: dict, action: str, cursor: int | None, limit: int) -> dict:
    """Read personal saves or likes after target-level authorization."""
    db.execute(
        VISIBLE
        + f""" SELECT {SUMMARY},k.seq,k.created_at FROM community.reactions k
        JOIN visible v USING(target,target_id)
        WHERE k.user_id=%s AND k.action=%s AND (%s::bigint IS NULL OR k.seq<%s)
        ORDER BY k.seq DESC LIMIT %s""",
        (*owner(member) * 2, member["user_id"], action, cursor, cursor, limit + 1),
    )
    return page(db, limit)
