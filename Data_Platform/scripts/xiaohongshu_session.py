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
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from scripts import probe_xiaohongshu_http as red

ROOT = Path(__file__).resolve().parents[1]
USER_MENU = 'a[href*="/user/profile/"]'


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
    if page.locator(
        '.login-container:visible,.login-modal:visible,[id*="captcha"]:visible'
    ).count():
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
                if not interactive and page.locator('[id*="captcha"]:visible').count():
                    raise ValueError("verification_required")
                page.wait_for_timeout(600)
            yield page
        finally:
            context.close()


def _state(page, url):
    response = page.goto(url, wait_until="domcontentloaded")
    if not response or response.status >= 400:
        raise ValueError(
            {429: "rate_limited", 401: "login_required"}.get(
                response.status if response else 0, "access_denied"
            )
        )
    if page.url.split("?")[0].rstrip("/") != url.split("?")[0] or not _signed_in(page):
        raise ValueError("login_required")
    state = red.page_state(page.content())
    if not state or not ("user" in state or "note" in state):
        raise ValueError("page_unavailable")
    return state


def _profile(page, uid):
    if not re.fullmatch(red.NATIVE_ID, uid):
        raise ValueError("author_identity_unverified")
    state = _state(page, f"{red.ORIGIN}/user/profile/{uid}")
    basic = ((state.get("user") or {}).get("userPageData") or {}).get("basicInfo") or {}
    if basic.get("userId") != uid:
        raise ValueError("author_identity_unverified")
    return state, basic


def resolve_profile(member: str, url: str) -> dict:
    """Read one exact profile with a verified local session. Fail on an unresolved author."""
    if not re.fullmatch(r"https://www\.xiaohongshu\.com/user/profile/[a-f0-9]{24}", url):
        raise ValueError("author_identity_unverified")
    uid = url.rsplit("/", 1)[1]
    with _session(member) as page:
        state, basic = _profile(page, uid)
        reason = None
        try:
            red.latest_note(state, uid)
        except ValueError as exc:
            if str(exc) != "latest_unconfirmed":
                raise
            reason = "latest_unconfirmed"
        return dict(
            uid=uid,
            name=basic.get("nickname"),
            handle=basic.get("redId"),
            bio=basic.get("desc"),
            reason=reason,
        )


def _latest(page, uid):
    state, _ = _profile(page, uid)
    note_id = red.latest_note(state, uid)
    token = red.profile_notes(state).get(note_id)
    if not token:
        raise ValueError("missing_profile_note_link")
    query = urlencode({"xsec_token": token, "xsec_source": "pc_user"})
    detail = _state(page, f"{red.ORIGIN}/user/profile/{uid}/{note_id}?{query}")
    note = (((detail.get("note") or {}).get("noteDetailMap") or {}).get(note_id) or {}).get(
        "note"
    ) or {}
    if note.get("noteId") != note_id or (note.get("user") or {}).get("userId") != uid:
        raise ValueError("author_mismatch")
    entry = red.note_observation(note, note_id)
    if not entry["published_at"]:
        raise ValueError("publication_time_missing")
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
                "docker",
                "compose",
                "exec",
                "-T",
                "api",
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
