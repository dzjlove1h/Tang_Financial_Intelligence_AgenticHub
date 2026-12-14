"""C2: local speech recognition independent of subtitle availability."""

import subprocess
import sys
from pathlib import Path

from .video_probe import local_input
from .video_transcript import PCM_BYTES_PER_SECOND

ASR_REVISION = "paraformer-zh-onnx-v2.0.4-energy20ms-context1-v1"
BYTES_MS = PCM_BYTES_PER_SECOND // 1000


def _decode(path: Path, mime: str, index: int, start: int, end: int) -> bytes:
    return subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-ss",
            f"{start / 1000:.3f}",
            *local_input(path, mime),
            "-map",
            f"0:{index}",
            "-vn",
            "-t",
            f"{(end - start) / 1000:.3f}",
            "-af",
            "aresample=16000:async=1:first_pts=0",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        check=True,
        timeout=90,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ).stdout


def _recognize(pcm: bytes) -> str:
    # Reject incomplete mounts before constructing the model. No hub or online fallback.
    required = ("am.mvn", "model_quant.onnx", "config.yaml", "tokens.json")
    if not all((Path("/models/paraformer") / item).is_file() for item in required):
        raise ValueError("asr_not_installed")
    result = subprocess.run(
        [sys.executable, "-m", "app.video_audio"],
        input=pcm,
        capture_output=True,
        check=True,
        timeout=120,
    )
    return result.stdout.decode("utf8")


if __name__ == "__main__":
    from contextlib import redirect_stdout

    from .media import recognize_paraformer

    with redirect_stdout(sys.stderr):
        transcript = recognize_paraformer(sys.stdin.buffer.read())
    sys.stdout.write(transcript)


def speech_window(path: Path, mime: str, info: dict, start: int, end: int) -> dict:
    """Return one bounded 16 kHz speech checkpoint. Never substitute subtitle text on error."""
    import numpy as np

    index = info["audio"]
    result = {
        "track": index,
        "start_ms": start,
        "end_ms": end,
        "kind": "speech",
        "text": "",
        "precision": "segment",
        "decoded_ms": 0,
    }
    if index is None:
        return dict(result, quality="no_audio")
    track = next(t for t in info["tracks"] if t["index"] == index)
    lower = max(0, track["start_ms"])
    upper = info["duration_ms"]
    if track["duration_ms"] is not None:
        upper = min(upper, track["start_ms"] + track["duration_ms"])
    if start >= upper or end <= lower:
        return dict(result, quality="outside_track")
    start, end = max(lower, start), min(upper, end)
    left, right = max(lower, start - 1000), min(upper, end + 1000)
    result.update(start_ms=start, end_ms=end, context_ms=[left, right], language=track["language"])
    pcm = _decode(path, mime, index, left, right)
    core = pcm[(start - left) * BYTES_MS : (end - left) * BYTES_MS]
    result["decoded_ms"] = len(core) // BYTES_MS
    if not core or result["decoded_ms"] + 100 < end - start:
        return dict(result, quality="audio_gap")
    # Classify the core alone: speech in the overlap cannot fill a silent window.
    samples = np.frombuffer(core, dtype="<i2").astype(np.float32) / 32768.0
    blocks = np.pad(samples, (0, -samples.size % 320)).reshape(-1, 320)
    active = np.flatnonzero(np.sqrt(np.mean(blocks**2, axis=1)) >= 0.002)
    if not active.size:
        return dict(result, quality="silence")
    if track["language"] not in ("und", "zh", "chi", "zho", "cmn"):
        return dict(result, quality="language_unavailable")
    first = max(left, start + int(active[0]) * 20 - 1000)
    last = min(right, start + (int(active[-1]) + 1) * 20 + 1000)
    text = _recognize(pcm[(first - left) * BYTES_MS : (last - left) * BYTES_MS]).strip()
    return dict(result, text=text, quality="candidate" if text else "unrecognized")
