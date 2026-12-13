"""Read attributed public reprints that explicitly link to the original WeChat article."""

import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urlsplit

from scripts.wechat_articles import article_id, normalize, plain


class BodyRegion(HTMLParser):
    """Capture one article region, excluding the surrounding navigation and related stories."""

    def __init__(self, attr: str, value: str):
        super().__init__(convert_charrefs=False)
        self.attr, self.value = attr, value
        self.depth = 0
        self.parts = []
        self.complete = False

    def handle_starttag(self, tag, attrs):
        if self.complete:
            return
        if self.depth:
            self.parts.append(self.get_starttag_text())
            self.depth += tag == "div"
        elif tag == "div" and dict(attrs).get(self.attr) == self.value:
            self.depth = 1

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= tag == "div"
            if self.depth:
                self.parts.append(f"</{tag}>")
            else:
                self.complete = True

    def handle_data(self, data):
        if self.depth:
            self.parts.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")


def reprint_article(page: str, url: str, name: str) -> dict:
    """Return an attributed reprint or raise ValueError on ambiguous attribution or missing text."""
    host = urlsplit(url).netloc
    titles = list(re.finditer(r"<h1\b[^>]*>(.*?)</h1>", page, re.S | re.I))
    if len(titles) != 1:
        raise ValueError("ambiguous_reprint_title")
    after = page[titles[0].end() :]
    if host == "www.meltoday.com":
        region = BodyRegion("id", "news-content")
        header = after.split('id="news-content"', 1)[0]
        credits = re.findall(
            r'来源[：:]\s*<a\s+href="([^"]+)"[^>]*>\s*([^<>]*?)\s+原文链接\s*</a>', header, re.S
        )
    elif host == "gptnb.com":
        region = BodyRegion("class", "content")
        lead = re.match(
            r'\s*<div class="content">\s*<p>文章来源[：:]\s*([^<>]+?)\s*<br\s*/?>\s*原文链接[：:]\s*<a\b[^>]*?href="([^"]+)"',
            after,
            re.S,
        )
        credits = [(lead[2], lead[1])] if lead else []
    elif host == "lingyuok.com":
        region = BodyRegion("class", "panel-body single mt-2")
        region.feed(after)
        region.close()
        lead = re.match(
            r"\s*<blockquote>\s*<p>文章来源[：:]([^<>]+)</p>.*?</blockquote>\s*<blockquote>\s*<p>原文链接[：:](https?://[^\s<>]+)</p>\s*</blockquote>",
            "".join(region.parts),
            re.S,
        )
        credits = [(lead[2], lead[1])] if lead else []
    else:
        raise ValueError("unsupported_reprint_site")
    if len(credits) != 1 or unescape(credits[0][1]).strip() != name:
        raise ValueError("reprint_account_mismatch")
    original = unescape(credits[0][0])
    if not article_id(original):
        raise ValueError("missing_wechat_original")
    if host != "lingyuok.com":
        region.feed(after)
        region.close()
    body = "".join(region.parts)
    if host == "gptnb.com":
        body = body.partition("</p>")[2]
        body = re.sub(r"<hr\s*/?>\s*<hr\s*/?>\s*<p>感谢阅读！如果您对AI.*$", "", body, flags=re.S)
    elif host == "lingyuok.com":
        body = body[lead.end() :]
    if not region.complete or not plain(body).strip():
        raise ValueError("missing_reprint_body")
    row = normalize(name, original, titles[0][1], body, "", None)
    if not row:
        raise ValueError("invalid_reprint_article")
    return {**row, "text_provenance": "attributed_reprint", "reprint_url": url}
