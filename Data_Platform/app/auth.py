from dataclasses import dataclass
from hashlib import sha256
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import database


@dataclass(frozen=True)
class Actor:
    org_id: str
    user_id: str
    role: str


bearer = HTTPBearer(auto_error=False)


def current_actor(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Actor:
    if credentials is None:
        raise HTTPException(401, "Login required")
    digest = sha256(credentials.credentials.encode()).hexdigest()
    with database() as cursor:
        cursor.execute(
            "SELECT org_id,user_id,role FROM identity.memberships WHERE key_hash=%s", (digest,)
        )
        row = cursor.fetchone()
    if row is None:
        raise HTTPException(401, "Invalid credentials")
    return Actor(**row)


CurrentActor = Annotated[Actor, Depends(current_actor)]
