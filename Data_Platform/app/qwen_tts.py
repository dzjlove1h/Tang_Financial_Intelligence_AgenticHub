"""Adapter for the asynchronous local Qwen3-TTS service."""

import json
import os
import shutil
import subprocess
import time
import wave
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import UUID

MODEL = "Qwen3-TTS-12Hz-0.6B-CustomVoice"
VOICES = {
    "Vivian": "明亮女声",
    "Serena": "温柔女声",
    "Uncle_Fu": "成熟男声",
    "Dylan": "青年男声",
}
LANGUAGES = {"zh-CN": "Chinese", "en-US": "English"}
CHUNK_CHARACTERS = 400


def text_chunks(text: str) -> Iterator[str]:
    """Split long input at nearby sentence boundaries without dropping text."""
    while len(text) > CHUNK_CHARACTERS:
        end = max(text.rfind(mark, 0, CHUNK_CHARACTERS) for mark in "。！？；.!?\n") + 1
        end = end if end >= CHUNK_CHARACTERS // 2 else CHUNK_CHARACTERS
        yield text[:end]
        text = text[end:]
    if text:
        yield text


def fetch_chunk(
    base: str,
    text: str,
    language: str,
    voice: str,
    destination: Path,
    register_task: Callable[[str, str], None],
) -> None:
    """Submit one chunk to Qwen and download its WAV or raise on failure."""
    request = Request(
        base + "/tts/tasks",
        data=json.dumps({"text": text, "language": LANGUAGES[language], "speaker": voice}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=15) as response:
        task_id = UUID(json.load(response)["task_id"]).hex
    register_task(base, task_id)
    status_url = f"{base}/tts/tasks/{task_id}"
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        with urlopen(status_url, timeout=15) as response:
            status = json.load(response)["status"]
        if status == "completed":
            with (
                urlopen(status_url + "/audio", timeout=45) as response,
                destination.open("wb") as out,
            ):
                shutil.copyfileobj(response, out)
            return
        if status == "failed":
            raise RuntimeError("tts_provider_failed")
        if status not in ("queued", "running", "processing"):
            raise ValueError("tts_provider_invalid_status")
        time.sleep(2)
    raise TimeoutError("tts_provider_timeout")


def delete_task(base: str, task_id: str) -> None:
    """Remove a tracked Qwen task and its WAV. An already absent task counts as removed."""
    request = Request(f"{base}/tts/tasks/{UUID(task_id).hex}", method="DELETE")
    try:
        with urlopen(request, timeout=5):
            pass
    except HTTPError as error:
        if error.code != 404:
            raise


def render(
    text: str,
    language: str,
    voice: str,
    output: Path,
    keep_lease: Callable[[], None],
    register_task: Callable[[str, str], None],
) -> float:
    """Synthesize the complete text and store one lossless, seekable FLAC."""
    base = os.getenv("DP_TTS_BASE_URL", "http://host.docker.internal:8008").rstrip("/")
    endpoint = urlsplit(base)
    if (
        endpoint.scheme not in ("http", "https")
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("invalid_tts_base_url")
    part = output.with_name("part.wav")
    joined = output.with_name("joined.wav")
    writer = None
    audio_format = None
    with ExitStack() as files:
        for text_part in text_chunks(text):
            if not text_part.strip():
                continue
            keep_lease()
            fetch_chunk(base, text_part, language, voice, part, register_task)
            with wave.open(str(part), "rb") as reader:
                current_format = reader.getnchannels(), reader.getsampwidth(), reader.getframerate()
                if not reader.getnframes():
                    raise ValueError("tts_provider_invalid_audio")
                if writer is None:
                    writer = files.enter_context(wave.open(str(joined), "wb"))
                    audio_format = current_format
                    writer.setnchannels(current_format[0])
                    writer.setsampwidth(current_format[1])
                    writer.setframerate(current_format[2])
                if current_format != audio_format:
                    raise ValueError("tts_provider_invalid_audio")
                while frames := reader.readframes(8192):
                    writer.writeframesraw(frames)
        if writer is None:
            raise ValueError("tts_input_empty")
        duration = writer.getnframes() / writer.getframerate()
    subprocess.run(
        ["flac", "--silent", "--output-name", str(output), str(joined)],
        check=True,
        capture_output=True,
        timeout=180,
    )
    return duration
