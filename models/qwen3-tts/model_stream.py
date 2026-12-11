"""Incremental audio from the model's codec-token streaming generator."""
from __future__ import annotations

from collections.abc import Callable, Iterator

import numpy as np

CODEC_CHUNK_SIZE = 8
MAX_NEW_TOKENS = 1024


def iter_model_audio(
    model,
    text: str,
    language: str,
    speaker: str,
    split_long_text: Callable[[str], list[str]],
) -> Iterator[tuple[np.ndarray, int]]:
    """Yield PCM waveforms as codec frames are decoded, not once per sentence.

    Long inputs are bounded to keep the model's context window manageable; each
    bounded input still yields multiple pieces while the model is generating.
    """
    previous_audio = False
    for part in split_long_text(text):
        first_piece = True
        yielded = False
        for waveform, sample_rate, timing in model.generate_custom_voice_streaming(
            text=part, language=language, speaker=speaker,
            chunk_size=CODEC_CHUNK_SIZE, max_new_tokens=MAX_NEW_TOKENS,
        ):
            if timing.get("total_steps_so_far", 0) >= MAX_NEW_TOKENS:
                raise RuntimeError("音频达到模型生成长度上限，请缩短文本后重试")
            waveform = np.asarray(waveform, dtype=np.float32).reshape(-1)
            if not waveform.size:
                continue
            if first_piece and previous_audio:
                waveform = np.concatenate((np.zeros(int(sample_rate * 0.2), dtype=np.float32), waveform))
            first_piece = False
            previous_audio = True
            yielded = True
            yield waveform, sample_rate
        if not yielded:
            raise RuntimeError("模型未生成音频，请缩短或调整文本后重试")
