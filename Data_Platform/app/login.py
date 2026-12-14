"""Employee login, session lifecycle, activation and password recovery."""

import secrets
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .db import database
from .session_store import (
    COOKIE,
    audit,
    csrf_token,
    digest,
    require_current,
    require_origin,
    resolve_session,
    revoke,
    session_cookie,
)

router = APIRouter(prefix="/v1/auth", tags=["employee login"])
Account = Annotated[dict, Depends(resolve_session)]
_hasher = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)
_unknown = _hasher.hash(secrets.token_urlsafe(32))


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Input):
    org_code: str = Field(min_length=1, max_length=64)
    login: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(max_length=128)
    device_label: str = Field(default="浏览器", min_length=1, max_length=64)


class Confirm(Input):
    ticket: SecretStr = Field(min_length=20, max_length=128)
    new_password: SecretStr = Field(min_length=15, max_length=128)


class Verify(Input):
    current_password: SecretStr = Field(max_length=128)


class Change(Verify):
    new_password: SecretStr = Field(min_length=15, max_length=128)


def password_hash(value: str) -> str:
    """Hash a new passphrase using Argon2id, rejecting weak input with HTTP 422."""
    if (
        not 15 <= len(value) <= 128
        or len(set(value.strip())) < 5
        or value.casefold()
        in {
            "password123456789",
            "123456789012345",
            "1234567890123456",
            "qwertyuiop123456",
            "passwordpassword",
            "abcdefghijklmnop",
            "admin1234567890",
            "letmein123456789",
        }
    ):
        raise HTTPException(422, "Choose a stronger passphrase (15–128 characters)")
    return _hasher.hash(value)


def _matches(encoded, value):
    try:
        return _hasher.verify(encoded or _unknown, value.get_secret_value()) and bool(encoded)
    except (ValueError, VerificationError):
        return False


def _limit(request, label, key=None):
    """Charge before hashing. Store fixed-window counters across API processes."""
    require_origin(request)
    if (
        "authorization" in request.headers
        or request.headers.get("content-type", "").split(";")[0].strip() != "application/json"
    ):
        raise HTTPException(403, "Same-origin JSON required")
    source = digest(request.client.host if request.client else "unknown").hex()[:16]
    buckets = [(digest(f"{label}/source/{source}"), 90)]
    if key:
        buckets.append((digest(f"{label}/account/{key}"), 10))
    denied = False
    with database(identity=True) as db:
        db.execute("DELETE FROM identity.auth_limits WHERE reset_at<=now()")
        for bucket, limit in buckets:
            db.execute(
                """INSERT INTO identity.auth_limits(bucket,attempts,reset_at)
                        VALUES (%s,1,now()+interval '10 minutes') ON CONFLICT (bucket)
                        DO UPDATE SET attempts=identity.auth_limits.attempts+1 RETURNING attempts""",
                (bucket,),
            )
            denied |= db.fetchone()["attempts"] > limit
        if denied:
            audit(db, label, result="limited", origin=source)
    if denied:
        raise HTTPException(429, "Try again later", headers={"Retry-After": "600"})
    return source, buckets[-1][0]


def _view(member, token):
    return {
        **{k: v for k, v in member.items() if k not in ("auth_epoch", "recent")},
        "csrf_token": csrf_token(token),
        "permissions": ["read", "subscribe", "profile"]
        + (["manage_sources", "manage_members", "audit"] if member["role"] == "admin" else []),
    }


