"""Opaque browser sessions and access checks shared by all authenticated routers."""

import hashlib
import os
import secrets
import time
from uuid import uuid4

import psycopg2
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool

from .db import database
from .http_errors import request_id

LOCAL = os.getenv("DP_ENV") == "local"
COOKIE = "tang_session" if LOCAL else "__Host-tang_session"
PUBLIC_ORIGIN = os.getenv("DP_PUBLIC_ORIGIN", "").rstrip("/")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def digest(value: str) -> bytes:
    """Return a one-way digest for high entropy session and ticket secrets."""
    return hashlib.sha256(value.encode()).digest()


def csrf_token(value: str) -> str:
    """Bind a readable CSRF proof to this particular HttpOnly secret."""
    return digest("csrf/v1/" + value).hex()


def require_origin(request: Request) -> None:
    """Reject browser writes without an exact approved Origin (HTTP 403)."""
    origin = request.headers.get("origin")
    local = (
        LOCAL and request.url.hostname in LOOPBACK and origin == str(request.base_url).rstrip("/")
    )
    if not local and not (PUBLIC_ORIGIN.startswith("https://") and origin == PUBLIC_ORIGIN):
        raise HTTPException(403, "Untrusted origin")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site request denied")


def session_cookie(response: Response, value: str | None) -> None:
    """Issue or expire the host-only login cookie."""
    response.set_cookie(
        COOKIE,
        value or "",
        max_age=604800 if value else 0,
        path="/",
        secure=not LOCAL,
        httponly=True,
        samesite="lax",
    )


