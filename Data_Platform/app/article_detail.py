"""Read article versions and their governed image and video objects."""

import re
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Header, HTTPException, Path
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import object_store
from .auth import CurrentActor
from .contents import VISIBILITY
from .db import database
from .reading import (
    MEDIA_TYPES,
    Cover,
    MediaBlock,
    catalog,
    incomplete_articles,
    media_block,
    presentation,
    reading_assets,
)
from .reading_images import MAX_BYTES, thumbnail

router = APIRouter(prefix="/v2/contents", tags=["article detail"])
Version = Annotated[int, Path(ge=1)]
MEDIA_CATALOG = """FROM data.content_objects o
    JOIN data.contents c ON c.id=o.content_id
    JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind
    WHERE c.status='active' AND o.content_id=%s AND o.version=%s AND p.storage_allowed
      AND o.kind IN ('image','video') AND (o.expires_at IS NULL OR o.expires_at>now())"""
BYTE_RANGE = re.compile(r"bytes=(?:[0-9]+-[0-9]*|-[0-9]+)", re.IGNORECASE)


class TextMark(BaseModel):
    start: int
    end: int
    bold: bool = False
    italic: bool = False
    highlight: bool = False
    href: str | None = None


class ParagraphBlock(BaseModel):
    type: Literal["paragraph"] = "paragraph"
    id: str
    text: str
    style: Literal["body", "heading", "quote", "caption", "list_item", "table_cell", "divider"] = (
        "body"
    )
    level: int | None = None
    marks: list[TextMark] = Field(default_factory=list)
    ordered: bool | None = None
    table: int | None = None
    row: int | None = None
    column: int | None = None
    header: bool | None = None


class SourcePreview(BaseModel):
    """Non-whitespace characters from the visible preview and any retained continuation."""

    visible_chars: int = Field(ge=0)
    retained_chars: int = Field(ge=0)
    manifest_slots: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    reconstructed_slots: int | None = Field(
        default=None, ge=0, exclude_if=lambda value: value is None
    )
    unplaced_slots: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)


class ArticleDetail(BaseModel):
    id: UUID
    platform: str
    version: int
    title: str
    author_name: str
    published_at: str | None
    published_precision: str | None
    collected_at: datetime
    display_time: str
    source_url: str | None
    body_text: str
    body_chars: int
    reading_minutes: int
    image_count: int
    video_count: int
    ready_media_count: int
    content_status: Literal["ready", "partial", "unavailable", "missing"]
    layout_source: Literal["original", "reconstructed", "grouped", "text", "empty"]
    source_preview: SourcePreview | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    cover: Cover | None
    content_blocks: list[Annotated[ParagraphBlock | MediaBlock, Field(discriminator="type")]]


def _blocks(body, layout, assets):
    media = [media_block(asset) for asset in assets]
    if layout and layout.get("schema") == 1:
        lines = body.split("\n") if body else []
        slots = layout["blocks"]
        indices = [slot["line"] for slot in slots if "line" in slot]
        if indices == list(range(1, len(lines) + 1)):
            refs = {
                (asset.get("presentation") or {}).get("ref"): m
                for asset, m in zip(assets, media, strict=True)
            }
            textures = {
                meta["ref"]: iter(meta["tile_chars"])
                for asset in assets
                if (meta := asset.get("presentation") or {}).get("ref")
                and meta.get("display_rules") == "wechat-display.1"
                and meta.get("purpose") == "background"
                and isinstance(meta.get("tile_chars"), list)
            }
            for asset, block in zip(assets, media, strict=True):
                poster_ref = (asset.get("presentation") or {}).get("poster_ref")
                poster = refs.get(poster_ref) if poster_ref else None
                if (
                    block.type == "video"
                    and poster
                    and poster.role == "poster"
                    and poster.type == "image"
                    and poster.url
                ):
                    block.poster_media_id, block.poster_url = poster.media_id, poster.url
            ordered = []
            for pos, slot in enumerate(slots, 1):
                if "line" in slot:
                    line = slot["line"]
                    ordered.append(ParagraphBlock(id=f"p{line}", text=lines[line - 1], **slot))
                elif slot.get("style") == "divider":
                    ordered.append(ParagraphBlock(id=f"d{pos}", text="", style="divider"))
                elif slot.get("ref") and (medium := refs.get(slot["ref"])):
                    update = {"alt": slot.get("alt")}
                    if (
                        layout.get("coverage") == "preview"
                        and medium.type == "image"
                        and slot.get("placement_basis")
                        in ("caption", "boundary", "section", "template")
                    ):
                        update["placement_basis"] = slot["placement_basis"]
                    if slot["ref"] in textures:
                        span = next(textures[slot["ref"]], None)
                        if type(span) is int and 0 <= span <= 2000000:
                            update["background_chars"] = span
                    ordered.append(medium.model_copy(update=update))
            return "original", ordered
    paragraphs = [
        ParagraphBlock(id=f"p{i}", text=line) for i, line in enumerate(body.splitlines(), 1) if line
    ]
    gallery = [m for m in media if m.role not in {"cover", "poster", "live_notice"}]
    return ("grouped" if gallery else "text" if paragraphs else "empty"), paragraphs + gallery


