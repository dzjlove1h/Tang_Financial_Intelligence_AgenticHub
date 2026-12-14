"""Read only platform-owned pages. Never treat a URL, handle or an empty feed as identity proof."""

import html
import json
import os
import re
from datetime import UTC, datetime
from http.client import HTTPException as TransportError
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from urllib.request import Request, build_opener

from scripts import probe_xiaohongshu_http as red
from scripts import x_direct
from scripts.x_public_io import AGENT, NoRedirect

from .wechat_verification import verify


class Unavailable(ValueError):
    """Only public diagnostic codes may leave an adapter."""


HOSTS = {
    "x": {"x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"},
    "xiaohongshu": {"www.xiaohongshu.com", "xiaohongshu.com", "xhslink.com"},
    "wechat": {"mp.weixin.qq.com"},
    "douyin": {"www.douyin.com", "v.douyin.com", "www.iesdouyin.com"},
}
SHORT = {"xhslink.com", "v.douyin.com"}
LINK = re.compile(r"https?://[^\s<>\"'，。！、）【】]+", re.I)
SEC = r"MS4w[A-Za-z0-9_-]{8,156}"


def _page(url: str, *, redirect: bool = False) -> str:
    try:
        with build_opener(NoRedirect()).open(
            Request(url, headers={"User-Agent": AGENT, "Accept": "text/html"}), timeout=12
        ) as reply:
            if redirect or reply.headers.get_content_type() != "text/html":
                raise Unavailable("page_unavailable")
            blob = reply.read(8_000_001)
            if len(blob) > 8_000_000:
                raise Unavailable("page_too_large")
            return blob.decode("utf-8-sig", errors="replace")
    except HTTPError as error:
        with error:
            if redirect and error.code in (301, 302, 303, 307, 308):
                return error.headers.get("Location", "")
            if 300 <= error.code < 400:
                destination = error.headers.get("Location", "").lower()
                raise Unavailable(
                    "verification_required" if "captcha" in destination else "redirect"
                ) from error
            reason = {
                401: "login_required",
                403: "access_denied",
                404: "not_found",
                429: "rate_limited",
            }
            raise Unavailable(reason.get(error.code, "http_error")) from error


def _link(platform: str, value: str):
    urls = LINK.findall(value)
    if len(urls) != 1:
        raise Unavailable("one_official_link_required")
    url = urls[0].rstrip(".,)")
    for hop in range(2):
        p = urlsplit(url)
        if p.scheme != "https" or p.netloc not in HOSTS[platform] or "\\" in url:
            raise Unavailable("invalid_platform_url")
        if p.netloc not in SHORT:
            return p
        if hop or not re.fullmatch(r"/(?:[A-Za-z0-9_-]+/){0,2}[A-Za-z0-9_-]+/?", p.path):
            raise Unavailable("invalid_share_link")
        url = _page(f"https://{p.netloc}{p.path}", redirect=True)
    raise Unavailable("invalid_share_link")


def x_locator(value: str) -> tuple[str, str | None]:
    """Normalize an exact X locator or raise Unavailable. A post link still requires owner checks."""
    if LINK.search(value):
        path = _link("x", value).path
        m = re.fullmatch(
            r"/([a-zA-Z0-9_]{1,15})(?:/status/([1-9][0-9]{14,18})(?:/(?:photo|video)/[0-9]+)?)?/?",
            path,
        )
        if not m:
            raise Unavailable("invalid_platform_url")
        handle, key = m.groups()
    else:
        handle, key = value.removeprefix("@"), None
    if not x_direct.HANDLE.fullmatch(handle) or handle.casefold() in {
        "home",
        "search",
        "explore",
        "settings",
        "i",
        "messages",
        "notifications",
        "intent",
        "login",
        "share",
    }:
        raise Unavailable("exact_handle_required")
    return handle.casefold(), key


def _x(value: str) -> dict:
    handle, key = x_locator(value)
    fields = {}
    profile = x_direct.profile(handle, fields=fields)
    if key:
        x_direct.verify_post_owner(profile, key)
    stamp = None
    if profile.latest:
        stamp = datetime.fromtimestamp(
            ((int(profile.latest) >> 22) + 1288834974657) / 1000, UTC
        ).isoformat()
    return dict(
        external_account_id=profile.user_id,
        display_name=profile.name,
        handle=profile.handle,
        home_url=profile.url,
        latest_published_at=stamp,
        reason_code=profile.unavailable,
        evidence_kind="post_and_profile" if key else "profile",
        **fields,
    )


