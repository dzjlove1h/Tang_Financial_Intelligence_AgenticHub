"""Membership administration and public directory with separate private profile views."""

import io
import secrets
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from PIL import Image, ImageOps
from psycopg2.errors import UniqueViolation
from pydantic import Field

from .db import database
from .login import Account, Input
from .session_store import audit, digest, require_current, revoke

router = APIRouter(prefix="/v1", tags=["member profiles and administration"])
Role = Literal["admin", "member"]
Match = Annotated[str | None, Header(alias="If-Match")]


class Profile(Input):
    nickname: str = Field(min_length=1, max_length=40)
    bio: str = Field(default="", max_length=500)


class Create(Input):
    login: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,63}$")
    nickname: str = Field(min_length=1, max_length=40)
    role: Role = "member"


class Update(Input):
    role: Role | None = None
    status: Literal["active", "disabled"] | None = None
    reason: str = Field(min_length=1, max_length=160)


class Ticket(Input):
    purpose: Literal["activate", "reset"]


def _match(header, actual):
    if not header:
        raise HTTPException(428, "If-Match required")
    if header not in (f'"{actual}"', str(actual)):
        raise HTTPException(412, "Refresh and retry")


def _admin(actor):
    if actor["role"] != "admin":
        raise HTTPException(403, "Administrator required")


def _lock_admin(db, actor):
    _admin(actor)
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,12))", (actor["org_id"],))
    require_current(db, actor, admin=True, recent=True)


def _nickname(name):
    if not name.strip():
        raise HTTPException(422, "Nickname required")
    return name.strip()