@router.post("/login")
def login(body: Login, request: Request, response: Response) -> dict:
    """Issue one independent session for an active membership or raise 401/429."""
    code, name = body.org_code.strip().lower(), body.login.strip().lower()
    source, bucket = _limit(request, "login", f"{code}/{name}")
    with database(identity=True) as db:
        db.execute(
            """SELECT m.org_id,m.user_id,m.role,m.auth_epoch,m.status,c.password_hash,
                      o.org_code,p.nickname,p.revision,c.login_key AS login
                   FROM identity.member_credentials c JOIN identity.memberships m USING(org_id,user_id)
                   JOIN identity.member_profiles p USING(org_id,user_id)
                   JOIN identity.organizations o ON o.id=c.org_id
                   WHERE o.org_code=%s AND c.login_key=%s""",
            (code, name),
        )
        row = db.fetchone()
    valid = _matches(row and row.pop("password_hash"), body.password)
    raw = secrets.token_urlsafe(32)
    with database(identity=True) as db:
        if valid and row.pop("status") == "active":
            db.execute(
                """SELECT role FROM identity.memberships WHERE org_id=%s AND user_id=%s
                        AND auth_epoch=%s AND status='active' FOR UPDATE""",
                (row["org_id"], row["user_id"], row["auth_epoch"]),
            )
            valid = bool(db.fetchone())
        else:
            valid = False
        if not valid:
            audit(db, "login", row, result="denied", origin=source)
        else:
            db.execute("DELETE FROM identity.auth_limits WHERE bucket=%s", (bucket,))
            if COOKIE in request.cookies:
                db.execute(
                    """UPDATE identity.login_sessions SET revoked_at=now(),reason='replaced'
                      WHERE token_hash=%s AND revoked_at IS NULL""",
                    (digest(request.cookies[COOKIE]),),
                )
            db.execute(
                """INSERT INTO identity.login_sessions(org_id,user_id,auth_epoch,token_hash,device_label,idle_until,expires_at)
                    VALUES (%s,%s,%s,%s,%s,now()+interval '12 hours',now()+interval '7 days')
                    RETURNING id session_id,expires_at,idle_until""",
                (row["org_id"], row["user_id"], row["auth_epoch"], digest(raw), body.device_label),
            )
            row.update(db.fetchone())
            audit(db, "login", row, row["session_id"], origin=source)
    if not valid:
        raise HTTPException(401, "Invalid credentials")
    session_cookie(response, raw)
    return _view(row, raw)


@router.get("/session")
def session(request: Request, member: Account) -> dict:
    """Return only the actual signed-in membership. No preview fallback."""
    return _view(member, request.cookies[COOKIE])


@router.get("/sessions")
def sessions(member: Account) -> dict:
    """List this member's unexpired devices, never their credentials."""
    with database(identity=True) as db:
        db.execute(
            """SELECT id,device_label,created_at,last_seen_at,expires_at,id=%s AS current
                  FROM identity.login_sessions WHERE org_id=%s AND user_id=%s
                  AND auth_epoch=%s AND revoked_at IS NULL AND least(idle_until,expires_at)>now()
                  ORDER BY last_seen_at DESC,id""",
            (member["session_id"], member["org_id"], member["user_id"], member["auth_epoch"]),
        )
        return {"items": db.fetchall()}


def _close(member, device, response):
    with database(identity=True) as db:
        db.execute(
            """UPDATE identity.login_sessions SET revoked_at=coalesce(revoked_at,now()),reason='logout'
                   WHERE id=%s AND org_id=%s AND user_id=%s RETURNING id""",
            (device, member["org_id"], member["user_id"]),
        )
        if not db.fetchone():
            raise HTTPException(404, "Device not found")
        audit(db, "logout" if device == member["session_id"] else "revoke_device", member, device)
    if device == member["session_id"]:
        session_cookie(response, None)
    return {"status": "revoked"}


@router.delete("/sessions/{device_id}")
def remove_device(device_id: UUID, member: Account, response: Response) -> dict:
    """Sign out one owned device, returning 404 for other memberships."""
    return _close(member, str(device_id), response)


@router.post("/logout")
def logout(member: Account, response: Response) -> dict:
    """Sign out only the current device."""
    return _close(member, member["session_id"], response)


