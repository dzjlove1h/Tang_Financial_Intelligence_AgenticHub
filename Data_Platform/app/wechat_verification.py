"""On-demand, read-only checks of visible WeChat articles using the bundled Verify parser."""

from contextlib import closing
from http.client import HTTPException as HTTPClientError
from http.client import HTTPSConnection
from importlib import import_module
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .auth import CurrentActor
from .contents import VISIBILITY
from .db import database

router = APIRouter(prefix="/v1/contents", tags=["contents"])
# Only the Python file is packaged in the Linux API. The Windows programs stay on the host.
verify = import_module(
    "tools.WeixinMp-Python-Collector-Verify-Windows-x64.WeixinMp-Windows-x64.WeixinMpVerify"
)
MAX_PAGE_BYTES = 8_000_000


class Verification(BaseModel):
    content_id: UUID
    version: int
    status: Literal[
        "invalid_url",
        "request_failed",
        "verification_required",
        "redirect",
        "http_error",
        "readable",
        "no_article",
        "title_mismatch",
        "response_too_large",
    ]
    http_status: int | None = None
    title_matches: bool | None = None
    body_chars: int | None = None


def check_article(source_url: str | None, title: str) -> dict:
    """Check a stored public URL. Return a diagnostic code on invalid links and transport errors."""
    url = verify.public_article_url(source_url or "")
    if not url:
        return {"status": "invalid_url"}
    # Fixed origin, no session, no automatic redirects or forwarded request headers.
    target = urlsplit(url)
    path = target.path + ("?" + target.query if target.query else "")
    try:
        with closing(HTTPSConnection("mp.weixin.qq.com", timeout=12)) as client:
            client.request("GET", path, headers={"User-Agent": "TangDataPlatform/1.0"})
            with client.getresponse() as response:
                data = response.read(MAX_PAGE_BYTES + 1) if response.status == 200 else b""
                if len(data) > MAX_PAGE_BYTES:
                    return {"status": "response_too_large", "http_status": 200}
                reply = {
                    "code": response.status,
                    "target": urlsplit(response.getheader("Location") or "").path,
                    "page": data.decode("utf-8-sig", errors="replace"),
                }
        result = verify.parse_reply(url, reply, title)
    except (OSError, HTTPClientError, ValueError):
        return {"status": "request_failed"}
    return {
        "status": result["status"],
        "http_status": result["httpStatus"],
        "body_chars": result.get("bodyChars"),
        "title_matches": result.get("titleMatches"),
    }


@router.post("/{content_id}/verify")
def verify_article(content_id: UUID, actor: CurrentActor) -> Verification:
    """Verify the current article. Raise 404 when invisible or 422 for another platform."""
    with database() as cursor:
        cursor.execute(
            f"""SELECT c.platform,c.source_url,c.title,c.version
                FROM data.contents c WHERE c.id=%s AND c.status='active' AND {VISIBILITY}""",
            (str(content_id), actor.org_id, actor.user_id),
        )
        row = cursor.fetchone()
    if not row:
        raise HTTPException(404, "Content not found")
    if row["platform"] != "wechat":
        raise HTTPException(422, "Verification is only supported for WeChat articles")
    return Verification(
        content_id=content_id,
        version=row["version"],
        **check_article(row["source_url"], row["title"]),
    )
