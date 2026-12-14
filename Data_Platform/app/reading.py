"""Shared, per-version presentation for authorized article rows. Never return storage keys."""

import math
import re
from collections import defaultdict
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

IMAGE_TYPES = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif")
VIDEO_TYPES = ("video/mp4", "video/webm")
MEDIA_TYPES = {"image": IMAGE_TYPES, "video": VIDEO_TYPES}

# One lookup per page. The caller already restricted rows to its visible articles.
MEDIA_PAGE = """
    SELECT o.content_id,o.version,o.id,o.kind,o.status,o.media_type,o.sha256,
           o.object_key IS NOT NULL AS stored,o.presentation,
           CASE WHEN c.platform='x' AND o.kind='video' AND o.status='reference'
                     AND o.presentation->>'role'='player' THEN o.source_url END AS x_player
      FROM unnest(%s::uuid[],%s::int[]) page(id,version)
      JOIN data.contents c ON c.id=page.id AND c.status='active'
      JOIN data.content_objects o ON (o.content_id,o.version)=(page.id,page.version)
      JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind AND p.storage_allowed
     WHERE o.kind IN ('image','video') AND o.status IN ('ready','pending','reference')
       AND (o.expires_at IS NULL OR o.expires_at>now())
     ORDER BY o.content_id,o.kind,(o.presentation->>'position')::int,
              substring(o.object_key from '/(?:image|poster|video)-([0-9]{1,9})$')::int,
              o.created_at,o.id
"""


class MediaBlock(BaseModel):
    type: Literal["image", "video"]
    media_id: UUID
    role: str
    availability: Literal["ready", "reference_only", "pending", "unavailable"]
    media_type: str | None
    url: str | None
    playback_url: str | None = Field(default=None, exclude_if=lambda value: value is None)
    thumbnail_url: str | None = None
    width: int | None = None
    height: int | None = None
    alt: str | None = None


class Cover(MediaBlock):
    source: Literal["original", "video_poster", "inline", "gallery", "archive"]
    repeated_in_body: bool


def catalog(db, rows: list[dict]) -> dict:
    """Load retained media for already authorized versions. Database errors propagate."""
    assets = defaultdict(list)
    if rows:
        db.execute(MEDIA_PAGE, ([str(r["id"]) for r in rows], [r["version"] for r in rows]))
        for row in db.fetchall():
            assets[(row["content_id"], row["version"])].append(row)
    return assets


def media_block(asset: dict) -> MediaBlock:
    """Expose a version-bound link only when the object is ready and supported."""
    kind = asset["kind"]
    meta = asset.get("presentation") or {}
    status = asset["status"]
    ready = status == "ready" and asset["stored"] and asset["media_type"] in MEDIA_TYPES[kind]
    state = {"reference": "reference_only", "pending": "pending"}.get(status, "unavailable")
    # X may allow public playback without offering downloads. Never expose an arbitrary
    # reference, credential-bearing query or internal URL as a player.
    player = asset.get("x_player") or ""
    playback = (
        kind == "video"
        and status == "reference"
        and re.fullmatch(
            r"https://video(?:-s)?\.twimg\.com/(?:amplify_video|ext_tw_video|tweet_video)/"
            r"[\w/-]+\.mp4(?:\?tag=\d+)?",
            player,
            re.ASCII,
        )
    )
    url = (
        f"/v2/contents/{asset['content_id']}/versions/{asset['version']}/media/{asset['id']}"
        if ready
        else None
    )
    return MediaBlock(
        type=kind,
        media_id=asset["id"],
        role=meta.get("role", kind),
        availability="ready" if ready else state,
        media_type=asset["media_type"],
        url=url,
        playback_url=player if playback else None,
        thumbnail_url=f"{url}?variant=thumbnail" if url and kind == "image" else None,
        width=meta.get("width"),
        height=meta.get("height"),
    )


def _cover(platform, assets, media):
    choices = {}
    for asset, block in zip(assets, media, strict=True):
        if block.type != "image" or not block.url:
            continue
        meta = asset.get("presentation") or {}
        if block.role == "cover":
            source = "original"
        elif block.role == "poster":
            source = "video_poster"
        elif platform == "xiaohongshu":
            source = "gallery"
        elif meta.get("candidate") and block.width and block.height:
            source = "inline" if meta.get("position") is not None else "archive"
        else:
            continue
        # Legacy media have no trustworthy order. Prefer a large landscape illustration.
        if (
            source == "archive"
            and source in choices
            and block.width * block.height <= choices[source][0].width * choices[source][0].height
        ):
            continue
        if source == "archive" or source not in choices:
            choices[source] = (block, asset.get("sha256"))
    for source in ("original", "video_poster", "gallery", "inline", "archive"):
        if source in choices:
            block, digest = choices[source]
            repeated = any(
                m.role == "image"
                and (m.media_id == block.media_id or (digest and a.get("sha256") == digest))
                for a, m in zip(assets, media, strict=True)
            )
            return Cover(**block.model_dump(), source=source, repeated_in_body=repeated)
    return None


def presentation(platform: str, body_chars: int, assets: list[dict]) -> dict:
    """Return matching list/detail indicators. Counts exclude dedicated covers and posters."""
    media = [media_block(a) for a in assets]
    cover = _cover(platform, assets, media)
    images = [m for m in media if m.type == "image" and m.role not in {"cover", "poster"}]
    videos = [m for m in media if m.type == "video" and m.role != "live_notice"]
    available = sum(m.availability == "ready" for m in images + videos)
    status = "ready"
    if not body_chars and not available:
        status = "missing" if not images and not videos else "unavailable"
    elif available < len(images) + len(videos):
        status = "partial"
    return dict(
        cover=cover,
        body_chars=body_chars,
        reading_minutes=math.ceil(body_chars / 450),
        image_count=len(images),
        video_count=len(videos),
        ready_media_count=available,
        content_status=status,
    )


def enrich_page(db, rows: list[dict]) -> None:
    """Attach display metadata in one batch, without an extra HTTP request per article."""
    groups = catalog(db, rows)
    for row in rows:
        assets = groups[(row["id"], row["version"])]
        row.update(presentation(row["platform"], row.pop("visible_chars") or 0, assets))
