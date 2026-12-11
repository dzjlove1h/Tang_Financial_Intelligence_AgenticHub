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
from urllib.error import HTTPError, URLError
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
QUEUE_TIMEOUT_SECONDS = 60 * 60
SYNTHESIS_TIMEOUT_SECONDS = 30 * 60
POLL_OUTAGE_SECONDS = 90
LEASE_REFRESH_SECONDS = 30


class SpeechInterrupted(Exception):
    """Qwen stopped an in-progress generation before producing a complete WAV."""


def provider_base() -> str:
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
    return base


def text_chunks(text: str) -> Iterator[str]:
    """Split long input at nearby sentence boundaries without dropping text."""
    while len(text) > CHUNK_CHARACTERS:
        end = max(text.rfind(mark, 0, CHUNK_CHARACTERS) for mark in "。！？；.!?\n") + 1
        end = end if end >= CHUNK_CHARACTERS // 2 else CHUNK_CHARACTERS
        yield text[:end]
        text = text[end:]
    if text:
        yield text


def provider_task(base: str, task_id: str, *, timeout: int = 15) -> dict:
    """Read the local provider's state for a previously submitted task."""
    with urlopen(f"{base}/tts/tasks/{UUID(task_id).hex}", timeout=timeout) as response:
        return json.load(response)


def reusable_tasks(
    base: str, tasks: list[tuple[str, str]], language: str, voice: str
) -> dict[str, str]:
    """Find viable tasks for the same input, preferring an already completed result."""
    matches = {}
    for origin, task_id in tasks:
        if origin != base:
            continue
        try:
            task = provider_task(base, task_id)
        except HTTPError as error:
            if error.code != 404:
                raise
            continue
        if task["speaker"] != voice or task["language"] != LANGUAGES[language]:
            continue
        if task["status"] == "cancelled":
            raise SpeechInterrupted()
        if task["status"] in ("queued", "running", "processing", "completed"):
            if task["status"] == "completed" or task["text"] not in matches:
                matches[task["text"]] = task_id
    return matches


def submit_chunk(
    base: str,
    text: str,
    language: str,
    voice: str,
    *,
    stream: bool = False,
    interrupt_current: bool = False,
) -> str:
    """Submit synthesis and return the provider ID to record before polling."""
    payload = {"text": text, "language": LANGUAGES[language], "speaker": voice}
    if interrupt_current:
        payload["interrupt_current"] = True
    request = Request(
        base + ("/tts/stream" if stream else "/tts/tasks"),
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=3 if interrupt_current else 15) as response:
            return UUID(json.load(response)["task_id"]).hex
    except HTTPError as error:
        if stream and not interrupt_current and error.code in (404, 405):
            return submit_chunk(base, text, language, voice)
        raise


def fetch_chunk(
    base: str,
    task_id: str,
    destination: Path,
    keep_lease: Callable[[], None],
) -> None:
    """Wait for an existing task with distinct queue, execution and connection deadlines."""
    status_url = f"{base}/tts/tasks/{UUID(task_id).hex}"
    last_response = time.monotonic()
    deadline = last_response + QUEUE_TIMEOUT_SECONDS
    renew_at = last_response + LEASE_REFRESH_SECONDS
    started = False
    while (now := time.monotonic()) < deadline:
        if now >= renew_at:
            keep_lease()
            renew_at = now + LEASE_REFRESH_SECONDS
        try:
            status = provider_task(base, task_id)["status"]
            if status == "completed":
                with (
                    urlopen(status_url + "/audio", timeout=45) as response,
                    destination.open("wb") as out,
                ):
                    shutil.copyfileobj(response, out)
                return
        except (URLError, TimeoutError, ConnectionError) as error:
            if isinstance(error, HTTPError) and error.code < 500 and error.code not in (408, 429):
                raise
            if time.monotonic() - last_response >= POLL_OUTAGE_SECONDS:
                raise
            time.sleep(2)
            continue
        last_response = time.monotonic()
        if status == "failed":
            raise RuntimeError("tts_provider_failed")
        if status == "cancelled":
            raise SpeechInterrupted()
        if status not in ("queued", "running", "processing"):
            raise ValueError("tts_provider_invalid_status")
        if status != "queued" and not started:
            started = True
            deadline = last_response + SYNTHESIS_TIMEOUT_SECONDS
        time.sleep(2)
    raise TimeoutError(
        "tts_provider_synthesis_timeout" if started else "tts_provider_queue_timeout"
    )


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
    previous_tasks: list[tuple[str, str]] | None = None,
    *,
    stream: bool = False,
) -> float:
    """Synthesize the complete text and store one lossless, seekable FLAC."""
    base = provider_base()
    part = output.with_name("part.wav")
    joined = output.with_name("joined.wav")
    writer = None
    audio_format = None
    saved = reusable_tasks(base, previous_tasks or [], language, voice)
    with ExitStack() as files:
        for text_part in text_chunks(text):
            if not text_part.strip():
                continue
            keep_lease()
            task_id = saved.get(text_part.strip())
            if task_id is None:
                task_id = submit_chunk(base, text_part, language, voice, stream=stream)
                register_task(base, task_id)
            fetch_chunk(base, task_id, part, keep_lease)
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
