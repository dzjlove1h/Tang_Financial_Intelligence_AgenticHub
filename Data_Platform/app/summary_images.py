"""Read bounded article images from the authorized summary input manifest."""

import base64
import hashlib
from dataclasses import dataclass

from botocore.exceptions import BotoCoreError, ClientError

from . import object_store

MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class SummaryImages:
    urls: tuple[str, ...]
    omitted: frozenset[str]


@dataclass(frozen=True)
class CloudMaterial:
    body: str
    urls: tuple[str, ...]
    fingerprints: list[str]
    coverage: str


def cloud_material(row: dict, *, use_images: bool = True) -> CloudMaterial:
    """Use permitted OCR when an approved image cannot be read from storage."""
    images = (
        load_images(row["images"])
        if use_images
        else SummaryImages(
            (), frozenset(f"image:{image['id']}:{image['sha256']}" for image in row["images"])
        )
    )
    unused = set(images.omitted)
    alternatives = []
    for image in row["images"]:
        fingerprint = f"image:{image['id']}:{image['sha256']}"
        if fingerprint in images.omitted and image["ocr"]:
            alternatives.append("图片识别\n" + image["ocr"])
        elif image["ocr_fingerprint"]:
            unused.add(image["ocr_fingerprint"])
    body = "\n\n".join(filter(None, [row["body"], *alternatives]))
    fingerprints = [item for item in row["fingerprints"] if item not in unused]
    if not body and not images.urls:
        raise ValueError("No readable summary material")
    coverage = row["coverage"]
    if len(images.omitted) > len(alternatives):
        coverage = (
            "partial" if any(not item.startswith("body:") for item in fingerprints) else "body_only"
        )
    return CloudMaterial(body, images.urls, fingerprints, coverage)


def image_format(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def load_images(images: list[dict]) -> SummaryImages:
    """Deduplicate by digest and skip unavailable, invalid or oversized media."""
    urls = []
    accepted = set()
    omitted = set()
    remaining = MAX_TOTAL_BYTES
    for image in images:
        digest = image["sha256"]
        if digest in accepted:
            continue
        limit = min(MAX_IMAGE_BYTES, remaining)
        try:
            response = object_store.client().get_object(
                Bucket=object_store.BUCKET, Key=image["key"]
            )
            with response["Body"] as stream:
                raw = stream.read(limit + 1) if response["ContentLength"] <= limit else b""
        except (BotoCoreError, ClientError, OSError):
            raw = b""
        media_type = image_format(raw)
        if not media_type or len(raw) > limit or hashlib.sha256(raw).hexdigest() != digest:
            omitted.add(f"image:{image['id']}:{digest}")
            continue
        accepted.add(digest)
        remaining -= len(raw)
        urls.append(f"data:{media_type};base64,{base64.b64encode(raw).decode('ascii')}")
    return SummaryImages(tuple(urls), frozenset(omitted))
