"""Import an authorized, locally supplied X timeline page into the normal ingestion queue."""

from datetime import datetime
from uuid import UUID, uuid5

import psycopg2
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, HttpUrl

from .auth import CurrentActor
from .db import database
from .providers import ManualInput, import_manual
from .sources import visible_source

router = APIRouter(prefix="/v1/sources", tags=["offline imports"])


class ExportUser(BaseModel):
    id: str = Field(pattern=r"^[0-9]{1,30}$")
    username: str = Field(pattern=r"^[A-Za-z0-9_]{1,15}$")


class Includes(BaseModel):
    users: list[ExportUser] = Field(min_length=1, max_length=1000)


class ExportPost(BaseModel):
    id: str = Field(pattern=r"^[0-9]{1,30}$")
    author_id: str
    text: str = Field(min_length=1, max_length=100000)
    created_at: datetime | None = None


class TimelinePage(BaseModel):
    data: list[ExportPost] = Field(max_length=100)
    includes: Includes


class AuthorizedExport(BaseModel):
    operation_id: UUID
    retention_basis: str = Field(min_length=1, max_length=500)
    page: TimelinePage


@router.post("/{source_id}/imports/x-timeline")
def import_x_timeline(source_id: UUID, request: AuthorizedExport, actor: CurrentActor) -> dict:
    """Require an explicit account match. Apply the entire page or roll it back."""
    with database() as cursor:
        source = visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            "SELECT platform,handle FROM data.source_accounts WHERE id=%s", (source["account_id"],)
        )
        account = cursor.fetchone()
        if account["platform"] != "x" or not account["handle"]:
            raise HTTPException(422, "Select an X source with a username")
        names = {u.id: u.username for u in request.page.includes.users}
        stats = {"staged": 0, "replayed": 0}
        try:
            for post in request.page.data:
                name = names.get(post.author_id, "")
                if name.casefold() != account["handle"].lstrip("@").casefold():
                    raise HTTPException(422, "Post author does not match the selected account")
                item = ManualInput(
                    platform="x",
                    source_ref=str(source_id),
                    external_content_id=post.id,
                    body_text=post.text,
                    source_url=HttpUrl(f"https://x.com/{name}/status/{post.id}"),
                    published_at=post.created_at,
                    retention_basis=request.retention_basis,
                )
                key = uuid5(request.operation_id, f"{source_id}/{post.id}")
                stats[import_manual(cursor, item, key)] += 1
        except psycopg2.errors.CheckViolation as error:
            raise HTTPException(403, "Source retention policy forbids this input") from error
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
    return stats
