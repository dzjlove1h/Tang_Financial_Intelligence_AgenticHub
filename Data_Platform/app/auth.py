import os
from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import database
from .session_store import COOKIE, LOCAL, resolve_session


@dataclass(frozen=True)
class Actor:
    org_id: str
    user_id: str
    role: str


bearer = HTTPBearer(auto_error=False)


def current_actor(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    request: Request = None,
) -> Actor:
    if request is not None and COOKIE in request.cookies:
        session = resolve_session(request)
        return Actor(session["org_id"], session["user_id"], session["role"])
    if credentials is None:
        raise HTTPException(401, "Login required")
    digest = sha256(credentials.credentials.encode()).hexdigest()
    with database() as cursor:
        cursor.execute(
            """SELECT org_id,user_id,role FROM identity.memberships
               WHERE key_hash=%s AND status='legacy' AND legacy_until>now()""",
            (digest,),
        )
        row = cursor.fetchone()
    allowed = os.getenv("DP_LEGACY_MEMBERS", "").split(",")
    if row is None or (not LOCAL and f"{row['org_id']}/{row['user_id']}" not in allowed):
        raise HTTPException(401, "Invalid credentials")
    if request is not None:
        request.state.account = dict(row)
        request.state.actor_kind = "legacy"
    return Actor(**row)


CurrentActor = Annotated[Actor, Depends(current_actor)]
