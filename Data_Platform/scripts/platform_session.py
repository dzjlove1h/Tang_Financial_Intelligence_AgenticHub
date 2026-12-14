"""Official X and Douyin sign-in. Only an explicit local --login can show a window."""

import argparse
import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

SITES = {
    "x": ("X", "https://x.com/home", "https://x.com/i/flow/login"),
    "douyin": ("Douyin", "https://www.douyin.com/", "https://www.douyin.com/"),
}
CHALLENGE = (
    'iframe[src*="captcha"]:visible,[id*="captcha"]:visible,'
    '.verify-container:visible,iframe[src*="challenge"]:visible'
)
X_SWITCH = '[data-testid="SideNav_AccountSwitcher_Button"]:visible'
X_PROFILE = 'a[data-testid="AppTabBar_Profile_Link"]:visible'
DY_SELF = (
    '[data-e2e="top-avatar"] a[href*="/user/"]:visible,'
    'a[data-e2e="top-avatar"][href*="/user/"]:visible,'
    '[data-e2e="top-user-info"] a[href*="/user/"]:visible,'
    'a[data-e2e="nav-user"][href*="/user/"]:visible'
)


class SessionError(ValueError):
    """Expose a fixed diagnostic code only. Never report browser output or profile paths."""


def profile_path(platform: str, member: str) -> Path:
    """Return the private member directory, or raise SessionError for an invalid binding."""
    try:
        org, user = member.split("/")
        identity = f"{UUID(org)}/{UUID(user)}"
        folder = SITES[platform][0]
    except (KeyError, AttributeError, ValueError):
        raise SessionError("browser_reader_not_configured") from None
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
    if not base.is_absolute():
        raise SessionError("browser_reader_not_configured")
    return (
        base / "TangFinancialIntelligence" / folder / hashlib.sha256(identity.encode()).hexdigest()
    )


def _authorized_directory(platform, member):
    if not member or member != os.getenv("DP_BROWSER_LOOKUP_MEMBER"):
        raise SessionError("browser_reader_not_configured")
    return profile_path(platform, member)


def check_page(platform: str, page) -> None:
    """Reject foreign origins, visible challenges or a login wall with a safe SessionError."""
    url = urlsplit(page.url)
    if url.scheme != "https" or url.netloc != urlsplit(SITES[platform][1]).netloc:
        raise SessionError("cross_origin_redirect")
    if (
        page.locator(CHALLENGE).count()
        or url.path.startswith(("/account/access", "/verify"))
        or re.search(r"安全验证|验证码|verify your identity", str(page.title()), re.I)
    ):
        raise SessionError("verification_required")
    if (
        url.path.startswith(("/login", "/i/flow/login"))
        or page.locator(
            '[data-testid="loginButton"]:visible,[data-e2e="top-login-button"]:visible,'
            '.login-mask:visible,[role="dialog"] input[autocomplete="username"]:visible'
        ).count()
    ):
        raise SessionError("login_required")


def _signed_in(platform, page):
    check_page(platform, page)
    if platform == "x":
        if page.locator(X_SWITCH).count() != 1:
            return False
        links = page.locator(X_PROFILE)
        if links.count() != 1:
            return False
        href = links.first.get_attribute("href") or ""
        if href.rstrip("/").split("/")[-1].lower() in {"home", "login", "explore", "settings", "i"}:
            return False
        return bool(re.fullmatch(r"(?:https://x\.com)?/[A-Za-z0-9_]{1,15}", href))
    # Only the site's own navigation counts, never a public creator's profile card.
    for link in page.locator(DY_SELF).all():
        href = link.get_attribute("href") or ""
        if re.fullmatch(
            r"(?:https://www\.douyin\.com)?/user/MS4w[\w-]{8,160}(?:\?.*)?", href, re.ASCII
        ):
            return True
    return False


def _wait_for_member(platform, page, interactive):
    deadline = time.monotonic() + (300 if interactive else 10)
    while not page.is_closed():
        try:
            if _signed_in(platform, page):
                return
        except SessionError as exc:
            if not interactive or str(exc) not in {"verification_required", "login_required"}:
                raise
        if time.monotonic() >= deadline:
            break
        page.wait_for_timeout(500)
    raise SessionError("login_required")


@contextmanager
def _session(platform, member, *, interactive=False):
    path = _authorized_directory(platform, member)
    if not interactive and not (path / "Default").is_dir():
        raise SessionError("login_required")
    try:
        with sync_playwright() as pw:
            context = pw.chromium.launch_persistent_context(
                str(path),
                headless=not interactive,
                accept_downloads=False,
                timezone_id="Asia/Shanghai",
                args=["--mute-audio"],
                timeout=20000,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(20000)
                response = page.goto(
                    SITES[platform][2 if interactive else 1], wait_until="domcontentloaded"
                )
                if not response or response.status >= 400:
                    raise SessionError(
                        "rate_limited" if response and response.status == 429 else "access_denied"
                    )
                _wait_for_member(platform, page, interactive)
                yield page
            finally:
                context.close()
    except BrowserTimeout:
        raise SessionError("network_error") from None
    except BrowserError as exc:
        busy = re.search("ProcessSingleton|profile.*in use|SingletonLock", str(exc), re.I)
        raise SessionError("session_busy" if busy else "browser_unavailable") from None
    except OSError:
        raise SessionError("browser_unavailable") from None


@contextmanager
def reader_page(platform: str, member: str):
    """Yield a verified headless page for one bound member. SessionError stops the read."""
    with _session(platform, member) as page:
        yield page


def main() -> int:
    """Run a local-only status check, background verification or explicit login. Return 0 on success."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--platform", required=True, choices=tuple(SITES))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", action="store_true", help="only check for a local directory")
    mode.add_argument(
        "--check", action="store_true", help="verify through the official site headlessly"
    )
    mode.add_argument(
        "--login", action="store_true", help="open the official site for up to five minutes"
    )
    args = parser.parse_args()
    member = os.getenv("DP_BROWSER_LOOKUP_MEMBER", "")
    try:
        path = _authorized_directory(args.platform, member)
        if args.status:
            state = "profile_present" if (path / "Default").is_dir() else "profile_missing"
        else:
            with _session(args.platform, member, interactive=args.login):
                state = "signed_in"
    except SessionError as exc:
        state = str(exc)
    print(json.dumps({"platform": args.platform, "state": state}))
    return int(state not in ("signed_in", "profile_present", "profile_missing"))


if __name__ == "__main__":
    raise SystemExit(main())
