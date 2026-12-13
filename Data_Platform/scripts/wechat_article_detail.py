"""Read public WeChat article links and extract their body and attachments."""

import re
from datetime import UTC, datetime
from html import unescape
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from xml.sax.saxutils import escape

from scripts.wechat_articles import article_id
from scripts.wechat_layout import reading_layout
from scripts.wechat_media import article_media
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
        self.publisher = ""
        self.publisher_tag = None
        self.cover = ""

    def handle_starttag(self, tag, attrs):
        props = dict(attrs)
        if not self.complete and tag == "div" and props.get("id") == "js_content":
            self.depth = 1
        elif self.depth:
            self.depth += tag == "div"
            self.body.append(self.get_starttag_text())
        elif props.get("id") == "js_name":
            self.publisher = ""
            self.publisher_tag = tag
        elif tag == "meta":
            if props.get("property") == "og:image":
                self.cover = props.get("content") or ""
            if props.get("property") == "og:article:author" and not self.publisher:
                self.publisher = props.get("content") or ""

    def handle_endtag(self, tag):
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
        elif self.publisher_tag:
            self.publisher += data


def parse_article(html: str, account: str) -> tuple[str, list[dict]]:
    """Extract text and media only from the verified article body."""
    text, assets, _ = _parts(html, account)
    return text, assets


def _parts(
    html: str, account: str, *, require_publisher: bool = False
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
    body = "".join(page.body)
    assets = article_media(body, "", [("cover", page.cover)])
    text, layout = reading_layout(body)
    if not text and not assets:
        raise ValueError("article_body_missing")
    if len(text) > 2_000_000:
        raise ValueError("article_body_too_large")
    return text, assets, layout


def _variable(page: str, key: str) -> str:
    match = re.search(r"^\s*var " + key + r'\s*=\s*"([^"]*)";', page, re.M)
    return unescape(match[1]).strip() if match else ""


def _identity(url: str) -> tuple:
    return article_id(url), dict(parse_qsl(urlsplit(url).query)).get("sn")


def verified_detail(article: dict, page: str) -> dict:
    """Accept a first-party export only if the article, title and publisher agree."""
    if not isinstance(page, str) or not page or len(page.encode()) > 8_000_000:
        raise ValueError("article_page_invalid")
    match = re.search(
        r'<h[1-6]\b[^>]*\bid=["\']activity-name["\'][^>]*>(.*?)</h[1-6]>', page, re.S | re.I
    )
    title = unescape(re.sub(r"<[^>]*>", "", match[1])).strip() if match else ""
    if not title or "".join(title.split()) != "".join(article["title"].split()):
        raise ValueError("article_title_mismatch")
    if _identity(_variable(page, "msg_link")) != _identity(article["article_url"]):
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
    text, assets, layout = _parts(page, article["account"], require_publisher=True)
    if not text and not any(a["role"] in {"image", "video", "player"} for a in assets):
        raise ValueError("article_body_missing")
    return {
        **article,
        "public_text": text,
        "assets": assets,
        "collector_account_id": account_id,
        "published_at": published.isoformat(),
        "published_precision": "minute",
        "reading_layout": layout,
        "detail_source": "wechat_public_page",
        "media_status": "extracted",
    }


def fetch_detail(article: dict) -> dict:
    """Enrich from the original WeChat page, or retain the local export with a detail error."""
    url = article["article_url"]
    if urlsplit(url).scheme != "https" or article_id(url) != article["article_id"]:
        raise ValueError("canonical_article_link_required")
    try:
        # Only fetch the canonical link. PublicIndex applies site rules and bounds reads.
        text, assets, layout = _parts(INDEX.fetch(url), article["account"])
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