def article_detail(content_id: UUID, actor: CurrentActor, version: int | None) -> ArticleDetail:
    """Read one visible article and its ordered, version-scoped media. Raise 404 when hidden."""
    with database() as cursor:
        cursor.execute(
            f"""SELECT c.id,c.platform,c.author_name,c.collected_at,v.version,
                      coalesce(v.snapshot->>'title',c.title) AS title,
                      v.snapshot->>'published_at' AS published_at,
                      v.snapshot->>'published_precision' AS published_precision,
                      v.snapshot->>'source_url' AS source_url,
                      CASE WHEN allowed.visible THEN coalesce(v.snapshot->>'body_text','') ELSE '' END AS body_text,
                      CASE WHEN allowed.visible THEN v.snapshot->'reading_layout' END AS layout
               FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                    AND v.version=coalesce(%s,c.version)
               CROSS JOIN LATERAL (SELECT v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version) AS visible) allowed
               WHERE c.id=%s AND c.status='active' AND {VISIBILITY}""",
            (version, str(content_id), actor.org_id, actor.user_id),
        )
        article = cursor.fetchone()
        if article is None:
            raise HTTPException(404, "Content not found")
        assets = catalog(cursor, [article])[(article["id"], article["version"])]
        incomplete = bool(incomplete_articles(cursor, [article]))
    body = article["body_text"]
    structure = article.pop("layout")
    layout, blocks = _blocks(body, structure, reading_assets(article["platform"], assets))
    preview = None
    if article["platform"] == "wechat" and (structure or {}).get("coverage") == "preview":
        counts = structure.get("counts", {})
        preview = SourcePreview(
            visible_chars=counts.get("preview_chars", 0),
            retained_chars=counts.get("retained_chars", 0),
            manifest_slots=counts.get("manifest_slots"),
            reconstructed_slots=counts.get("reconstructed_slots"),
            unplaced_slots=counts.get("unplaced_slots"),
        )
        if layout == "original" and preview.reconstructed_slots:
            layout = "reconstructed"
    return ArticleDetail(
        **article,
        display_time=article["published_at"] or article["collected_at"].isoformat(),
        layout_source=layout,
        source_preview=preview,
        content_blocks=blocks,
        **presentation(article["platform"], len(body), assets, incomplete=incomplete),
    )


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
    variant: Literal["original", "thumbnail"] = "original",
) -> Response:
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

    if variant == "thumbnail" and (asset["kind"] != "image" or byte_range):
        raise HTTPException(416 if byte_range else 422, "Expected an image without a range")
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

    if variant == "thumbnail":
        try:
            with closing(stored["Body"]) as stream:
                if stored["ContentLength"] > MAX_BYTES:
                    raise HTTPException(413, "Image too large")
                payload = thumbnail(stream.read(MAX_BYTES + 1))
        except (ValueError, OSError) as error:
            raise HTTPException(422, "Thumbnail unavailable") from error
        except BotoCoreError as error:
            raise HTTPException(503, "Media storage unavailable") from error
        return Response(
            content=payload,
            media_type="image/webp",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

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
