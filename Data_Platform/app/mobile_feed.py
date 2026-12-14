"""Read-only local development feed for the mobile information plaza."""

import os
from collections.abc import Iterator
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from . import article_detail, object_store
from .auth import Actor, current_actor
from .db import database
from .http_errors import install_error_contract
from .reading import IMAGE_TYPES, enrich_page

IMAGE_CATALOG = """FROM data.content_objects o
                   JOIN data.contents c ON c.id=o.content_id AND c.version=o.version
                   JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind
                   WHERE c.id=%s AND c.status='active' AND o.kind='image' AND p.storage_allowed
                     AND (o.expires_at IS NULL OR o.expires_at>now())"""


def require_development_key(authorization: Annotated[str | None, Header()] = None) -> None:
    """Accept requests from the configured local mobile development server."""
    key = os.environ.get("DP_MOBILE_FEED_KEY")
    if (
        os.getenv("DP_ENV") != "local"
        or not key
        or not compare_digest((authorization or "").encode(), f"Bearer {key}".encode())
    ):
        raise HTTPException(401, "Local development key required")


router = APIRouter(prefix="/v1/contents", dependencies=[Depends(require_development_key)])


@router.get("")
def list_contents(
    platform: str | None = None,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    """List active content across all platforms, or apply the selected platform filter."""
    after = str(cursor) if cursor else None
    with database() as db:
        db.execute(
            """WITH page AS (
                   SELECT c.id, c.platform, c.title, c.version, c.source_url, c.author_name,
                          c.published_at, c.collected_at, c.source_id,
                          coalesce(c.published_at,c.collected_at) AS display_time
                   FROM data.contents c
                   WHERE c.status='active' AND (%s::text IS NULL OR c.platform=%s)
                     AND (%s::uuid IS NULL OR (coalesce(c.published_at,c.collected_at),c.id) < (
                         SELECT coalesce(p.published_at,p.collected_at),p.id
                         FROM data.contents p WHERE p.id=%s AND (%s::text IS NULL OR p.platform=%s)
                     ))
                   ORDER BY display_time DESC, c.id DESC LIMIT %s
               )
               SELECT p.id, p.platform, p.title, p.version, p.source_url, p.author_name,
                      p.published_at, p.collected_at, p.display_time,
                      v.snapshot->>'published_precision' AS published_precision,
                      CASE WHEN v.body_erased_at IS NULL AND data.body_visible(p.source_id,p.id,p.version)
                           THEN left(v.snapshot->>'body_text',280) END AS body_preview,
                      CASE WHEN v.body_erased_at IS NULL AND data.body_visible(p.source_id,p.id,p.version)
                           THEN length(v.snapshot->>'body_text') END AS visible_chars,
                      summary.processing_status AS summary_status,left(published.summary,300) AS summary_preview,
                      summary.stage AS summary_stage,summary.coverage AS summary_coverage,
                      summary.generation_status AS summary_generation_status
               FROM page p JOIN data.content_versions v ON v.content_id=p.id AND v.version=p.version
               CROSS JOIN LATERAL data.summary_view(p.id,p.version) summary
               LEFT JOIN data.content_summaries published ON published.run_id=summary.published_id
               ORDER BY p.display_time DESC, p.id DESC""",
            (platform, platform, after, after, platform, platform, limit + 1),
        )
        rows = db.fetchall()
        enrich_page(db, rows[:limit])
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


@router.get("/{content_id}")
def read_content(content_id: UUID) -> dict:
    """Read the current version of active content or raise HTTP 404."""
    with database() as db:
        db.execute(
            """SELECT c.id, c.platform, c.title, c.version, c.source_url, c.author_name,
                      c.published_at, c.collected_at,
                      coalesce(c.published_at,c.collected_at) AS display_time,
                      v.snapshot->>'published_precision' AS published_precision,
                      CASE WHEN v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)
                           THEN v.snapshot->>'body_text' END AS body_text
               FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
               WHERE c.id=%s AND c.status='active'""",
            (str(content_id),),
        )
        article = db.fetchone()
        if not article:
            raise HTTPException(404, "Content not found")
        db.execute(
            f"""SELECT o.id,o.source_url,o.sha256,o.status,o.media_type,o.object_key IS NOT NULL AS stored
                {IMAGE_CATALOG} AND o.version=%s AND o.status IN ('ready','reference','pending')
                ORDER BY o.created_at,o.id""",
            (str(content_id), article["version"]),
        )
        assets = db.fetchall()

    body = article.pop("body_text") or ""
    article["paragraphs"] = [
        {"id": f"p{index}", "text": text} for index, text in enumerate(body.splitlines(), 1) if text
    ]
    seen = set()
    available_urls = set()
    images = []
    for asset in assets:
        if (
            asset["status"] != "ready"
            or not asset["stored"]
            or asset["media_type"] not in IMAGE_TYPES
        ):
            continue
        if asset["source_url"]:
            available_urls.add(asset["source_url"])
        key = asset["sha256"] or asset["source_url"] or asset["id"]
        if key not in seen:
            seen.add(key)
            images.append(
                {"id": asset["id"], "url": f"/v1/contents/{content_id}/images/{asset['id']}"}
            )
    article["images"] = images
    article["has_unavailable_images"] = any(
        asset["status"] in ("reference", "pending") and asset["source_url"] not in available_urls
        for asset in assets
    )
    return article


@router.get("/{content_id}/images/{image_id}")
def read_image(content_id: UUID, image_id: UUID) -> StreamingResponse:
    """Display a retained image from the current article version or return HTTP 404."""
    with database() as db:
        db.execute(
            f"""SELECT o.object_key,o.media_type {IMAGE_CATALOG}
                AND o.id=%s AND o.status='ready' AND o.object_key IS NOT NULL AND o.media_type IN %s""",
            (str(content_id), str(image_id), IMAGE_TYPES),
        )
        image = db.fetchone()
    if not image:
        raise HTTPException(404, "Image not found")
    try:
        asset = object_store.client().get_object(
            Bucket=object_store.BUCKET, Key=image["object_key"]
        )
    except ClientError as error:
        if error.response["Error"]["Code"] in ("NoSuchKey", "404"):
            raise HTTPException(404, "Image not found") from error
        raise HTTPException(503, "Image storage unavailable") from error
    except BotoCoreError as error:
        raise HTTPException(503, "Image storage unavailable") from error

    def chunks() -> Iterator[bytes]:
        stream = asset["Body"]
        try:
            yield from stream.iter_chunks(chunk_size=64 * 1024)
        finally:
            stream.close()

    return StreamingResponse(
        chunks(),
        media_type=image["media_type"],
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


def preview_actor(content_id: UUID) -> Actor:
    """Use the content's own source member for an explicitly local request."""
    with database() as cursor:
        cursor.execute(
            """SELECT s.org_id,m.user_id,m.role FROM data.contents c
               JOIN data.sources s ON s.id=c.source_id
               JOIN identity.memberships m ON m.org_id=s.org_id
                   AND m.user_id=coalesce(s.owner_id,s.created_by)
               WHERE c.id=%s AND c.status='active'""",
            (str(content_id),),
        )
        row = cursor.fetchone()
    if not row:
        raise HTTPException(404, "Content not found")
    return Actor(**row)


app = FastAPI(
    title="Local mobile information feed", docs_url=None, redoc_url=None, openapi_url=None
)
install_error_contract(app)
app.include_router(router)
app.include_router(article_detail.router, dependencies=[Depends(require_development_key)])
app.dependency_overrides[current_actor] = preview_actor
