"""Read attachments from the article's public HTML and feed metadata."""

import math
import re
from html import unescape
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


def _inline_candidate(asset: dict) -> bool:
    """Recognise a small inline WeChat vector, excluding promotion, posters and QR codes."""
    return (
        asset.get("role") == "image"
        and asset.get("kind") == "image"
        and asset.get("purpose") in {None, "decoration"}
        and downloadable(asset["url"], "image")
        and urlsplit(asset["url"]).path.startswith("/mmbiz_svg/")
    )


def is_inline_icon(asset: dict, width: int | None) -> bool:
    """An inline vector qualifies only with an explicitly recorded small width."""
    return type(width) is int and 1 <= width <= 24 and _inline_candidate(asset)


def tiny_inline_width(asset: dict, style: str) -> int | None:
    """Require an unambiguous icon-sized inline width. Never infer one from file size."""
    if not _inline_candidate(asset):
        return None
    sizes = re.findall(r"(?:^|;)\s*((?:min-|max-)?(?:width|height))\s*:\s*([^;]+)", style, re.I)
    widths = [v for k, v in sizes if k.lower() == "width"]
    if len(widths) != 1 or any(
        k.lower() in {"min-width", "min-height", "height"} for k, _ in sizes
    ):
        return None
    pixels = re.fullmatch(r"([1-9]\d?(?:\.\d{1,6})?)px\s*(?:!important)?\s*", widths[0], re.I)
    if not pixels or float(pixels[1]) > 24:
        return None
    return math.ceil(float(pixels[1]))


def public_url(value: str) -> str:
    value = value.strip()
    if len(value) > 8192 or re.search(r"[\x00-\x20\\]", value):
        return ""
    if value.startswith("//"):
        value = "https:" + value
    try:
        return _normalize(value)
    except ValueError:
        return ""


def _normalize(value: str) -> str:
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


def _srcset(value: str) -> str:
    choices = []
    for item in value.split(","):
        fields = item.split()
        if not fields or len(fields) > 2:
            continue
        url = public_url(fields[0])
        size = fields[1] if len(fields) == 2 else "1x"
        if url and re.fullmatch(r"\d{1,5}(?:\.\d{1,3})?[wx]", size):
            choices.append((float(size[:-1]), url))
    return max(choices, default=(0, ""))[1]


def _image_source(a: dict) -> str:
    # Transparent placeholders in src must not mask the lazy source.
    for name in ("data-original", "data-src", "data-lazy-src", "data-srcset", "srcset", "src"):
        if value := a.get(name):
            if url := (_srcset(value) if name.endswith("srcset") else public_url(value)):
                return url
    return ""


def _image_metadata(a: dict) -> dict:
    meta = {}
    width = a.get("data-w") or a.get("width", "")
    ratio = a.get("data-ratio", "")
    if re.fullmatch(r"[1-9]\d{0,4}", width):
        meta["source_width"] = int(width)
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,20})?", ratio) and 0 < float(ratio) < 100:
        meta["source_ratio"] = float(ratio)
    label = " ".join(a.get(k, "") for k in ("alt", "title", "class", "role")).lower()
    if re.search(r"二维码|扫码|qr[-_ ]?code", label):
        meta["purpose"] = "qr"
    elif re.search(r"广告|推广|赞助|sponsored|advertisement", label):
        meta["purpose"] = "promotion"
    elif (
        re.search(r"分隔线|装饰|divider|decoration|presentation", label)
        or a.get("aria-hidden") == "true"
        or meta.get("source_width", 1000) < 96
    ):
        meta["purpose"] = "decoration"
    if a.get("data-type", "").lower() == "gif":
        meta["format_hint"] = "gif"
    return meta


def _video_source(value: str, kind: str) -> str:
    url = public_url(unescape(value.replace(r"\x26", "&").replace(r"\/", "/")))
    if not url or not downloadable(url, kind):
        return ""
    # Only stable public variants may enter the media catalog. WeChat also
    # advertises transient player-only grants, often already expired on replay.
    if any(
        k.lower() not in {"wx_fmt", "wxfrom", "from", "play_scene", "tp", "wx_lazy"}
        for k in parse_qs(urlsplit(url).query, keep_blank_values=True)
    ):
        return ""
    return url


