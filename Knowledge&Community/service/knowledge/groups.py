"""Enterprise groups. Membership grants discussion access only, never article rights."""

import hashlib
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db import database
from app.login import Account

from .discussion import scope
from .store import check, owner

router = APIRouter(prefix="/v1/community/groups", tags=["groups"])
Tag = Annotated[str | None, Header(alias="If-Match")]


class Roster(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=48, pattern=r"^[^\x00-\x1f\x7f]+$")
    members: list[UUID] = Field(max_length=500)

    @field_validator("members")
    @classmethod
    def distinct(cls, ids: list[UUID]) -> list[UUID]:
        """Reject ambiguous assignments with HTTP 422."""
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate member")
        return ids


class Create(Roster):
    operation_id: UUID


def _admin(member):
    if member["role"] != "admin":
        raise HTTPException(403, "Organization admin required")


def _require(db, member, gid, *, manage=False):
    db.execute(
        """SELECT g.id,g.name,g.revision,g.archived_at,
            EXISTS(SELECT 1 FROM community.group_members m WHERE m.org_id=g.org_id
               AND m.group_id=g.id AND m.user_id=%s) AS joined
            FROM community.groups g WHERE g.id=%s""",
        (member["user_id"], gid),
    )
    row = db.fetchone()
    if not row or (not manage and (row["archived_at"] or not row["joined"])):
        raise HTTPException(404, "Group unavailable")
    return row


def audience(db, member: dict, gid: str | None) -> dict | None:
    """Return a joined active audience or raise 404, even for administrators."""
    return _require(db, member, gid) if gid else None


def _members(db, gid):
    db.execute("SELECT user_id FROM community.group_members WHERE group_id=%s", (gid,))
    return {row["user_id"] for row in db.fetchall()}


def _validate(identity, org, ids):
    if not ids:
        return
    identity.execute(
        """SELECT user_id FROM identity.memberships
        WHERE org_id=%s AND status='active' AND user_id=ANY(%s::uuid[]) ORDER BY user_id FOR SHARE""",
        (org, sorted(ids)),
    )
    if identity.rowcount != len(ids):
        raise HTTPException(422, "Expected active members of this organization")


def _record(db, member, gid, revision, action, subject=None):
    db.execute(
        """INSERT INTO community.group_events(org_id,actor_id,group_id,revision,action,subject_id)
           VALUES(%s,%s,%s,%s,%s,%s)""",
        (*owner(member), gid, revision, action, subject),
    )


def _apply(db, member, gid, revision, old, new, *, leaving=False):
    for uid in sorted(old - new):
        db.execute(
            "DELETE FROM community.group_members WHERE group_id=%s AND user_id=%s", (gid, uid)
        )
        _record(db, member, gid, revision, "left" if leaving else "removed", uid)
    for uid in sorted(new - old):
        db.execute(
            "INSERT INTO community.group_members(org_id,group_id,user_id) VALUES(%s,%s,%s)",
            (member["org_id"], gid, uid),
        )
        _record(db, member, gid, revision, "added", uid)


@router.get("")
def groups(member: Account, manage: bool = False) -> dict:
    """List current groups or admin metadata. Ordinary management requests raise 403."""
    if manage:
        _admin(member)
    with scope(member) as (db, _):
        db.execute(
            """SELECT g.id,g.name,g.revision,g.archived_at,m.user_id IS NOT NULL AS joined
              FROM community.groups g LEFT JOIN community.group_members m
                ON g.org_id=m.org_id AND m.group_id=g.id AND m.user_id=%s
              WHERE %s OR (g.archived_at IS NULL AND m.user_id IS NOT NULL)
              ORDER BY g.archived_at IS NOT NULL,g.name,g.id""",
            (member["user_id"], manage),
        )
        return dict(items=db.fetchall())


