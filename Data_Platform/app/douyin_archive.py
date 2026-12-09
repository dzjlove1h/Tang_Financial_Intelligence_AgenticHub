"""Archive a verified Douyin attachment under its governed content version."""

from http.client import HTTPException
from typing import BinaryIO
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .content_archive import archive_content_asset
from .media_archive import CDNRedirect, read_media


def is_media_url(url: str, kind: str) -> bool:
    """Recognize public CDN hosts for a video or image."""
    parts = urlsplit(url)
    domains = (
        ("douyinvod.com", "zjcdn.com", "bytecdn.cn")
        if kind == "video"
        else (
            "douyinpic.com",
            "byteimg.com",
            "zjcdn.com",
        )
    )
    return (
        parts.scheme == "https"
        and parts.netloc == parts.hostname
        and any(parts.netloc.endswith("." + d) for d in domains)
    )


def download(urls: list[str], kind: str, post_url: str, target: BinaryIO) -> tuple[int, str, str]:
    """Spool a complete public media file or raise ValueError after all mirrors fail."""
    opener = build_opener(CDNRedirect(kind, is_media_url))
    failure = "no_public_media_url"
    for url in dict.fromkeys(urls):
        if not is_media_url(url, kind):
            continue
        if kind == "video" and any(
            s in urlsplit(url).path for s in ("/media-video-", "/media-audio-")
        ):
            continue
        try:
            target.seek(0)
            target.truncate()
            with opener.open(Request(url, headers={"Referer": post_url}), timeout=35) as response:
                return read_media(response, target, kind)
        except (OSError, HTTPException, ValueError) as error:
            failure = f"http_{error.code}" if hasattr(error, "code") else type(error).__name__
    raise ValueError(failure)


def archive_asset(content: dict, asset: dict, slot: int) -> dict:
    """Archive one Douyin attachment or raise on a transfer failure."""
    return archive_content_asset(content, asset, slot, platform="douyin", fetch_media=download)
