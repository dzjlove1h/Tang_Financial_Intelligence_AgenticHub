"""Validate X post identity and archive its verified public CDN attachments."""

import re
from urllib.parse import urlsplit

from .media_archive import CHUNK as CHUNK
from .media_archive import archive_asset
from .media_archive import read_media as read_media

ARCHIVE_BUCKET = "tang-x-media-local"
HOSTS = {"image": {"pbs.twimg.com"}, "video": {"video.twimg.com", "video-s.twimg.com"}}


def valid_url(url, kind):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc in HOSTS[kind] and not parts.fragment


def archive_file(folder, job, store_error=None):
    kind, url = job["kind"], job["url"]
    if not valid_url(url, kind):
        raise ValueError("No supported public CDN file URL")
    # Only verified handles and numeric post IDs are accepted by the batch reader.
    if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", job["handle"]) or not re.fullmatch(
        r"[0-9]{1,20}", job["post_id"]
    ):
        raise ValueError("Invalid post identity")
    role = job["role"]
    if (role, kind) not in {
        ("image", "image"),
        ("video", "video"),
        ("poster", "image"),
        ("cover", "image"),
    }:
        raise ValueError("Invalid asset role")
    return archive_asset(
        folder,
        job,
        f"{job['handle'].lower()}/{job['post_id']}",
        ARCHIVE_BUCKET,
        valid_url,
        store_error,
    )
