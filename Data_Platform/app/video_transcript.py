"""Extract time-coded subtitles, speech and keyframe text from a local video."""

import hashlib
import re
import subprocess
from array import array
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

PCM_BYTES_PER_SECOND = 32_000
MAX_VIDEO_BYTES = 1024 * 1024 * 1024
MAX_AUDIO_SECONDS = 4 * 60 * 60
VIDEO_FORMATS = {"video/mp4": "mov", "video/webm": "matroska"}
PCM_WINDOW = PCM_BYTES_PER_SECOND // 4


@dataclass(frozen=True)
class Segment:
    kind: str
    start_ms: int
    end_ms: int

    def label(self) -> str:
        def clock(stamp: int) -> str:
            minutes, seconds = divmod(stamp // 1000, 60)
            return f"{minutes:02}:{seconds:02}"

        start, end = clock(self.start_ms), clock(self.end_ms)
        duration = start if self.start_ms == self.end_ms else f"{start}–{end}"
        return f"画面识别 [{duration}]" if self.kind == "frame" else f"[{duration}]"


@dataclass(frozen=True)
class VideoTranscript:
    text: str
    complete: bool


def download(stream: BinaryIO, path: Path, expected_hash: str) -> None:
    """Stream the archived asset to disk while verifying its recorded checksum."""
    digest = hashlib.sha256()
    size = 0
    with path.open("wb") as target:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            if size > MAX_VIDEO_BYTES:
                raise ValueError("Video exceeds worker size limit")
            digest.update(block)
            target.write(block)
    if digest.hexdigest() != expected_hash:
        raise ValueError("Checksum mismatch")


def timed_subtitles(command: list[str]) -> list[tuple[Segment, str]]:
    result = subprocess.run(
        [*command, "-map", "0:s:0", "-f", "webvtt", "pipe:1"],
        capture_output=True,
        timeout=45,
        check=False,
    )
    if result.returncode:
        return []

    def milliseconds(timestamp: str) -> int:
        *higher, seconds = timestamp.split(":")
        return int(float(seconds) * 1000) + sum(
            int(n) * 60**i * 1000 for i, n in enumerate(reversed(higher), 1)
        )

    lines = []
    for cue in result.stdout.decode("utf-8", "replace").split("\n\n"):
        match = re.search(r"(?m)^([0-9:.]+) --> ([0-9:.]+).*\n([\s\S]+)", cue)
        if not match:
            continue
        text = re.sub(r"<[^>]+>", "", match[3]).strip()
        if text:
            lines.append((Segment("speech", milliseconds(match[1]), milliseconds(match[2])), text))
    return lines


def audio_segments(path: Path) -> Iterator[tuple[Segment, bytes]]:
    """Find quiet boundaries around 45 seconds and keep original time offsets."""
    size = path.stat().st_size
    with path.open("rb") as audio:
        offset = 0
        while offset < size:
            boundary = min(offset + 45 * PCM_BYTES_PER_SECOND, size)
            if size - boundary > 4 * PCM_BYTES_PER_SECOND:
                first = boundary - 6 * PCM_BYTES_PER_SECOND
                last = min(boundary + 8 * PCM_BYTES_PER_SECOND, size)
                audio.seek(first)
                silence = []
                for start in range(first, last - PCM_WINDOW + 1, PCM_WINDOW):
                    values = array("h", audio.read(PCM_WINDOW))
                    energy = sum(abs(sample) for sample in values) // len(values)
                    silence.append((energy, abs(boundary - start), start))
                if silence:
                    boundary = min(silence)[2]
            else:
                boundary = size
            audio.seek(offset)
            segment = Segment(
                "speech",
                offset * 1000 // PCM_BYTES_PER_SECOND,
                boundary * 1000 // PCM_BYTES_PER_SECOND,
            )
            yield segment, audio.read(boundary - offset)
            offset = boundary


def keyframes(command: list[str], directory: Path) -> Iterator[tuple[Segment, bytes]]:
    filters = "fps=2,scale='min(1280,iw)':-2,select='eq(n,0)+gt(scene,0.18)*gte(t-prev_selected_t,2)+gte(t-prev_selected_t,45)',showinfo"
    result = subprocess.run(
        [
            *command,
            "-an",
            "-vf",
            filters,
            "-frames:v",
            "12",
            "-fps_mode",
            "vfr",
            str(directory / "frame-%02d.png"),
        ],
        capture_output=True,
        timeout=180,
        check=False,
    )
    stamps = re.findall(rb"\bn:\s*\d+.*?\bpts_time:([0-9.]+)", result.stderr)
    for timestamp, path in zip(stamps, sorted(directory.glob("frame-*.png")), strict=False):
        position = int(float(timestamp) * 1000)
        yield Segment("frame", position, position), path.read_bytes()


def transcribe_video(
    path: Path,
    mime: str,
    recognize: Callable[[Segment, bytes], str],
    subtitles: list[tuple[Segment, str]] | None = None,
) -> VideoTranscript:
    """Prefer time-coded subtitles, then recognize audio and selected visual changes."""
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "info",
        "-protocol_whitelist",
        "file,pipe",
        "-f",
        VIDEO_FORMATS[mime],
        "-i",
        str(path),
    ]
    output = list(subtitles or timed_subtitles(command))
    complete = True
    if not output:
        pcm = path.parent / "audio.pcm"
        extraction = subprocess.run(
            [
                *command,
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-t",
                str(MAX_AUDIO_SECONDS + 1),
                "-f",
                "s16le",
                str(pcm),
            ],
            capture_output=True,
            timeout=300,
            check=False,
        )
        if extraction.returncode == 0 and pcm.stat().st_size:
            if pcm.stat().st_size > MAX_AUDIO_SECONDS * PCM_BYTES_PER_SECOND:
                with pcm.open("r+b") as truncated:
                    truncated.truncate(MAX_AUDIO_SECONDS * PCM_BYTES_PER_SECOND)
                complete = False
            for segment, audio in audio_segments(pcm):
                try:
                    output.append((segment, recognize(segment, audio)))
                except (RuntimeError, ValueError, subprocess.SubprocessError):
                    complete = False
    seen_frames = set()
    try:
        for segment, image in keyframes(command, path.parent):
            text = recognize(segment, image)
            key = "".join(text.split())
            if key and key not in seen_frames:
                seen_frames.add(key)
                output.append((segment, text))
    except (RuntimeError, ValueError, subprocess.SubprocessError):
        complete = False
    text = "\n".join(
        f"{segment.label()} {value}"
        for segment, value in sorted(output, key=lambda item: item[0].start_ms)
        if value
    )
    return VideoTranscript(text, complete and bool(text))
