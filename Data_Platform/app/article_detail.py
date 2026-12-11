"""Read article versions and their governed image and video objects."""

import re
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Header, HTTPException, Path
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import object_store
from .auth import CurrentActor
from .contents import VISIBILITY
from .db import database

router = APIRouter(prefix="/v2/contents", tags=["article detail"])
Version = Annotated[int, Path(ge=1)]
IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif")
VIDEO_TYPES = ("video/mp4", "video/webm")
MEDIA_TYPES = {"image": IMAGE_TYPES, "video": VIDEO_TYPES}
MEDIA_CATALOG = """FROM data.content_objects o
    JOIN data.contents c ON c.id=o.content_id
    JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind
    WHERE c.status='active' AND o.content_id=%s AND o.version=%s AND p.storage_allowed
      AND o.kind IN ('image','video') AND (o.expires_at IS NULL OR o.expires_at>now())"""
BYTE_RANGE = re.compile(r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", re.IGNORECASE)


class ParagraphBlock(BaseModel):
    type: Literal["paragraph"] = "paragraph"
    id: str
    text: str


class MediaBlock(BaseModel):
    type: Literal["image", "video"]
    media_id: UUID
    availability: Literal["ready", "reference_only", "pending", "unavailable"]
    media_type: str | None
    url: str | None


class ArticleDetail(BaseModel):
    id: UUID
    platform: str
    version: int
    title: str
    author_name: str
    published_at: str | None
    published_precision: str | None
    collected_at: datetime
    source_url: str | None
    body_text: str
    content_blocks: list[Annotated[ParagraphBlock | MediaBlock, Field(discriminator="type")]]


def article_detail(content_id: UUID, actor: CurrentActor, version: int | None) -> ArticleDetail:
    """Return a readable article version and its media catalog, or raise HTTP 404."""
    with database() as cursor:
        cursor.execute(
            f"""SELECT c.id,c.platform,c.author_name,c.collected_at,v.version,
                      coalesce(v.snapshot->>'title',c.title) AS title,
                      v.snapshot->>'published_at' AS published_at,
                      v.snapshot->>'published_precision' AS published_precision,
                      v.snapshot->>'source_url' AS source_url,
                      CASE WHEN v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)
                           THEN coalesce(v.snapshot->>'body_text','') ELSE '' END AS body_text
               FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                    AND v.version=coalesce(%s,c.version)
               WHERE c.id=%s AND c.status='active' AND {VISIBILITY}""",
            (version, str(content_id), actor.org_id, actor.user_id),
        )
        article = cursor.fetchone()
        if article is None:
            raise HTTPException(404, "Content not found")
        cursor.execute(
            f"""SELECT o.id,o.kind,o.status,o.media_type,o.object_key IS NOT NULL AS stored
               {MEDIA_CATALOG} AND {VISIBILITY} AND o.status IN ('ready','pending','reference')
               ORDER BY o.kind, substring(o.object_key from '/(?:image|poster|video)-([0-9]{{1,9}})$')::int,
                        o.created_at,o.id""",
            (str(content_id), article["version"], actor.org_id, actor.user_id),
        )
        assets = cursor.fetchall()

    blocks: list[ParagraphBlock | MediaBlock] = [
        ParagraphBlock(id=f"p{index}", text=line)
        for index, line in enumerate(article["body_text"].splitlines(), 1)
        if line
    ]
    for asset in assets:
        status = asset["status"]
        playable = (
            status == "ready"
            and asset["stored"]
            and asset["media_type"] in MEDIA_TYPES[asset["kind"]]
        )
        availability = {"reference": "reference_only", "pending": "pending"}.get(
            status, "unavailable"
        )
        media_url = f"/v2/contents/{content_id}/versions/{article['version']}/media/{asset['id']}"
        blocks.append(
            MediaBlock(
                type=asset["kind"],
                media_id=asset["id"],
                availability="ready" if playable else availability,
                media_type=asset["media_type"],
                url=media_url if playable else None,
            )
        )
    return ArticleDetail(**article, content_blocks=blocks)


@router.get("/{content_id}")
def read_article(content_id: UUID, actor: CurrentActor) -> ArticleDetail:
    """Read the current article version with its complete retained text and media."""
    return article_detail(content_id, actor, None)


@router.get("/{content_id}/versions/{version}")
def read_article_version(content_id: UUID, version: Version, actor: CurrentActor) -> ArticleDetail:
    """Read the specified article version and its media."""
    return article_detail(content_id, actor, version)


@router.get(
    "/{content_id}/versions/{version}/media/{media_id}",
    response_class=StreamingResponse,
    responses={
        200: {"description": "Full image or video object"},
        206: {"description": "Requested byte range"},
        416: {"description": "Invalid or unsatisfiable byte range"},
    },
)
def read_media(
    content_id: UUID,
    version: Version,
    media_id: UUID,
    actor: CurrentActor,
    byte_range: Annotated[str | None, Header(alias="Range")] = None,
) -> StreamingResponse:
    """Stream a readable version's media and support single byte ranges for seeking."""
    with database() as cursor:
        cursor.execute(
            f"""SELECT o.object_key,o.kind,o.media_type {MEDIA_CATALOG}
               AND o.id=%s AND o.status='ready' AND o.object_key IS NOT NULL AND {VISIBILITY}""",
            (str(content_id), version, str(media_id), actor.org_id, actor.user_id),
        )
        asset = cursor.fetchone()
    if not asset or asset["media_type"] not in MEDIA_TYPES[asset["kind"]]:
        raise HTTPException(404, "Media not found")

    request = {"Bucket": object_store.BUCKET, "Key": asset["object_key"]}
    if byte_range:
        if not BYTE_RANGE.fullmatch(byte_range):
            raise HTTPException(416, "Only one byte range is supported")
        request["Range"] = byte_range.lower()
    try:
        stored = object_store.client().get_object(**request)
    except ClientError as error:
        status = error.response["ResponseMetadata"]["HTTPStatusCode"]
        if status == 404:
            raise HTTPException(404, "Media not found") from error
        if status == 416:
            raise HTTPException(416, "Media range unavailable") from error
        raise HTTPException(503, "Media storage unavailable") from error
    except BotoCoreError as error:
        raise HTTPException(503, "Media storage unavailable") from error

    def chunks() -> Iterator[bytes]:
        with closing(stored["Body"]) as stream:
            yield from stream.iter_chunks(chunk_size=64 * 1024)

    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Accept-Ranges": "bytes",
        "Content-Length": str(stored["ContentLength"]),
    }
    content_range = stored.get("ContentRange")
    if content_range:
        headers["Content-Range"] = content_range
    return StreamingResponse(
        chunks(),
        status_code=206 if content_range else 200,
        media_type=asset["media_type"],
        headers=headers,
    )
