"""Bounded, replayable first-party responses for the existing governed raw JSON objects."""

import base64
import binascii
import gzip
import hashlib
import re
import zlib
from collections.abc import Collection
from datetime import UTC, datetime
from io import BytesIO
from urllib.parse import parse_qsl, urlencode, urlsplit

from scripts.wechat_articles import article_id

MAX_PAGE = 8_000_000
RULE_VERSION = "wechat-2026-12-15.1"
PUBLIC_FIELDS = ("__biz", "mid", "idx", "sn")


def title_key(title: str) -> str:
    """Compare visible title text without modifying either stored title or its punctuation."""
    return "".join(title.replace("\u200b", "").replace("\ufeff", "").split())


def public_link(url: str) -> str:
    """Return a public HTTPS article URL without session fields, or raise ValueError."""
    if not isinstance(url, str) or len(url) > 2083 or re.search(r"[\s\\\x00-\x1f]", url):
        raise ValueError("canonical_article_link_required")
    parts = urlsplit(url)
    if parts.netloc != "mp.weixin.qq.com" or parts.scheme not in ("http", "https"):
        raise ValueError("canonical_article_link_required")
    if parts.path.startswith("/s/") and parts.path != "/s/index.html" and article_id(url):
        return f"https://mp.weixin.qq.com{parts.path}"
    if parts.path not in ("/s", "/s/index.html"):
        raise ValueError("canonical_article_link_required")
    pairs = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key in (*PUBLIC_FIELDS, "chksm")
    ]
    values = dict(pairs)
    if len(values) != len(pairs) or any(not values.get(name) for name in PUBLIC_FIELDS):
        raise ValueError("canonical_article_link_required")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", values["sn"]):
        raise ValueError("canonical_article_link_required")
    if "chksm" in values and not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", values["chksm"]):
        pairs = [(key, value) for key, value in pairs if key != "chksm"]
    clean = "https://mp.weixin.qq.com/s?" + urlencode(pairs)
    if not article_id(clean):
        raise ValueError("canonical_article_link_required")
    return clean


def album_candidate(page: str) -> bool:
    """Recognise the photo-message shell. The adapter still has to verify its static data."""
    return (
        "picture_page_info_list" in page
        and "js_share_content_page_hd" in page
        and "img_swiper" in page
        and not re.search(r"""\bid\s*=\s*["']js_content["']""", page)
    )


def validate_page(page: str, *, complete: bool = True) -> None:
    """Reject challenge/error documents, damaged encoding and partial HTML with stable codes."""
    if not isinstance(page, str) or not page:
        raise ValueError("article_page_invalid")
    if len(page) > MAX_PAGE or len(page.encode()) > MAX_PAGE:
        raise ValueError("response_too_large")
    if "\ufffd" in page or "\x00" in page:
        raise ValueError("article_encoding_invalid")
    if not re.search(r"""\bid\s*=\s*["']js_content["']""", page):
        if re.search(r"wappoc_appmsgcaptcha|环境异常|完成验证|验证后|captcha\.qq\.com", page, re.I):
            raise ValueError("verification_required")
        if complete and not album_candidate(page):
            raise ValueError("article_body_missing")
    if complete and re.search(r"<html\b", page, re.I) and not re.search(r"</html\s*>", page, re.I):
        raise ValueError("article_page_truncated")


def pack_response(page: str, url: str, *, source: str = "http") -> dict:
    """Keep exact UTF-8 bytes and request evidence. Never guess the timestamp of a supplied file."""
    data = page.encode()
    if len(data) > MAX_PAGE or source not in {"http", "file", "browser"}:
        raise ValueError("article_page_invalid")
    return {
        "schema": 1,
        "url": public_link(url),
        "source": source,
        "captured_at": datetime.now(UTC).isoformat() if source != "file" else None,
        "status": 200 if source != "file" else None,
        "encoding": "utf-8",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "gzip_base64": base64.b64encode(gzip.compress(data, compresslevel=4, mtime=0)).decode(),
    }


def bound_link(link: str, url: str, aliases: Collection[str] = ()) -> str:
    """Allow only the same signed link or a source-local alias previously verified for this ID."""
    actual = public_link(link)
    expected = public_link(url)
    if article_id(actual) != article_id(expected):
        if article_id(actual) not in aliases:
            raise ValueError("article_identity_mismatch")
    elif dict(parse_qsl(urlsplit(actual).query)).get("sn") != dict(
        parse_qsl(urlsplit(expected).query)
    ).get("sn"):
        raise ValueError("article_identity_mismatch")
    return actual


def unpack_response(response: dict, url: str, *, aliases: Collection[str] = ()) -> str:
    """Verify binding, length and digest before reuse. Raise ValueError on any corruption."""
    try:
        bound_link(response["url"], url, aliases)
        if (
            response["schema"] != 1
            or response["encoding"] != "utf-8"
            or (response["source"], response["status"])
            not in {("http", 200), ("browser", 200), ("file", None)}
            or not 0 < response["size"] <= MAX_PAGE
            or len(response["gzip_base64"]) > 11_000_000
        ):
            raise ValueError
        raw = base64.b64decode(response["gzip_base64"], validate=True)
        with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
            data = stream.read(MAX_PAGE + 1)
        if len(data) != response["size"] or hashlib.sha256(data).hexdigest() != response["sha256"]:
            raise ValueError
        return data.decode("utf-8")
    except (KeyError, TypeError, ValueError, OSError, EOFError, zlib.error, binascii.Error) as exc:
        raise ValueError("article_response_corrupt") from exc
