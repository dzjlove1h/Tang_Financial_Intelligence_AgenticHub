"""Extract attachment references from the primary card on a public Sotwe post page."""

import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

BASE = "https://www.sotwe.com/tweet/"


def cdn_url(value, hosts, prefix="/"):
    link = urlsplit(value or "")
    if link.scheme == "https" and link.netloc in hosts and link.path.startswith(prefix):
        return value
    return None


class PostMediaPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = None
        self.author = None
        self.started = False
        self.depth = 0
        self.carousel = 0
        self.excluded = 0
        self.video = None
        self.assets = []
        self.text_depth = 0
        self.body_depth = 0
        self.text_parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "link" and "canonical" in (attrs.get("rel") or "").split():
            self.canonical = attrs.get("href")
        if tag == "div":
            if not self.started and "tweet-card" in classes:
                self.started = True
                self.depth = 1
            elif self.depth:
                self.depth += 1
                if not self.excluded and any(
                    "quot" in name or name == "tweet-card" for name in classes
                ):
                    self.excluded = self.depth
                if not self.carousel and "media-carousel" in classes:
                    self.carousel = self.depth
                if not self.excluded and "tweet-text" in classes:
                    self.body_depth = self.depth
                if self.body_depth and not self.excluded and "dynamic-link-content" in classes:
                    self.text_depth = self.depth
        if not self.depth or self.excluded:
            return
        if tag == "br" and self.text_depth:
            self.text_parts.append("\n")
        if tag == "a" and not self.author:
            match = re.fullmatch(r"/([A-Za-z0-9_]{1,15})", attrs.get("href") or "")
            if match:
                self.author = match[1]
        if not self.carousel:
            return
        if tag == "img":
            url = cdn_url(attrs.get("src"), {"pbs.twimg.com"}, "/media/")
            if url:
                self.add({"kind": "image", "url": url})
        if tag == "video":
            self.video = {"kind": "video", "variants": []}
            poster = cdn_url(attrs.get("poster"), {"pbs.twimg.com"})
            if poster:
                self.video["poster_url"] = poster
        if tag in ("video", "source") and self.video is not None:
            url = cdn_url(attrs.get("src"), {"video.twimg.com", "video-s.twimg.com"})
            if url and url not in self.video["variants"]:
                self.video["variants"].append(url)

    def add(self, asset):
        if asset not in self.assets:
            self.assets.append(asset)

    def handle_data(self, data):
        if self.text_depth and not self.excluded:
            self.text_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "video" and self.video is not None:
            self.add(self.video)
            self.video = None
        if tag == "div" and self.depth:
            if self.text_depth == self.depth:
                self.text_depth = 0
            if self.body_depth == self.depth:
                self.body_depth = 0
            if self.excluded == self.depth:
                self.excluded = 0
            if self.carousel == self.depth:
                self.carousel = 0
            self.depth -= 1

    def result(self, post_id, handle):
        if self.canonical != BASE + post_id or not self.author:
            return {"status": "unverified_page", "assets": []}
        if self.author.casefold() != handle.casefold():
            return {
                "status": "author_mismatch",
                "page_author": self.author,
                "assets": [],
                "unattributed_assets": self.assets,
            }
        return {
            "status": "media_found" if self.assets else "no_media_exposed",
            "page_author": self.author,
            "detail_text": "".join(self.text_parts).strip(),
            "assets": self.assets,
        }
