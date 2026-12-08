"""Read public Douyin profile cards and their rendered work descriptions."""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout

BASE = "https://www.douyin.com"
PROFILE_ID = re.compile(r"MS4w[A-Za-z0-9_-]{8,160}")
WORK_PATH = re.compile(r"/(video|note)/([0-9]{15,20})/?")
POST_LIST = '[data-e2e="user-post-list"]'


def work_url(url: str) -> tuple[str, str]:
    """Return the work ID and canonical public URL or raise ValueError."""
    parts = urlsplit(url)
    match = WORK_PATH.fullmatch(parts.path)
    if parts.scheme != "https" or parts.netloc != "www.douyin.com" or not match:
        raise ValueError("invalid_work_url")
    return match[2], BASE + parts.path.rstrip("/")


def profile_pages(page: Page, profile_id: str, max_pages: int):
    """Yield candidate URLs and stop reasons from the author's Works tab only."""
    url = f"{BASE}/user/{profile_id}"
    page.goto(url, wait_until="domcontentloaded")
    listing = page.locator(POST_LIST).first
    listing.wait_for(state="attached")
    seen = set()
    for number in range(1, max_pages + 1):
        # Wait for cards, a terminal message, or a bounded idle interval.
        try:
            page.wait_for_function(
                r"""([sel, old]) => {
                    const list = document.querySelector(sel);
                    return list && (/服务异常|暂时没有作品|还没有作品|没有更多/.test(list.innerText)
                      || [...list.querySelectorAll('a[href]')].some(a =>
                        /^\/(video|note)\/\d+\/?$/.test(a.pathname) && !old.includes(a.pathname)));
                }""",
                arg=[POST_LIST, sorted(seen)],
                timeout=7000,
            )
        except PlaywrightTimeout:
            pass
        if page.url.split("?", 1)[0].rstrip("/") != url:
            raise ValueError("profile_redirected")
        links = listing.locator("a[href]").evaluate_all("(nodes) => nodes.map(a => a.href)")
        candidates = []
        for link in links:
            try:
                _, canonical = work_url(link)
            except ValueError:
                continue
            path = urlsplit(canonical).path
            if path not in seen:
                seen.add(path)
                candidates.append(canonical)
        label = listing.inner_text()
        if "服务异常" in label:
            result = "list_unavailable"
        elif any(word in label for word in ("没有更多", "暂时没有作品", "还没有作品")):
            result = "list_end_reported"
        elif not candidates:
            result = "no_new_visible_cards"
        elif number == max_pages:
            result = "page_limit"
        else:
            result = "more"
        yield candidates, result
        if result != "more":
            break
        listing.locator('a[href*="/video/"], a[href*="/note/"]').last.scroll_into_view_if_needed()
        page.mouse.wheel(0, 850)


def read_work(page: Page, url: str, profile_id: str) -> dict:
    """Read one matched work and author. Raise ValueError on ambiguous attribution."""
    post_id, canonical = work_url(url)
    page.goto(canonical, wait_until="domcontentloaded")
    info = page.locator(f'[data-e2e="detail-video-info"][data-e2e-aweme-id="{post_id}"]')
    heading = info.locator("h1")
    heading.wait_for(state="attached")
    authors = page.locator('[data-e2e="user-info"] a[href*="/user/"]')
    authors.first.wait_for(state="attached")
    by_author = {}
    for item in authors.evaluate_all("(nodes) => nodes.map(a => [a.href, a.textContent.trim()])"):
        href, name = item
        if name:
            by_author[href.split("?", 1)[0]] = name
    profile_url = f"{BASE}/user/{profile_id}"
    if set(by_author) != {profile_url} or work_url(page.url)[0] != post_id:
        raise ValueError("author_or_work_mismatch")
    caption = heading.evaluate(
        """node => {
            const copy = node.cloneNode(true);
            for (const image of copy.querySelectorAll('img')) image.replaceWith(image.alt || '');
            for (const br of copy.querySelectorAll('br')) br.replaceWith('\\n');
            return copy.textContent.trim();
        }"""
    )
    if not caption:
        raise ValueError("missing_caption")
    published_at = None
    stamp = info.locator('[data-e2e="detail-video-publish-time"]')
    if stamp.count():
        match = re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", stamp.first.inner_text())
        if match:
            published_at = (
                datetime.fromisoformat(match[0])
                .replace(tzinfo=timezone(timedelta(hours=8)))
                .isoformat()
            )
    return {
        "post_id": post_id,
        "post_url": canonical,
        "author_name": by_author[profile_url],
        "author_url": profile_url,
        "public_text": caption,
        "published_at": published_at,
    }
