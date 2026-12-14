"""Local-only Xiaohongshu sign-in and one-note reader. Credentials stay in Chromium."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from uuid import UUID

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

from scripts import probe_xiaohongshu_http as red
from scripts.collector_transport import helper_command

ROOT = Path(__file__).resolve().parents[1]
USER_MENU = 'a[href*="/user/profile/"]'
VERIFY = '[id*="captcha"]:visible,.verify-container:visible'
LOGIN = ".login-container:visible,.login-modal:visible"


def profile_path(member: str) -> Path:
    """Locate one isolated member profile. Reject missing or malformed member bindings."""
    org, user = member.split("/")
    identity = f"{UUID(org)}/{UUID(user)}"
    tag = hashlib.sha256(identity.encode()).hexdigest()
    base = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local/share")
    return base / "TangFinancialIntelligence" / "Xiaohongshu" / tag


def _signed_in(page):
    if (urlsplit(page.url).scheme, urlsplit(page.url).netloc) != ("https", "www.xiaohongshu.com"):
        return False
    if page.locator(LOGIN + "," + VERIFY).count():
        return False
    # Do not mistake an author's profile card or an anonymous session for the own-user menu.
    items = page.locator(USER_MENU).filter(has_text=re.compile(r"^\s*我\s*$"))
    for item in items.all():
        href = item.get_attribute("href") or ""
        if item.is_visible() and re.fullmatch(
            r"(?:https://www\.xiaohongshu\.com)?/user/profile/[0-9a-f]{24}(?:\?.*)?", href
        ):
            return True
    return False


@contextmanager
def _session(member: str, *, interactive: bool = False):
    directory = profile_path(member)
    if not interactive and not (directory / "Default").is_dir():
        raise ValueError("login_required")
    with sync_playwright() as pw:
        try:
            context = pw.chromium.launch_persistent_context(
                str(directory),
                headless=not interactive,
                accept_downloads=False,
                timezone_id="Asia/Shanghai",
            )
        except BrowserError as exc:
            if "ProcessSingleton" in str(exc) or "profile in use" in str(exc):
                raise ValueError("session_busy") from None
            raise
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(20000)
            response = page.goto(red.ORIGIN + "/explore", wait_until="domcontentloaded")
            if not response or response.status >= 400:
                raise ValueError(
                    "rate_limited" if response and response.status == 429 else "access_denied"
                )
            deadline = time.monotonic() + (300 if interactive else 8)
            while not _signed_in(page):
                if page.is_closed() or time.monotonic() >= deadline:
                    raise ValueError("login_required")
                if not interactive and page.locator(VERIFY).count():
                    raise ValueError("verification_required")
                page.wait_for_timeout(600)
            yield page
        finally:
            context.close()


def _check_access(page):
    if page.locator(VERIFY).count():
        raise ValueError("verification_required")
    if page.locator(LOGIN).count():
        raise ValueError("login_required")
    if page.get_by_text(re.compile(r"^(?:访问过于频繁|操作频繁|请求过于频繁)")).count():
        raise ValueError("rate_limited")


def _check_search(page, term):
    _check_access(page)
    dest = urlsplit(page.url)
    query = parse_qs(dest.query).get("keyword", [])
    if (
        (dest.scheme, dest.netloc) != ("https", "www.xiaohongshu.com")
        or dest.path not in ("/search_result", "/search_result_ai")
        or len(query) != 1
        or unquote(query[0]) != term
    ):
        raise ValueError("search_unconfirmed")
    # The sidebar collapses on the results page. The visible own-avatar link remains.
    if (
        not _signed_in(page)
        and not page.locator(
            '.side-bar-component a.link-wrapper[href*="/user/profile/"]:visible'
        ).count()
    ):
        raise ValueError("login_required")


def _search_item(row):
    match = re.fullmatch(
        r"https://www\.xiaohongshu\.com/user/profile/([a-f0-9]{24})/?(?:\?.*)?", row["href"]
    )
    if not match or not row["name"].strip():
        raise ValueError("author_identity_unverified")
    account = re.search(r"小红书号[：:]\s*([^\s]+)", row["text"])
    # Rounded counts such as 2.3万 are not exact. The profile supplies the integer on selection.
    followers = re.search(r"粉丝[・·：:]\s*([0-9]{1,15})(?=\s|$)", row["text"])
    return dict(
        uid=match[1],
        name=row["name"].strip()[:128],
        handle=account[1][:80] if account else None,
        followers=int(followers[1]) if followers else None,
        avatar=row["avatar"].split("?")[0][:350],
    )


def search_accounts(member: str, term: str) -> list[dict]:
    """Search the signed-in site's Users tab. Raise ValueError if the query or page is unclear."""
    if not 1 <= len(term) <= 64 or not term.isprintable() or re.search(r"[/\\?#=&:%]", term):
        raise ValueError("invalid_search_term")
    with _session(member) as page:
        page.set_viewport_size({"width": 1536, "height": 960})
        try:
            box = page.locator("#search-input-in-feeds:visible,#search-input:visible").first
            box.click()
            box.fill(term)
            if box.input_value() != term:
                raise ValueError("search_unconfirmed")
            box.press("Enter")
            tab = page.locator(".channel-content:visible").filter(
                has_text=re.compile(r"^\s*用户\s*$")
            )
            tab.first.wait_for()
            _check_search(page, term)
            if tab.count() != 1:
                raise ValueError("search_unconfirmed")
            tab.click()
            cards = page.locator(".user-list-item:visible")
            cards.first.wait_for(timeout=10000)
            _check_search(page, term)
            rows = cards.evaluate_all("""nodes => nodes.slice(0,10).map(card=>({
                href:card.querySelector('a[href*="/user/profile/"]')?.href || '',
                name:card.querySelector('.user-name')?.innerText || '',
                text:card.querySelector('.user-info')?.innerText || '',
                avatar:card.querySelector('img.user-image, .user-image img, img')?.src || ''
            }))""")
            return [_search_item(row) for row in rows]
        except BrowserTimeout:
            _check_access(page)
            if page.get_by_text(re.compile("没有找到相关用户|暂无相关用户")).count():
                raise ValueError("no_matching_users") from None
            raise ValueError("search_unconfirmed") from None