def _red(value: str) -> dict:
    p = _link("xiaohongshu", value)
    path = p.path.rstrip("/")
    m = re.fullmatch(rf"/user/profile/({red.NATIVE_ID})(?:/({red.NATIVE_ID}))?", path)
    note = re.fullmatch(rf"/(?:explore|discovery/item)/({red.NATIVE_ID})", path)
    if not m and not note:
        raise Unavailable("invalid_platform_url")
    uid = m[1] if m else None
    note_id = note[1] if note else m[2]
    cookie = os.getenv("DP_XHS_COOKIE", "")
    if note_id:
        params = parse_qs(p.query)
        query = urlencode({k: params[k][0] for k in ("xsec_token", "xsec_source") if k in params})
        page, info = red.checked_page(red.ORIGIN + path + ("?" + query if query else ""), cookie)
        item = (((page.get("note") or {}).get("noteDetailMap") or {}).get(note_id) or {}).get(
            "note"
        ) or {}
        actual = (item.get("user") or {}).get("userId")
        if not item:
            raise Unavailable(info["state"])
        if (
            item.get("noteId") != note_id
            or not re.fullmatch(red.NATIVE_ID, actual or "")
            or uid
            and actual != uid
        ):
            raise Unavailable("author_mismatch")
        uid = actual
    home = f"{red.ORIGIN}/user/profile/{uid}"
    page, info = red.checked_page(home, cookie)
    profile = ((page.get("user") or {}).get("userPageData") or {}).get("basicInfo") or {}
    if not profile:
        raise Unavailable(info["state"])
    if profile.get("userId") != uid:
        raise Unavailable("author_identity_unverified")
    reason = None
    try:
        red.latest_note(page, uid)
    except ValueError as exc:
        reason = str(exc)
    return dict(
        external_account_id=uid,
        display_name=profile.get("nickname"),
        handle=profile.get("redId"),
        home_url=home,
        avatar_url=profile.get("images"),
        bio=profile.get("desc"),
        evidence_kind="note_and_profile" if note_id else "profile",
        reason_code=reason if red.profile_notes(page) else "list_unavailable",
    )


def _wechat(value: str) -> dict:
    p = _link("wechat", value)
    url = verify.public_article_url(p.geturl())
    if not url:
        raise Unavailable("invalid_platform_url")
    page = _page(url)
    info = verify.parse_reply(url, {"code": 200, "page": page}, None)
    if info["status"] == "readable":
        ids = set(re.findall(r'^\s*var user_name\s*=\s*"([^"]*)";', page, re.M))
        name = re.search(r'<a\b[^>]*\bid="js_name"[^>]*>(.*?)</a>', page, re.S)
        uid = ids.pop() if len(ids) == 1 else ""
        nickname = html.unescape(name[1]).strip() if name else ""
    else:
        info = verify._post_fields(page)
        uid, nickname = info.get("author_id", ""), info.get("publisher")
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", uid) or not nickname:
        raise Unavailable("author_identity_unverified")
    return dict(
        display_name=nickname,
        external_account_id=uid,
        handle=uid,
        home_url=None,
        evidence_kind="article",
        reason_code="background_check_required",
    )


def browser_locator(platform: str, value: str, *, nickname: bool = False) -> str | None:
    """Normalize an eligible public browser target. Raise Unavailable for invalid hosts."""
    if platform == "x":
        term = value.strip()
        if not nickname and (
            LINK.search(value) or term.startswith("@") or x_direct.HANDLE.fullmatch(term)
        ):
            return None
        if not term.isprintable() or not 1 <= len(term) <= 64 or re.search(r"[/\\?#=&:%@]", term):
            raise Unavailable("invalid_search_term")
        return "x-search:" + term
    if platform == "xiaohongshu" and not LINK.search(value):
        term = value.removeprefix("@").strip()
        if re.fullmatch(red.NATIVE_ID, term):
            return f"{red.ORIGIN}/user/profile/{term}"
        # A search term goes only in the site's search box, never into a navigation URL.
        if not term.isprintable() or not 1 <= len(term) <= 64 or re.search(r"[/\\?#=&:%]", term):
            raise Unavailable("invalid_search_term")
        return "xhs-search:" + term
    if not LINK.search(value) or platform not in {"douyin", "xiaohongshu"}:
        return None
    try:
        path = _link(platform, value).path
    except (OSError, TransportError, ValueError) as exc:
        if isinstance(exc, Unavailable):
            raise
        raise Unavailable("invalid_platform_url") from exc
    if platform == "douyin":
        work = re.fullmatch(r"/(?:share/)?(video|note)/([1-9][0-9]{14,19})/?", path)
        if work:
            return f"https://www.douyin.com/{work[1]}/{work[2]}"
        if re.fullmatch(rf"/user/{SEC}/?", path):
            return "https://www.douyin.com" + path.rstrip("/")
    elif re.fullmatch(r"/user/profile/[a-f0-9]{24}(?:/[a-f0-9]{24})?/?", path):
        return red.ORIGIN + path.rstrip("/")
    elif note := re.fullmatch(r"/(?:explore|discovery/item)/([a-f0-9]{24})/?", path):
        return f"{red.ORIGIN}/explore/{note[1]}"
    return None


