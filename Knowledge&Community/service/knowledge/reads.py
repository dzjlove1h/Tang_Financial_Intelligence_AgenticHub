"""Read private resources only after rechecking source and body access."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from app.knowledge_access import MAX_INT, Part, article, documents, match
from app.login import Account

from .public_notes import visible_notes
from .store import clean, one, transaction
from .writes import Color

router = APIRouter(prefix="/v1/knowledge", tags=["personal knowledge"])
HIGHLIGHTS = """SELECT h.*,a.version,a.segments FROM knowledge.highlights h
    JOIN knowledge.anchors a ON (a.org_id,a.user_id,a.content_id,a.highlight_id,a.anchor_no)
    =(h.org_id,h.user_id,h.content_id,h.id,h.anchor_no)"""


def _resolve(rows, member, version=0, cache=None):
    docs = cache if cache is not None else {}
    keys = {(r["content_id"], v) for r in rows for v in (r["version"], version)}
    docs.update(documents(member, keys - docs.keys()))
    items = []
    for row in rows:
        cid = row["content_id"]
        target = docs.get((cid, version))
        if not target:
            continue
        source = docs.get((cid, row["version"]))
        result = match(source, target, [Part(**p) for p in row["segments"]])
        quote = "\n".join(p["selected_text"] for p in result.pop("segments"))
        items.append(
            dict(
                **clean(row),
                **result,
                quote=quote,
                target_version=target["version"],
                title=target["title"],
                author=target["author_name"],
            )
        )
    return items


@router.get("/articles/{content_id}/state")
def state(
    content_id: UUID, member: Account, version: Annotated[int, Query(ge=1, le=MAX_INT)]
) -> dict:
    """Restore one exact version in a consistent private snapshot, or raise 404."""
    cid = str(content_id)
    with transaction(member) as db:
        # A single SQL statement returns a coherent view even during cross-device deletes.
        db.execute(
            f"""SELECT
            coalesce((SELECT json_agg(h) FROM ({HIGHLIGHTS} WHERE h.content_id=%s ORDER BY h.created_at) h),'[]') highlights,
            coalesce((SELECT json_agg(n ORDER BY n.updated_at DESC) FROM knowledge.notes n WHERE content_id=%s),'[]') notes,
            (SELECT row_to_json(b) FROM knowledge.bookmarks b WHERE content_id=%s) bookmark""",
            (cid, cid, cid),
        )
        result = db.fetchone()
    keys = {(cid, version)} | {(cid, h["version"]) for h in result["highlights"]}
    docs = documents(member, keys)
    doc = docs.get((cid, version))
    if not doc:
        raise HTTPException(404, "Article unavailable")
    rows = _resolve(result["highlights"], member, version, docs)
    return dict(
        content_id=cid,
        version=version,
        latest=doc["latest"],
        can_select=bool(doc["paragraphs"]),
        highlights=rows,
        notes=visible_notes(member, result["notes"]),
        bookmark=clean(result["bookmark"]) if result["bookmark"] else None,
    )


@router.get("/folders")
def folders(member: Account) -> dict:
    """List this member's folders in user-defined order."""
    with transaction(member) as db:
        db.execute("SELECT * FROM knowledge.folders ORDER BY sort_order,created_at,id")
        return {"items": [clean(row) for row in db.fetchall()]}


@router.get("/highlights/{highlight_id}/anchors")
def anchors(highlight_id: UUID, member: Account) -> dict:
    """Read personal revision metadata without releasing text from unavailable versions."""
    with transaction(member) as db:
        h = one(db, "highlights", str(highlight_id))
        article(member, h["content_id"])
        db.execute(
            """SELECT anchor_no,reason,version,created_at FROM knowledge.anchors
            WHERE content_id=%s AND highlight_id=%s ORDER BY anchor_no DESC""",
            (h["content_id"], str(highlight_id)),
        )
        return {"items": db.fetchall()}


@router.get("/highlights/{highlight_id}")
def highlight(highlight_id: UUID, member: Account) -> dict:
    """Resolve one private highlight against the latest version. Raise 404 if hidden."""
    with transaction(member) as db:
        db.execute(HIGHLIGHTS + " WHERE h.id=%s", (str(highlight_id),))
        rows = _resolve(db.fetchall(), member)
        if not rows:
            raise HTTPException(404, "Highlight unavailable")
        db.execute(
            "SELECT * FROM knowledge.notes WHERE highlight_id=%s ORDER BY created_at",
            (str(highlight_id),),
        )
        return dict(**rows[0], notes=visible_notes(member, db.fetchall()))


@router.get("/notes/{note_id}")
def note(note_id: UUID, member: Account) -> dict:
    """Return one authorized member note, otherwise raise 404."""
    with transaction(member) as db:
        row = one(db, "notes", str(note_id))
        article(member, row["content_id"])
        return visible_notes(member, [row])[0]


@router.get("/{kind}")
def library(
    kind: Literal["highlights", "bookmarks", "notes"],
    member: Account,
    content_id: UUID | None = None,
    folder_id: UUID | None = None,
    unfiled: bool = False,
    color: Color | None = None,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 30,
) -> dict:
    """Page through visible private records. Opaque cursors refer to this member's rows."""
    key = "content_id" if kind == "bookmarks" else "id"
    clauses = []
    args = []
    with transaction(member) as db:
        if content_id:
            clauses.append("h.content_id=%s")
            args.append(str(content_id))
        if kind == "bookmarks" and folder_id:
            one(db, "folders", str(folder_id))
            clauses.append("h.folder_id=%s")
            args.append(str(folder_id))
        if kind == "bookmarks" and unfiled:
            clauses.append("h.folder_id IS NULL")
        if kind == "highlights" and color:
            clauses.append("h.color=%s")
            args.append(color)
        if cursor:
            point = one(db, kind, str(cursor))
            clauses.append(f"(h.updated_at,h.{key})<(%s,%s)")
            args.extend([point["updated_at"], str(cursor)])
        sql = HIGHLIGHTS if kind == "highlights" else f"SELECT h.* FROM knowledge.{kind} h"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        db.execute(sql + f" ORDER BY h.updated_at DESC,h.{key} DESC LIMIT %s", (*args, limit + 1))
        rows = db.fetchall()
    after = rows[limit - 1][key] if len(rows) > limit else None
    rows = rows[:limit]
    if kind == "highlights":
        items = _resolve(rows, member)
    else:
        docs = documents(member, {(r["content_id"], 0) for r in rows}, text=False)
        if kind == "notes":
            rows = visible_notes(member, rows)
        items = [
            dict(**clean(r), title=d["title"], author=d["author_name"], latest=d["version"])
            for r in rows
            if (d := docs.get((r["content_id"], 0)))
        ]
    return dict(items=items, next_cursor=after)
