"""Optional single-member access for a loopback-only development server."""

import os
from ipaddress import ip_address
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials

from .auth import Actor, bearer, current_actor
from .db import database
from .session_store import COOKIE

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def local_request(request: Request, gateway: str) -> bool:
    """Accept local development clients only. Invalid origin and peer data fail closed."""
    if not request.client or request.url.hostname not in LOCAL_HOSTS:
        return False
    if "authorization" in request.headers or request.headers.get("sec-fetch-site") == "cross-site":
        return False
    try:
        peer = ip_address(request.client.host)
        if not peer.is_loopback and not (peer.is_private and str(peer) == gateway):
            return False
        if "origin" in request.headers:
            origin = urlsplit(request.headers["origin"])
            if origin.scheme not in {"http", "https"} or origin.hostname not in LOCAL_HOSTS:
                return False
    except ValueError:
        return False
    return not any(
        h in request.headers for h in ("forwarded", "x-forwarded-for", "x-forwarded-host")
    )


def install_local_access(app: FastAPI) -> None:
    """Enable local development only for one configured membership. Reject invalid UUIDs."""
    configured = os.getenv("DP_LOCAL_DEV_MEMBER")
    if not configured and not os.getenv("DP_LOCAL_DEV_ENABLED"):
        return
    if os.getenv("DP_ENV") != "local" or os.getenv("DP_LOCAL_DEV_ENABLED") != "1" or not configured:
        raise RuntimeError("Local access requires an explicit development overlay and member")
    org, user = (str(UUID(part)) for part in configured.split("/"))
    gateway = os.getenv("DP_LOCAL_DEV_GATEWAY", "")

    def local_actor(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Actor:
        if (
            "authorization" in request.headers
            or COOKIE in request.cookies
            or "__Host-tang_session" in request.cookies
            or "x-session-id" in request.headers
            or "x-csrf-token" in request.headers
            or "x-session-required" in request.headers
        ):
            return current_actor(credentials, request)
        if not local_request(request, gateway):
            raise HTTPException(403, "Local development client required")
        with database() as cursor:
            cursor.execute(
                """SELECT org_id,user_id,role FROM identity.memberships WHERE org_id=%s AND user_id=%s
                   AND status IN ('active','legacy')""",
                (org, user),
            )
            row = cursor.fetchone()
        if not row:
            raise HTTPException(403, "Development member is unavailable")
        request.state.account = dict(row)
        request.state.actor_kind = "local"
        return Actor(**row)

    app.dependency_overrides[current_actor] = local_actor
