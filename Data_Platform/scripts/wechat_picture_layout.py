"""Recover only ordered placements supported by both retained lines and article metadata."""

import re
from collections import defaultdict
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from scripts.wechat_layout import MAX_BLOCKS, asset_reference
from scripts.wechat_media import ArticleMedia
from scripts.wechat_picture_list import Picture, picture_list
from scripts.wechat_preview import PREVIEW_RULES


class _Position(NamedTuple):
    before: int  # zero-based index into the preserved text; len(lines) is after the last line
    basis: str
    purpose: str = ""


_CREDIT = re.compile(
    r"^(?:.{1,70}[。 ，、｜|])?(?:图片来源|图源|摄影|供图|Photo credit)\s*[：:]\s*\S", re.I
)
_RANK = re.compile(r"^([1-9]\d{0,2})[.．]\s*(.+?)(?:[（(]|$)")


def _photo(pic):
    return pic.width >= 240 and 0.3 <= pic.height / pic.width <= 3


def _blank_runs(lines, visible):
    # The last visible paragraph can end partway through a retained line.
    # Never place a new image before or inside that paragraph.
    gaps = []
    blanks = 0
    for i, line in enumerate(lines):
        if visible > 0:
            visible -= len("".join(line.split()))
        elif not line:
            blanks += 1
        elif blanks:
            gaps.append((i, blanks))
            blanks = 0
    return gaps


def _ranked_feature(account, lines, gaps, pictures):
    """Recognise a ranked magazine feature with photo credits and a recurring end panel."""
    if len(gaps) < 7 or len(pictures) < 11:
        return None
    # The rights notice, follow prompt, recommendations and download caption
    # are distinct anchors. The QR belongs AFTER the final caption.
    (credits, c), (follow, f), (download, d) = gaps[-3:]
    if not (
        c == 1
        and f == 2
        and d >= 5
        and lines[credits] in {"本文译自：", "本文译自:"}
        and follow - credits >= 5
        and "转载" in lines[follow - f - 1]
        and lines[follow : follow + 3] == [f"关注《{account}》微信公众号", "精彩资讯永不错过", "▽"]
        and download == follow + 3 + d == len(lines) - 1
        and re.fullmatch(r"长按图片扫码下载.{1,40}APP", lines[download], re.I)
    ):
        return None
    quote, header, *banners, dots, qr = pictures[-7:]
    if not (
        0.3 < quote.height / quote.width < 0.5
        and 0.07 < header.height / header.width < 0.15
        and all(0.2 < b.height / b.width < 0.26 for b in banners)
        and len({b.width for b in banners}) == 1
        and max(b.height for b in banners) - min(b.height for b in banners) <= 2
        and dots.height / dots.width < 0.05
        and _gif(dots)
        and 0.3 < qr.height / qr.width < 0.4
    ):
        return None

    (start, space), *body = gaps[:-3]
    if space != 1 or not re.match(r"^1[.．]\s*\S", lines[start]):
        return None
    photos = []
    headings = []
    for i, n in body:
        if not headings and n == 1 and _CREDIT.match(lines[i]):
            photos.append(i)
        elif n == 2 and 2 <= len(lines[i]) <= 36 and not re.search(r"[。！？：:]", lines[i]):
            headings.append(i)
        else:
            return None
    # One photo or number per gap, two separators and the seven end-panel positions.
    if not photos or len(headings) < 2 or len(pictures) != len(body) + 2 + 7:
        return None
    # Both edges of the ranked list must be the very same separator.
    divider, *rest = pictures[:-7]
    illustrations, end, numbers = rest[: len(photos)], rest[len(photos)], rest[len(photos) + 1 :]
    if not (
        divider == end
        and 0.03 < divider.height / divider.width < 0.1
        and all(map(_photo, illustrations))
        and len({(p.width, p.height) for p in numbers}) == 1
        and 0.08 < numbers[0].height / numbers[0].width < 0.15
        and len({p.url for p in numbers}) == len(headings)
    ):
        return None
    ranks = []
    rank = 0
    last_name = ""
    credited = set()
    for i in range(start, headings[0]):
        match = _RANK.match(lines[i])
        if match:
            current = int(match[1])
            name = match[2].strip()
            if current not in (rank, rank + 1) or (current == rank and name != last_name):
                return None
            ranks.append(i)
            last_name = name
            rank = current
        if i in photos:
            if not last_name or lines[i].split("。", 1)[0] != last_name or rank in credited:
                return None
            credited.add(rank)
    if rank < 2:
        return None
    positions = [
        _Position(start, "boundary", "decoration"),
        *(_Position(i, "caption") for i in photos),
        _Position(headings[0], "boundary", "decoration"),
        *(_Position(i, "section", "decoration") for i in headings),
        _Position(follow, "template"),
        _Position(download, "template", "decoration"),
        *(_Position(download, "template", "promotion") for _ in banners),
        _Position(download, "template", "decoration"),
        _Position(len(lines), "template", "qr"),
    ]
    return positions, ranks, headings


