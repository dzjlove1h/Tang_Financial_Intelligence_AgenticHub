"""Read public Douyin profile cards and their rendered work descriptions."""

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout

if __package__:
    from .douyin_sources import BASE
else:
    from douyin_sources import BASE

WORK_PATH = re.compile(r"/(video|note)/([0-9]{15,20})/?")
POST_LIST = '[data-e2e="user-post-list"]'
CHALLENGE = 'iframe[src*="captcha"]:visible, [id*="captcha"]:visible'


def _check_access(page: Page) -> None:
    parts = urlsplit(page.url)
    if (parts.scheme, parts.netloc) != ("https", "www.douyin.com"):
        raise ValueError("cross_origin_redirect")
    if (
        parts.path.startswith("/verify")
        or re.search("安全验证|验证码", page.title())
        or page.locator(CHALLENGE).count()
    ):
        raise ValueError("verification_required")
    # An optional sign-in button in the navigation bar does not block a public work.
    if parts.path.startswith("/login") or page.locator(".login-mask:visible").count():
        raise ValueError("login_required")


def open_public_page(page: Page, url: str) -> None:
    """Open a canonical author or work page. Raise ValueError on a blocked or failed request."""
    if not re.fullmatch(
        r"https://www\.douyin\.com/(?:user/MS4w[A-Za-z0-9_-]{8,160}|(?:video|note)/[0-9]{15,20})",
        url,
    ):
        raise ValueError("invalid_platform_url")
    try:
        response = page.goto(url, wait_until="domcontentloaded")
    except BrowserError as exc:
        if isinstance(exc, PlaywrightTimeout) or "net::ERR_" in str(exc):
            raise ValueError("network_error") from None
        raise ValueError("page_unavailable") from None
    if not response or response.status != 200:
        raise ValueError(
            {401: "login_required", 403: "access_denied", 429: "rate_limited"}.get(
                response.status if response else 0, "page_unavailable"
            )
        )
    _check_access(page)


def wait_public_element(page: Page, target: Locator, *, visible: bool = False) -> None:
    """Wait for page content and reject late sign-in or verification walls with ValueError."""
    try:
        target.wait_for(state="visible" if visible else "attached")
    except PlaywrightTimeout:
        _check_access(page)
        raise ValueError("page_unavailable") from None
    _check_access(page)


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
    open_public_page(page, url)
    listing = page.locator(POST_LIST).first
    wait_public_element(page, listing)
    seen = set()
    for number in range(1, max_pages + 1):
        # Wait for cards, a terminal message, or a bounded idle interval.
        try:
            page.wait_for_function(
                r"""([sel, old]) => {
                    const list = document.querySelector(sel);
                    return list && (/服务异常|暂时没有作品|还没有作品|没有更多|登录后查看|登录后即可查看|请先登录|安全验证|访问受限/.test(list.innerText)
                      || [...list.querySelectorAll('a[href]')].some(a =>
                        /^\/(video|note)\/\d+\/?$/.test(a.pathname) && !old.includes(a.pathname)));
                }""",
                arg=[POST_LIST, sorted(seen)],
                timeout=7000,
            )
        except PlaywrightTimeout:
            pass
        _check_access(page)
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
        if "安全验证" in label:
            result = "verification_required"
        elif "访问受限" in label:
            result = "access_denied"
        elif re.search("登录后(?:即可)?查看|请先登录", label):
            result = "login_required"
        elif "服务异常" in label:
            result = "list_unavailable"
        elif any(word in label for word in ("没有更多", "暂时没有作品", "还没有作品")):
            result = "list_end_reported"
        elif not candidates:
            result = "no_new_visible_cards"
        elif number == max_pages:
            result = "page_limit"
        else:
            result = "more"
        if result not in ("list_end_reported", "more", "page_limit"):
            candidates = []
        yield candidates, result
        if result != "more":
            break
        listing.locator('a[href*="/video/"], a[href*="/note/"]').last.scroll_into_view_if_needed()
        page.mouse.wheel(0, 850)