def audit(
    db, action: str, member=None, target=None, result="success", *, kind="member", origin=None
) -> None:
    """Append an audit record in the caller's transaction without raw credentials."""
    db.execute(
        """INSERT INTO audit.audit_logs(org_id,actor_id,actor_kind,action,object_id,request_id,result,origin_digest)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            member["org_id"] if member else None,
            member["user_id"] if member else None,
            kind,
            action,
            str(target) if target else None,
            request_id.get() or str(uuid4()),
            result,
            origin,
        ),
    )


def revoke(db, member, reason: str) -> None:
    """Invalidate every device, legacy key and outstanding ticket under the member lock."""
    ids = (member["org_id"], member["user_id"])
    db.execute(
        """UPDATE identity.memberships SET auth_epoch=auth_epoch+1,revision=revision+1,
                key_hash=NULL,legacy_until=NULL WHERE org_id=%s AND user_id=%s""",
        ids,
    )
    db.execute(
        """UPDATE identity.login_sessions SET revoked_at=now(),reason=%s
                  WHERE org_id=%s AND user_id=%s AND revoked_at IS NULL""",
        (reason, *ids),
    )
    db.execute(
        """UPDATE identity.password_tickets SET invalidated_at=now()
                WHERE org_id=%s AND user_id=%s AND used_at IS NULL AND invalidated_at IS NULL""",
        ids,
    )


def resolve_session(request: Request) -> dict:
    """Authenticate a real browser session or raise 401/403. Never use the dev identity."""
    raw = request.cookies.get(COOKIE)
    if not raw or "authorization" in request.headers or len(raw) > 128:
        raise HTTPException(401, "Login required")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        require_origin(request)
        if not secrets.compare_digest(
            request.headers.get("x-csrf-token", "").encode(), csrf_token(raw).encode()
        ):
            raise HTTPException(403, "Invalid CSRF proof")
    with database(identity=True) as db:
        db.execute(
            """SELECT m.org_id,m.user_id,m.role,m.auth_epoch,s.id session_id,s.expires_at,s.idle_until,
                    (s.reauthenticated_at>now()-interval '10 minutes') recent,
                    o.org_code, p.nickname, p.revision, c.login_key AS login
                  FROM identity.login_sessions s JOIN identity.memberships m USING(org_id,user_id)
                  JOIN identity.member_profiles p USING(org_id,user_id)
                  JOIN identity.member_credentials c USING(org_id,user_id)
                  JOIN identity.organizations o ON o.id=m.org_id
                  WHERE s.token_hash=%s AND s.auth_epoch=m.auth_epoch AND m.status='active'
                    AND s.revoked_at IS NULL AND least(s.expires_at,s.idle_until)>now()""",
            (digest(raw),),
        )
        row = db.fetchone()
        if not row or request.headers.get("x-session-id", row["session_id"]) != row["session_id"]:
            raise HTTPException(401, "Session expired")
        if (
            request.url.path != "/v1/auth/session"
            and not request.url.path.endswith(("/stream", "/processing"))
            and "/jobs/" not in request.url.path
        ):
            db.execute(
                """UPDATE identity.login_sessions SET last_seen_at=now(),
                        idle_until=least(expires_at,now()+interval '12 hours')
                        WHERE id=%s AND last_seen_at<now()-interval '5 minutes' AND revoked_at IS NULL""",
                (row["session_id"],),
            )
    request.state.account = row
    return dict(row)


def require_current(db, member: dict, *, admin=False, recent=False, shared=False) -> None:
    """Lock and re-check the actor before a sensitive change, or raise 401/403."""
    # A separate writer referencing memberships needs KEY SHARE for its foreign key.
    # SHARE still serializes disabling a member or revoking the selected session.
    mode = "SHARE" if shared else "UPDATE"
    db.execute(
        f"""SELECT m.role,s.reauthenticated_at>now()-interval '10 minutes' recent
               FROM identity.memberships m JOIN identity.login_sessions s USING(org_id,user_id)
               WHERE m.org_id=%s AND m.user_id=%s AND s.id=%s AND m.status='active'
               AND s.revoked_at IS NULL AND m.auth_epoch=s.auth_epoch
           AND least(s.idle_until,s.expires_at)>now() FOR {mode} OF m,s""",
        (member["org_id"], member["user_id"], member["session_id"]),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(401, "Session expired")
    if admin and row["role"] != "admin":
        raise HTTPException(403, "Administrator required")
    if recent and not row["recent"]:
        raise HTTPException(403, "Reauthentication required")


def _record_request(member, kind, action, code):
    with database(identity=True) as db:
        audit(db, action, member, result=str(code), kind=kind)


async def _checked_stream(request, iterator):
    checkpoint = time.monotonic() + 10
    async for chunk in iterator:
        if time.monotonic() >= checkpoint:
            try:
                await run_in_threadpool(resolve_session, request)
            except (HTTPException, psycopg2.Error):
                return
            checkpoint = time.monotonic() + 10
        yield chunk


def install_session_controls(app: FastAPI) -> None:
    """Reject unsafe deployment combinations and trace authenticated mutations."""
    if not LOCAL and any(
        os.getenv(k)
        for k in (
            "DP_MOBILE_FEED_KEY",
            "MOBILE_PREVIEW_TOKEN",
            "DP_LOCAL_DEV_MEMBER",
            "DP_LOCAL_DEV_ENABLED",
        )
    ):
        raise RuntimeError("Preview credentials are forbidden outside local development")
    if PUBLIC_ORIGIN and not PUBLIC_ORIGIN.startswith("https://"):
        raise RuntimeError("DP_PUBLIC_ORIGIN must be an HTTPS origin")

    @app.middleware("http")
    async def session_controls(request: Request, call_next):
        try:
            response = await call_next(request)
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            from .http_errors import error_response

            return error_response(503, "Service unavailable", "Service unavailable")
        path = request.url.path
        if path.startswith(("/v1/", "/v2/")):
            response.headers["Cache-Control"] = "private, no-store"
        member = getattr(request.state, "account", None)
        if (
            member
            and member.get("session_id")
            and request.method == "GET"
            and "content-length" not in response.headers
        ):
            response.body_iterator = _checked_stream(request, response.body_iterator)
        failed = response.status_code >= 400
        route = request.scope.get("route")
        if (
            member
            and route
            and (
                failed
                or (
                    request.method not in ("GET", "HEAD")
                    and not path.startswith(("/v1/auth/", "/v1/admin/", "/v1/me"))
                )
            )
        ):
            await run_in_threadpool(
                _record_request,
                member,
                getattr(request.state, "actor_kind", "member"),
                f"{request.method} {route.path}",
                response.status_code,
            )
        return response
