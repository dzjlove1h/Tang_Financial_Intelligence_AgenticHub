"""C2: local decoder, energy detection and offline Chinese ASR."""

import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.video_audio import _recognize, speech_window
from app.video_probe import probe
from tests.video_samples import render


class AudioCheck(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "voice.mp4"

    def test_no_track_and_silence(self):
        with patch("app.video_audio._recognize") as asr:
            for audio, state in [(None, "no_audio"), ("anullsrc=r=16000:cl=mono", "silence")]:
                info = probe(render(self.path, audio=audio), "video/mp4")
                self.assertEqual(
                    speech_window(self.path, "video/mp4", info, 0, 3000)["quality"], state
                )
            asr.assert_not_called()

    def test_subtitles_do_not_skip_asr_and_windows_keep_boundaries(self):
        info = probe(
            render(self.path, duration=33, audio="sine=frequency=440", subs=True), "video/mp4"
        )
        self.assertTrue(info["subtitles"])
        with patch("app.video_audio._recognize", return_value="测试文本") as model:
            parts = [
                speech_window(self.path, "video/mp4", info, *span)
                for span in [(0, 30000), (30000, 33000)]
            ]
            self.assertEqual(model.call_count, 2)
            self.assertEqual(parts[0]["context_ms"], [0, 31000])
            self.assertEqual(parts[1]["context_ms"], [29000, 33000])
            self.assertEqual(parts[0]["end_ms"], parts[1]["start_ms"])
            self.assertTrue(all(p["quality"] == "candidate" for p in parts))

    def test_gap_language_and_non_speech_are_not_coverage(self):
        info = probe(render(self.path, audio="sine=frequency=500"), "video/mp4")
        with patch("app.video_audio._decode", return_value=b""):
            self.assertEqual(
                speech_window(self.path, "video/mp4", info, 0, 3000)["quality"], "audio_gap"
            )
        with patch("app.video_audio._recognize", return_value=""):
            self.assertEqual(
                speech_window(self.path, "video/mp4", info, 0, 3000)["quality"], "unrecognized"
            )
            info["tracks"][1]["language"] = "eng"
            self.assertEqual(
                speech_window(self.path, "video/mp4", info, 0, 3000)["quality"],
                "language_unavailable",
            )

    def test_offline_paraformer_synthetic_voice(self):
        voice = subprocess.run(
            ["espeak-ng", "-v", "cmn", "-s", "130", "--stdout", "今天我们来测试语音识别。"],
            capture_output=True,
            check=True,
            timeout=10,
        )
        pcm = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                "pipe:0",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            input=voice.stdout,
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout
        self.assertTrue(_recognize(pcm).strip())
