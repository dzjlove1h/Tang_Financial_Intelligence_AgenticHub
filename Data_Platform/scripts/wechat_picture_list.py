"""Read only static article picture metadata. No script or URL is executed here."""

import re
from html import unescape
from typing import NamedTuple
from urllib.parse import parse_qsl, urlsplit

from scripts.wechat_media import downloadable, public_url
from scripts.wechat_response import title_key

_START = re.compile(
    r"\s*(?:\(function\s*\(\s*\)\s*\{\s*(?:try\s*\{\s*)?)?window\.cgiDataNew\s*=\s*(?=\{)"
)
_TOKEN = re.compile(
    r"""'(?:[^'\\\r\n]++|\\[^\r\n])*+'|[a-zA-Z_]\w*+|[0-9]++|[][{}:,*;]""", re.ASCII
)
_ESCAPE = re.compile(r"""\\(x[0-9a-fA-F]{2}|['"\\\/])""")
_SPACE = re.compile(r"\s*+")


class Picture(NamedTuple):
    url: str
    width: int
    height: int


class PhotoMessage(NamedTuple):
    title: str
    text: str
    account: str
    account_id: str
    link: str
    timestamp: str
    cover: str
    photos: list[tuple[Picture, bool]]


class _Literal:
    """Parse the bounded object literal used by the publisher, including '123' * 1 fields."""

    def __init__(self, script: str):
        start = _START.match(script)
        if not start or len(script) > 1_500_000:
            raise ValueError
        self.script = script
        self.offset = start.end()
        self.budget = 50000
        self._advance()

    def _advance(self):
        self.budget -= 1
        token = _TOKEN.match(self.script, self.offset)
        if not token or self.budget < 0:
            raise ValueError
        self.token = token[0]
        self.offset = _SPACE.match(self.script, token.end()).end()

    def _take(self, expected):
        if self.token != expected:
            raise ValueError
        self._advance()

    def value(self, depth=0):
        if depth > 24:
            raise ValueError
        head = self.token
        self._advance()
        if head in ("[", "{"):
            obj = head == "{"
            end = "}" if obj else "]"
            result = {} if obj else []
            while self.token != end:
                if obj:
                    name = self.token
                    if not name.isidentifier() or name in result:
                        raise ValueError
                    self._advance()
                    self._take(":")
                    result[name] = self.value(depth + 1)
                else:
                    result.append(self.value(depth + 1))
                if self.token != end:
                    self._take(",")
            self._take(end)
            return result
        if head.startswith("'"):
            if self.token == "*":
                self._advance()
                self._take("1")
            # Decode only the publisher's string escapes. An unknown escape
            # remains a backslash, which is not valid in an image URL.
            return _ESCAPE.sub(
                lambda m: chr(int(m[1][1:], 16)) if m[1].startswith("x") else m[1], head[1:-1]
            )
        if head in ("true", "false", "null") or head.isdigit():
            return head
        raise ValueError


def _picture(item):
    if not isinstance(item, dict):
        raise ValueError
    raw = item.get("cdn_url")
    if not isinstance(raw, str) or not raw.startswith("https://") or len(raw) > 8192:
        raise ValueError
    # imgIndex identifies a placement in the reading UI. It is not sent to
    # the CDN and can differ when a single image appears twice.
    url = re.sub(r"#imgIndex=[0-9]{1,5}\Z", "", unescape(unescape(raw)))
    if url != public_url(url) or not downloadable(url, "image"):
        raise ValueError
    parts = urlsplit(url)
    if not re.fullmatch(
        r"/(?:sz_)?mmbiz(?:_(?:png|jpg|gif|webp|svg))?/[a-zA-Z0-9_-]{8,512}/(?:0|640)",
        parts.path,
    ):
        raise ValueError
    for key, value in parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True):
        if key == "tp" and value in {"wxpic", "webp"}:
            continue
        if key not in {"wx_fmt", "from", "wxfrom", "wx_lazy", "wx_co"} or not re.fullmatch(
            r"[\w-]{1,32}", value, re.ASCII
        ):
            raise ValueError
    dimensions = [item.get(key) for key in ("width", "height")]
    if "/mmbiz_svg/" in parts.path or "/sz_mmbiz_svg/" in parts.path:
        # Keep a placeholder for alignment only. No vector is fetched from
        # metadata. Existing scoped CSS validation owns actual decoration files.
        if dimensions != ["0", "0"]:
            raise ValueError
        return Picture(url, 0, 0)
    if not all(isinstance(x, str) and re.fullmatch(r"[1-9][0-9]{0,4}", x) for x in dimensions):
        raise ValueError
    return Picture(url, *map(int, dimensions))


