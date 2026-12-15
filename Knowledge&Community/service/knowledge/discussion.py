"""Organization-scoped threads. Public responses use an explicit field list only."""

from contextlib import contextmanager, nullcontext

from fastapi import HTTPException

from app.contents import VISIBILITY
from app.db import database
from app.knowledge_access import Part, article, documents, match
from app.references import AVAILABLE_SQL

from .activity import feedback, flags
from .store import owner, transaction


@contextmanager
def scope(member: dict, *, write: bool = False, acl: bool = False):
    """Serialize with private edits and session revocation. Grants and publications share one commit."""
    with transaction(member, write=True) if write else nullcontext() as private:
        with database() as db:
            db.execute("SET LOCAL lock_timeout='5s'")
            db.execute("SET LOCAL statement_timeout='12s'")
            # A roster change waits for ongoing reads and publishes in this org. Read
            # access is recomputed after acquiring the lock, including preview retries.
            lock = "pg_advisory_xact_lock" if acl else "pg_advisory_xact_lock_shared"
            db.execute(f"SELECT {lock}(hashtextextended(%s,24))", (member["org_id"],))
            db.execute(
                "SELECT set_config('community.org',%s,true),set_config('community.member',%s,true)",
                owner(member),
            )
            db.execute(
                "SELECT set_config('community.admin',%s,true)",
                ("yes" if member["role"] == "admin" else "no",),
            )
            yield db, private


def event(db, member, kind: str, uid: str, action: str) -> None:
    """Record the public target only. Do not log text or private resource identifiers."""
    db.execute(
        """INSERT INTO community.events(org_id,actor_id,target_kind,target_id,action)
                  VALUES(%s,%s,%s,%s,%s)""",
        (*owner(member), kind, uid, action),
    )


def sources(db, member, cid: str) -> list:
    """Return readable citation policies. A private source must be selected explicitly."""
    db.execute(
        """SELECT s.id AS source_id,s.scope,coalesce(s.display_label,a.display_name) AS name,
                 coalesce(p.allow_article,false) AS allow_article, coalesce(p.max_excerpt,0) AS max_excerpt
              FROM data.source_contents sc JOIN data.sources s ON s.id=sc.source_id
              JOIN data.source_accounts a ON s.account_id=a.id
              LEFT JOIN data.quote_permissions p ON p.source_id=s.id
              WHERE sc.content_id=%s AND s.org_id=%s AND (s.scope='organization' OR s.owner_id=%s)
              ORDER BY (s.scope='organization') DESC,s.id""",
        (cid, *owner(member)),
    )
    return db.fetchall()


def first(db) -> dict:
    """Return a visible row, concealing inaccessible and missing resources alike."""
    row = db.fetchone()
    if not row:
        raise HTTPException(404, "Discussion unavailable")
    return row


def post(db, uid: str, *, lock: bool = False) -> dict:
    """Require a live post, optionally serializing against withdrawal."""
    db.execute(
        """SELECT * FROM community.posts WHERE id=%s AND status='published'"""
        + (" FOR SHARE" if lock else ""),
        (uid,),
    )
    return first(db)


def root(
    db, member, *, cid: str | None = None, pid: str | None = None, create: bool = False
) -> dict | None:
    """Resolve the sole discussion root for this resource or raise 404."""
    if pid:
        post(db, pid, lock=True)
    else:
        article(member, cid)
    field = "post_id" if pid else "content_id"
    if create:
        db.execute(
            f"""INSERT INTO community.threads(org_id,{field}) VALUES(%s,%s)
                    ON CONFLICT(org_id,{field}) DO NOTHING""",
            (member["org_id"], pid or cid),
        )
    db.execute(f"SELECT * FROM community.threads WHERE {field}=%s", (pid or cid,))
    return db.fetchone()


def comment(db, member, uid: str, *, write: bool = False) -> dict:
    """Validate thread visibility first. Never let a reply change its root."""
    db.execute(
        """SELECT t.content_id,t.post_id FROM community.comments r JOIN community.threads t
        ON t.id=r.thread_id AND t.org_id=r.org_id WHERE r.id=%s""",
        (uid,),
    )
    thread = first(db)
    root(db, member, cid=thread["content_id"], pid=thread["post_id"])
    db.execute(
        "SELECT * FROM community.comments WHERE id=%s" + (" FOR UPDATE" if write else ""), (uid,)
    )
    return {**first(db), **thread}


def cards(db, member, rows: list, kind: str) -> dict:
    """Batch-check live grants and immutable quoted posts. Never return nested quotations."""
    ids = [r["id"] for r in rows if r["status"] == "published"]
    if not ids:
        return {}
    field = "post_id" if kind == "posts" else "comment_id"
    db.execute(
        f"""SELECT a.{field} AS host,a.quoted_post_id,a.detached_at,
          p.body AS quoted_body,p.nickname AS quoted_author,p.created_at AS quoted_at,
          CASE WHEN a.detached_at IS NULL AND ({AVAILABLE_SQL}) AND s.org_id=a.org_id
             AND g.content_id=a.content_id AND g.version=a.version
             AND ((g.reference_type='article' AND perm.allow_article)
                OR (g.reference_type='highlight' AND perm.max_excerpt>=g.end_offset-g.start_offset))
             THEN g.snapshot END AS snapshot,
          g.reference_type,({VISIBILITY}) AS can_read
          FROM community.citations a
          LEFT JOIN community.posts p ON p.org_id=a.org_id AND p.id=a.quoted_post_id AND p.status='published' AND a.detached_at IS NULL
          LEFT JOIN data.reference_grants g ON g.id=a.grant_id
          LEFT JOIN data.sources s ON s.id=g.source_id
          LEFT JOIN data.source_contents sc ON sc.content_id=g.content_id AND sc.source_id=s.id
          LEFT JOIN data.quote_permissions perm ON perm.source_id=sc.source_id
          LEFT JOIN data.contents c ON c.id=g.content_id
          LEFT JOIN data.content_versions v ON v.content_id=c.id AND v.version=g.version
          WHERE a.{field}=ANY(%s::uuid[])""",
        (*owner(member), ids),
    )
    result = {}
    for row in db.fetchall():
        card = {"state": "unavailable"}
        if row["quoted_body"]:
            card = dict(
                state="available",
                kind="post",
                post_id=row["quoted_post_id"],
                body=row["quoted_body"],
                author=row["quoted_author"],
                published_at=row["quoted_at"],
            )
        elif row["snapshot"]:
            snap = row["snapshot"]
            card = dict(
                state="available",
                kind=row["reference_type"],
                title=snap["title"],
                author=snap.get("author"),
                version=snap["version"],
                can_read=row["can_read"],
            )
            if row["can_read"]:
                card.update(content_id=snap["content_id"], source_url=snap.get("source_url"))
            if "quoted_text" in snap:
                card["quoted_text"] = snap["quoted_text"]
                if row["can_read"]:
                    card["segments"] = snap.get("segments", [])
        result[row["host"]] = card
    return result


