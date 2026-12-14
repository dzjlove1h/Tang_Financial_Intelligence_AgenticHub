"""Direct X adapter. Read the profile and selected post HTML, never execute page scripts."""

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from app.x_archive import valid_url
from scripts.x_public_io import NoRedirect

HANDLE = re.compile(r"[a-zA-Z0-9_]{1,15}")
POST_ID = re.compile(r"[1-9]\d{14,18}", re.ASCII)
MEDIA = re.compile(
    r"https://(?:x|twitter)\.com/(\w{1,15})/status/(\d+)/(photo|video)/(\d+)", re.ASCII
)
MAX_HTML = 8_000_000
# The server renders the profile and post cards with JSON-encoded data in separate script tags.
DATA = re.compile(r'\bvalue:(?="\{\\"data\\":)')


class PageError(ValueError):
    """A safe reason for the job queue. Never include HTML, cookies or request URLs."""

    def __init__(self, reason: str, retryable: bool = False):
        super().__init__(reason)
        self.retryable = retryable


@dataclass(frozen=True)
class Profile:
    handle: str
    user_id: str
    name: str
    latest: str | None
    unavailable: str | None = None

    @property
    def url(self) -> str:
        return f"https://x.com/{self.handle}"


def _read(handle: str, key: str | None = None) -> str:
    if not HANDLE.fullmatch(handle) or (key is not None and not POST_ID.fullmatch(key)):
        raise PageError("x_invalid_path")
    url = f"https://x.com/{handle}" + (f"/status/{key}" if key else "")
    headers = {"Accept": "text/html"}
    # Only an explicitly supplied local session. No browser profile access or cross-origin redirects.
    if cookie := os.getenv("DP_X_COOKIE"):
        if not cookie.isascii() or not cookie.isprintable():
            raise PageError("x_invalid_session")
        headers["Cookie"] = cookie
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=20) as response:
            if response.status != 200 or response.headers.get_content_type() != "text/html":
                raise PageError("x_page_unavailable", True)
            raw = response.read(MAX_HTML + 1)
            if len(raw) > MAX_HTML:
                raise PageError("x_page_too_large")
            return raw.decode("utf-8")
    except HTTPError as exc:
        if exc.code == 404:
            raise PageError("x_post_not_found" if key else "x_profile_not_found") from exc
        if exc.code in (401, 403):
            raise PageError("x_access_denied") from exc
        if 300 <= exc.code < 400:
            raise PageError("x_unexpected_redirect") from exc
        raise PageError(f"x_http_{exc.code}", exc.code in (408, 429) or exc.code >= 500) from exc
    except (OSError, HTTPException) as exc:
        raise PageError("x_fetch_failed", True) from exc


def _data(html: str):
    decoder = json.JSONDecoder()
    for script in re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S | re.I):
        if "$R[" not in script:
            continue
        for match in DATA.finditer(script):
            raw, _ = decoder.raw_decode(script, match.end())
            data = json.loads(raw)["data"]
            if isinstance(data, dict):
                yield data


def _result(obj):
    result = obj.get("result") or {}
    if result.get("__typename") == "TweetWithVisibilityResults":
        result = result["tweet"]
    return result


def _author(tweet, handle, uid):
    owner = _result(tweet["core"]["user_results"])
    if owner.get("rest_id") != uid or owner["core"]["screen_name"].casefold() != handle.casefold():
        raise PageError("x_author_mismatch")


def _latest(instructions, handle, uid):
    candidates = []
    for instruction in instructions:
        kind = instruction.get("__typename")
        if kind == "TimelinePinEntry":
            entries = [instruction["entry"]]
        elif kind == "TimelineAddEntries":
            entries = instruction["entries"]
        else:
            continue
        for entry in entries:
            item = entry["content"]
            if item.get("__typename") == "TimelineTimelineCursor":
                continue
            if item.get("__typename") != "TimelineTimelineItem":
                raise PageError("x_unknown_timeline_item")
            card = item["content"]
            if card.get("promoted_metadata") or "tweet_results" not in card:
                if entry.get("entry_id", "").startswith("tweet-"):
                    raise PageError("x_post_unavailable")
                continue
            tweet = _result(card["tweet_results"])
            legacy = tweet.get("legacy", {})
            if (
                tweet.get("retweeted_status_result")
                or legacy.get("retweeted_status_result")
                or legacy.get("in_reply_to_status_id_str")
                or (card.get("social_context") or {}).get("context_type") == "Retweet"
            ):
                continue
            # A lower-ranked preview can be unreadable. Keep its real ID in
            # the comparison, so a *newer* unreadable post still blocks fallback.
            entry_key = entry.get("entry_id", "").removeprefix("tweet-")
            key = tweet.get("rest_id") or card["tweet_results"].get("rest_id") or entry_key
            if not POST_ID.fullmatch(key) or (entry_key and key != entry_key):
                raise PageError("x_invalid_post_id")
            candidates.append((key, tweet))
    if not candidates:
        return None
    # A pin changes rank, never publication time. Do not let a stale pin win.
    key, tweet = max(candidates, key=lambda pair: int(pair[0]))
    if tweet.get("__typename") != "Tweet" or tweet.get("rest_id") != key:
        raise PageError("x_post_unavailable")
    _author(tweet, handle, uid)
    return key