def _static(script: str) -> dict:
    if len(re.findall(r"window\.cgiDataNew\s*=(?!=)", script)) != 1:
        raise ValueError
    parser = _Literal(script)
    data = parser.value()
    if parser.token != ";" or not isinstance(data, dict):
        raise ValueError
    return data


def _free_document(scripts: list[str]) -> dict:
    # The app bundle also assigns this name inside functions. Only accept a
    # standalone, literal initialiser at the start of a page script.
    initialisers = [s for s in scripts if _START.match(s)]
    if len(initialisers) != 1:
        raise ValueError
    data = _static(initialisers[0])
    info = data.get("user_info")
    base = data.get("base_resp")
    items = data.get("picture_page_info_list")
    if (
        not isinstance(base, dict)
        or base.get("ret") != "0"
        or not isinstance(info, dict)
        or info.get("is_paid") != "0"
        or info.get("partial_show_mode") not in (None, "0")
        or data.get("type") != "9"
        or not isinstance(items, list)
        or not 1 <= len(items) <= 256
    ):
        raise ValueError
    return data


def complete_image_list(scripts: list[str], title: str, observed: list[str]) -> bool:
    """Confirm a full article's ordered raster list, failing closed on any disagreement."""
    try:
        data = _free_document(scripts)
        origin = data.get("title")
        if (
            not observed
            or data.get("item_show_type") != "0"
            or not isinstance(origin, str)
            or not title_key(title)
            or title_key(unescape(unescape(origin))) != title_key(title)
        ):
            return False
        pictures = [_picture(item) for item in data["picture_page_info_list"]]
        return all(p.width for p in pictures) and observed == [p.url for p in pictures]
    except (ValueError, TypeError):
        return False


def photo_message(scripts: list[str], title: str) -> PhotoMessage:
    """Accept a free, original photo post. Reject ambiguous or executable data as ValueError."""
    try:
        data = _free_document(scripts)
        if (data.get("page_type"), data.get("item_show_type")) != ("2", "8"):
            raise ValueError

        def field(name: str, limit: int) -> str:
            raw = data.get(name)
            if not isinstance(raw, str) or len(raw) > limit:
                raise ValueError
            raw = unescape(unescape(raw)).strip()
            if not raw or any(ord(c) < 32 and c not in "\n\r\t" for c in raw):
                raise ValueError
            return raw

        headline = field("title", 4096)
        # Multi-line messages use a literal backslash-n in og:title but a
        # decoded line break in the signed page data. Do not weaken DB matching.
        if "\n" in headline:
            title = title.replace(r"\n", "\n")
        if not title_key(title) or title_key(headline) != title_key(title):
            raise ValueError
        pictures = []
        for item in data["picture_page_info_list"]:
            pic = _picture(item)
            if not pic.width or not pic.height or item.get("is_qr_code") not in ("0", "1"):
                raise ValueError
            pictures.append((pic, item["is_qr_code"] == "1"))
        return PhotoMessage(
            headline,
            field("content_noencode", 200000),
            field("nick_name", 256),
            field("user_name", 256),
            field("link", 2083),
            field("ori_create_time", 10),
            field("cdn_url", 8192),
            pictures,
        )
    except (ValueError, TypeError) as exc:
        raise ValueError("article_picture_list_invalid") from exc


def picture_list(scripts: list[str], title: str) -> list[Picture]:
    """Return ordered image occurrences for this free preview, or raise ValueError on ambiguity."""
    try:
        # Page code also reads the variable after initialisation. Only the
        # initial assignment can contain an authoritative static object.
        assignments = [s for s in scripts if re.search(r"window\.cgiDataNew\s*=(?!=)", s)]
        if len(assignments) != 1:
            raise ValueError
        data = _static(assignments[0])
        origin = data.get("title")
        info = data.get("user_info")
        if (
            not isinstance(origin, str)
            or not title_key(title)
            or title_key(unescape(unescape(origin))) != title_key(title)
            or not isinstance(info, dict)
            or info.get("is_paid") != "0"
            or info.get("partial_show_mode") != "1"
        ):
            raise ValueError
        items = data.get("picture_page_info_list")
        if not isinstance(items, list) or len(items) > 256:
            raise ValueError
        # A nested watermark_info.cdn_url, a related article, or a share crop
        # never represents another position in the body.
        return [_picture(item) for item in items]
    except ValueError as exc:
        raise ValueError("article_picture_list_invalid") from exc
