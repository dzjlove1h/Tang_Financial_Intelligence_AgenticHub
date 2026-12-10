"""Read-only, local development feed for the mobile WeChat integration."""

import os
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query

from .db import database
from .http_errors import install_error_contract


def require_development_key(authorization: Annotated[str | None, Header()] = None) -> None:
    """Accept requests from the configured local mobile development server."""
    key = os.environ.get("DP_MOBILE_WECHAT_KEY")
    if not key or not compare_digest((authorization or "").encode(), f"Bearer {key}".encode()):
        raise HTTPException(401, "Local development key required")


router = APIRouter(prefix="/v1/contents", dependencies=[Depends(require_development_key)])


@router.get("")
def list_wechat(
    platform: str | None = None,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    """List active WeChat content in reverse time order; a missing cursor ends pagination."""
    if platform not in (None, "wechat"):
        return {"items": [], "next_cursor": None}

    with database() as db:
        db.execute(
            """WITH page AS (
                   SELECT c.id, c.platform, c.title, c.version, c.source_url, c.author_name,
                          c.published_at, c.collected_at, c.source_id,
                          coalesce(c.published_at,c.collected_at) AS display_time
                   FROM data.contents c
                   WHERE c.platform='wechat' AND c.status='active'
                     AND (%s::uuid IS NULL OR (coalesce(c.published_at,c.collected_at),c.id) < (
                         SELECT coalesce(p.published_at,p.collected_at),p.id
                         FROM data.contents p WHERE p.id=%s AND p.platform='wechat'
                     ))
                   ORDER BY display_time DESC, c.id DESC LIMIT %s
               )
               SELECT p.id, p.platform, p.title, p.version, p.source_url, p.author_name,
                      p.published_at, p.collected_at, p.display_time,
                      CASE WHEN v.body_erased_at IS NULL AND data.body_visible(p.source_id,p.id,p.version)
                           THEN left(v.snapshot->>'body_text',280) END AS body_preview
               FROM page p JOIN data.content_versions v ON v.content_id=p.id AND v.version=p.version
               ORDER BY p.display_time DESC, p.id DESC""",
            (str(cursor) if cursor else None, str(cursor) if cursor else None, limit + 1),
        )
        rows = db.fetchall()
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


@router.get("/{content_id}")
def read_wechat(content_id: UUID) -> dict:
    """Read the current version of an active WeChat article or raise HTTP 404."""
    with database() as db:
        db.execute(
            """SELECT c.id, c.platform, c.title, c.version, c.source_url, c.author_name,
                      c.published_at, c.collected_at,
                      coalesce(c.published_at,c.collected_at) AS display_time,
                      CASE WHEN v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)
                           THEN v.snapshot->>'body_text' END AS body_text
               FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
               WHERE c.id=%s AND c.platform='wechat' AND c.status='active'""",
            (str(content_id),),
        )
        article = db.fetchone()
    if not article:
        raise HTTPException(404, "Content not found")
    body = article.pop("body_text") or ""
    article["paragraphs"] = [
        {"id": f"p{index}", "text": text} for index, text in enumerate(body.splitlines(), 1) if text
    ]
    return article


app = FastAPI(title="Local mobile WeChat feed", docs_url=None, redoc_url=None, openapi_url=None)
install_error_contract(app)
app.include_router(router)
