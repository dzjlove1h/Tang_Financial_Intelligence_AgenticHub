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
    purpose: Literal["background", "decoration", "qr", "promotion"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    placement_basis: Literal["caption", "boundary", "section", "template"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    source_width: int | None = Field(default=None, exclude_if=lambda value: value is None)
    source_ratio: float | None = Field(default=None, exclude_if=lambda value: value is None)
    display_width: int | None = Field(
        default=None, ge=32, le=2048, exclude_if=lambda value: value is None
    )
    background_chars: int | None = Field(
        default=None, ge=0, le=2000000, exclude_if=lambda value: value is None
    )
    poster_media_id: UUID | None = Field(default=None, exclude_if=lambda value: value is None)
    poster_url: str | None = Field(default=None, exclude_if=lambda value: value is None)


class Cover(MediaBlock):
    source: Literal["original", "share", "video_poster", "inline", "gallery", "archive"]
    repeated_in_body: bool


def catalog(db, rows: list[dict]) -> dict:
    """Load retained media for already authorized versions. Database errors propagate."""
    assets = defaultdict(list)
    if rows:
        db.execute(MEDIA_PAGE, ([str(r["id"]) for r in rows], [r["version"] for r in rows]))
        for row in db.fetchall():
            assets[(row["content_id"], row["version"])].append(row)
    return assets


def incomplete_articles(db, rows: list[dict]) -> set[tuple]:
    """Batch explicit WeChat failures for visible versions. Never infer failure from zero images."""
    selected = [r for r in rows if r["platform"] == "wechat"]
    if not selected:
        return set()
    db.execute(
        """SELECT c.id,v.version FROM unnest(%s::uuid[],%s::int[]) page(id,version)
           JOIN data.contents c ON c.id=page.id AND c.platform='wechat' AND c.status='active'
           JOIN data.content_versions v ON (v.content_id,v.version)=(c.id,page.version)
           WHERE v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)
             AND (v.snapshot#>>'{reading_layout,coverage}'='preview'
               OR coalesce((v.snapshot#>>'{reading_layout,counts,missing_source}')::int,0)>0
               OR (v.snapshot#>'{reading_layout,counts}' IS NOT NULL AND EXISTS (
                 SELECT 1 FROM jsonb_array_elements(v.snapshot#>'{reading_layout,blocks}') b
                 WHERE b ? 'ref' AND NOT EXISTS (
                   SELECT 1 FROM data.content_objects o JOIN data.retention_policies p
                     ON p.source_id=c.source_id AND p.kind=o.kind AND p.storage_allowed
                   WHERE (o.content_id,o.version)=(c.id,v.version) AND o.kind IN ('image','video')
                     AND o.status IN ('ready','reference','pending') AND o.presentation->>'ref'=b->>'ref'
                     AND (o.expires_at IS NULL OR o.expires_at>now()))))
               OR EXISTS (
                SELECT 1 FROM data.content_objects o JOIN data.retention_policies p
                  ON p.source_id=c.source_id AND p.kind='raw' AND p.storage_allowed
                WHERE (o.content_id,o.version)=(c.id,v.version) AND o.kind='raw'
                  AND o.status IN ('ready','reference','pending') AND (o.expires_at IS NULL OR o.expires_at>now())
                  AND (o.status<>'ready' OR o.presentation ? 'detail_error'
                     OR (o.presentation#>>'{processing,error}' IS NOT NULL
                         AND (NOT v.snapshot ? 'reading_layout' OR o.presentation#>>'{processing,phase}' IN ('raw','media','verify')))))
               OR (NOT v.snapshot ? 'reading_layout' AND EXISTS (
                SELECT 1 FROM data.collector_jobs j JOIN data.wechat_link_jobs w ON w.job_id=j.id
                WHERE j.result_content_id=c.id AND j.result_version=v.version AND j.source_id=c.source_id
                  AND w.phase='done' AND w.link ? 'detail_error')))""",
        ([str(r["id"]) for r in selected], [r["version"] for r in selected]),
    )
    return {(r["id"], r["version"]) for r in db.fetchall()}


def media_block(asset: dict) -> MediaBlock:
    """Expose a version-bound link only when the object is ready and supported."""
    kind = asset["kind"]
    meta = asset.get("presentation") or {}
    status = asset["status"]
    ready = (
        status == "ready"
        and asset["stored"]
        and not meta.get("file_missing")
        and asset["media_type"] in MEDIA_TYPES[kind]
    )
    state = {"reference": "reference_only", "pending": "pending"}.get(status, "unavailable")
    if meta.get("archive_error") and not ready:
        state = "unavailable"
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
        purpose=meta.get("purpose")
        if meta.get("purpose") in {"qr", "promotion", "decoration", "background"}
        else None,
        source_width=meta.get("source_width"),
        source_ratio=meta.get("source_ratio"),
        display_width=meta.get("display_width")
        if meta.get("display_rules") == "wechat-display.1"
        else None,
    )


def _cover(platform, assets, media):
    choices = {}
    for asset, block in zip(assets, media, strict=True):
        if block.type != "image" or not block.url:
            continue
        meta = asset.get("presentation") or {}
        if block.role == "cover":
            source = (
                "share"
                if platform == "wechat" and meta.get("cover_source") == "share"
                else "original"
            )
        elif block.role == "poster":
            source = "video_poster"
        elif platform == "xiaohongshu":
            source = "gallery"
        elif platform == "wechat" and block.purpose:
            continue
        elif platform == "wechat" and meta.get("position") is not None:
            if not (
                block.width
                and block.height
                and min(block.width, block.height) >= 120
                and max(block.width, block.height) >= 300
                and 0.2 <= block.width / block.height <= 4
            ):
                continue
            source = "inline"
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
            choices[source] = (
                block,
                asset.get("sha256"),
                meta.get("repeated_sha256") if platform == "wechat" else None,
            )
    priority = (
        ("original", "share", "inline", "video_poster", "archive")
        if platform == "wechat"
        else ("original", "video_poster", "gallery", "inline", "archive")
    )
    for source in priority:
        if source in choices:
            block, digest, crop = choices[source]
            repeated = any(
                m.role == "image"
                and m.availability == "ready"
                and (
                    m.media_id == block.media_id
                    or (digest and a.get("sha256") == digest)
                    or (crop and a.get("sha256") == crop)
                )
                for a, m in zip(assets, media, strict=True)
            )
            return Cover(**block.model_dump(), source=source, repeated_in_body=repeated)
    return None


def reading_assets(platform: str, assets: list[dict]) -> list[dict]:
    """Leave the full audit catalog intact. Only exclude verified WeChat template vectors."""
    if platform != "wechat":
        return assets
    return [a for a in assets if (a.get("presentation") or {}).get("role") != "decoration"]


def presentation(
    platform: str, body_chars: int, assets: list[dict], *, incomplete: bool = False
) -> dict:
    """Return matching list/detail indicators. Counts exclude dedicated covers and posters."""
    assets = reading_assets(platform, assets)
    media = [media_block(a) for a in assets]
    cover = _cover(platform, assets, media)
    images = [m for m in media if m.type == "image" and m.role not in {"cover", "poster"}]
    videos = [m for m in media if m.type == "video" and m.role != "live_notice"]
    available = sum(m.availability == "ready" for m in images + videos)
    status = "ready"
    if not body_chars and not available:
        status = "missing" if not images and not videos else "unavailable"
    elif (
        available < len(images) + len(videos)
        or incomplete
        or (
            platform == "wechat" and any(m.role in {"cover", "poster"} and not m.url for m in media)
        )
    ):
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
    incomplete = incomplete_articles(db, rows)
    for row in rows:
        assets = groups[(row["id"], row["version"])]
        row.update(
            presentation(
                row["platform"],
                row.pop("visible_chars") or 0,
                assets,
                incomplete=(row["id"], row["version"]) in incomplete,
            )
        )