def newest_visible(links: list[str], works: list[dict], profile_id: str) -> str:
    """Pick one dated work from the author's visible cards. Raise ValueError on insufficient evidence."""
    visible = dict(work_url(url) for url in links)
    times = {}
    for record in works:
        key = str(record.get("aweme_id"))
        if key not in visible:
            continue
        if (record.get("author") or {}).get("sec_uid") != profile_id:
            raise ValueError("author_mismatch")
        published = record.get("create_time")
        if type(published) is not int or published <= 0 or times.get(key, published) != published:
            raise ValueError("latest_unconfirmed")
        times[key] = published
    if (
        times.keys() != visible.keys()
        or not times
        or list(times.values()).count(max(times.values())) != 1
    ):
        raise ValueError("latest_unconfirmed")
    return visible[max(times, key=times.get)]


def latest_page(page: Page, profile_id: str):
    """Use the first visible Works page and the corresponding normal browser responses only."""
    responses = []

    def observe(response):
        if (
            response.status == 200
            and response.url.split("?", 1)[0] == BASE + "/aweme/v1/web/aweme/post/"
        ):
            responses.append(response)

    page.on("response", observe)
    try:
        links, state = next(profile_pages(page, profile_id, 1))
        if state not in ("page_limit", "list_end_reported"):
            raise ValueError(state)
        works = []
        for response in responses:
            try:
                batch = response.json().get("aweme_list")
                if isinstance(batch, list):
                    works.extend(row for row in batch if isinstance(row, dict))
            except (ValueError, AttributeError, BrowserError):
                continue
        yield [newest_visible(links, works, profile_id)], state
    finally:
        page.remove_listener("response", observe)


def read_work(page: Page, url: str, profile_id: str) -> dict:
    """Read one matched work and author. Raise ValueError on ambiguous attribution."""
    post_id, canonical = work_url(url)
    responses = []

    def observe(response):
        if (
            response.status == 200
            and response.url.split("?", 1)[0] == BASE + "/aweme/v1/web/aweme/detail/"
        ):
            responses.append(response)

    page.on("response", observe)
    try:
        work = read_page(page, canonical, post_id, profile_id)
        for response in responses:
            try:
                detail = response.json().get("aweme_detail") or {}
            except (ValueError, BrowserError):
                continue
            if str(detail.get("aweme_id")) == post_id:
                if (detail.get("author") or {}).get("sec_uid") != profile_id:
                    raise ValueError("author_or_work_mismatch")
                merge_media(work, detail)
        return work
    finally:
        page.remove_listener("response", observe)


def merge_media(work: dict, detail: dict) -> None:
    """Use only media delivered to the public player for this verified author/work."""
    assets = work["assets"]
    video = detail.get("video") or {}
    cover = video.get("origin_cover") or video.get("cover") or {}
    if cover.get("url_list") and not any(a["role"] == "poster" for a in assets):
        assets.append({"role": "poster", "urls": cover["url_list"]})
    images = detail.get("images") or []
    if images:
        photos = [
            dict(role="image", urls=image["url_list"]) for image in images if image.get("url_list")
        ]
        if photos:
            assets[:] = [a for a in assets if a["role"] not in ("video", "image")] + photos
        return
    variants = []
    for field in ("download_addr", "play_addr_h264", "play_addr", "play_addr_265"):
        variants.extend((video.get(field) or {}).get("url_list") or [])
    visible = next((a for a in assets if a["role"] == "video"), None)
    if visible:
        variants.extend(visible["urls"])
    if variants:
        urls = list(
            dict.fromkeys(u for u in variants if isinstance(u, str) and u.startswith("https://"))
        )
        if urls:
            assets[:] = [a for a in assets if a["role"] != "video"]
            assets.append({"role": "video", "urls": urls})