def _state(page, url):
    response = page.goto(url, wait_until="domcontentloaded")
    if not response or response.status >= 400:
        raise ValueError(
            {429: "rate_limited", 401: "login_required"}.get(
                response.status if response else 0, "access_denied"
            )
        )
    _check_access(page)
    if page.url.split("?")[0].rstrip("/") != url.split("?")[0]:
        raise ValueError("page_unavailable")
    if not _signed_in(page):
        raise ValueError("login_required")
    state = red.page_state(page.content())
    if not state or not ("user" in state or "note" in state):
        raise ValueError("page_unavailable")
    return state


def _checked_profile(state: dict, uid: str) -> dict:
    """Verify a canonical profile against its header or the authors of all published cards."""
    user = state.get("user") or {}
    basic = (user.get("userPageData") or {}).get("basicInfo") or {}
    if basic.get("userId") and basic["userId"] != uid:
        raise ValueError("author_mismatch")
    if not basic.get("nickname"):
        raise ValueError("author_identity_unverified")
    # Some profiles supply the ID only on their Notes tab. Never infer it from redId or a name.
    keys = red.profile_notes(state)
    confirmed = set()
    for batch in user.get("notes") or []:
        for row in batch if isinstance(batch, list) else [batch]:
            if not isinstance(row, dict):
                continue
            card = row.get("noteCard") or {}
            key = row.get("id") or row.get("noteId") or card.get("noteId") or card.get("id")
            owner = (card.get("user") or {}).get("userId")
            if owner and owner != uid:
                raise ValueError("author_mismatch")
            if key in keys and owner == uid:
                confirmed.add(key)
    if not basic.get("userId") and (not confirmed or confirmed != set(keys)):
        raise ValueError("author_identity_unverified")
    return basic


def _profile(page, uid):
    if not re.fullmatch(red.NATIVE_ID, uid):
        raise ValueError("author_identity_unverified")
    state = _state(page, f"{red.ORIGIN}/user/profile/{uid}")
    return state, _checked_profile(state, uid)


def _published(state, key):
    for batch in state["user"]["notes"]:
        for row in batch if isinstance(batch, list) else [batch]:
            if not isinstance(row, dict):
                continue
            card = row.get("noteCard") or {}
            if (row.get("id") or row.get("noteId") or card.get("noteId") or card.get("id")) == key:
                return red.publication_time(card.get("time") or row.get("time"))
    return None