def note_locations(member: dict, rows: list, target: dict | None = None) -> dict:
    """Resolve coordinates for this reader only, on the requested or each comment's own version."""
    notes = [r for r in rows if r["kind"] == "note" and r["status"] == "published"]
    if not notes:
        return {}
    docs = {(target["content_id"], target["version"]): target} if target else {}
    keys = {(r["content_id"], r["content_version"]) for r in notes if r["segments"]}
    docs.update(documents(member, keys - docs.keys()))
    locations = {}
    for row in notes:
        if row["segments"] is None:
            locations[row["id"]] = dict(status="none", ranges=[])
            continue
        original = docs.get((row["content_id"], row["content_version"]))
        dest = target or original
        result = match(original, dest, [Part(**s) for s in row["segments"]])
        location = dict(status=result["status"], ranges=result["ranges"])
        if result["status"] == "resolved":
            # A revision may split or join paragraphs. Never use match's original segments.
            location["quote"] = "\n".join(
                dest["paragraphs"][p["paragraph_id"]][p["start"] : p["end"]]
                for p in result["ranges"]
            )
        locations[row["id"]] = location
    return locations


def render(db, member, rows: list, kind: str) -> list:
    """Translate records to the authorized, non-private wire representation."""
    refs = cards(db, member, rows, kind)
    locations = note_locations(member, rows) if kind == "comments" else {}
    reactions = feedback(db, member, kind, [r["id"] for r in rows if r["status"] == "published"])
    result = []
    for row in rows:
        live = row["status"] == "published"
        item = dict(
            id=row["id"],
            thread_id=row["thread_id"],
            status=row["status"],
            parent_id=row.get("parent_id"),
            group_id=row["group_id"],
            created_at=row["created_at"],
        )
        if live:
            item.update(flags(reactions, row["id"]))
            if "score" in row:
                item["score"] = row["score"]
            item.update(
                kind=row["kind"],
                body=row["body"],
                author=row["nickname"],
                mine=row["author_id"] == member["user_id"],
                citation=refs.get(row["id"]),
            )
            if kind == "posts":
                item.update(comment_count=row["comment_count"], has_image=row["has_image"])
            else:
                item.update(
                    content_version=row["content_version"],
                    post_id=row["post_id"],
                    content_id=row["content_id"],
                )
                if row["kind"] == "note":
                    item["edited_at"] = row["edited_at"]
                    location = locations[row["id"]]
                    if "quote" in location:
                        item["quote"] = location["quote"]
        result.append(item)
    return result


POSTS = """SELECT p.*,t.id AS thread_id,
       EXISTS(SELECT 1 FROM community.media m WHERE m.org_id=p.org_id AND m.post_id=p.id) AS has_image,
       (SELECT count(*) FROM community.comments r WHERE r.org_id=t.org_id AND r.thread_id=t.id
          AND r.status='published') AS comment_count
       FROM community.posts p JOIN community.threads t ON t.post_id=p.id AND t.org_id=p.org_id
       WHERE p.status='published'"""
COMMENTS = """SELECT r.*,t.content_id,t.post_id FROM community.comments r JOIN community.threads t
       ON r.thread_id=t.id AND r.org_id=t.org_id"""


def view(db, member, kind: str, uid: str) -> dict:
    """Load one public target, or a comment tombstone, under current visibility."""
    if kind == "posts":
        db.execute(POSTS + " AND p.id=%s FOR SHARE OF p", (uid,))
        row = first(db)
    else:
        row = comment(db, member, uid)
    return render(db, member, [row], kind)[0]


def listing(
    db, member, kind: str, where: str, args: list, cursor: str | None, limit: int, *, recent=True
) -> dict:
    """Page by stable creation time and ID. Filters are server-built, never client SQL."""
    posts = kind == "posts"
    alias = "p" if posts else "r"
    order, op = ("DESC", "<") if recent else ("ASC", ">")
    sql = POSTS + " AND " if posts else COMMENTS + " WHERE "
    sql += where
    if cursor:
        anchor = view(db, member, kind, cursor)
        sql += f" AND ({alias}.created_at,{alias}.id){op}(%s,%s)"
        args.extend([anchor["created_at"], cursor])
    db.execute(
        sql + f" ORDER BY {alias}.created_at {order},{alias}.id {order} LIMIT %s",
        (*args, limit + 1),
    )
    rows = db.fetchall()
    return dict(
        items=render(db, member, rows[:limit], kind),
        next_cursor=rows[limit - 1]["id"] if len(rows) > limit else None,
    )