def profile(handle: str, *, fields: dict | None = None) -> Profile:
    """Verify the public identity and choose the newest main post. Raise PageError on ambiguity."""
    if not HANDLE.fullmatch(handle):
        raise PageError("x_source_handle_required")
    try:
        users = [
            _result(d["user_result_by_screen_name"])
            for d in _data(_read(handle))
            if d.get("user_result_by_screen_name")
        ]
        user = next((u for u in users if u.get("core", {}).get("name")), None)
        if not user:
            raise PageError("x_profile_unavailable", True)
        uid = user["rest_id"]
        core = user["core"]
        canonical = core["screen_name"]
        name = core["name"].strip()
        if (
            not re.fullmatch(r"[1-9][0-9]{0,19}", uid)
            or not HANDLE.fullmatch(canonical)
            or canonical.casefold() != handle.casefold()
            or not 0 < len(name) <= 250
            or any(u.get("rest_id", uid) != uid for u in users)
        ):
            raise PageError("x_profile_mismatch")
        timeline = next(
            (
                u["profile_user_originals_timeline"]
                for u in users
                if u.get("profile_user_originals_timeline")
            ),
            None,
        )
        if fields is not None:
            fields.update(
                avatar_url=(user.get("avatar") or {}).get("image_url"),
                bio=(user.get("profile_bio") or {}).get("description"),
                verification=(user.get("verification") or {}).get("is_blue_verified"),
                followers_count=(user.get("relationship_counts") or {}).get("followers"),
            )
        if user["privacy"]["protected"]:
            return Profile(canonical, uid, name, None, "x_profile_protected")
        if not timeline:
            if user.get("tweet_counts", {}).get("tweets") == 0:
                return Profile(canonical, uid, name, None, "x_no_public_posts")
            raise PageError("x_timeline_unavailable", True)
        latest = _latest(timeline["timeline"]["instructions"], canonical, uid)
        return Profile(canonical, uid, name, latest, None if latest else "x_no_public_posts")
    except PageError:
        raise
    except (KeyError, AttributeError, TypeError, ValueError, RecursionError) as exc:
        raise PageError("x_profile_format") from exc


def _body(tweet):
    details = tweet["details"]
    if tweet.get("note_tweet"):
        note = _result(tweet["note_tweet"]["note_tweet_results"])
        text = note["text"]
        entities = note.get("entity_set", {}).get("urls", [])
    else:
        text = details["full_text"]
        start, end = details.get("display_text_range", (0, len(text)))
        if not 0 <= start <= end <= len(text):
            raise PageError("x_text_range_invalid")
        text = text[start:end]
        entities = tweet.get("url_entities", [])
    for entity in entities:
        short = entity.get("url", "")
        full = entity.get("expanded_url", "")
        if re.fullmatch(r"https://t\.co/\w+", short) and full.startswith(("https://", "http://")):
            text = text.replace(short, full)
    return text.strip()


def _card_cover(tweet):
    bindings = (tweet.get("card") or {}).get("legacy", {}).get("binding_values", [])
    images = []
    for entry in bindings:
        if not entry["key"].startswith(
            ("photo_image_full_size", "summary_photo_image", "thumbnail_image")
        ):
            continue
        image = entry["value"].get("image_value") or {}
        url = image.get("url", "")
        if valid_url(url, "image"):
            images.append((image.get("width", 0) * image.get("height", 0), url))
    if images:
        return {"kind": "image", "role": "cover", "url": max(images)[1]}
    return None