def resolve_profile(member: str, url: str) -> dict:
    """Resolve an exact profile or checked note. Never use a shared note as proof of recency."""
    profile = re.fullmatch(
        r"https://www\.xiaohongshu\.com/user/profile/([a-f0-9]{24})(?:/([a-f0-9]{24}))?", url
    )
    shared = re.fullmatch(r"https://www\.xiaohongshu\.com/explore/([a-f0-9]{24})", url)
    if not profile and not shared:
        raise ValueError("author_identity_unverified")
    with _session(member) as page:
        if shared:
            key = shared[1]
            note = _selected_note(_state(page, url), key)
            uid = (note.get("user") or {}).get("userId") or ""
        else:
            uid, key = profile.groups()
        state, basic = _profile(page, uid)
        if key and not shared:
            _detail(page, state, uid, key)
        reason = None
        published = None
        try:
            published = _published(state, red.latest_note(state, uid))
        except ValueError as exc:
            if str(exc) != "latest_unconfirmed":
                raise
            reason = "latest_unconfirmed"
        user = state["user"]["userPageData"]
        followers = next(
            (f.get("count") for f in user.get("interactions", []) if f.get("type") == "fans"), None
        )
        return dict(
            uid=uid,
            note_id=key,
            name=basic.get("nickname"),
            handle=basic.get("redId"),
            bio=basic.get("desc"),
            avatar=basic.get("images"),
            followers=int(followers) if str(followers).isdecimal() else None,
            published=published,
            reason=reason,
        )


def _selected_note(detail, note_id):
    note = (((detail.get("note") or {}).get("noteDetailMap") or {}).get(note_id) or {}).get(
        "note"
    ) or {}
    if not note:
        raise ValueError("page_unavailable")
    if note.get("noteId") != note_id:
        raise ValueError("author_mismatch")
    return note


def _detail(page, state, uid, note_id):
    token = red.profile_notes(state).get(note_id)
    if not token:
        raise ValueError("missing_profile_note_link")
    query = urlencode({"xsec_token": token, "xsec_source": "pc_user"})
    detail = _state(page, f"{red.ORIGIN}/user/profile/{uid}/{note_id}?{query}")
    note = _selected_note(detail, note_id)
    if (note.get("user") or {}).get("userId") != uid:
        raise ValueError("author_mismatch")
    return note


def _latest(page, uid):
    state, _ = _profile(page, uid)
    note_id = red.latest_note(state, uid)
    note = _detail(page, state, uid, note_id)
    entry = red.note_observation(note, note_id)
    if not entry["published_at"]:
        raise ValueError("publication_time_missing")
    if entry["published_at"] != _published(state, note_id):
        raise ValueError("publication_time_mismatch")
    # A single video may have several encodings. Pick one browser-compatible stream.
    if entry["videos"]:
        media = (note.get("video") or {}).get("media") or {}
        streams = media.get("stream") or {}
        compatible = [
            v
            for codec, group in streams.items()
            for v in group or []
            if str(v.get("videoCodec") or codec).lower() in ("h264", "h.264", "avc", "avc1")
        ]
        preferred = red.media_urls(
            [v.get("masterUrl") for v in sorted(compatible, key=lambda s: s.get("height") or 0)]
        )
        entry["videos"] = (preferred or entry["videos"])[:1]
        # The site varies filename and rendition between reads of the same video.
        if re.fullmatch(r"[1-9][0-9]{0,29}", str(media.get("videoId"))):
            entry["video_id"] = str(media["videoId"])
    if entry["has_video_player"] and not entry["videos"]:
        raise ValueError("video_unavailable")
    return red.checkpoint(uid, {note_id: entry})


def main() -> int:
    """Only --login may open a window. Report safe states and never print login details."""
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--login", action="store_true")
    mode.add_argument("--source-id", type=UUID)
    parser.add_argument("--author")
    parser.add_argument("--member", default=os.getenv("DP_BROWSER_LOOKUP_MEMBER", ""))
    args = parser.parse_args()
    try:
        if not args.member:
            raise ValueError("browser_reader_not_configured")
        if args.login:
            print(
                "请在小红书官网完成登录。扫码或站内验证后等页面出现“我”，窗口会自动关闭。",
                flush=True,
            )
        with _session(args.member, interactive=args.login) as page:
            if not args.source_id:
                print(json.dumps({"state": "signed_in"}))
                return 0
            checkpoint = _latest(page, args.author or "")
        process = subprocess.run(
            [
                *helper_command(),
                "collector-store",
                "python",
                "-m",
                "scripts.persist_xiaohongshu_history",
                "--source-id",
                str(args.source_id),
                "--browser-note",
            ],
            cwd=ROOT,
            input=json.dumps(checkpoint).encode(),
            capture_output=True,
            check=False,
            timeout=540,
        )
        result = json.loads(process.stdout)
        print(json.dumps(result))
        return process.returncode
    except (
        ValueError,
        BrowserError,
        KeyError,
        OSError,
        TypeError,
        AttributeError,
        subprocess.TimeoutExpired,
    ) as exc:
        reason = (
            str(exc)
            if type(exc) is ValueError and str(exc).isascii() and str(exc).isidentifier()
            else "browser_unavailable"
        )
        print(json.dumps({"state": reason, "reason": reason}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
