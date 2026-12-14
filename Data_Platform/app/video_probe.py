"""Offline, bounded video reads. Only verified archives enter FFmpeg."""

import json
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

from . import object_store
from .video_transcript import MAX_AUDIO_SECONDS, VIDEO_FORMATS, download

MAX_TRACKS = 32
MAX_PIXELS = 16_777_216


@contextmanager
def archived_video(key: str, sha: str, mime: str) -> Iterator[Path]:
    """Copy one approved object. Fail before probing on format, size or checksum mismatch."""
    if mime not in VIDEO_FORMATS:
        raise ValueError("unsupported_video")
    with TemporaryDirectory(prefix="video-") as directory:
        path = Path(directory) / "asset"
        reply = object_store.client().get_object(Bucket=object_store.BUCKET, Key=key)
        with closing(reply["Body"]) as stream:
            download(stream, path, sha)
        yield path


def local_input(path: Path, mime: str) -> list[str]:
    """Restrict demuxers to local MP4/WebM, with no playlist or network protocols."""
    if mime not in VIDEO_FORMATS or not path.is_file():
        raise ValueError("unsupported_video")
    return ["-protocol_whitelist", "file", "-f", VIDEO_FORMATS[mime], "-i", str(path.resolve())]


def _ms(value: str | None, fallback: int = 0) -> int:
    if value in (None, "N/A"):
        return fallback
    try:
        return round(Decimal(value) * 1000)
    except (ValueError, OverflowError, InvalidOperation) as exc:
        raise ValueError("bad_timestamp") from exc


def describe(info: dict) -> dict:
    """Normalize ffprobe JSON, retaining native stream PTS. Reject unbounded or audio-only input."""
    fmt = info["format"]
    origin = _ms(fmt.get("start_time"))
    duration = _ms(fmt.get("duration"))
    if not 0 < duration <= MAX_AUDIO_SECONDS * 1000:
        raise ValueError("invalid_duration")
    if len(info["streams"]) > MAX_TRACKS:
        raise ValueError("too_many_tracks")
    tracks = []
    for stream in info["streams"]:
        kind = stream["codec_type"]
        flags = stream.get("disposition", {})
        if kind not in ("video", "audio", "subtitle") or flags.get("attached_pic"):
            continue
        tags = stream.get("tags", {})
        start = _ms(stream.get("start_time"), origin) - origin
        track = {
            "index": int(stream["index"]),
            "kind": kind,
            "codec": stream.get("codec_name", "unknown"),
            "language": str(tags.get("language", "und"))[:16],
            "default": bool(flags.get("default")),
            "time_base": stream.get("time_base"),
            "start_pts": stream.get("start_pts"),
            "start_ms": start,
            "duration_ms": _ms(stream.get("duration")) or None,
        }
        if kind == "video":
            width, height = stream["width"], stream["height"]
            if min(width, height) < 1 or width * height > MAX_PIXELS or max(width, height) > 8192:
                raise ValueError("oversized_frame")
            rotation = next(
                (x["rotation"] for x in stream.get("side_data_list", []) if "rotation" in x),
                tags.get("rotate", 0),
            )
            track.update(
                width=width,
                height=height,
                rotation=int(rotation) % 360,
                fps=stream.get("avg_frame_rate"),
            )
        if kind == "audio":
            track.update(sample_rate=stream.get("sample_rate"), channels=stream.get("channels"))
        tracks.append(track)

    def primary(kind: str) -> int | None:
        choices = [t for t in tracks if t["kind"] == kind]
        return max(choices, key=lambda t: t["default"])["index"] if choices else None

    video = primary("video")
    if video is None:
        raise ValueError("no_video_track")
    return {
        "container": fmt["format_name"],
        "duration_ms": duration,
        "origin_ms": origin,
        "tracks": tracks,
        "video": video,
        "audio": primary("audio"),
        "subtitles": [t["index"] for t in tracks if t["kind"] == "subtitle"],
    }


def probe(path: Path, mime: str) -> dict:
    """Inspect a verified local archive. Decoding, subprocess and timeout errors propagate."""
    fields = (
        "format=format_name,duration,start_time:"
        "stream=index,codec_type,codec_name,time_base,start_pts,start_time,duration,"
        "width,height,avg_frame_rate,sample_rate,channels:"
        "stream_tags=language,rotate:stream_disposition=default,attached_pic:stream_side_data=rotation"
    )
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            fields,
            "-of",
            "json",
            *local_input(path, mime),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=True,
    )
    return describe(json.loads(result.stdout))