def _profile(db, org, user):
    db.execute(
        """SELECT p.user_id,p.nickname,p.bio,p.revision,
                   EXISTS(SELECT 1 FROM identity.member_avatars a WHERE a.org_id=p.org_id AND a.user_id=p.user_id) AS has_avatar
                   FROM identity.member_profiles p JOIN identity.memberships m USING(org_id,user_id)
                   WHERE p.org_id=%s AND p.user_id=%s AND m.status='active'""",
        (org, user),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(404, "Member not found")
    if row.pop("has_avatar"):
        row["avatar_url"] = f"/v1/members/{user}/avatar"
    else:
        row["avatar_url"] = None
    return dict(row)


@router.get("/members/{user_id}/profile")
def directory_profile(user_id: UUID, member: Account) -> dict:
    """Return only public fields for an active member of the same organization."""
    with database(identity=True) as db:
        return _profile(db, member["org_id"], str(user_id))


@router.get("/me")
def my_profile(member: Account, response: Response) -> dict:
    """Read my profile and current revision."""
    with database(identity=True) as db:
        row = _profile(db, member["org_id"], member["user_id"])
        response.headers["ETag"] = f'"{row["revision"]}"'
        return {
            **row,
            "role": member["role"],
            "login": member["login"],
            "org_code": member["org_code"],
        }


def _lock_profile(db, member, match):
    require_current(db, member)
    db.execute(
        "SELECT revision FROM identity.member_profiles WHERE org_id=%s AND user_id=%s FOR UPDATE",
        (member["org_id"], member["user_id"]),
    )
    _match(match, db.fetchone()["revision"])


@router.patch("/me")
def edit_profile(
    body: Profile, member: Account, response: Response, if_match: Match = None
) -> dict:
    """Update only this member's directory fields. Return 412 on stale revision."""
    with database(identity=True) as db:
        _lock_profile(db, member, if_match)
        ids = (member["org_id"], member["user_id"])
        db.execute(
            """UPDATE identity.member_profiles SET nickname=%s,bio=%s,revision=revision+1,updated_at=now()
                      WHERE org_id=%s AND user_id=%s""",
            (_nickname(body.nickname), body.bio.strip(), *ids),
        )
        audit(db, "profile_updated", member, member["user_id"])
        row = _profile(db, *ids)
        response.headers["ETag"] = f'"{row["revision"]}"'
        return row


@router.get("/members/{user_id}/avatar")
def avatar(user_id: UUID, member: Account) -> Response:
    """Return an active organization member's re-encoded avatar or 404."""
    with database(identity=True) as db:
        db.execute(
            """SELECT a.payload FROM identity.member_avatars a JOIN identity.memberships m USING(org_id,user_id)
                   WHERE a.org_id=%s AND a.user_id=%s AND m.status='active'""",
            (member["org_id"], str(user_id)),
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(404, "Avatar not found")
        return Response(
            bytes(row["payload"]),
            media_type="image/webp",
            headers={"X-Content-Type-Options": "nosniff"},
        )


def _save_avatar(member, match, payload):
    with database(identity=True) as db:
        _lock_profile(db, member, match)
        ids = (member["org_id"], member["user_id"])
        if payload is None:
            db.execute("DELETE FROM identity.member_avatars WHERE org_id=%s AND user_id=%s", ids)
        else:
            db.execute(
                """INSERT INTO identity.member_avatars(org_id,user_id,payload) VALUES (%s,%s,%s)
                  ON CONFLICT(org_id,user_id) DO UPDATE SET payload=excluded.payload,updated_at=now()""",
                (*ids, payload),
            )
        db.execute(
            "UPDATE identity.member_profiles SET revision=revision+1,updated_at=now() WHERE org_id=%s AND user_id=%s",
            ids,
        )
        audit(
            db, "avatar_removed" if payload is None else "avatar_updated", member, member["user_id"]
        )
        return _profile(db, *ids)


@router.put(
    "/me/avatar",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload_avatar(member: Account, request: Request, if_match: Match = None) -> dict:
    """Accept a bounded still PNG, JPEG or WebP and discard original metadata."""
    if request.headers.get("content-type") != "application/octet-stream":
        raise HTTPException(415, "Expected binary image")
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > 2_097_152:
            raise HTTPException(413, "Image too large")
        body.extend(part)
    return await run_in_threadpool(_encode_avatar, member, if_match, body)


def _encode_avatar(member, if_match, body):
    output = io.BytesIO()
    try:
        with Image.open(io.BytesIO(body), formats=("PNG", "JPEG", "WEBP")) as source:
            if source.width * source.height > 12_000_000 or getattr(source, "n_frames", 1) != 1:
                raise ValueError
            source.thumbnail((384, 384))
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.info.clear()
            image.save(output, "WEBP", quality=85)
    except (ValueError, OSError, Image.DecompressionBombError):
        raise HTTPException(422, "Unsupported avatar") from None
    return _save_avatar(member, if_match, output.getvalue())


@router.delete("/me/avatar")
def remove_avatar(member: Account, if_match: Match = None) -> dict:
    """Discard my avatar without affecting my account."""
    return _save_avatar(member, if_match, None)


@router.get("/admin/members")
def list_members(
    member: Account,
    query: str = Query("", max_length=64),
    cursor: UUID | None = None,
    limit: int = Query(50, ge=1, le=100),
) -> dict:
    """Page through managed memberships in the administrator's own organization."""
    _admin(member)
    with database(identity=True) as db:
        db.execute(
            """SELECT m.user_id,c.login_key AS login,p.nickname,m.role,m.status,m.revision
                 FROM identity.memberships m JOIN identity.member_profiles p USING(org_id,user_id)
                 JOIN identity.member_credentials c USING(org_id,user_id)
                 WHERE m.org_id=%s AND (%s::uuid IS NULL OR m.user_id>%s)
                 AND (position(lower(%s) in lower(p.nickname))>0 OR position(lower(%s) in c.login_key)>0)
                 ORDER BY m.user_id LIMIT %s""",
            (
                member["org_id"],
                str(cursor) if cursor else None,
                str(cursor) if cursor else None,
                query,
                query,
                limit + 1,
            ),
        )
        rows = db.fetchall()
        return {
            "items": rows[:limit],
            "next_cursor": rows[limit - 1]["user_id"] if len(rows) > limit else None,
        }


def bind_credentials(db, org: str, user: str, login: str, nickname: str) -> None:
    """Create credentials for a verified existing membership. Duplicates raise UniqueViolation."""
    db.execute(
        "INSERT INTO identity.member_credentials(org_id,user_id,login_key) VALUES(%s,%s,%s)",
        (org, user, login),
    )
    db.execute(
        "INSERT INTO identity.member_profiles(org_id,user_id,nickname) VALUES(%s,%s,%s)",
        (org, user, nickname),
    )


@router.post("/admin/members", status_code=201)
def create_member(body: Create, member: Account) -> dict:
    """Invite a new employee. A separate activation code is needed to enter."""
    name = _nickname(body.nickname)
    org = member["org_id"]
    user = str(uuid4())
    try:
        with database(identity=True) as db:
            _lock_admin(db, member)
            db.execute("INSERT INTO identity.users(id,name) VALUES(%s,%s)", (user, name))
            db.execute(
                """INSERT INTO identity.memberships(org_id,user_id,role,status,legacy_until)
                       VALUES(%s,%s,%s,'invited',NULL)""",
                (org, user, body.role),
            )
            bind_credentials(db, org, user, body.login, name)
            audit(db, "invite_" + body.role, member, user)
    except UniqueViolation:
        raise HTTPException(409, "Login already exists") from None
    return {"user_id": user, "status": "invited", "revision": 1}


def _target(db, member, user):
    _lock_admin(db, member)
    db.execute(
        """SELECT m.org_id,m.user_id,m.role,m.status,m.revision,c.password_hash IS NOT NULL AS activated
               FROM identity.memberships m JOIN identity.member_credentials c USING(org_id,user_id)
               WHERE m.org_id=%s AND m.user_id=%s FOR UPDATE OF m""",
        (member["org_id"], user),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(404, "Member not found")
    return row


@router.patch("/admin/members/{user_id}")
def update_member(user_id: UUID, body: Update, member: Account, if_match: Match = None) -> dict:
    """Lock the organization before changing privileges or disabling a membership."""
    user = str(user_id)
    with database(identity=True) as db:
        row = _target(db, member, user)
        _match(if_match, row["revision"])
        role = body.role or row["role"]
        status = body.status or row["status"]
        if status == "active" and not row["activated"]:
            status = "invited"
        if status == row["status"] and role == row["role"]:
            raise HTTPException(409, "No change")
        if (
            row["role"] == "admin"
            and row["status"] == "active"
            and (role != "admin" or status != "active")
        ):
            db.execute(
                """SELECT 1 FROM identity.memberships WHERE org_id=%s AND user_id<>%s
                        AND role='admin' AND status='active'""",
                (member["org_id"], user),
            )
            if not db.fetchone():
                raise HTTPException(409, "Cannot remove the last administrator")
        db.execute(
            "UPDATE identity.memberships SET role=%s,status=%s WHERE org_id=%s AND user_id=%s",
            (role, status, member["org_id"], user),
        )
        revoke(db, row, "membership_changed")
        audit(db, f"member_{role}_{status}", member, user)
        return {"user_id": user, "role": role, "status": status, "revision": row["revision"] + 1}


@router.post("/admin/members/{user_id}/tickets", status_code=201)
def issue_ticket(user_id: UUID, body: Ticket, member: Account) -> dict:
    """Hand off a code once to the verified administrator, never persist its plaintext."""
    user = str(user_id)
    with database(identity=True) as db:
        row = _target(db, member, user)
        purpose = body.purpose
        if (
            row["status"] != ("invited" if purpose == "activate" else "active")
            or user == member["user_id"]
        ):
            raise HTTPException(409, "Ticket not available for this member")
        code = secrets.token_urlsafe(32)
        db.execute(
            """UPDATE identity.password_tickets SET invalidated_at=now()
                    WHERE org_id=%s AND user_id=%s AND used_at IS NULL AND invalidated_at IS NULL""",
            (member["org_id"], user),
        )
        db.execute(
            """INSERT INTO identity.password_tickets(org_id,user_id,issuer_id,purpose,token_hash,expires_at)
                  VALUES (%s,%s,%s,%s,%s,now()+%s::interval) RETURNING expires_at""",
            (
                member["org_id"],
                user,
                member["user_id"],
                purpose,
                digest(code),
                "24 hours" if purpose == "activate" else "15 minutes",
            ),
        )
        expiry = db.fetchone()["expires_at"]
        audit(db, "issue_" + purpose, member, user)
        return {"ticket": code, "purpose": purpose, "expires_at": expiry}


@router.get("/admin/audit-events")
def events(
    member: Account,
    action: str | None = Query(None, max_length=80),
    request_id: UUID | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100000),
) -> dict:
    """Read redacted events in this organization, newest first."""
    _admin(member)
    with database(identity=True) as db:
        rid = str(request_id) if request_id else None
        db.execute(
            """SELECT id,created_at,actor_id,actor_kind,action,object_id,request_id,result
                  FROM audit.audit_logs WHERE org_id=%s AND (%s IS NULL OR action=%s)
                  AND (%s::uuid IS NULL OR request_id=%s) ORDER BY created_at DESC,id LIMIT %s OFFSET %s""",
            (member["org_id"], action, action, rid, rid, limit, offset),
        )
        return {"items": db.fetchall()}
