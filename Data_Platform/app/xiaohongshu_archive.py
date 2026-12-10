"""Download Xiaohongshu media from its CDN for content-version storage."""

from http.client import HTTPException
from typing import BinaryIO
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .content_archive import archive_content_asset
from .media_archive import CDNRedirect, read_media


def is_media_url(url: str, kind: str) -> bool:
    """Check that a media URL uses HTTPS on the platform's CDN."""
    parts = urlsplit(url)
    return (
        kind in ("image", "video")
        and parts.scheme == "https"
        and parts.netloc == parts.hostname
        and parts.netloc.endswith(".xhscdn.com")
    )


def download(urls: list[str], kind: str, post_url: str, target: BinaryIO) -> tuple[int, str, str]:
    """Read and validate one complete file, raising ValueError if all locations fail."""
    opener = build_opener(CDNRedirect(kind, is_media_url))
    failure = "unsupported_media_url"
    for url in urls:
        parts = urlsplit(url)
        if parts.scheme == "http":
            url = parts._replace(scheme="https").geturl()
        if not is_media_url(url, kind):
            continue
        try:
            target.seek(0)
            target.truncate()
            request = Request(
                url, headers={"Referer": post_url, "User-Agent": "TangDataPlatform/1.0"}
            )
            with opener.open(request, timeout=35) as response:
                return read_media(response, target, kind)
        except (OSError, HTTPException, ValueError) as error:
            failure = f"http_{error.code}" if hasattr(error, "code") else type(error).__name__
    raise ValueError(failure)


def archive_asset(content: dict, asset: dict, slot: int) -> dict:
    """Persist one governed note attachment or raise on transfer failure."""
    return archive_content_asset(content, asset, slot, platform="xiaohongshu", fetch_media=download)