def _douyin(value: str) -> dict:
    p = _link("douyin", value)
    m = re.fullmatch(rf"/user/({SEC})/?", p.path)
    item = re.fullmatch(r"/(?:share/)?(video|note)/([1-9][0-9]{10,23})/?", p.path)
    if not m and not item:
        raise Unavailable("invalid_platform_url")
    origin = "https://www.douyin.com"
    url = origin + (f"/user/{m[1]}" if m else f"/{item[1]}/{item[2]}")
    page = _page(url)
    if re.search(r"<title[^>]*>[^<]*(验证码|安全验证)", page):
        raise Unavailable("verification_required")
    # Only the official page's embedded JSON. Never scan recommended creators.
    data = re.search(r'<script[^>]*\bid="RENDER_DATA"[^>]*>([^<]+)</script>', page)
    if not data:
        raise Unavailable("page_has_no_selected_content")
    doc = json.loads(unquote(data[1]))
    users = []
    for section in doc.values():
        if not isinstance(section, dict):
            continue
        if m:
            user = (section.get("user") or {}).get("user") or section.get("userInfo") or {}
        else:
            work = section.get("aweme") or section.get("awemeDetail") or {}
            if str(work.get("awemeId") or work.get("aweme_id")) != item[2]:
                continue
            user = work.get("author") or {}
        uid = user.get("secUid") or user.get("sec_uid")
        if re.fullmatch(SEC, uid or ""):
            users.append((uid, user))
    if not users or len({u for u, _ in users}) != 1 or m and users[0][0] != m[1]:
        raise Unavailable("author_identity_unverified")
    uid, user = users[0]
    return dict(
        display_name=user.get("nickname"),
        external_account_id=uid,
        home_url=origin + "/user/" + uid,
        handle=user.get("uniqueId") or user.get("unique_id"),
        bio=user.get("signature"),
        followers_count=user.get("followerCount"),
        evidence_kind="profile" if m else "work",
        work_url=None if m else url,
        reason_code="manual_only",
    )


def matches_identity(platform: str, uid: str, profile: dict) -> bool:
    """Check a stored candidate against its native ID and canonical author page, without I/O."""
    if not uid or profile.get("platform") != platform or profile.get("external_account_id") != uid:
        return False
    if platform == "x":
        handle = profile.get("handle")
        return bool(
            re.fullmatch("[1-9][0-9]{0,19}", uid)
            and isinstance(handle, str)
            and x_direct.HANDLE.fullmatch(handle)
            and profile.get("home_url") == "https://x.com/" + handle
        )
    if platform == "douyin":
        return bool(
            re.fullmatch(SEC, uid)
            and profile.get("home_url") == "https://www.douyin.com/user/" + uid
        )
    if profile.get("evidence_kind") == "wechat_profile_cache":
        return profile.get("handle") == uid
    return True


def lookup(platform: str, value: str) -> dict:
    """Return verified platform fields only. Raise Unavailable with a safe public reason."""
    if not LINK.search(value) and platform != "x":
        raise Unavailable("official_link_required")
    try:
        row = {"x": _x, "douyin": _douyin, "xiaohongshu": _red, "wechat": _wechat}[platform](value)
        name = row["display_name"]
        if not isinstance(name, str) or not 0 < len(name.strip()) <= 250:
            raise Unavailable("author_identity_unverified")
        row["display_name"] = name.strip()
        for key, limit in (("handle", 250), ("bio", 1000), ("avatar_url", 2048)):
            field = row.get(key)
            row[key] = field[:limit] if isinstance(field, str) and field.strip() else None
        if row["avatar_url"]:
            avatar = urlsplit(row["avatar_url"])
            if avatar.scheme != "https" or avatar.query or avatar.fragment or avatar.username:
                row["avatar_url"] = None
        if not isinstance(row.get("followers_count"), int):
            row["followers_count"] = None
        return {"platform": platform, **row}
    except Unavailable:
        raise
    except x_direct.PageError as error:
        raise Unavailable(str(error)) from error
    except (OSError, TransportError) as error:
        raise Unavailable("network_error") from error
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
        OverflowError,
    ) as error:
        raise Unavailable("invalid_page_data") from error
