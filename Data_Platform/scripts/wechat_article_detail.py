"""Read public WeChat article links and extract their body and attachments."""

import re
from datetime import UTC, datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from xml.sax.saxutils import escape

from scripts.wechat_articles import article_id
from scripts.wechat_layout import ReadingParser, asset_reference
from scripts.wechat_media import ArticleMedia, public_url, video_metadata
from scripts.wechat_picture_layout import complete_pictures
from scripts.wechat_preview import align_preview
from scripts.wechat_response import pack_response, public_link, validate_page
from scripts.x_public_io import PublicIndex

ORIGIN = "https://mp.weixin.qq.com"
INDEX = PublicIndex(ORIGIN)


class PublicArticle(HTMLParser):
    """Capture body HTML and cover metadata while ignoring unrelated page media."""

    def __init__(self):
        super().__init__()
        self.body = []
        self.depth = 0
        self.complete = False
        self.preview = False
        self.publisher = ""
        self.publisher_tag = None
        self.cover = ""
        self.inline_script = False
        self.picture_scripts = []

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if (
            not self.depth
            and not self.complete
            and tag == "div"
            and props.get("id") == "js_content"
        ):
            self.depth = 1
        elif self.depth:
            self.depth += tag == "div"
            self.body.append(self.get_starttag_text())
        elif tag == "script":
            self.inline_script = "src" not in props
        elif (
            self.complete
            and tag == "a"
            and "anticrawler_goto_link" in (props.get("class") or "").split()
        ):
            # A real link in the page footer, not the name in a script or a
            # guess based on article length. The body above is a preview.
            self.preview = True
        elif props.get("id") == "js_name":
            self.publisher = ""
            self.publisher_tag = tag
        elif tag == "meta":
            if (props.get("property") or props.get("name")) == "og:image":
                self.cover = props.get("content") or ""
            if props.get("property") == "og:article:author" and not self.publisher:
                self.publisher = props.get("content") or ""

    def handle_endtag(self, tag):
        if tag == "script":
            self.inline_script = False
        if self.depth:
            self.depth -= tag == "div"
            if self.depth:
                self.body.append(f"</{tag}>")
            else:
                self.complete = True
        if tag == self.publisher_tag:
            self.publisher_tag = None

    def handle_data(self, data):
        if self.depth:
            self.body.append(escape(data))
        elif (
            self.inline_script and "window.cgiDataNew" in data and "picture_page_info_list" in data
        ):
            self.picture_scripts.append(data)
        elif self.publisher_tag:
            self.publisher += data


def parse_article(html: str, account: str) -> tuple[str, list[dict]]:
    """Extract text and media only from the verified article body."""
    text, assets, _ = _parts(html, account)
    return text, assets


def _parts(
    html: str, account: str, *, require_publisher: bool = False, picture_scripts: list | None = None
) -> tuple[str, list[dict], dict]:
    page = PublicArticle()
    page.feed(html)
    page.close()
    if not page.complete:
        raise ValueError("article_body_missing")
    if (require_publisher or page.publisher) and " ".join(page.publisher.split()) != " ".join(
        account.split()
    ):
        raise ValueError("article_publisher_mismatch")
    parser = ReadingParser(video_metadata(html))
    parser.feed("".join(page.body))
    parser.close()
    text, layout = parser.result()
    # The scoped body is authoritative. A signed preview can also supply
    # a separate picture list for reconciliation after the text is aligned.
    covers = ArticleMedia()
    original = public_url(_variable(html, "msg_cdn_url"))
    share = public_url(page.cover)
    if original:
        covers.add("cover", original, cover_source="original")
    if share and share != original:
        covers.add("cover", share, cover_source="share")
    assets = [*parser.assets.values(), *covers.assets.values()]
    layout["counts"].update(original_cover=bool(original), share_cover=bool(share))
    if page.preview:
        layout["coverage"] = "preview"
        if picture_scripts is not None:
            picture_scripts.extend(page.picture_scripts)
    if not text and not assets:
        raise ValueError("article_body_missing")
    if len(text) > 2_000_000:
        raise ValueError("article_body_too_large")
    return text, assets, layout


def _variable(page: str, key: str) -> str:
    match = re.search(
        r"""^[ \t]*var\s+""" + re.escape(key) + r"""\s*=\s*(['"])([^\r\n]*?)\1\s*(?:;|\|\|)""",
        page,
        re.M,
    )
    return unescape(match[2].replace(r"\x26", "&").replace(r"\/", "/")).strip() if match else ""


def _identity(url: str) -> tuple:
    return article_id(url), dict(parse_qsl(urlsplit(url).query)).get("sn")


def _matches(page: str, url: str, canonical: str) -> bool:
    if _identity(url) == _identity(canonical):
        return True
    # WeChat often publishes a short msg_link even for a request made with
    # a signed long URL. Require all four independent public fields to agree.
    if not urlsplit(canonical).path.startswith("/s/") or urlsplit(url).path != "/s":
        return False
    query = dict(parse_qsl(urlsplit(url).query))
    return all(
        query.get(name) == _variable(page, name.lstrip("_"))
        for name in ("__biz", "mid", "idx", "sn")
    )


