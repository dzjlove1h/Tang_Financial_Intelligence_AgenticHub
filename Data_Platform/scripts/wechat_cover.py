"""Detect near-identical publisher crops without modifying either archived image."""

from contextlib import closing
from io import BytesIO

from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageChops, ImageOps, ImageStat

from app import object_store
from app.db import database
from app.reading_images import MAX_BYTES, MAX_PIXELS


def same_illustration(cover: bytes, first: bytes) -> bool:
    """Compare a resized crop with the first image. Reject flat colours and unsafe inputs."""
    try:
        with Image.open(BytesIO(cover)) as a, Image.open(BytesIO(first)) as b:
            if any(
                min(im.size) < 120
                or im.width * im.height > MAX_PIXELS
                or getattr(im, "is_animated", False)
                for im in (a, b)
            ):
                return False
            ratio = a.width / a.height
            if not 0.5 <= ratio <= 3 or not 0.3 <= ratio * b.height / b.width <= 3:
                return False
            size = (96, round(96 / ratio))
            target = a.convert("RGB").resize(size, Image.Resampling.LANCZOS)
            contrast = sum(ImageStat.Stat(target).stddev) / 3
            if contrast < 18:
                return False
            b.thumbnail((576, 576), Image.Resampling.LANCZOS)
            image = b.convert("RGB")

            # A portrait cropped to a wide banner can move several pixels
            # between coarse samples. Refine only the nearest plausible crop.
            def score(n: int) -> tuple[bool, float]:
                crop = ImageOps.fit(
                    image, size, Image.Resampling.LANCZOS, centering=(n / 200, n / 200)
                )
                diff = ImageStat.Stat(ImageChops.difference(target, crop))
                distance = sum(diff.mean) / 3
                return distance <= min(5, contrast * 0.2) and max(diff.rms) < 13, distance

            best = (float("inf"), 0)
            for n in range(0, 201, 10):
                matched, distance = score(n)
                if matched:
                    return True
                best = min(best, (distance, n))
            if best[0] < 18:
                return any(
                    score(n)[0]
                    for n in range(max(1, best[1] - 9), min(200, best[1] + 10))
                    if n != best[1]
                )
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        return False
    return False


def _read(key: str) -> bytes:
    stored = object_store.client().get_object(Bucket=object_store.BUCKET, Key=key)
    with closing(stored["Body"]) as stream:
        if stored["ContentLength"] > MAX_BYTES:
            return b""
        return stream.read(MAX_BYTES + 1)


def mark_repeated_cover(content_id: str, version: int) -> bool:
    """Save a display hint for a ready original and the first ordered body image of one version."""
    with database() as cur:
        cur.execute(
            """SELECT DISTINCT ON (o.presentation->>'role')
                     o.id,o.object_key,o.sha256,o.presentation->>'role' AS role,
                     o.presentation->>'ref' AS ref,o.presentation->>'repeated_sha256' AS repeated
                   FROM data.content_objects o JOIN data.contents c ON c.id=o.content_id
                   JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='image'
                   WHERE c.platform='wechat' AND c.status='active' AND p.storage_allowed
                     AND o.content_id=%s AND o.version=%s AND o.kind='image' AND o.status='ready'
                     AND o.object_key IS NOT NULL AND (o.expires_at IS NULL OR o.expires_at>now())
                     AND ((o.presentation->>'role'='cover' AND o.presentation->>'cover_source'='original')
                       OR (o.presentation->>'role'='image' AND o.presentation->>'position' IS NOT NULL
                           AND o.presentation->>'purpose' IS NULL))
                   ORDER BY o.presentation->>'role',(o.presentation->>'position')::int,o.id""",
            (content_id, version),
        )
        images = {r["role"]: r for r in cur.fetchall()}
    if "cover" not in images or "image" not in images:
        return False
    cover, first = images["cover"], images["image"]
    if first["sha256"] in (cover["sha256"], cover["repeated"]):
        return True
    try:
        if not same_illustration(_read(cover["object_key"]), _read(first["object_key"])):
            return False
    except (ClientError, BotoCoreError, OSError):
        # A failed optional comparison never hides the source cover.
        return False
    with database() as cur:
        cur.execute(
            """UPDATE data.content_objects SET presentation=presentation ||
                       jsonb_build_object('repeated_sha256',%s::text)
                       WHERE id=%s AND sha256=%s AND status='ready'""",
            (first["sha256"], cover["id"], cover["sha256"]),
        )
        return cur.rowcount == 1
