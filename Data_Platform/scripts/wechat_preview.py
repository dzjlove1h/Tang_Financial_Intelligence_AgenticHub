"""Preserve known text while placing only the media visible in a signed article preview."""

from bisect import bisect_left

from scripts.wechat_layout import MAX_BLOCKS
from scripts.wechat_response import RULE_VERSION

PREVIEW_RULES = RULE_VERSION + ".preview.1"


def _text(line: str) -> str:
    return "".join(line.split())


def _marks(marks: list[dict], source: str, retained: str) -> list[dict]:
    # Offsets count Unicode code points. A prefix can end in the middle of
    # a sentence. Never extend a style or a link beyond the observed text.
    before = [i for i, c in enumerate(source) if not c.isspace()]
    after = [i for i, c in enumerate(retained) if not c.isspace()]
    result = []
    for mark in marks:
        first = bisect_left(before, mark["start"])
        end = bisect_left(before, mark["end"])
        if end > first:
            result.append({**mark, "start": after[first], "end": after[end - 1] + 1})
    return result


def align_preview(text: str, layout: dict, retained: str) -> tuple[str, dict]:
    """Keep the original body verbatim. Reject any ambiguous media position or textual conflict."""
    prefix, known = _text(text), _text(retained)
    counts = {**layout["counts"], "preview_chars": len(prefix)}
    layout = {**layout, "rules": PREVIEW_RULES, "counts": counts, "coverage": "preview"}
    if not known or text == retained or (len(prefix) > len(known) and prefix.startswith(known)):
        return text, layout
    if not prefix or not known.startswith(prefix):
        raise ValueError("article_text_conflict")
    observed, lines = text.split("\n"), retained.split("\n")
    blocks = []
    index = 0
    for pos, block in enumerate(layout["blocks"]):
        if "line" not in block:
            blocks.append(block)
            continue
        source = observed[block["line"] - 1]
        while index < len(lines) and not lines[index].strip():
            index += 1
            blocks.append({"line": index})
        if index >= len(lines):
            raise ValueError("article_layout_conflict")
        line = lines[index]
        # An incomplete last line can be extended only when no subsequent
        # image, divider, or video might be moved across the new text.
        if _text(line) != _text(source) and not (
            pos == len(layout["blocks"]) - 1 and _text(line).startswith(_text(source))
        ):
            raise ValueError("article_layout_conflict")
        index += 1
        slot = {**block, "line": index}
        if block.get("marks"):
            slot["marks"] = _marks(block["marks"], source, line)
        blocks.append(slot)
    if len(blocks) + len(lines) - index > MAX_BLOCKS:
        raise ValueError("article_too_many_blocks")
    blocks.extend({"line": n} for n in range(index + 1, len(lines) + 1))
    counts.update(
        preview_paragraphs=counts["paragraphs"],
        paragraphs=len(lines),
        retained_chars=len(known) - len(prefix),
    )
    return retained, {**layout, "blocks": blocks}
