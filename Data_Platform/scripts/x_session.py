"""Read public X People results and verify visible post links against the public profile."""

import re
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit

from playwright.sync_api import TimeoutError as BrowserTimeout

from scripts.platform_session import SessionError, check_page, reader_page

CARDS = 'main article[data-testid="tweet"]'
PRIMARY = 'main [data-testid="primaryColumn"]'
USER_CELLS = PRIMARY + ' [data-testid="UserCell"]:visible'
LINK = re.compile(r"(?:https://x\.com)?/([A-Za-z0-9_]{1,15})/status/([1-9][0-9]{14,18})")


def _people_location(url, term):
    parts = urlsplit(url)
    params = parse_qs(parts.query)
    return (
        (parts.scheme, parts.netloc, parts.path) == ("https", "x.com", "/search")
        and params.get("f") == ["user"]
        and params.get("q") == [term]
    )


def _people(rows):
    result = {}
    handles = {}
    for row in rows[:10]:
        handle = row.get("handle") or ""
        uid = row.get("uid") or ""
        name = str(row.get("name") or "").strip()
        if not (
            re.fullmatch("[A-Za-z0-9_]{1,15}", handle)
            and re.fullmatch("[1-9][0-9]{0,19}", uid)
            and 0 < len(name) <= 250
            and (row.get("path") or "").casefold() == "/" + handle.casefold()
        ):
            continue
        key = handle.casefold()
        if handles.setdefault(key, uid) != uid or (
            uid in result and result[uid]["handle"].casefold() != key
        ):
            raise SessionError("author_mismatch")
        result.setdefault(
            uid,
            dict(
                uid=uid,
                handle=handle,
                name=name,
                bio=str(row.get("bio") or "")[:360],
                avatar=str(row.get("avatar") or "")[:500],
            ),
        )
    if not result:
        raise SessionError("search_unconfirmed")
    return list(result.values())


def search_accounts(member: str, term: str) -> list[dict]:
    """Read visible public People results for one term. SessionError rejects uncertain evidence."""
    if not 1 <= len(term) <= 64 or not term.isprintable() or re.search(r"[/\\?#=&:%@]", term):
        raise SessionError("invalid_search_term")
    with reader_page("x", member) as page:
        response = page.goto(
            "https://x.com/search?" + urlencode({"q": term, "f": "user"}),
            wait_until="domcontentloaded",
        )
        if not response or response.status != 200:
            raise SessionError(
                "rate_limited" if response and response.status == 429 else "access_denied"
            )
        check_page("x", page)
        cards = page.locator(USER_CELLS)
        try:
            cards.first.wait_for(state="visible", timeout=15000)
        except BrowserTimeout:
            check_page("x", page)
            raise SessionError("search_unconfirmed") from None
        check_page("x", page)
        tab = page.locator(PRIMARY + ' [role="tab"][aria-selected="true"]:visible')
        box = page.locator('main [data-testid="SearchBox_Search_Input"]:visible')
        if (
            not _people_location(page.url, term)
            or tab.count() != 1
            or not _people_location(tab.first.evaluate("a=>a.href") or "", term)
            or box.count() != 1
            or box.first.input_value() != term
        ):
            raise SessionError("search_unconfirmed")
        # Read identifiers only. Do not click social controls or retain personal follow state.
        rows = cards.evaluate_all(r"""cards=>cards.slice(0,10).map(c=>{
            const lines=c.innerText.split('\n').map(s=>s.trim()).filter(Boolean)
            const i=lines.findIndex(s=>/^@[A-Za-z0-9_]{1,15}$/.test(s))
            if(i<1) return {}
            const handle=lines[i].slice(1)
            const path=[...c.querySelectorAll('a[href]')].find(a=>a.origin==='https://x.com' &&
               a.pathname.toLowerCase()==='/'+handle.toLowerCase())?.pathname
            const ids=[...new Set([...c.querySelectorAll('[data-testid]')].map(e=>
                e.getAttribute('data-testid').match(/^(\d{1,20})-(?:un)?follow$/)?.[1]).filter(Boolean))]
            const avatar=c.querySelector('img[src^="https://pbs.twimg.com/profile_images/"]')?.src
            const bio=lines.slice(i+1).filter(s=>!/^(?:Follow|Following|Follows you|关注|已关注|关注了你)$/i.test(s)).join(' ')
            return {uid:ids.length===1?ids[0]:null,handle,path,name:lines[i-1],avatar,bio}
        })""")
        if not _people_location(page.url, term):
            raise SessionError("search_unconfirmed")
        return _people(rows)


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
