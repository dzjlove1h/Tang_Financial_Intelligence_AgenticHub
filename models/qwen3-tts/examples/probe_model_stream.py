"""Run a standalone GPU smoke test before switching the local service backend."""
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from faster_qwen3_tts import FasterQwen3TTS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from model_stream import iter_model_audio


def main():
    t0 = time.monotonic()
    model_path = ROOT / "model" / "Qwen3-TTS-12Hz-0.6B-CustomVoice"
    model = FasterQwen3TTS.from_pretrained(str(model_path), device="cuda:0", dtype=torch.bfloat16,
                                           attn_implementation="sdpa", max_seq_len=2048,
                                           local_files_only=True)
    model.warmup(prefill_len=100)
    print(f"model ready after {time.monotonic()-t0:.2f}s", flush=True)
    start = time.monotonic()
    segments = []
    sample_rate = None
    text = "你好，欢迎收听今天的财经新闻播报。"
    for audio, sr in iter_model_audio(model, text, "Chinese", "Serena", lambda value: [value]):
        segments.append(audio)
        sample_rate = sr
        print(f"chunk {len(segments)-1}: {len(audio)} samples at {time.monotonic()-start:.2f}s", flush=True)
    if len(segments) < 2:
        raise RuntimeError("没有产生多个模型级音频片段")
    output = ROOT / "data" / "model-stream-probe.wav"
    sf.write(str(output), np.concatenate(segments), sample_rate)
    print(f"done in {time.monotonic()-start:.2f}s, wav={output}", flush=True)


if __name__ == "__main__":
    main()
