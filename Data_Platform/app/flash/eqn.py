"""Equation News public REST adapter. One fixed destination, no browser or user credentials."""

import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .adapters import ADAPTERS, SourceError, _NoRedirect
from .models import SHANGHAI, Entry, utc
from .routing import EQN

MAX_BYTES = 2_000_000


class PollError(SourceError):
    """A controlled status code with an optional upstream retry delay in seconds."""

    def __init__(self, reason: str, delay: int = 0):
        super().__init__(reason, True)
        self.delay = delay


@dataclass(frozen=True)
class RequestPage:
    channel: str
    kind: str = "head"
    before: str | None = None
    etag: str | None = None


@dataclass(frozen=True)
class Page:
    received: datetime
    status: int
    entries: list[dict]
    cursor: str | None = None
    etag: str | None = None


def _retry_after(value):
    if not value:
        return 0
    try:
        if value.isdecimal():
            return min(int(value), 31536000)
        return max(0, math.ceil((parsedate_to_datetime(value) - utc()).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return 0


def _entry(item, channel):
    number = item["no"]
    if type(number) is not int or number < 1:
        raise ValueError("invalid_number")
    external = str(number)
    channels = item["channels"]
    if not isinstance(channels, list) or channel not in channels:
        raise ValueError("unexpected_channel")
    keys = [name for name in EQN if name in channels]
    stamp = datetime.fromisoformat(item["time"])
    if stamp.utcoffset() is None:
        raise ValueError("missing_offset")
    text = next(
        (v.strip() for v in (item.get("zh"), item.get("en")) if isinstance(v, str) and v.strip()),
        "",
    )
    link = item.get("url")
    row = {
        "clock": stamp.astimezone(SHANGHAI).strftime("%H:%M:%S"),
        "published_at": stamp.astimezone(UTC),
        "body": text,
        "important_hint": False,
        "source_no": external,
        "channels": keys,
        "native_categories": [{"name": EQN[k][0]} for k in keys],
    }
    if link == f"https://eqn.news/monitor/{external}":
        row["link"] = link
    else:
        row["link_issue"] = "invalid_permalink" if link else "missing_permalink"
    return Entry.model_validate(row).model_dump(mode="json", exclude_unset=True)


def parse_page(data: dict, channel: str, received: datetime, etag: str | None = None) -> Page:
    """Whitelist fields and type-check a complete page. Raise PollError on a broken envelope."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise PollError("eqn_invalid_response")
    cursor = data.get("next_cursor")
    if cursor is not None and (
        not isinstance(cursor, str) or not 1 <= len(cursor) <= 512 or not cursor.isprintable()
    ):
        raise PollError("eqn_invalid_cursor")
    if len(data["items"]) > 50 or channel not in EQN:
        raise PollError("eqn_unexpected_page")
    entries = []
    for item in data["items"]:
        try:
            entries.append(_entry(item, channel))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            # Don't let one broken upstream item silently disappear or prevent valid rows landing.
            entries.append({})
    return Page(received, 200, entries, cursor, etag)


def fetch(request: RequestPage, timeout: int) -> Page:
    """Perform one bounded HTTPS GET. Raise PollError with no response content on failure."""
    if request.channel not in EQN:
        raise PollError("eqn_unknown_channel")
    params = {"channel": request.channel, "limit": 50}
    if request.before:
        params["before"] = request.before
    headers = {"User-Agent": "TangDataPlatform/1.0", "Accept": "application/json"}
    if request.etag and not request.before:
        headers["If-None-Match"] = request.etag
    url = ADAPTERS["eqn"].target + "?" + urlencode(params)
    try:
        with build_opener(_NoRedirect).open(Request(url, headers=headers), timeout=timeout) as r:
            if r.status != 200 or r.headers.get_content_type() != "application/json":
                raise PollError("eqn_invalid_response")
            body = r.read(MAX_BYTES + 1)
            received = utc()
            if len(body) > MAX_BYTES:
                raise PollError("eqn_response_too_large")
            tag = r.headers.get("ETag", "")
            etag = tag if re.fullmatch(r'(?:W/)?"[!#-~]{1,200}"', tag) else None
            return parse_page(json.loads(body), request.channel, received, etag)
    except HTTPError as error:
        with error:
            if error.code == 304 and request.etag and not request.before:
                return Page(utc(), 304, [], etag=request.etag)
            raise PollError(
                f"eqn_http_{error.code}", _retry_after(error.headers.get("Retry-After"))
            ) from None
    except (OSError, HTTPException):
        raise PollError("eqn_transport") from None
    except (ValueError, RecursionError):
        raise PollError("eqn_invalid_json") from None
