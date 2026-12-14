"""C6: combine independently recoverable speech, subtitle and frame checkpoints."""

import hashlib
import subprocess
from pathlib import Path

from . import evidence_ocr
from .analysis_manifest import digest
from .video_audio import speech_window
from .video_cache import Checkpoints
from .video_frames import frame_coverage, scan_window, windows
from .video_probe import probe
from .video_text import frame_png, inspect_png, read_subtitles
from .video_timeline import MAX_EVENTS, align

MEDIA_ERRORS = (ValueError, KeyError, IndexError, RuntimeError, OSError, subprocess.SubprocessError)


def _error(exc: Exception) -> str:
    if isinstance(exc, subprocess.TimeoutExpired):
        return "timeout"
    if isinstance(exc, ValueError) and str(exc) in {
        "audio_gap",
        "invalid_duration",
        "invalid_cue",
        "asr_not_installed",
        "frame_time_mismatch",
        "unsupported_video",
        "engine_changed",
        "frame_text_limit",
        "subtitle_limit",
        "frame_gap",
    }:
        return str(exc)
    return "media_failed"


def process_video(path: Path, mime: str, cache: Checkpoints) -> dict:
    """Recover each local step. Lease, authorization and DB errors propagate; media errors stay local."""
    info = cache.step("probe", "probe", lambda: probe(path, mime))
    duration = info["duration_ms"]
    events = []
    issues = []
    audio = []
    scans = []
    captions = []
    frame_times = []
    bytes_used = 0

    def add(item: dict, ref: list) -> None:
        nonlocal bytes_used
        if item["text"]:
            bytes_used += len(str(item).encode())
            if len(events) >= MAX_EVENTS or bytes_used > 32 * 1024 * 1024:
                raise OverflowError("timeline_limit")
            events.append({**item, "ref": digest([cache.sha, *ref])})

    for track in info["tracks"]:
        if track["kind"] != "subtitle":
            continue
        index = track["index"]
        try:
            cues = cache.step(
                "subtitles", index, lambda: {"items": read_subtitles(path, mime, track, duration)}
            )["items"]
        except MEDIA_ERRORS as exc:
            issues.append({"stage": "subtitles", "track": index, "code": _error(exc)})
            continue
        captions.append({"track": index, "language": track["language"], "cues": len(cues)})
        for i, cue in enumerate(cues):
            add(cue, ["subtitle", index, i])

    def read_frame(at: int) -> dict:
        # A retained frame can still be used. A cache miss must not decode or store a blank.
        if evidence_ocr.recognize_png is None:
            return {"quality": "ocr_disabled"}
        png = frame_png(path, mime, info["video"], at)
        sha = hashlib.sha256(png).hexdigest()
        result = cache.step("frame_ocr", sha, lambda: inspect_png(png))
        return {"image_sha256": sha, **result}

    for start, end in windows(duration):
        span = [start, end]
        if info["audio"] is not None:
            try:
                speech = cache.step(
                    "speech", span, lambda: speech_window(path, mime, info, start, end)
                )
                audio.append({k: v for k, v in speech.items() if k != "text"})
                if speech["quality"] not in ("candidate", "silence", "outside_track"):
                    issues.append({"stage": "speech", "span_ms": span, "code": speech["quality"]})
                add(speech, ["speech", start])
            except MEDIA_ERRORS as exc:
                issues.append({"stage": "speech", "span_ms": span, "code": _error(exc)})
        try:
            scan = cache.step("scan", span, lambda: scan_window(path, mime, info, start, end))
        except MEDIA_ERRORS as exc:
            issues.append({"stage": "scan", "span_ms": span, "code": _error(exc)})
            continue
        scans.append(scan)
        if not scan["frames"]:
            issues.append({"stage": "scan", "span_ms": span, "code": "frame_gap"})
        for frame in scan["frames"]:
            at = frame["at_ms"]
            entry = {"at_ms": at, "reasons": frame["reasons"], "ocr": "failed"}
            frame_times.append(entry)
            try:
                image = cache.step("frame", at, lambda: read_frame(at))
            except MEDIA_ERRORS as exc:
                issues.append({"stage": "frame", "at_ms": at, "code": _error(exc)})
                continue
            if image.get("quality") == "ocr_disabled":
                entry["ocr"] = "unavailable"
                continue
            entry.update(
                ocr="no_text" if image["no_text"] else "candidate",
                chart_candidate=image["chart_candidate"],
            )
            for i, line in enumerate(image["lines"]):
                add(
                    {**line, "start_ms": at, "end_ms": at, "track": info["video"]}, ["frame", at, i]
                )
        cache.done += 1

    groups = align(events, duration)
    frames = frame_coverage(duration, scans)
    frames.update(
        ocr_frames=sum(p["ocr"] in {"no_text", "candidate"} for p in frame_times),
        ocr_unavailable_frames=sum(p["ocr"] == "unavailable" for p in frame_times),
        chart_candidates=sum(bool(p.get("chart_candidate")) for p in frame_times),
        visual_model_frames=0,
    )
    possible_conflicts = sum(bool(g["possible_conflicts"]) for g in groups)
    uncertain = sum(g["quality"] == "uncertain" for g in groups)
    coverage = {
        "duration_ms": duration,
        "frames": frames,
        "audio": {
            "track": info["audio"],
            "decoded_ms": sum(a["decoded_ms"] for a in audio),
            "speech_segments": sum(a["quality"] == "candidate" for a in audio),
            "silent_windows": sum(a["quality"] == "silence" for a in audio),
        },
        "subtitle_tracks": len(info["subtitles"]),
        "subtitle_tracks_read": len(captions),
        "subtitle_cues": sum(c["cues"] for c in captions),
        "groups": len(groups),
        "sources": len(events),
        "possible_conflict_groups": possible_conflicts,
        "uncertain_groups": uncertain,
        "errors": len(issues),
        "new_units": cache.written,
        "reused_units": cache.reused,
        "state": "partial"
        if issues or not frames["sampled_throughout"] or not events
        else "succeeded",
    }
    cache.publish(
        {
            "probe": info,
            "coverage": coverage,
            "audio_windows": audio,
            "subtitle_streams": captions,
            "frame_times": frame_times,
            "issues": issues,
        },
        groups,
    )
    return coverage