@router.post("/logout-all")
def logout_all(member: Account, response: Response) -> dict:
    """Invalidate the current membership's devices."""
    with database(identity=True) as db:
        require_current(db, member)
        revoke(db, member, "logout_all")
        audit(db, "logout_all", member)
    session_cookie(response, None)
    return {"status": "revoked"}


def _verify(request, member, body):
    source, bucket = _limit(request, "verify", member["user_id"])
    with database(identity=True) as db:
        db.execute(
            "SELECT password_hash FROM identity.member_credentials WHERE org_id=%s AND user_id=%s",
            (member["org_id"], member["user_id"]),
        )
        encoded = db.fetchone()["password_hash"]
    if not _matches(encoded, body.current_password):
        with database(identity=True) as db:
            audit(db, "verify", member, result="denied", origin=source)
        raise HTTPException(403, "Current password is incorrect")
    with database(identity=True) as db:
        db.execute("DELETE FROM identity.auth_limits WHERE bucket=%s", (bucket,))


@router.post("/reauthenticate")
def reauthenticate(body: Verify, request: Request, member: Account) -> dict:
    """Require a fresh password check for administrator operations."""
    _verify(request, member, body)
    with database(identity=True) as db:
        require_current(db, member)
        db.execute(
            "UPDATE identity.login_sessions SET reauthenticated_at=now() WHERE id=%s",
            (member["session_id"],),
        )
        audit(db, "reauthenticate", member)
    return {"status": "confirmed"}


def _set_password(db, member, encoded, action):
    ids = (member["org_id"], member["user_id"])
    db.execute(
        """UPDATE identity.member_credentials SET password_hash=%s,password_changed_at=now()
                  WHERE org_id=%s AND user_id=%s""",
        (encoded, *ids),
    )
    db.execute(
        "UPDATE identity.memberships SET status='active' WHERE org_id=%s AND user_id=%s", ids
    )
    revoke(db, member, action)
    audit(db, action, member, member["user_id"])


@router.post("/password/change", status_code=204)
def change_password(body: Change, request: Request, member: Account, response: Response) -> None:
    """Replace the password and revoke all devices. Reject incorrect current secrets."""
    _verify(request, member, body)
    if body.current_password == body.new_password:
        raise HTTPException(422, "Choose a different password")
    encoded = password_hash(body.new_password.get_secret_value())
    with database(identity=True) as db:
        require_current(db, member)
        _set_password(db, member, encoded, "password_changed")
    session_cookie(response, None)


def _consume(body, request, purpose):
    source, _ = _limit(request, purpose)
    token = digest(body.ticket.get_secret_value())
    encoded = password_hash(body.new_password.get_secret_value())
    with database(identity=True) as db:
        db.execute(
            """SELECT m.org_id,m.user_id FROM identity.password_tickets t
                   JOIN identity.memberships m USING(org_id,user_id)
                   WHERE t.token_hash=%s AND t.purpose=%s AND t.expires_at>now()
                   AND t.used_at IS NULL AND t.invalidated_at IS NULL AND m.status=%s FOR UPDATE OF m""",
            (token, purpose, "invited" if purpose == "activate" else "active"),
        )
        row = db.fetchone()
        if row:
            db.execute(
                """UPDATE identity.password_tickets SET used_at=clock_timestamp()
                       WHERE token_hash=%s AND used_at IS NULL AND invalidated_at IS NULL AND expires_at>clock_timestamp()
                       RETURNING id""",
                (token,),
            )
            if not db.fetchone():
                row = None
        if row:
            _set_password(db, row, encoded, purpose)
        else:
            audit(db, purpose, result="denied", origin=source)
    if not row:
        raise HTTPException(422, "Invalid or expired code")


@router.post("/activate", status_code=204)
def activate(body: Confirm, request: Request) -> None:
    """Consume a one-use activation code without auto-login."""
    _consume(body, request, "activate")


@router.post("/password/reset", status_code=204)
def reset_password(body: Confirm, request: Request) -> None:
    """Consume a one-use recovery code and invalidate all sessions."""
    _consume(body, request, "reset")
