"""Keep tiny WeChat template vectors as inert, governed originals. Never serve them as images."""

import hashlib
import math
import re
from contextlib import closing
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from xml.etree.ElementTree import ParseError

from botocore.exceptions import ClientError
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.media_archive import CDNRedirect, object_hash
from scripts.wechat_media import downloadable, is_inline_icon

MAX_BYTES = 65536
MIME = "application/octet-stream"
SVG = "{http://www.w3.org/2000/svg}"


def is_tiny_background(asset: dict, size: list[int] | None) -> bool:
    """Accept only an explicitly sized WeChat SVG background. No guesses from file size."""
    return (
        asset.get("role") == "image"
        and asset.get("kind") == "image"
        and asset.get("purpose") == "background"
        and isinstance(size, list)
        and len(size) == 2
        and all(type(i) is int and 0 < i <= 64 for i in size)
        and min(size) <= 24
        and downloadable(asset["url"], "image")
        and urlsplit(asset["url"]).path.startswith("/mmbiz_svg/")
    )


def _validate_vector(data: bytes, *, inline: bool = False) -> None:
    # Only flat filled paths are known template ornaments. No CSS, composed
    # resources, scripts, references, processing instructions or active content.
    if not 0 < len(data) <= MAX_BYTES or b"<!" in data or b"<?" in data or b"\x00" in data:
        raise ValueError("invalid_wechat_decoration")
    try:
        svg = ElementTree.fromstring(data.decode("utf-8"), forbid_dtd=True)
        box = [float(n) for n in svg.get("viewBox", "").split()]
    except (DefusedXmlException, ParseError, ValueError) as exc:
        raise ValueError("invalid_wechat_decoration") from exc
    attrs = dict(svg.attrib)
    if inline:
        # Only the fixed, passive size wrapper observed on inline arrows.
        if (
            attrs.pop("x", "0px") != "0px"
            or attrs.pop("y", "0px") != "0px"
            or attrs.pop("width", "100%") != "100%"
            or "".join(attrs.pop("style", "").split())
            not in {"", "vertical-align:middle;max-width:100%;width:100%;"}
            or len(box) != 4
            or not (0 < box[3] <= 2 * box[2] <= 4 * box[3])
        ):
            raise ValueError("invalid_wechat_decoration")
    if (
        svg.tag != SVG + "svg"
        or len(svg) != 1
        or set(attrs) - {"viewBox", "preserveAspectRatio"}
        or (svg.text or "").strip()
        or len(box) != 4
        or not all(math.isfinite(v) for v in box)
        or not (0 < box[2] <= 256 and 0 < box[3] <= 256)
    ):
        raise ValueError("invalid_wechat_decoration")
    path = svg[0]
    fill = path.get("fill", "")
    rgb = re.fullmatch(r"rgb\(([0-9]{1,3}),([0-9]{1,3}),([0-9]{1,3})\)", fill)
    valid_rgb = inline and rgb and all(int(channel) < 256 for channel in rgb.groups())
    if (
        path.tag != SVG + "path"
        or len(path)
        or (path.text or "").strip()
        or (path.tail or "").strip()
        or set(path.attrib) - {"d", "fill", "fill-rule"}
        or not (valid_rgb or re.fullmatch(r"#[\da-fA-F]{6}", fill, re.ASCII))
        or path.get("fill-rule", "nonzero") not in {"nonzero", "evenodd"}
        or not re.fullmatch(r"[Mm][MmZzLlHhVvCcSsQqTtAaEe0-9,.\s+-]+", path.get("d", ""), re.ASCII)
    ):
        raise ValueError("invalid_wechat_decoration")


def archive_decoration(
    store,
    bucket: str,
    key: str,
    asset: dict,
    size: list[int] | None,
    expected: str | None,
    *,
    icon_width: int | None = None,
) -> str:
    """Store the original with a non-renderable MIME. Reject a bad signature or changed hash."""
    inline = is_inline_icon(asset, icon_width)
    if not inline and not is_tiny_background(asset, size):
        raise ValueError("invalid_wechat_decoration")
    try:
        saved = store.get_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        saved = None
    if saved is not None:
        with closing(saved["Body"]) as stream:
            data = stream.read(MAX_BYTES + 1)
        if (
            saved.get("ContentType") != MIME
            or saved["Metadata"].get("sha256") != hashlib.sha256(data).hexdigest()
        ):
            raise ValueError("archived_media_digest_changed")
    else:
        request = Request(asset["url"], headers={"User-Agent": "TangDataPlatform/1.0"})
        with build_opener(CDNRedirect("image", downloadable)).open(request, timeout=30) as response:
            if (
                response.status != 200
                or response.headers.get("Content-Range")
                or response.headers.get("Content-Type", "").split(";")[0].strip().lower()
                != "image/svg+xml"
            ):
                raise ValueError("invalid_wechat_decoration")
            data = response.read(MAX_BYTES + 1)
            if (length := response.headers.get("Content-Length")) and length != str(len(data)):
                raise ValueError("incomplete_decoration")
    _validate_vector(data, inline=inline)
    digest = hashlib.sha256(data).hexdigest()
    if expected and digest != expected:
        raise ValueError("archived_media_digest_changed")
    if saved is None:
        store.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType=MIME,
            ContentDisposition="attachment",
            Metadata={"sha256": digest},
        )
        if object_hash(store, key, bucket) != digest:
            raise ValueError("archived_media_digest_changed")
    return digest
