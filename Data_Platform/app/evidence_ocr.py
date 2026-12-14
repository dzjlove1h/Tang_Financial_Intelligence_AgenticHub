"""Bounded local image OCR with stable, page-independent word coordinates."""

import hashlib
import io
import subprocess
import unicodedata
from contextlib import closing

from . import object_store
from .analysis_manifest import digest

ENGINE = "tesseract-5.3.0"
LANGUAGES = "chi_sim+eng"
RECIPE = digest([ENGINE, LANGUAGES, "original-rgb-png-v1", "tsv-word-nfc-v1", 0.85])
MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 32_000_000


def normalized_words(tsv: str, width: int, height: int) -> list[dict]:
    """Normalize bounded word boxes without repairing digits. Reject malformed engine output."""
    if not tsv.startswith("level\tpage_num\t"):
        raise ValueError("invalid_tsv")
    words = []
    for record in tsv.splitlines()[1:]:
        fields = record.split("\t", 11)
        if fields[0] != "5":
            continue
        if len(fields) != 12:
            raise ValueError("invalid_tsv")
        raw = fields[11]
        value = unicodedata.normalize("NFC", raw).strip()
        if not value:
            continue
        left, top, w, h = map(int, fields[6:10])
        if min(left, top) < 0 or min(w, h) <= 0 or left + w > width or top + h > height:
            raise ValueError("invalid_box")
        score = float(fields[10]) / 100
        confidence = round(score, 6) if 0 <= score <= 1 else None
        words.append(
            {
                "text": value,
                "bbox": [
                    round(n, 7)
                    for n in (left / width, top / height, (left + w) / width, (top + h) / height)
                ],
                "confidence": confidence,
                "quality": "candidate"
                if confidence is not None and confidence >= 0.85
                else "uncertain",
                "structured": {"raw": raw, "line": [int(x) for x in fields[2:5]]},
            }
        )
        if len(words) > 30000:
            raise ValueError("too_many_words")
    return words


def recognize_png(png: bytes, width: int, height: int) -> list[dict]:
    """Run the pinned CPU engine. Subprocess errors and timeouts are handled by the worker."""
    version = subprocess.run(["tesseract", "--version"], capture_output=True, check=True, timeout=5)
    if version.stdout.splitlines()[0].strip() != ENGINE.replace("-", " ").encode():
        raise ValueError("engine_changed")
    proc = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", LANGUAGES, "tsv"],
        input=png,
        capture_output=True,
        check=True,
        timeout=90,
    )
    return normalized_words(proc.stdout.decode("utf-8"), width, height)


def local_ocr(key: str, expected_sha256: str) -> tuple[dict, list[dict]]:
    """Read only the authorized object, verify bytes and return OCR candidates, never inferred metrics."""
    from PIL import Image

    reply = object_store.client().get_object(Bucket=object_store.BUCKET, Key=key)
    with closing(reply["Body"]) as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("image_too_large")
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("checksum_mismatch")
    with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP", "GIF")) as image:
        width, height = image.size
        if width * height > MAX_PIXELS or getattr(image, "is_animated", False):
            raise ValueError("unsupported_image")
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, "PNG")
    words = recognize_png(buffer.getvalue(), width, height)
    meta = {
        "width": width,
        "height": height,
        "words": len(words),
        "no_text": not words,
        "uncertain": sum(w["quality"] == "uncertain" for w in words),
    }
    return meta, words
