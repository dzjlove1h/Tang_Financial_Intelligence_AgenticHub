"""Normalize articles from named WeChat RSS channels and their public archives."""

import json
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from scripts.wechat_media import article_media

CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"
MEDIA_VERSION = 2


class ArticleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = True
        elif tag in {"br", "p", "div", "section", "li", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = False
        elif tag in {"p", "div", "section", "li"}:
            self.parts.append("\n")


def plain(html: str) -> str:
    parser = ArticleText()
    parser.feed(html)
    parser.close()
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())


def article_id(url: str) -> str | None:
    link = urlsplit(url)
    if link.scheme not in {"http", "https"} or link.netloc != "mp.weixin.qq.com":
        return None
    if re.fullmatch(r"/s/[A-Za-z0-9_-]+", link.path):
        return link.path[3:]
    if link.path == "/s":
        values = parse_qs(link.query)
        biz, mid, idx = (values.get(key, [""])[0] for key in ("__biz", "mid", "idx"))
        if re.fullmatch(r"[A-Za-z0-9+/=_-]+", biz) and mid.isdigit() and idx.isdigit():
            return f"{biz}:{mid}:{idx}"
    return None


def checked_assets(account: str, key: str, observations: dict) -> tuple[bool, list[dict]]:
    """Return current article attachments, raising ValueError for a mismatched identity."""
    assets = {}
    checked = False
    if not observations:
        raise ValueError("article_identity_mismatch")
    for obs in observations.values():
        if (
            obs["account"] != account
            or article_id(obs["article_url"]) != key
            or obs["article_id"] != key
        ):
            raise ValueError("article_identity_mismatch")
        if obs.get("media_version") == MEDIA_VERSION:
            checked = True
            for a in obs.get("assets", []):
                assets[(a["role"], a["url"], a["marker"])] = a
    return checked, [assets[k] for k in sorted(assets)]


def normalize(name, url, title, body, summary, published, attachments=()):
    key = article_id(url)
    if not key or not title.strip():
        return None
    return {
        "article_id": key,
        "account": name,
        "article_url": url,
        "title": plain(title),
        "public_text": plain(body),
        "summary": plain(summary),
        "assets": article_media(body, summary, attachments),
        "media_version": MEDIA_VERSION,
        "published_at": published,
    }


def check_name(title, name):
    if title.removeprefix("微信公众号-").strip() != name:
        raise ValueError("account_mismatch")


def rss_articles(xml: str, name: str) -> list:
    channel = ET.fromstring(xml).find("channel")
    if channel is None:
        raise ValueError("invalid_rss_channel")
    channel_title = channel.findtext("title", "")
    legacy_index = channel_title.endswith(" | wechat-feeds")
    check_name(channel_title.removesuffix(" | wechat-feeds"), name)
    articles = []
    for item in channel.findall("item"):
        date = item.findtext("pubDate")
        attachments = []
        for element in item.iter():
            tag = element.tag.rsplit("}", 1)[-1]
            url = element.get("url", "")
            mime = element.get("type") or element.get("medium", "")
            if tag == "thumbnail":
                attachments.append(("cover", url))
            elif tag in {"enclosure", "content"} and mime.startswith(("image", "video")):
                attachments.append(("video" if mime.startswith("video") else "image", url))
        title = item.findtext("title", "")
        body = item.findtext(CONTENT, "")
        if legacy_index and plain(body).strip() == plain(title).strip():
            body = ""
        articles.append(
            normalize(
                name,
                item.findtext("link", ""),
                title,
                body,
                item.findtext("description", ""),
                parsedate_to_datetime(date).astimezone(UTC).isoformat() if date else None,
                attachments,
            )
        )
    return articles


def archive_page(raw: str, name: str, feed: str) -> tuple:
    page = json.loads(raw)
    if page.get("id") != "feed/" + feed or not isinstance(page.get("items"), list):
        raise ValueError("invalid_archive_stream")
    articles, times = [], []
    for item in page["items"]:
        origin = item.get("origin") or {}
        if origin.get("streamId") != page["id"]:
            raise ValueError("archive_stream_mismatch")
        check_name(origin.get("title", ""), name)
        stamp = item["published"]
        times.append(stamp)
        links = [item.get("originId"), item.get("canonicalUrl")]
        links.extend(row.get("href") for row in item.get("alternate", []))
        body = (item.get("content") or {}).get("content", "")
        if urlsplit(feed).hostname == "feedmaker.kindle4rss.com":
            # This archive puts a search result in alternate, and labels its
            # original article in a separate footer link. Ignore inline citations.
            originals = re.findall(r'<a href="([^"]+)"[^>]*>原文</a>', body)
            if len(set(originals)) == 1:
                links.append(unescape(originals[0]))
        url = next((link for link in links if link and article_id(link)), "")
        attachments = [("cover", (item.get("visual") or {}).get("url", ""))]
        for enc in item.get("enclosure") or []:
            mime = enc.get("type", "")
            if mime.startswith(("image/", "video/")):
                attachments.append(
                    ("video" if mime.startswith("video") else "image", enc.get("href", ""))
                )
        articles.append(
            normalize(
                name,
                url,
                item.get("title", ""),
                body,
                (item.get("summary") or {}).get("content", ""),
                datetime.fromtimestamp(stamp / 1000, UTC).isoformat(),
                attachments,
            )
        )
    return articles, times, page.get("continuation")
