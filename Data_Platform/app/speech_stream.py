"""Relay chunks from the worker's Qwen tasks while the original job archives audio."""

import json
import os
from collections.abc import Callable, Iterator
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import UUID

from .qwen_tts import text_chunks

IO_TIMEOUT = 4
MAX_LINE = 8 * 1024 * 1024


def line(kind: str, **fields) -> bytes:
    return (json.dumps({"type": kind, **fields}, separators=(",", ":")) + "\n").encode()


def events(read_job: Callable[[], dict], first: dict, from_chunk: int = 0) -> Iterator[bytes]:
    """Follow the same job across provider reconnects; an archive covers older tasks."""
    base = os.getenv("DP_TTS_BASE_URL", "http://host.docker.internal:8008").rstrip("/")
    parts = [part.strip() for part in text_chunks(first.get("body", "")) if part.strip()]
    metadata = {}
    selected = None
    part_index = offset = sequence = 0
    status = first
    yield line("start", from_chunk=from_chunk)
    while True:
        if (
            parts
            and part_index == len(parts)
            and status["status"] in ("queued", "running", "succeeded")
        ):
            yield line("completed", next_sequence=sequence)
            return
        if status.get("playback_url"):
            yield line("asset", playback_url=status["playback_url"])
            return
        if status["status"] not in ("queued", "running"):
            error = status.get("error_code")
            yield line(
                "error",
                code="speech_unavailable"
                if status["status"] == "revoked"
                else "speech_interrupted"
                if error == "speech_interrupted"
                else "speech_failed",
            )
            return

        try:
            if selected is None and parts:
                for receipt in status["receipts"]:
                    if receipt["provider_url"] != base:
                        continue
                    task_id = UUID(str(receipt["task_id"])).hex
                    endpoint = f"{base}/tts/tasks/{task_id}"
                    if task_id not in metadata:
                        try:
                            with urlopen(endpoint, timeout=IO_TIMEOUT) as provider:
                                task = json.load(provider)
                            metadata[task_id] = (task["text"], task["stream_url"])
                        except HTTPError as error:
                            if error.code != 404:
                                raise
                            continue
                    text, stream = metadata[task_id]
                    if text == parts[part_index]:
                        if not stream:
                            yield line("fallback")
                            return
                        selected = endpoint
                        break

            if selected:
                check_at = monotonic() + IO_TIMEOUT
                with urlopen(
                    f"{selected}/stream?from_chunk={offset}", timeout=IO_TIMEOUT
                ) as provider:
                    while chunk := provider.readline(MAX_LINE + 1):
                        if len(chunk) > MAX_LINE:
                            raise ValueError("Speech chunk exceeded limit")
                        if monotonic() >= check_at:
                            status = read_job()
                            if status["status"] not in ("queued", "running"):
                                break
                            check_at = monotonic() + IO_TIMEOUT
                        event = json.loads(chunk)
                        kind = event["type"]
                        if kind == "audio" and event["sequence"] == offset:
                            if sequence >= from_chunk:
                                yield line(
                                    "audio",
                                    sequence=sequence,
                                    sample_rate=event["sample_rate"],
                                    channels=event["channels"],
                                    encoding=event["encoding"],
                                    audio_base64=event["audio_base64"],
                                )
                            offset += 1
                            sequence += 1
                        elif kind == "completed":
                            selected = None
                            part_index += 1
                            offset = 0
                            break
                        elif kind == "error" and event.get("status") == "cancelled":
                            yield line("error", code="speech_interrupted")
                            return
                        elif kind != "start":
                            yield line("fallback")
                            return
        except HTTPError as error:
            if error.code in (404, 405, 409, 416):
                yield line("fallback")
                return
        except OSError:
            # Qwen can be quiet while queued. Reconnect at the first unplayed provider chunk.
            pass
        except (ValueError, KeyError, TypeError):
            yield line("fallback")
            return

        if not parts or part_index < len(parts):
            yield line("waiting")
            sleep(0.75)
        status = read_job()