def _gif(pic: Picture) -> bool:
    return parse_qs(urlsplit(pic.url).query).get("wx_fmt") == ["gif"]


def _plan(account, lines, visible, pictures):
    gaps = _blank_runs(lines, visible)
    if (
        len(gaps) == len(pictures)
        and all(n == 1 and _CREDIT.match(lines[i]) for i, n in gaps)
        and all(map(_photo, pictures))
    ):
        return [_Position(i, "caption") for i, _ in gaps], [], []
    return _ranked_feature(account, lines, gaps, pictures)


def _add_positions(plan, pictures, assets, layout, lines):
    positions, ranks, headings = plan
    extra = ArticleMedia()
    existing = {a["url"] for a in assets if a["role"] == "image"}
    insert = defaultdict(list)
    styles = {i: {"style": "heading", "level": 2} for i in ranks}
    styles.update({i: {"style": "heading", "level": 1} for i in headings})
    for pic, position in zip(pictures, positions, strict=True):
        metadata = {"source_width": pic.width, "source_ratio": pic.height / pic.width}
        if position.purpose:
            metadata["purpose"] = position.purpose
        if _gif(pic):
            metadata["format_hint"] = "gif"
        extra.add("image", pic.url, **metadata)
        asset = extra.assets[("image", pic.url, "")]
        slot = {"ref": asset_reference(asset), "placement_basis": position.basis}
        if position.basis == "caption":
            styles[position.before] = {"style": "caption"}
            slot["alt"] = lines[position.before][:200]
        insert[position.before].append(slot)
    blocks = []
    for original in layout["blocks"]:
        if "line" in original:
            index = original["line"] - 1
            blocks.extend(insert.pop(index, []))
            original = {**original, **styles.get(index, {})}
        blocks.append(original)
    blocks.extend(insert.pop(len(lines), []))
    if insert or len(blocks) > MAX_BLOCKS:
        raise ValueError("article_layout_conflict")
    assets.extend(a for a in extra.assets.values() if a["url"] not in existing)
    layout.update(blocks=blocks, rules=PREVIEW_RULES + ".pictures.1")
    layout["counts"].update(
        reconstructed_slots=len(positions),
        unplaced_slots=0,
        image_slots=layout["counts"]["image_slots"] + len(positions),
        image_files=sum(a["role"] == "image" for a in assets),
    )


def complete_pictures(
    scripts: list[str], article: dict, text: str, assets: list[dict], layout: dict
) -> None:
    """Supplement aligned preview blocks in place. Never guess a partial plan or append a gallery."""
    counts = layout["counts"]
    try:
        pictures = picture_list(scripts, article["title"])
    except ValueError:
        counts["picture_list_invalid"] = True
        return
    if not pictures:
        return
    images = {asset_reference(a): a["url"] for a in assets if a["role"] == "image"}
    observed = [images[b["ref"]] for b in layout["blocks"] if b.get("ref") in images]
    counts.update(
        manifest_slots=len(pictures),
        manifest_files=len({p.url for p in pictures}),
        dom_image_slots=len(observed),
    )
    vectors = sum(not p.width for p in pictures)
    if vectors:
        counts["manifest_decorations"] = vectors
    if observed != [p.url for p in pictures[: len(observed)]]:
        counts["picture_prefix_mismatch"] = True
        return
    remaining = pictures[len(observed) :]
    counts["unplaced_slots"] = sum(p.width > 0 for p in remaining)
    if (
        not observed
        or not remaining
        or any(not p.width for p in remaining)
        or not counts.get("retained_chars")
        or counts["missing_source"]
        or counts["video_slots"]
    ):
        return
    lines = [line.strip() for line in text.split("\n")]
    plan = _plan(article["account"], lines, counts["preview_chars"], remaining)
    if plan:
        _add_positions(plan, remaining, assets, layout, lines)
