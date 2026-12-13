"""Bounded image inspection and thumbnails for already authorized objects."""

from io import BytesIO

from PIL import Image, ImageOps

MAX_PIXELS = 32_000_000
MAX_BYTES = 20 * 1024 * 1024


def _dimensions(data: bytes) -> tuple[int, int, str | None]:
    # Pillow's WebP reader requires the whole file. Use the canvas size in the
    # first chunk for a bounded range read, falling back to Pillow for other formats.
    if len(data) >= 30 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        if data[12:16] == b"VP8X":
            return (
                1 + int.from_bytes(data[24:27], "little"),
                1 + int.from_bytes(data[27:30], "little"),
                "WEBP",
            )
        if data[12:16] == b"VP8L" and data[20] == 47:
            bits = int.from_bytes(data[21:25], "little")
            return 1 + (bits & 16383), 1 + ((bits >> 14) & 16383), "WEBP"
        if data[12:16] == b"VP8 " and data[23:26] == bytes.fromhex("9d012a"):
            return (
                int.from_bytes(data[26:28], "little") & 16383,
                int.from_bytes(data[28:30], "little") & 16383,
                "WEBP",
            )
    with Image.open(BytesIO(data)) as image:
        return image.width, image.height, image.format


def inspect_image(data: bytes) -> dict:
    """Return intrinsic geometry, ignoring corrupt or unsupported image headers."""
    try:
        width, height, fmt = _dimensions(data)
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        return {}
    if width <= 0 or height <= 0:
        return {}
    # Only infer a cover from a substantial landscape illustration. Explicit
    # covers do not pass through this heuristic.
    eligible = (
        width >= 360
        and height >= 200
        and 1.1 <= width / height <= 2.5
        and width * height <= MAX_PIXELS
        and fmt != "GIF"
    )
    return {"width": width, "height": height, "candidate": eligible}


def thumbnail(data: bytes) -> bytes:
    """Convert the first frame to a bounded WebP. Invalid or large inputs raise ValueError."""
    if len(data) > MAX_BYTES:
        raise ValueError("image_too_large")
    try:
        with Image.open(BytesIO(data)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("image_too_large")
            image.thumbnail((384, 384), Image.Resampling.LANCZOS)
            frame = ImageOps.exif_transpose(image)
            target = BytesIO()
            frame.save(target, "WEBP", quality=80, method=3)
            return target.getvalue()
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("image_unreadable") from exc