def _open_work(page: Page, canonical: str, post_id: str):
    open_public_page(page, canonical)
    info = page.locator(f'[data-e2e="detail-video-info"][data-e2e-aweme-id="{post_id}"]')
    heading = info.locator("h1")
    wait_public_element(page, heading)
    authors = page.locator('[data-e2e="user-info"] a[href*="/user/"]')
    wait_public_element(page, authors.first)
    by_author = {}
    for item in authors.evaluate_all("(nodes) => nodes.map(a => [a.href, a.textContent.trim()])"):
        href, name = item
        if name:
            by_author[href.split("?", 1)[0]] = name
    if len(by_author) != 1 or work_url(page.url)[0] != post_id:
        raise ValueError("author_or_work_mismatch")
    profile_url, name = next(iter(by_author.items()))
    if not re.fullmatch(r"https://www\.douyin\.com/user/MS4w[A-Za-z0-9_-]{8,156}", profile_url):
        raise ValueError("author_or_work_mismatch")
    return info, heading, profile_url, name


def work_author(page: Page, url: str) -> dict:
    """Identify the displayed work owner. Raise ValueError on conflicting player metadata."""
    post_id, canonical = work_url(url)
    replies = []

    def observe(response):
        if (
            response.status == 200
            and response.url.split("?", 1)[0] == BASE + "/aweme/v1/web/aweme/detail/"
        ):
            replies.append(response)

    page.on("response", observe)
    try:
        _, _, home, name = _open_work(page, canonical, post_id)
        uid = home.rsplit("/", 1)[-1]
        author = {}
        for response in replies:
            try:
                detail = response.json().get("aweme_detail") or {}
            except (ValueError, BrowserError):
                continue
            if str(detail.get("aweme_id")) != post_id:
                continue
            author = detail.get("author") or {}
            if author.get("sec_uid") != uid:
                raise ValueError("author_mismatch")
        return dict(
            uid=uid,
            name=author.get("nickname") or name,
            handle=author.get("unique_id"),
            bio=author.get("signature"),
            followers=author.get("follower_count"),
        )
    finally:
        page.remove_listener("response", observe)


def read_page(page: Page, canonical: str, post_id: str, profile_id: str) -> dict:
    """Read a single exact work. Reject a different author before downloading any assets."""
    info, heading, profile_url, author_name = _open_work(page, canonical, post_id)
    if profile_url != f"{BASE}/user/{profile_id}":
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
    player = page.locator(f'[data-e2e="player-container"].video_{post_id}')
    if "/video/" in canonical:
        try:
            player.locator(
                "video source[src], video[src^='https'], video[src^='blob:']"
            ).first.wait_for(state="attached", timeout=8000)
        except PlaywrightTimeout:
            pass
    media = player.locator("video").evaluate_all(
        """nodes => nodes.map(v => ({
          urls: [v.currentSrc, v.src, ...Array.from(v.querySelectorAll('source'), s => s.src)],
          poster: v.poster
        }))"""
    )
    video_urls = list(
        dict.fromkeys(url for video in media for url in video["urls"] if url.startswith("https://"))
    )
    assets = []
    if video_urls:
        assets.append({"role": "video", "urls": video_urls})
    poster = next((video["poster"] for video in media if video["poster"]), None)
    if not poster:
        cover = page.locator(
            'meta[name="lark:url:video_cover_image_url"],meta[property="lark:url:video_cover_image_url"]'
        )
        if cover.count():
            poster = cover.first.get_attribute("content")
    if poster:
        assets.append({"role": "poster", "urls": [poster]})
    if "/note/" in canonical:
        gallery = player.locator('[data-e2e="note-image"] img, img[data-e2e="note-image"]')
        images = gallery.evaluate_all("(ns) => ns.map(n => n.currentSrc || n.src)")
        assets.extend({"role": "image", "urls": [url]} for url in dict.fromkeys(images) if url)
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
        "author_name": author_name,
        "author_url": profile_url,
        "public_text": caption,
        "published_at": published_at,
        "assets": assets,
    }