def page_title(page: str) -> str:
    """Return the heading as text, or an empty string for an unidentified page."""
    match = re.search(
        r'<h[1-6]\b[^>]*\bid=["\']activity-name["\'][^>]*>(.*?)</h[1-6]>', page, re.S | re.I
    )
    return unescape(re.sub(r"<[^>]*>", "", match[1])).strip() if match else ""


def identify_page(article: dict, page: str) -> dict:
    """Verify the signed article identity before archiving. Raise ValueError on disagreement."""
    validate_page(page, complete=False)
    title = page_title(page)
    if not title or "".join(title.split()) != "".join(article["title"].split()):
        raise ValueError("article_title_mismatch")
    validate_page(page)
    url = public_link(article["article_url"])
    try:
        canonical = public_link(_variable(page, "msg_link"))
    except ValueError as exc:
        raise ValueError("article_identity_mismatch") from exc
    if not _matches(page, url, canonical) or article_id(url) != article["article_id"]:
        raise ValueError("article_identity_mismatch")
    account_id = _variable(page, "user_name")
    if not account_id or (
        article.get("collector_account_id") and account_id != article["collector_account_id"]
    ):
        raise ValueError("article_publisher_mismatch")
    stamp = _variable(page, "ct")
    if not stamp.isdigit() or len(stamp) > 10:
        raise ValueError("article_publication_missing")
    published = datetime.fromtimestamp(int(stamp), UTC)
    if article.get("published_at") and article.get("published_precision") == "minute":
        if (
            int(datetime.fromisoformat(article["published_at"]).timestamp()) // 60
            != int(stamp) // 60
        ):
            raise ValueError("article_publication_mismatch")
    if article.get("published_at") and article.get("published_precision") == "day":
        china = timezone(timedelta(hours=8))
        if (
            datetime.fromisoformat(article["published_at"]).astimezone(china).date()
            != published.astimezone(china).date()
        ):
            raise ValueError("article_publication_mismatch")
    return {
        **article,
        "collector_account_id": account_id,
        "published_at": published.isoformat(),
        "published_precision": "minute",
    }


def structure_page(article: dict, page: str, response: dict) -> dict:
    """Parse an identified first-party document. Invalid or unresolved bodies raise ValueError."""
    scripts = []
    text, assets, layout = _parts(
        page, article["account"], require_publisher=True, picture_scripts=scripts
    )
    if layout["counts"]["missing_source"] and not layout["counts"]["image_slots"]:
        raise ValueError("article_media_unresolved")
    if not text and not any(a["role"] in {"image", "video", "player"} for a in assets):
        raise ValueError("article_body_missing")
    preview = layout.get("coverage") == "preview"
    if preview:
        text, layout = align_preview(text, layout, article.get("public_text") or "")
        if scripts:
            complete_pictures(scripts, article, text, assets, layout)
    # Display size hints belong to the media object. They must not change the
    # edition identity or detach existing inline references during media repair.
    sizes = {asset_reference(a): a.pop("css_size") for a in assets if "css_size" in a}
    hints = {asset_reference(a): a.pop("display_hint") for a in assets if "display_hint" in a}
    return {
        **article,
        "public_text": text,
        "assets": assets,
        "reading_layout": layout,
        **({"css_sizes": sizes} if sizes else {}),
        **({"image_hints": hints} if hints else {}),
        "detail_source": "wechat_public_preview" if preview else "wechat_public_page",
        "media_status": "detail_unavailable" if preview else "extracted",
        **({"detail_error": "article_preview_only"} if preview else {}),
        "web_response": response,
    }


def verified_detail(article: dict, page: str, *, source: str = "http") -> dict:
    """Validate, capture and structure a public page. Raise ValueError on disagreement."""
    identified = identify_page(article, page)
    return structure_page(
        identified, page, pack_response(page, article["article_url"], source=source)
    )


def fetch_detail(article: dict) -> dict:
    """Enrich from the original WeChat page, or retain the local export with a detail error."""
    url = article["article_url"]
    if urlsplit(url).scheme != "https" or article_id(url) != article["article_id"]:
        raise ValueError("canonical_article_link_required")
    try:
        # Only fetch the canonical link. PublicIndex applies site rules and bounds reads.
        page = INDEX.fetch(url)
        if re.search(r"<html\b", page, re.I) or page_title(page):
            return verified_detail(article, page)
        # Legacy fragments have no signature, so never treat them as replayable pages.
        validate_page(page)
        text, assets, layout = _parts(page, article["account"])
    except (OSError, ValueError) as error:
        reason = f"http_{error.code}" if isinstance(error, HTTPError) else str(error)
        return {
            **article,
            "media_status": "detail_unavailable",
            "detail_error": reason
            if reason.isascii() and reason.replace("_", "").isalnum()
            else type(error).__name__,
        }
    return {
        **article,
        "public_text": article["public_text"] or text,
        **(
            {"reading_layout": layout}
            if not article["public_text"] or article["public_text"] == text
            else {}
        ),
        "assets": assets,
        "media_status": "extracted",
        "detail_source": "original_page",
    }
