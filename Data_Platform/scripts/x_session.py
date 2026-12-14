"""Use only visible post links as a second check against X's public profile."""

import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as BrowserTimeout

from scripts.platform_session import SessionError, check_page, reader_page

CARDS = 'main article[data-testid="tweet"]'
LINK = re.compile(r"(?:https://x\.com)?/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{14,18})")


def _latest_visible(handle, rows):
    seen = set()
    for row in rows:
        match = LINK.fullmatch(row.get("href") or "")
        if not match:
            raise SessionError("latest_unconfirmed")
        if match[1].casefold() != handle.casefold():
            # Another author's repost card is never evidence for this account.
            continue
        try:
            when = datetime.fromisoformat(row.get("published") or "")
            if when.tzinfo is None:
                raise ValueError
            snowflake_ms = (int(match[2]) >> 22) + 1288834974657
            if abs(when.timestamp() * 1000 - snowflake_ms) > 2000 or when > datetime.now(UTC):
                raise ValueError
        except (TypeError, ValueError, OverflowError, OSError):
            raise SessionError("latest_unconfirmed") from None
        seen.add(int(match[2]))
    if not seen:
        raise SessionError("latest_unconfirmed")
    return str(max(seen))


def visible_latest(member: str, handle: str) -> str:
    """Return one visible ID for cross-checking only. SessionError forbids a public fallback."""
    handle = (handle or "").removeprefix("@")
    if not re.fullmatch("[A-Za-z0-9_]{1,15}", handle):
        raise SessionError("author_identity_unverified")
    with reader_page("x", member) as page:
        reply = page.goto("https://x.com/" + handle, wait_until="domcontentloaded")
        if not reply or reply.status != 200:
            raise SessionError("rate_limited" if reply and reply.status == 429 else "access_denied")
        check_page("x", page)
        cards = page.locator(CARDS)
        try:
            cards.first.wait_for(state="visible", timeout=12000)
        except BrowserTimeout:
            check_page("x", page)
            raise SessionError("latest_unconfirmed") from None
        check_page("x", page)
        if urlsplit(page.url).path.rstrip("/").casefold() != "/" + handle.casefold():
            raise SessionError("author_mismatch")
        # Only the card header carries its own timestamp. Do not pick a quoted post's link.
        rows = cards.evaluate_all("""cards => cards.map(card => {
            const header = card.querySelector('[data-testid="User-Name"]')
            const t = header?.querySelector('a[href*="/status/"] time[datetime]')
            return {href: t?.closest('a')?.getAttribute('href'), published: t?.dateTime}
        })""")
        return _latest_visible(handle, rows)
