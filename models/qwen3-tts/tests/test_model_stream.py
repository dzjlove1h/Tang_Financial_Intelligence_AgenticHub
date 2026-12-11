import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from model_stream import iter_model_audio


class FakeModel:
    def __init__(self):
        self.inputs = []

    def generate_custom_voice_streaming(self, **kwargs):
        self.inputs.append(kwargs)
        yield np.ones(240, dtype=np.float32), 24000, {"total_steps_so_far": 8}
        yield np.ones(240, dtype=np.float32), 24000, {"total_steps_so_far": 16}


class ModelStreamTest(unittest.TestCase):
    def test_one_input_yields_several_audio_chunks_without_sentence_split(self):
        model = FakeModel()
        pieces = list(iter_model_audio(model, "第一句。第二句。", "Chinese", "Serena", lambda text: [text]))
        self.assertEqual(len(model.inputs), 1)
        self.assertEqual(model.inputs[0]["text"], "第一句。第二句。")
        self.assertEqual(len(pieces), 2)
        self.assertEqual([len(piece) for piece, _ in pieces], [240, 240])
        self.assertEqual(model.inputs[0]["chunk_size"], 8)

    def test_long_input_boundaries_insert_silence_only_once(self):
        model = FakeModel()
        pieces = list(iter_model_audio(model, "long", "Chinese", "Serena", lambda text: ["one", "two"]))
        self.assertEqual([len(piece) for piece, _ in pieces], [240, 240, 5040, 240])
        self.assertTrue(np.all(pieces[2][0][:4800] == 0))

    def test_token_limit_reports_error_instead_of_silent_truncation(self):
        class Truncated:
            def generate_custom_voice_streaming(self, **kwargs):
                yield np.ones(240, dtype=np.float32), 24000, {"total_steps_so_far": kwargs["max_new_tokens"]}

        with self.assertRaisesRegex(RuntimeError, "长度上限"):
            list(iter_model_audio(Truncated(), "text", "Chinese", "Serena", lambda text: [text]))

    def test_empty_generator_reports_error(self):
        class Empty:
            def generate_custom_voice_streaming(self, **kwargs):
                return iter(())

        with self.assertRaisesRegex(RuntimeError, "未生成音频"):
            list(iter_model_audio(Empty(), "text", "Chinese", "Serena", lambda text: [text]))


if __name__ == "__main__":
    unittest.main()