def video_metadata(html: str) -> dict[str, dict[str, str]]:
    """Map inline player IDs to stable public MP4s and posters. Never evaluate page scripts."""
    start = re.search(r"\bvideo_page_infos\s*:\s*\[", html)
    if not start:
        return {}
    # The public document contains other, unrelated video lists after this array.
    # Only entries matching the original inline player ID can produce a poster.
    data = html[start.end() : start.end() + 1_000_000]
    # Nested transcode arrays must not terminate the outer list. Read only
    # bracket and quoted-string tokens, never evaluate JavaScript.
    depth = 1
    for token in re.finditer(r"""'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"|[][]""", data):
        depth += (token[0] == "[") - (token[0] == "]")
        if depth == 0:
            data = data[: token.start()]
            break
    else:
        return {}
    entries = re.split(r"""\bvideo_id\s*:\s*["']([\w-]{1,128})["']""", data)
    videos = {}
    for vid, fields in zip(entries[1::2], entries[2::2], strict=True):
        if re.search(r"""\bis_mp_video_(?:forbid|delete)\s*:\s*['"]?1""", fields):
            continue
        info = {}
        cover = re.search(r"""\bcover_url\s*:\s*["']([^"']{1,2083})["']""", fields[:32000])
        if cover and (poster := _video_source(cover[1], "image")):
            info["poster"] = poster
        variants = re.search(r"\bmp_video_trans_info\s*:\s*\[([^\]]{1,32000})\]", fields)
        if variants:
            for link in re.findall(r"""\burl\s*:\s*["']([^"']{1,2083})["']""", variants[1]):
                url = _video_source(link, "video")
                if url and urlsplit(url).path.lower().endswith(".mp4"):
                    info["video"] = url
                    break
        if info:
            videos.setdefault(vid, info)
    return videos


class ArticleMedia(HTMLParser):
    def __init__(self, videos: dict[str, dict[str, str]] | None = None):
        super().__init__()
        self.assets = {}
        self.videos = videos or {}
        self.in_video = False
        self.video_source = False
        self.video_poster = ""

    def add(self, role, value="", marker="", **metadata):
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
            **metadata,
        }

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        src = a.get("data-src") or a.get("src", "")
        sizes = re.findall(r"(?:^|;)\s*background-size\s*:\s*([^;]+)", a.get("style", ""), re.I)
        size = (
            re.fullmatch(r"\s*(\d{1,3})px\s+(\d{1,3})px\s*", sizes[0], re.I)
            if len(sizes) == 1
            else None
        )
        for style in re.findall(
            r"(?:^|;)\s*background(?:-image)?\s*:\s*([^;]+)", a.get("style", ""), re.I
        ):
            for bg in re.findall(r"""url\(\s*['"]?([^)'"]+)""", style, re.I):
                metadata = {}
                if size and tag != "img" and "/mmbiz_svg/" in bg:
                    width, height = map(int, size.groups())
                    if (
                        min(width, height) > 0
                        and max(width, height) <= 64
                        and min(width, height) <= 24
                    ):
                        metadata["css_size"] = [width, height]
                self.add("image", bg.strip(), purpose="background", **metadata)
        if tag == "img":
            self.add("image", _image_source(a), **_image_metadata(a))
        elif tag == "video":
            self.in_video = True
            self.video_source = bool(public_url(src))
            self.video_poster = public_url(a.get("poster") or a.get("data-poster", ""))
            self.add("poster", self.video_poster)
            self.add("video", src, **self._poster_hint())
        elif tag == "source" and self.in_video:
            if not self.video_source and public_url(src):
                # Alternative codecs in a single <video> are one video position.
                self.video_source = True
                self.add("video", src, **self._poster_hint())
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
                or urlsplit(public_url(src)).hostname in {"v.qq.com", "player.youku.com"}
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
                info = self.videos.get(marker, {})
                # Some iframe tags percent-encode the entire data-cover. An
                # unusable attribute must not mask the same player's verified
                # public poster. Never decode or fetch the player URL itself.
                poster = public_url(
                    a.get("data-cover")
                    or a.get("data-coverurl")
                    or a.get("data-poster")
                    or a.get("poster")
                    or ""
                ) or info.get("poster", "")
                direct = info.get("video") or public_url(src)
                role = "video" if direct and downloadable(direct, "video") else "player"
                self.add(
                    role,
                    direct,
                    marker if role == "player" else "",
                    **({"poster": poster} if poster else {}),
                )
                self.add("poster", poster)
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
                self.add("player", marker="video", **self._poster_hint())
            self.in_video = False
            self.video_poster = ""

    def _poster_hint(self) -> dict:
        return {"poster": self.video_poster} if self.video_poster else {}


def article_media(body: str, summary: str, attachments: list | tuple) -> list[dict]:
    """Return the distinct media references in one article and its feed metadata."""
    parser = ArticleMedia()
    for html in (body, summary):
        parser.feed(html)
        parser.close()
    for role, value in attachments:
        parser.add(role, value)
    return list(parser.assets.values())
