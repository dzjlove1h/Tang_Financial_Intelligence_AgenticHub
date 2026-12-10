"""Refresh the localized media-summary prompt assets using the local Qwen service."""

import argparse
import shutil
import subprocess
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from app import qwen_tts

PROMPT = "该文章将使用AI摘要来解读"
LIMIT_SECONDS = 2.75


def build(base: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as temp:
        staging = Path(temp)
        for voice in qwen_tts.VOICES:
            wav = staging / f"{voice}.wav"
            flac = staging / f"{voice}.flac"
            tasks = []
            try:
                qwen_tts.fetch_chunk(
                    base, PROMPT, "zh-CN", voice, wav, lambda url, task: tasks.append((url, task))
                )
                with wave.open(str(wav), "rb") as input_audio:
                    duration = input_audio.getnframes() / input_audio.getframerate()
                tempo = max(1, duration / LIMIT_SECONDS)
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-i",
                        str(wav),
                        "-af",
                        f"atempo={tempo:.6f}",
                        str(flac),
                    ],
                    check=True,
                )
            finally:
                for task in tasks:
                    qwen_tts.delete_task(*task)
        for voice in qwen_tts.VOICES:
            shutil.copyfile(staging / f"{voice}.flac", output / f"{voice}.flac")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8008")
    args = parser.parse_args()
    build(args.base_url.rstrip("/"), Path(__file__).resolve().parents[1] / "app" / "listen_prompts")
