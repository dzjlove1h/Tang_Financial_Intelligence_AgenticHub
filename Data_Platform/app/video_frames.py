"""C3: bounded scans at original frame times with independent tail coverage."""

import hashlib
import re
import subprocess
from pathlib import Path

from .video_probe import local_input

WINDOW_MS = 30_000
MAX_PICKS = 6
WIDTH, HEIGHT = 128, 72
FRAME_REVISION = "pts-128x72-scene18-caption45-max6-v1"


def windows(duration_ms: int) -> list[tuple[int, int]]:
    """Split the presentation timeline into half-open windows, including any short tail."""
    return [
        (start, min(start + WINDOW_MS, duration_ms)) for start in range(0, duration_ms, WINDOW_MS)
    ]


def _preview(path: Path, mime: str, track: int, start: int, end: int) -> list[tuple[int, bytes]]:
    # select retains actual presentation times. fps would fabricate duplicates across holes.
    tail = max(0, (end - start) / 1000 - 0.5)
    filters = (
        f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,0.48)+"
        f"gte(t,{tail:.3f})*gte(t-prev_selected_t,0.05)',"
        f"scale={WIDTH}:{HEIGHT}:flags=area,format=gray,showinfo"
    )
    result = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostdin",
            "-nostats",
            "-loglevel",
            "info",
            "-ss",
            f"{start / 1000:.3f}",
            "-t",
            f"{(end - start) / 1000:.3f}",
            "-threads",
            "2",
            *local_input(path, mime),
            "-map",
            f"0:{track}",
            "-vf",
            filters,
            "-frames:v",
            "80",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        timeout=90,
        check=True,
        capture_output=True,
    )
    times = re.findall(
        rb"\[Parsed_showinfo_[^\]]+\]\s+n:\s*\d+\s+pts:.*?pts_time:([0-9.eE+-]+)", result.stderr
    )
    size = WIDTH * HEIGHT
    if len(times) * size != len(result.stdout):
        raise ValueError("frame_time_mismatch")
    frames = []
    for i, offset in enumerate(times):
        time = start + round(float(offset) * 1000)
        if start <= time < end:
            frames.append((time, result.stdout[i * size : (i + 1) * size]))
    return frames


def scan_window(path: Path, mime: str, info: dict, start: int, end: int) -> dict:
    """Choose endpoints plus major changes. No decoded frame means a visible coverage gap."""
    import numpy as np

    samples = _preview(path, mime, info["video"], start, end)
    picks = []
    previous = None
    for time, raw in samples:
        preview = np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH).astype(np.int16)
        scene = caption = 0.0
        reasons = []
        if previous is not None:
            delta = np.abs(preview - previous)
            scene = float(delta.mean()) / 255
            caption = float(delta[HEIGHT * 2 // 3 :].mean()) / 255
            if scene >= 0.18:
                reasons.append("scene")
            if caption >= 0.045:
                reasons.append("caption_change")
        if time == samples[0][0]:
            reasons.append("first")
        if time == samples[-1][0]:
            reasons.append("last")
        if reasons:
            picks.append(
                {
                    "at_ms": time,
                    "reasons": reasons,
                    "preview_sha256": hashlib.sha256(raw).hexdigest(),
                    "score": round(max(scene, caption), 5),
                }
            )
        previous = preview
    selected = picks
    if len(picks) > MAX_PICKS:
        changes = sorted(picks[1:-1], key=lambda x: -x["score"])
        selected = [
            picks[0],
            *sorted(changes[: MAX_PICKS - 2], key=lambda x: x["at_ms"]),
            picks[-1],
        ]
    return {
        "start_ms": start,
        "end_ms": end,
        "scanned": len(samples),
        "frames": selected,
        "capped": len(picks) > MAX_PICKS,
        "quality": "sampled" if selected else "frame_gap",
    }


def frame_coverage(duration: int, scans: list[dict]) -> dict:
    """Report missing windows and the last tenth separately. Scanning does not imply OCR."""
    expected = windows(duration)
    times = [p["at_ms"] for w in scans for p in w["frames"]]
    covered = {w["start_ms"] for w in scans if w["frames"]}
    missing = [list(span) for span in expected if span[0] not in covered]
    tail = any(9 * duration <= 10 * t < 10 * duration for t in times)
    return {
        "windows": len(expected),
        "sampled_windows": len(expected) - len(missing),
        "gaps_ms": missing,
        "frames": len(times),
        "last_frame_ms": max(times, default=None),
        "tail_sampled": tail,
        "sampled_throughout": not missing and tail,
        "capped_windows": sum(s["capped"] for s in scans),
    }
