"""Private highlights, notes, bookmarks and folders."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.knowledge_access import MAX_INT, Part, article, canonical, positions
from app.login import Account

from .discussion import scope
from .public_notes import edit_copy, linked_ids, move_copies, remove_copies, set_visibility
from .store import check, clean, one, owner, reserve, transaction

router = APIRouter(prefix="/v1/knowledge", tags=["personal knowledge"])
Tag = Annotated[str | None, Header(alias="If-Match")]
Version = Annotated[int, Field(ge=1, le=MAX_INT)]
Color = Literal["yellow", "green", "blue", "pink"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    @field_validator("body", "note", "name", check_fields=False)
    @classmethod
    def nonempty(cls, value):
        if value is not None and (not value.strip() or "\x00" in value):
            raise ValueError("Empty or invalid text")
        return value.strip() if value is not None else None


class Selection(Input):
    version: Version
    segments: list[Part] = Field(min_length=1, max_length=100)
    operation_id: UUID


class Create(Selection):
    color: Color = "yellow"
    note: str | None = Field(None, max_length=10000)


class Relink(Selection):
    reason: Literal["edit", "relink"] = "relink"


class Paint(Input):
    color: Color


class Body(Input):
    body: str = Field(min_length=1, max_length=10000)


class Note(Body):
    content_id: UUID
    content_version: Version
    highlight_id: UUID | None = None
    operation_id: UUID


class Visibility(Input):
    public: StrictBool


class Folder(Input):
    name: str = Field(min_length=1, max_length=48)
    sort_order: int = Field(default=0, ge=0, le=100000)


class NewFolder(Folder):
    operation_id: UUID


class Bookmark(Input):
    folder_id: UUID | None = None


def _coordinates(member, cid, body):
    if any(segment.selected_text is None for segment in body.segments):
        raise HTTPException(422, "Original selection required")
    return positions(canonical(article(member, cid, body.version, text=True), body.segments))


def _anchor(db, member, cid, uid, number, body, parts):
    db.execute(
        """INSERT INTO knowledge.anchors
        (org_id,user_id,content_id,highlight_id,anchor_no,version,reason,segments)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *owner(member),
            cid,
            uid,
            number,
            body.version,
            getattr(body, "reason", "initial"),
            Json(parts),
        ),
    )