def _video(media, preview):
    variants = []
    for variant in media.get("video_info", {}).get("variants", []):
        url = variant.get("url", "")
        if (
            variant.get("content_type") == "video/mp4"
            and valid_url(url, "video")
            and urlsplit(url).path.endswith(".mp4")
        ):
            variants.append((variant.get("bitrate", 0), url))
    if not variants:
        raise PageError("x_missing_mp4")
    return {
        "kind": "video",
        "poster_url": preview,
        "variants": [url for _, url in sorted(variants, reverse=True)],
        "reference_only": (media.get("allow_download_status") or {}).get("allow_download") is False,
    }


def _media(tweet, handle, key):
    result = []
    items = tweet["media_entities2"]
    if len(tweet.get("legacy", {}).get("entities", {}).get("media", [])) > len(items):
        raise PageError("x_incomplete_media")
    mixed = any(m["type"] in {"video", "animated_gif"} for m in items)
    for slot, item in enumerate(items, 1):
        link = MEDIA.fullmatch(item.get("expanded_url", ""))
        preview = item.get("media_url_https", "")
        if not link or not valid_url(preview, "image"):
            raise PageError("x_media_identity_mismatch")
        if (item.get("ext_media_availability") or {}).get("status", "Available") != "Available":
            raise PageError("x_media_unavailable")
        same = link[1].casefold() == handle.casefold() and link[2] == key
        # X can link the lead still of a mixed gallery to /video/1. Trust its
        # typed photo only when the post, slot and actual photo CDN path agree.
        if item["type"] == "photo" and (
            link[3] == "photo" or (mixed and slot == 1 and link[4] == "1")
        ):
            if not same or not urlsplit(preview).path.startswith("/media/"):
                raise PageError("x_media_identity_mismatch")
            result.append({"kind": "image", "url": preview})
        elif item["type"] in {"animated_gif", "video"} and link[3] == "video":
            asset = _video(item, preview)
            if not same:
                movie = re.match(
                    r"/(?:amplify_video|ext_tw_video)/(\d+)/", urlsplit(asset["variants"][0]).path
                )
                if not movie or movie[1] != item["id_str"] or int(link[2]) >= int(key):
                    raise PageError("x_media_identity_mismatch")
                asset["attribution"] = f"https://x.com/{link[1]}/status/{link[2]}"
            result.append(asset)
        else:
            raise PageError("x_unsupported_media")
    if not result and (cover := _card_cover(tweet)):
        result.append(cover)
    return result


def verify_post_owner(account: Profile, key: str) -> None:
    """Check a pasted post against its profile without fetching media. Raise PageError on mismatch."""
    try:
        for data in _data(_read(account.handle, key)):
            if "tweet_result_by_rest_id" in data:
                tweet = _result(data["tweet_result_by_rest_id"])
                if tweet.get("__typename") != "Tweet" or tweet.get("rest_id") != key:
                    raise PageError("x_post_mismatch")
                _author(tweet, account.handle, account.user_id)
                return
        raise PageError("x_detail_unavailable")
    except PageError:
        raise
    except (KeyError, AttributeError, TypeError, ValueError, RecursionError) as exc:
        raise PageError("x_detail_format") from exc


def detail(account: Profile) -> dict:
    """Return one verified original, excluding threads and quoted cards. Raise PageError on gaps."""
    key = account.latest
    if not key:
        raise PageError(account.unavailable or "x_no_public_posts")
    try:
        for data in _data(_read(account.handle, key)):
            if "tweet_result_by_rest_id" not in data:
                continue
            tweet = _result(data["tweet_result_by_rest_id"])
            if tweet.get("__typename") != "Tweet" or tweet.get("rest_id") != key:
                raise PageError("x_post_mismatch")
            _author(tweet, account.handle, account.user_id)
            stamp = datetime.fromtimestamp(tweet["details"]["created_at_ms"] / 1000, tz=UTC)
            assets = _media(tweet, account.handle, key)
            return {
                "post_id": key,
                "handle": account.handle,
                "page_author": account.handle,
                "author_id": account.user_id,
                "author_name": account.name,
                "post_url": f"{account.url}/status/{key}",
                "published_at": stamp.isoformat(),
                "detail_text": _body(tweet),
                "assets": assets,
                "status": "media_found" if assets else "no_media_exposed",
            }
        raise PageError("x_detail_unavailable", True)
    except PageError:
        raise
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise PageError("x_detail_format") from exc
