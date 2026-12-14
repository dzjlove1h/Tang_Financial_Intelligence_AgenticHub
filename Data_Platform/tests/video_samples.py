"""Generate original local fixtures with FFmpeg, never read the content archive."""

import subprocess
from pathlib import Path


def render(
    path: Path,
    *,
    duration: float = 3,
    audio: str | None = None,
    subs: bool = False,
    visual: str = "color=white:s=320x180:r=5",
) -> Path:
    """Build a synthetic MP4, optionally with audio and two timed text cues."""
    args = ["-f", "lavfi", "-i", visual]
    if audio:
        args += ["-f", "lavfi", "-i", audio]
    if subs:
        srt = path.with_suffix(".srt")
        srt.write_text(
            "1\n00:00:00,100 --> 00:00:01,300\nEPS 1.20\n\n2\n00:00:01,500 --> 00:00:02,500\nEPS 1.50\n",
            encoding="utf8",
        )
        args += ["-i", str(srt), "-metadata:s:s:0", "language=eng", "-c:s", "mov_text"]
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            *args,
            "-t",
            str(duration),
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        timeout=45,
    )
    return path