@router.get("/{group_id}")
def detail(group_id: UUID, member: Account) -> dict:
    """Return the admin roster and latest 50 changes. Raise 403 or 404 outside authority."""
    _admin(member)
    gid = str(group_id)
    with scope(member) as (db, _):
        data = _require(db, member, gid, manage=True)
        data["members"] = sorted(_members(db, gid))
        db.execute(
            """SELECT actor_id,action,subject_id,revision,created_at
            FROM community.group_events WHERE group_id=%s ORDER BY seq DESC LIMIT 50""",
            (gid,),
        )
        return dict(**data, events=db.fetchall())


@router.post("", status_code=201)
def create(body: Create, member: Account) -> dict:
    """Create a named group with an explicit roster. Changed retries raise 409."""
    _admin(member)
    ids = {str(i) for i in body.members}
    digest = hashlib.sha256(json.dumps([body.name, sorted(ids)]).encode()).digest()
    key = (*owner(member), str(body.operation_id))
    with database(identity=True) as identity, scope(member, write=True, acl=True) as (db, _):
        db.execute(
            """SELECT id,fingerprint FROM community.groups
             WHERE org_id=%s AND created_by=%s AND operation_id=%s""",
            key,
        )
        prior = db.fetchone()
        if prior:
            if bytes(prior["fingerprint"]) != digest:
                raise HTTPException(409, "Group operation reused")
            return _require(db, member, prior["id"], manage=True)
        _validate(identity, member["org_id"], ids)
        db.execute(
            """INSERT INTO community.groups(org_id,created_by,operation_id,name,fingerprint)
            VALUES(%s,%s,%s,%s,%s) RETURNING id""",
            (*key, body.name, digest),
        )
        gid = db.fetchone()["id"]
        _record(db, member, gid, 1, "created")
        _apply(db, member, gid, 1, set(), ids)
        return _require(db, member, gid, manage=True)


def _guard(db, member, gid, tag, *, manage=True):
    row = _require(db, member, gid, manage=manage)
    check(row, tag)
    if row["archived_at"]:
        raise HTTPException(409, "Group archived")
    return row


@router.put("/{group_id}")
def replace(group_id: UUID, body: Roster, member: Account, tag: Tag = None) -> dict:
    """Atomically rename and replace the roster. Invalid or stale updates raise 422/412."""
    _admin(member)
    gid = str(group_id)
    ids = {str(i) for i in body.members}
    with database(identity=True) as identity, scope(member, write=True, acl=True) as (db, _):
        before = _guard(db, member, gid, tag)
        old = _members(db, gid)
        rename = before["name"] != body.name
        if not rename and old == ids:
            return before
        _validate(identity, member["org_id"], ids)
        db.execute(
            "UPDATE community.groups SET name=%s,revision=revision+1 WHERE id=%s", (body.name, gid)
        )
        rev = before["revision"] + 1
        if rename:
            _record(db, member, gid, rev, "renamed")
        _apply(db, member, gid, rev, old, ids)
        return _require(db, member, gid, manage=True)


@router.delete("/{group_id}/membership", status_code=204)
def leave(group_id: UUID, member: Account, tag: Tag = None) -> None:
    """Leave only one's own active membership or raise 404/412."""
    gid = str(group_id)
    with scope(member, write=True, acl=True) as (db, _):
        before = _guard(db, member, gid, tag, manage=False)
        db.execute("UPDATE community.groups SET revision=revision+1 WHERE id=%s", (gid,))
        _apply(db, member, gid, before["revision"] + 1, {member["user_id"]}, set(), leaving=True)


@router.post("/{group_id}/archive", status_code=204)
def archive(group_id: UUID, member: Account, tag: Tag = None) -> None:
    """Permanently close the group to readers, preserving audit. Raise 403/404/412."""
    _admin(member)
    gid = str(group_id)
    with scope(member, write=True, acl=True) as (db, _):
        before = _guard(db, member, gid, tag)
        rev = before["revision"] + 1
        db.execute(
            "UPDATE community.groups SET archived_at=now(),revision=revision+1 WHERE id=%s", (gid,)
        )
        _apply(db, member, gid, rev, _members(db, gid), set())
        _record(db, member, gid, rev, "archived")
