"""Map the verified WeChat body to lines and ordered media occurrences, without executable HTML."""

import hashlib
import json
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

from scripts.wechat_media import ArticleMedia, tiny_inline_width
from scripts.wechat_response import RULE_VERSION

BLOCKS = {
    "div",
    "section",
    "p",
    "li",
    "blockquote",
    "figcaption",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "td",
    "th",
    "tr",
    "pre",
    "table",
    "figure",
}
VOID = {
    "br",
    "hr",
    "img",
    "input",
    "source",
    "meta",
    "link",
    "wbr",
    "area",
    "base",
    "col",
    "embed",
    "param",
    "track",
}
HIDDEN = {"script", "style", "template", "noscript"}
MAX_BLOCKS = 20000


def asset_reference(asset: dict) -> str:
    """Return a stable key for an attachment. A repeated image may occupy many slots."""
    raw = json.dumps([asset["role"], asset["url"], asset["marker"]], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def matches_rendered_list(previous: str, body: str, layout: dict) -> bool:
    """Check old line-leading bullets against actual li blocks and their ordinal positions."""
    if not layout or layout.get("coverage") == "preview":
        return False
    # A desktop export can include the marker that the reader's ul/ol
    # renders itself. Never remove punctuation from ordinary paragraphs.
    markers = {}
    offset = 0
    for text in previous.split("\n"):
        match = re.fullmatch(r"([•◦]|[1-9][0-9]{0,3}\.)[ \t\u00a0]+(.+)", text.strip())
        if match:
            markers[offset] = (match[1], "".join(match[2].split()))
        offset += len("".join(text.split()))
    if not markers:
        return False
    old = "".join(previous.split())
    lines = body.split("\n")
    number = index = pos = matched = 0
    for block in layout.get("blocks", []):
        item = block.get("style") == "list_item"
        ordered = item and block.get("ordered") is True
        number = number + 1 if ordered else 0
        if "line" not in block:
            continue
        if block["line"] != index + 1 or index >= len(lines):
            return False
        value = "".join(lines[index].split())
        index += 1
        if item and pos in markers:
            prefix, rest = markers[pos]
            valid = prefix == f"{number}." if ordered else prefix in {"•", "◦"}
            if valid and value and rest == value:
                pos += len(prefix)
                matched += 1
        if not old.startswith(value, pos):
            return False
        pos += len(value)
    return matched > 0 and pos == len(old) and index == len(lines)


def _marks(tag: str, attributes: dict) -> dict:
    css = attributes.get("style", "").lower()
    marks = {}
    if tag in ("b", "strong") or re.search(r"font-weight:\s*(?:bold|[6-9]00)", css):
        marks["bold"] = True
    if tag in ("i", "em") or "font-style:italic" in css.replace(" ", ""):
        marks["italic"] = True
    if tag == "mark":
        marks["highlight"] = True
    if tag == "a":
        url = attributes.get("href", "").strip()
        try:
            target = urlsplit(url)
            if (
                target.scheme in {"http", "https"}
                and target.hostname
                and not target.username
                and not target.password
                and len(url) <= 2083
                and not re.search(r"[\x00-\x20\\]", url)
                and not re.search(
                    r"(?i)[?&](?:key|pass_ticket|sessionid|uin|token|auth|access_token)=", url
                )
            ):
                marks["href"] = url
        except ValueError:
            pass
    return marks


class ReadingParser(HTMLParser):
    """Parse only the body fragment. Only semantic fields, never CSS or DOM attributes, go to clients."""

    def __init__(self, videos: dict[str, dict[str, str]] | None = None):
        super().__init__()
        self.stack = []
        self.lines = []
        self.blocks = []
        self.runs = []
        self.media = ArticleMedia(videos)
        self.assets = {}
        self.counts = dict(
            img_tags=0,
            lazy=0,
            hidden=0,
            missing_source=0,
            backgrounds=0,
            image_slots=0,
            video_slots=0,
        )
        self.table = 0
        self.row = 0
        self.column = 0
        self.chars = 0
        self.textures = []
        self.last_picture_line = 0
        self.live_intro = ""
        self.notice_count = 0
        self.empty_image_tags = 0

    def _emit(self, block):
        if len(self.blocks) >= MAX_BLOCKS:
            raise ValueError("article_too_many_blocks")
        self.blocks.append(block)

    def _display(self, asset: dict, prior: dict, tag: str, style: str) -> None:
        """Keep only constrained layout facts, without copying CSS or evaluating it."""
        hints = {}
        if tag == "img" and asset.get("purpose") != "background":
            widths = re.findall(
                r"(?:^|;)\s*width\s*:\s*([1-9]\d{1,3})px\s*(?:!important)?\s*(?=;|$)", style, re.I
            )
            if len(widths) == 1 and 32 <= int(widths[0]) <= 2048:
                hints["display_width"] = int(widths[0])
            if pixels := tiny_inline_width(asset, style):
                hints["icon_width"] = pixels
            # A square alone is insufficient. Require a nearby explicit scan
            # instruction and no intervening illustration.
            start = max(self.last_picture_line, len(self.lines) - 3)
            context = "".join(line[-80:] for line in self.lines[start:])[-80:]
            self.last_picture_line = len(self.lines)
            if (
                not asset.get("purpose")
                and asset.get("source_ratio") == 1
                and self.blocks
                and "line" in self.blocks[-1]
                and re.search(
                    r"(?:扫码(?:报名|注册|参与|关注|加入)|扫描(?:下方)?二维码)[^。！？]{0,48}$",
                    context,
                )
            ):
                hints["purpose"] = "qr"
        if (
            asset.get("purpose") == "background"
            and tag not in VOID
            and re.search(r"(?:^|;)\s*background-repeat\s*:\s*repeat\s*(?=;|$)", style, re.I)
        ):
            hints["tile_chars"] = []
        if asset is prior:
            if hints:
                prior["display_hint"] = hints
        else:
            previous = prior.get("display_hint", {})
            for key in list(previous):
                if key not in hints or (key != "tile_chars" and previous[key] != hints[key]):
                    previous.pop(key)
        if (tiles := prior.get("display_hint", {}).get("tile_chars")) is not None:
            self.textures.append((len(self.stack), tiles, len(tiles), self.chars))
            tiles.append(None)

    def _attachments(self, alt: str = "", tag: str = "", style: str = "") -> None:
        # Drain events, not a deduplicated gallery. A file can have many positions.
        for asset in self.media.assets.values():
            role = asset["role"]
            ref = asset_reference(asset)
            prior = self.assets.setdefault(ref, asset)
            # Never suppress a shared file if any occurrence is an illustration,
            # has a different size, or lacks explicit CSS dimensions.
            if prior.get("css_size") != asset.get("css_size"):
                prior.pop("css_size", None)
            if role not in {"image", "video", "player"}:
                continue
            self._flush()
            if role == "image":
                self._display(asset, prior, tag, style)
            self.counts["image_slots" if role == "image" else "video_slots"] += 1
            if asset.get("purpose") == "background":
                self.counts["backgrounds"] += 1
            self._emit({"ref": ref, **({"alt": alt[:300]} if alt else {})})
        self.media.assets.clear()

    def _flush(self):
        if not self.runs:
            return
        full = "".join(text for text, _ in self.runs)
        line = full.strip()
        runs, self.runs = self.runs, []
        if not line:
            return
        self.lines.append(line)
        attrs = dict(self.stack[-1][1]) if self.stack else {}
        marks = []
        offset = -(len(full) - len(full.lstrip()))
        for text, fmt in runs:
            end = offset + len(text)
            if fmt and end > 0 and offset < len(line):
                marks.append({"start": max(0, offset), "end": min(len(line), end), **fmt})
            offset = end
        if marks:
            attrs["marks"] = marks
        self._emit({"line": len(self.lines), **attrs})

    def handle_data(self, data):
        if self.stack and self.stack[-1][3]:
            return
        self.chars += len("".join(data.split()))
        fmt = self.stack[-1][2] if self.stack else {}
        for i, part in enumerate(data.split("\n")):
            if i:
                self._flush()
            if part:
                self.runs.append((part, fmt))

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "img":
            self.counts["img_tags"] += 1
            self.counts["lazy"] += bool(a.get("data-src") or a.get("data-original"))
        if len(self.stack) > 256:
            raise ValueError("article_layout_too_deep")
        _, style, fmt, hidden = self.stack[-1] if self.stack else ("", {}, {}, False)
        if hidden or tag in HIDDEN:
            self.counts["hidden"] += tag == "img"
            if tag not in VOID:
                self.stack.append((tag, style, fmt, True))
            return
        if tag in BLOCKS or tag in {"hr", "br"}:
            self._flush()
        if tag == "hr":
            self._emit({"style": "divider"})
        if tag == "table":
            self.table += 1
            self.row = 0
        if tag == "tr":
            self.row += 1
            self.column = 0
        if tag in {"td", "th"}:
            self.column += 1
            style = {
                "style": "table_cell",
                "table": self.table,
                "row": self.row,
                "column": self.column,
                "header": tag == "th",
            }
        elif tag in {"blockquote", "figcaption", "li"}:
            style = {
                "style": {"blockquote": "quote", "figcaption": "caption", "li": "list_item"}[tag]
            }
            if tag == "li":
                style["ordered"] = next(
                    (t == "ol" for t, *_ in reversed(self.stack) if t in {"ol", "ul"}), False
                )
        elif re.fullmatch("h[1-6]", tag):
            style = {"style": "heading", "level": int(tag[1])}
        self.media.handle_starttag(tag, attrs)
        if any(asset["role"] == "live_notice" for asset in self.media.assets.values()):
            self.notice_count += 1
            # A rendered index may include the label of a leading reservation card.
            # Do not invent a media slot, booking action or new copy for other pages.
            if tag == "mp-common-videosnap" and not self.blocks and not self.chars:
                fields = [
                    a.get(k, "").strip() for k in ("data-nickname", "data-desc", "data-intro")
                ]
                if all(x and len(x) <= 256 and x.isprintable() for x in fields):
                    self.live_intro = f"{fields[0]}，{fields[1]} 预约 {fields[2]}"
        if tag == "img" and not any(
            asset["role"] == "image" and asset.get("purpose") != "background"
            for asset in self.media.assets.values()
        ):
            self.counts["missing_source"] += 1
            if len(attrs) == 1 and a.get("class", "").split() == ["rich_pages", "wxw-img"]:
                self.empty_image_tags += 1
        self._attachments(a.get("alt", "").strip() if tag == "img" else "", tag, a.get("style", ""))
        if tag not in VOID:
            self.stack.append((tag, style, {**fmt, **_marks(tag, a)}, False))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if tag in BLOCKS:
            self._flush()
        if tag == "video" and not (self.stack and self.stack[-1][3]):
            self.media.handle_endtag(tag)
            self._attachments()
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                while self.textures and self.textures[-1][0] >= index:
                    _, spans, pos, start = self.textures.pop()
                    spans[pos] = self.chars - start
                del self.stack[index:]
                return

    def result(self, previous: str = "") -> tuple[str, dict]:
        """Return the canonical text and layout. Text is referenced by one-based line number."""
        self._flush()
        rules = RULE_VERSION
        if (
            previous
            and self.notice_count == 1
            and self.live_intro
            and self.lines
            and "".join(previous.split())
            == "".join((self.live_intro + "".join(self.lines)).split())
        ):
            self.lines.insert(0, self.live_intro)
            for block in self.blocks:
                if "line" in block:
                    block["line"] += 1
            self._emit({"line": 1, "style": "caption"})
            self.blocks.insert(0, self.blocks.pop())
            self.counts["notice_captions"] = 1
            rules += ".live.1"
        return "\n".join(self.lines), {
            "schema": 1,
            "rules": rules,
            "counts": {
                **self.counts,
                "paragraphs": len(self.lines),
                "image_files": sum(a["role"] == "image" for a in self.assets.values()),
            },
            "blocks": self.blocks,
        }


def reading_layout(fragment: str) -> tuple[str, dict]:
    """Parse one scoped fragment, raising ValueError for excessive content."""
    parser = ReadingParser()
    parser.feed(fragment)
    parser.close()
    return parser.result()
