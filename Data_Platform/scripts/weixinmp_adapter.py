"""Convert the Windows tool's UTF-8 JSON output into a WeChat archive observation."""

import re
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from scripts.wechat_articles import MEDIA_VERSION, article_id

CHINA = timezone(timedelta(hours=8))
MAX_BYTES = 8_500_000
PUBLIC_QUERY_KEYS = {"__biz", "mid", "idx", "sn"}


def _published(value: str) -> tuple[str, str]:
    match = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日(?:\s+(\d{1,2}):(\d{2}))?", value)
    if match:
        year, month, day, hour, minute = match.groups()
        stamp = datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0))
        precision = "minute" if hour else "day"
    else:
        stamp = datetime.strptime(value, "%Y-%m-%d")
        precision = "day"
    return stamp.replace(tzinfo=CHINA).astimezone(UTC).isoformat(), precision


def observation(payload: object, account: str, expected_id: str | None) -> dict:
    """Validate the account, canonical link and date. Invalid input raises ValueError."""
    if not isinstance(payload, dict) or payload.get("account") != account:
        raise ValueError("account_mismatch")
    identifier = payload.get("accountId")
    if not isinstance(identifier, str) or len(identifier) > 500:
        raise ValueError("invalid_account_id")
    if expected_id and identifier != expected_id:
        raise ValueError("account_id_mismatch")
    url, title, text, published = (
        payload.get(key) for key in ("url", "title", "text", "publishedAt")
    )
    if not isinstance(url, str) or not url or len(url) > 2083:
        raise ValueError("canonical_article_link_required")
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "mp.weixin.qq.com":
        raise ValueError("canonical_article_link_required")
    path = "/s" if parts.path == "/s/index.html" else parts.path
    query = sorted(
        (key, value) for key, value in parse_qsl(parts.query) if key in PUBLIC_QUERY_KEYS
    )
    if len({key for key, _ in query}) != len(query):
        raise ValueError("ambiguous_article_link")
    link = urlunsplit(("https", parts.netloc, path, urlencode(query) if path == "/s" else "", ""))
    key = article_id(link)
    if not key:
        raise ValueError("canonical_article_link_required")
    if not isinstance(title, str) or not title.strip() or len(title) > 1000:
        raise ValueError("invalid_article_title")
    if text is not None and (not isinstance(text, str) or len(text) > 2_000_000):
        raise ValueError("invalid_article_text")
    if not isinstance(published, str):
        raise ValueError("invalid_publication_date")
    published_at, precision = _published(published)
    return {
        "account": account,
        "collector_account_id": identifier,
        "article_id": key,
        "article_url": link,
        "title": title.strip(),
        "public_text": (text or "").strip(),
        "published_at": published_at,
        "published_precision": precision,
        "media_version": MEDIA_VERSION,
        "assets": [],
        "media_status": "not_provided",
    }


def can_retain_text(reason: str, last_attempt: bool) -> bool:
    """Only transport and missing-page failures may fall back to verified client text."""
    if reason in {"verification_required", "response_too_large"}:
        return True
    return last_attempt and reason in {
        "http_error",
        "redirect",
        "request_failed",
        "article_body_missing",
        "article_page_invalid",
        "article_publication_missing",
        "article_body_too_large",
    }
