"""C4: text subtitles and *candidate* on-screen text, never inferred financial values."""

import html
import io
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import evidence_ocr
from .video_probe import local_input

TEXT_REVISION = "vtt-multitrack-ocr-lines-region-v1"
VTT_LIMIT = 4 * 1024 * 1024
MAX_CUES = 25000


def _time(value: str) -> int:
    *clock, seconds = value.split(":")
    return round(float(seconds) * 1000) + sum(
        int(part) * 1000 * 60**i for i, part in enumerate(reversed(clock), 1)
    )


def parse_cues(raw: str, track: dict, duration: int) -> list[dict]:
    """Read timed cues, preserving languages and signs. Reject timestamps outside the clip."""
    cues = []
    for chunk in re.split(r"\n\s*\n", raw.replace("\r", "")):
        if "-->" not in chunk:
            continue
        match = re.search(r"(?m)^([0-9:.]+) --> ([0-9:.]+).*\n([\s\S]+)", chunk)
        if not match:
            raise ValueError("invalid_cue")
        start, end = _time(match[1]), _time(match[2])
        if not 0 <= start < end or start >= duration:
            raise ValueError("invalid_cue")
        text = html.unescape(re.sub(r"<[^>]+>", "", match[3])).strip().replace("\x00", "")
        if not text:
            continue
        if len(cues) >= MAX_CUES or len(text) > 8192:
            raise ValueError("subtitle_limit")
        cues.append(
            {
                "kind": "subtitle",
                "track": track["index"],
                "language": track["language"],
                "start_ms": start,
                "end_ms": min(end, duration),
                "text": text,
                "quality": "candidate",
            }
        )
    return cues


def read_subtitles(path: Path, mime: str, track: dict, duration: int) -> list[dict]:
    """Extract one text track. Unsupported image tracks fail independently of ASR."""
    with TemporaryDirectory() as tmp:
        dest = Path(tmp) / "cues.vtt"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-copyts",
                "-start_at_zero",
                *local_input(path, mime),
                "-map",
                f"0:{track['index']}",
                "-fs",
                str(VTT_LIMIT + 16384),
                "-f",
                "webvtt",
                str(dest),
            ],
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=60,
        )
        if dest.stat().st_size > VTT_LIMIT:
            raise ValueError("subtitle_limit")
        return parse_cues(dest.read_text(encoding="utf8"), track, duration)


def frame_png(path: Path, mime: str, index: int, at: int) -> bytes:
    """Seek to a sampled frame and check the decoded PTS. Refuse time-shifted replacements."""
    before = max(0, at - 1)
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-nostats",
            "-loglevel",
            "info",
            "-ss",
            f"{before / 1000:.3f}",
            "-threads",
            "2",
            *local_input(path, mime),
            "-map",
            f"0:{index}",
            "-vf",
            "scale='min(1600,iw)':'min(1600,ih)':force_original_aspect_ratio=decrease,showinfo",
            "-frames:v",
            "1",
            "-c:v",
            "png",
            "-threads",
            "1",
            "-f",
            "image2pipe",
            "pipe:1",
        ],
        capture_output=True,
        timeout=60,
        check=True,
    )
    match = re.search(
        rb"\[Parsed_showinfo_[^\]]+\]\s+n:\s*0\s+pts:.*?pts_time:([0-9.eE+-]+)", result.stderr
    )
    if not match or not result.stdout or abs(before + round(float(match[1]) * 1000) - at) > 2:
        raise ValueError("frame_time_mismatch")
    return result.stdout


def inspect_png(png: bytes) -> dict:
    """Keep OCR boxes and confidence per line. Flag possible charts without certifying numbers."""
    if evidence_ocr.recognize_png is None:
        raise ValueError("local_ocr_removed")
    from PIL import Image

    with Image.open(io.BytesIO(png), formats=("PNG",)) as image:
        width, height = image.size
    words = evidence_ocr.recognize_png(png, width, height)
    if len(words) > 1500:
        raise ValueError("frame_text_limit")
    grouped = {}
    for word in words:
        grouped.setdefault(tuple(word["structured"]["line"]), []).append(word)
    lines = []
    for group in grouped.values():
        box = [(min if i < 2 else max)(w["bbox"][i] for w in group) for i in range(4)]
        kind = "burned_caption_candidate" if box[1] >= 0.66 else "screen_text"
        quality = "uncertain" if any(w["quality"] == "uncertain" for w in group) else "candidate"
        lines.append(
            {
                "kind": kind,
                "bbox": box,
                "quality": quality,
                "words": group,
                "text": " ".join(w["text"] for w in group),
            }
        )
    text = " ".join(w["text"] for w in words)
    possible = len(re.findall(r"\d+(?:[.,]\d+)*", text)) >= 2 or bool(
        re.search(r"[%￥$亿万]|EPS|EBIT", text, re.I)
    )
    return {
        "width": width,
        "height": height,
        "lines": lines,
        "chart_candidate": possible,
        "no_text": not lines,
        "verified_financial_data": False,
    }