def _note(db, member, cid, version, uid, body, hid):
    db.execute(
        """INSERT INTO knowledge.notes(org_id,user_id,content_id,content_version,id,body,highlight_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (*owner(member), cid, version, uid, body, hid),
    )


@router.post("/articles/{content_id}/highlights", status_code=201)
def create_highlight(content_id: UUID, body: Create, member: Account) -> dict:
    """Save validated coordinates and optional note atomically. Invalid selections raise 422."""
    cid = str(content_id)
    with transaction(member, write=True) as db:
        uid, replay = reserve(db, member, body.operation_id, "highlight/" + cid, body)
        if not replay:
            db.execute(
                """INSERT INTO knowledge.highlights(org_id,user_id,id,content_id,original_version,color)
                VALUES(%s,%s,%s,%s,%s,%s)""",
                (*owner(member), uid, cid, body.version, body.color),
            )
            _anchor(db, member, cid, uid, 1, body, _coordinates(member, cid, body))
            if body.note:
                db.execute("SELECT gen_random_uuid() AS id")
                _note(db, member, cid, body.version, db.fetchone()["id"], body.note, uid)
        else:
            article(member, cid)
        return clean(one(db, "highlights", uid))


@router.post("/highlights/{highlight_id}/anchors")
def relink(highlight_id: UUID, body: Relink, member: Account, tag: Tag = None) -> dict:
    """Append one anchor revision on the same article. Stale writes raise 412."""
    uid = str(highlight_id)
    with scope(member, write=True) as (community, db):
        row = one(db, "highlights", uid, lock=True)
        _, replay = reserve(db, member, body.operation_id, "relink/" + uid, body, uid)
        if replay:
            article(member, row["content_id"])
            return clean(row)
        check(row, tag)
        parts = _coordinates(member, row["content_id"], body)
        move_copies(community, member, linked_ids(db, uid), body.version, parts)
        _anchor(db, member, row["content_id"], uid, row["anchor_no"] + 1, body, parts)
        db.execute(
            """UPDATE knowledge.highlights SET revision=revision+1,anchor_no=anchor_no+1,
            updated_at=now() WHERE id=%s RETURNING *""",
            (uid,),
        )
        return clean(db.fetchone())


@router.patch("/highlights/{highlight_id}")
def recolor(highlight_id: UUID, body: Paint, member: Account, tag: Tag = None) -> dict:
    """Update color without rewriting coordinates. Raise 404 or 412 on conflict."""
    with transaction(member, write=True) as db:
        row = one(db, "highlights", str(highlight_id), lock=True)
        check(row, tag)
        article(member, row["content_id"])
        db.execute(
            """UPDATE knowledge.highlights SET color=%s,revision=revision+1,updated_at=now()
            WHERE id=%s RETURNING *""",
            (body.color, str(highlight_id)),
        )
        return clean(db.fetchone())


@router.delete("/highlights/{highlight_id}", status_code=204)
def delete_highlight(
    highlight_id: UUID,
    member: Account,
    tag: Tag = None,
    notes: Literal["detach", "delete"] = "detach",
) -> None:
    """Detach notes by default. Only explicitly requested private notes can be deleted."""
    uid = str(highlight_id)
    with scope(member, write=True) as (community, db):
        check(one(db, "highlights", uid, lock=True), tag)
        ids = linked_ids(db, uid)
        if notes == "delete":
            remove_copies(community, member, ids)
            db.execute("DELETE FROM knowledge.notes WHERE highlight_id=%s", (uid,))
        else:
            move_copies(community, member, ids)
            db.execute(
                """UPDATE knowledge.notes SET highlight_id=NULL,revision=revision+1,updated_at=now()
                WHERE highlight_id=%s""",
                (uid,),
            )
        db.execute("DELETE FROM knowledge.highlights WHERE id=%s", (uid,))


@router.post("/notes", status_code=201)
def write_note(body: Note, member: Account) -> dict:
    """Create an article note or attach to a private highlight. Cross-owner references raise 404."""
    cid = str(body.content_id)
    hid = str(body.highlight_id) if body.highlight_id else None
    with transaction(member, write=True) as db:
        uid, replay = reserve(db, member, body.operation_id, "note", body)
        article(member, cid, body.content_version)
        if not replay:
            if hid and one(db, "highlights", hid)["content_id"] != cid:
                raise HTTPException(404, "Highlight unavailable")
            _note(db, member, cid, body.content_version, uid, body.body, hid)
        return clean(one(db, "notes", uid))


@router.put("/notes/{note_id}/visibility")
def visibility(note_id: UUID, body: Visibility, member: Account, tag: Tag = None) -> dict:
    """Publish or withdraw a note. If-Match is mandatory, including on retries."""
    with scope(member, write=True) as (db, private):
        return set_visibility(db, private, member, str(note_id), body.public, tag)


@router.patch("/notes/{note_id}")
def edit_note(note_id: UUID, body: Body, member: Account, tag: Tag = None) -> dict:
    """Update a private note with optimistic locking, raising 412 for stale clients."""
    with scope(member, write=True) as (community, db):
        row = one(db, "notes", str(note_id), lock=True)
        check(row, tag)
        article(member, row["content_id"])
        state = edit_copy(community, member, row, body.body)
        db.execute(
            """UPDATE knowledge.notes SET body=%s,revision=revision+1,updated_at=now()
             WHERE id=%s RETURNING *""",
            (body.body, str(note_id)),
        )
        return dict(**clean(db.fetchone()), visibility=state)


@router.delete("/notes/{note_id}", status_code=204)
def delete_note(note_id: UUID, member: Account, tag: Tag = None) -> None:
    """Delete one private note. The highlighted passage remains."""
    with scope(member, write=True) as (community, db):
        note = one(db, "notes", str(note_id), lock=True)
        check(note, tag)
        if note["public_id"]:
            remove_copies(community, member, [note["public_id"]])
        db.execute("DELETE FROM knowledge.notes WHERE id=%s", (str(note_id),))


@router.post("/folders", status_code=201)
def new_folder(body: NewFolder, member: Account) -> dict:
    """Create a personal folder. Duplicate names raise 409."""
    with transaction(member, write=True) as db:
        uid, replay = reserve(db, member, body.operation_id, "folder", body)
        if not replay:
            db.execute(
                """INSERT INTO knowledge.folders(org_id,user_id,id,name,sort_order) VALUES(%s,%s,%s,%s,%s)""",
                (*owner(member), uid, body.name, body.sort_order),
            )
        return clean(one(db, "folders", uid))


@router.patch("/folders/{folder_id}")
def edit_folder(folder_id: UUID, body: Folder, member: Account, tag: Tag = None) -> dict:
    """Rename or reorder a folder. Reject stale revisions and duplicate names."""
    with transaction(member, write=True) as db:
        row = one(db, "folders", str(folder_id), lock=True)
        check(row, tag)
        db.execute(
            """UPDATE knowledge.folders SET name=%s,sort_order=%s,revision=revision+1,updated_at=now()
            WHERE id=%s RETURNING *""",
            (
                body.name,
                body.sort_order if "sort_order" in body.model_fields_set else row["sort_order"],
                str(folder_id),
            ),
        )
        return clean(db.fetchone())


@router.delete("/folders/{folder_id}", status_code=204)
def delete_folder(folder_id: UUID, member: Account, tag: Tag = None) -> None:
    """Move all contained bookmarks to Unfiled and then remove the folder."""
    with transaction(member, write=True) as db:
        check(one(db, "folders", str(folder_id), lock=True), tag)
        db.execute(
            """UPDATE knowledge.bookmarks SET folder_id=NULL,updated_at=now(),
            revision=nextval('knowledge.bookmark_revision') WHERE folder_id=%s""",
            (str(folder_id),),
        )
        db.execute("DELETE FROM knowledge.folders WHERE id=%s", (str(folder_id),))


@router.put("/bookmarks/{content_id}")
def bookmark(content_id: UUID, body: Bookmark, member: Account, tag: Tag = None) -> dict:
    """Bookmark once or move to a personal folder with a matching revision."""
    cid = str(content_id)
    folder = str(body.folder_id) if body.folder_id else None
    with transaction(member, write=True) as db:
        article(member, cid)
        if folder:
            one(db, "folders", folder, lock=True)
        db.execute("SELECT * FROM knowledge.bookmarks WHERE content_id=%s FOR UPDATE", (cid,))
        row = db.fetchone()
        if not row:
            if tag is not None:
                raise HTTPException(412, "Bookmark no longer exists")
            db.execute(
                """INSERT INTO knowledge.bookmarks(org_id,user_id,content_id,folder_id)
                VALUES(%s,%s,%s,%s)""",
                (*owner(member), cid, folder),
            )
        elif row["folder_id"] != folder:
            check(row, tag)
            db.execute(
                """UPDATE knowledge.bookmarks SET folder_id=%s,updated_at=now(),
                revision=nextval('knowledge.bookmark_revision') WHERE content_id=%s""",
                (folder, cid),
            )
        return clean(one(db, "bookmarks", cid))


@router.delete("/bookmarks/{content_id}", status_code=204)
def remove_bookmark(content_id: UUID, member: Account, tag: Tag = None) -> None:
    """Remove only the selected member's bookmark, preserving notes and highlights."""
    with transaction(member, write=True) as db:
        check(one(db, "bookmarks", str(content_id), lock=True), tag)
        db.execute("DELETE FROM knowledge.bookmarks WHERE content_id=%s", (str(content_id),))
