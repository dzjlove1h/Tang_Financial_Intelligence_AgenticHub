"""Read public WeChat article links and extract their body and attachments."""

from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from scripts.wechat_articles import article_id, plain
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
    page = PublicArticle()
    page.feed(html)
    page.close()
    if not page.complete:
        raise ValueError("article_body_missing")
    if page.publisher and " ".join(page.publisher.split()) != " ".join(account.split()):
        raise ValueError("article_publisher_mismatch")
    body = "".join(page.body)
    assets = article_media(body, "", [("cover", page.cover)])
    text = plain(body)
    if not text and not assets:
        raise ValueError("article_body_missing")
    if len(text) > 2_000_000:
        raise ValueError("article_body_too_large")
    return text, assets


def fetch_detail(article: dict) -> dict:
    """Enrich from the original WeChat page, or retain the local export with a detail error."""
    url = article["article_url"]
    if urlsplit(url).scheme != "https" or article_id(url) != article["article_id"]:
        raise ValueError("canonical_article_link_required")
    try:
        # Only fetch the canonical link. PublicIndex applies site rules and bounds reads.
        text, assets = parse_article(INDEX.fetch(url), article["account"])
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
        "assets": assets,
        "media_status": "extracted",
        "detail_source": "original_page",
    }
