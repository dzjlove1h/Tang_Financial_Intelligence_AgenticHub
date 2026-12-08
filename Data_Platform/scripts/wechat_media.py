"""Read attachments from the article's public HTML and feed metadata."""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

IMAGE_HOSTS = {"mmbiz.qpic.cn", "mmbiz.qlogo.cn", "mmecoa.qpic.cn"}
VIDEO_HOSTS = {
    "mpvideo.qpic.cn",
    "mpvideo.qlogo.cn",
    "wxsnsdy.video.qq.com",
    "wxsnsdythumb.wxs.qq.com",
    "finder.video.qq.com",
}
WRAPPERS = {"wechat2rss.bestblogs.dev", "wechat2rss.xlab.app", "img2.jintiankansha.me"}


def downloadable(url: str, kind: str) -> bool:
    parts = urlsplit(url)
    hosts = IMAGE_HOSTS if kind == "image" else VIDEO_HOSTS
    return (
        parts.scheme == "https"
        and parts.netloc in hosts
        and not parts.fragment
        and not parts.path.lower().endswith((".m3u8", ".mpd"))
    )


def public_url(value: str) -> str:
    if value.startswith("//"):
        value = "https:" + value
    parts = urlsplit(value)
    if parts.netloc in WRAPPERS and parts.path.rstrip("/") in {
        "/img-proxy",
        "/video-proxy",
        "/get",
    }:
        qs = parse_qs(parts.query)
        value = (qs.get("u") or qs.get("src") or [value])[0]
        parts = urlsplit(value)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        return ""
    if parts.netloc in IMAGE_HOSTS | VIDEO_HOSTS:
        return parts._replace(scheme="https", fragment="").geturl()
    return value


class ArticleMedia(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = {}
        self.in_video = False
        self.video_source = False

    def add(self, role, value="", marker=""):
        url = public_url(value) if value else ""
        if not url and not marker:
            return
        kind = (
            "live_notice"
            if role == "live_notice"
            else ("video" if role in {"video", "player"} else "image")
        )
        self.assets[(role, url, marker)] = {
            "role": role,
            "kind": kind,
            "url": url,
            "marker": marker,
            "downloadable": role != "player" and bool(url) and downloadable(url, kind),
        }

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        src = a.get("data-src") or a.get("src", "")
        for bg in re.findall(
            r"""background(?:-image)?\s*:[^;]*?url\(\s*['"]?([^)'"]+)""", a.get("style", ""), re.I
        ):
            self.add("image", bg.strip())
        if tag == "img":
            self.add("image", a.get("data-original") or src)
        elif tag == "video":
            self.in_video = True
            self.video_source = bool(public_url(src))
            self.add("poster", a.get("poster") or a.get("data-poster", ""))
            self.add("video", src)
        elif tag == "source" and self.in_video:
            self.video_source |= bool(public_url(src))
            self.add("video", src)
        elif tag in {
            "mpvideo",
            "mpvideosnap",
            "mp-common-videosnap",
            "mp-common-videoplayer",
            "mp-common-videoclip",
        } or (
            tag == "iframe"
            and (
                "video" in src.lower()
                or "vid=" in src
                or "video" in a.get("class", "")
                or urlsplit(src).hostname in {"v.qq.com", "player.youku.com"}
            )
        ):
            if a.get("data-type") == "live" and a.get("data-noticeid"):
                self.add("live_notice", marker=a["data-noticeid"])
            else:
                marker = (
                    a.get("data-mpvid")
                    or a.get("data-vid")
                    or a.get("vid")
                    or a.get("data-objectid")
                    or a.get("data-id")
                    or tag
                )
                self.add("player", src, marker)
                self.add(
                    "poster", a.get("data-cover") or a.get("data-coverurl") or a.get("poster", "")
                )
        elif tag == "a":
            href = public_url(a.get("href", ""))
            link = urlsplit(href)
            if link.hostname == "weixin.qq.com" and link.path.startswith("/sph/"):
                self.add("player", href)
            elif link.hostname in VIDEO_HOSTS:
                self.add("video", href)

    def handle_endtag(self, tag):
        if tag == "video":
            if self.in_video and not self.video_source:
                self.add("player", marker="video")
            self.in_video = False


def article_media(body: str, summary: str, attachments: list | tuple) -> list[dict]:
    """Return the distinct media references in one article and its feed metadata."""
    parser = ArticleMedia()
    for html in (body, summary):
        parser.feed(html)
        parser.close()
    for role, value in attachments:
        parser.add(role, value)
    return list(parser.assets.values())
