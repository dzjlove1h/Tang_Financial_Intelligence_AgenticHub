"""Measure the existing local C6 path on two synthetic clips. No production inputs."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from app import video_pipeline
from tests import check_video_c6 as videos
from tests.video_samples import render


class Timing(videos.VideoJobs):
    @classmethod
    def setUpClass(cls):
        if os.getenv("DP_FUSION_TEST_ISOLATED") != "1" or os.getenv("PGHOST") != "db":
            raise RuntimeError("Run scripts/check-fusion.ps1 -Stage F1")
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        subprocess.run(
            [
                "espeak-ng",
                "-v",
                "cmn",
                "-s",
                "130",
                "-w",
                str(cls.root / "sample.wav"),
                "今天我们来测试语音识别。公司公布了新的季度报告。",
            ],
            check=True,
            timeout=10,
        )

    def setUp(self):
        self.seconds = 32 if self._testMethodName != "test_long" else 548.4
        self.path = render(
            self.root / "clip.mp4",
            duration=self.seconds,
            subs=True,
            audio=(
                f"amovie={self.root}/sample.wav,aresample=16000,adelay=3000:all=1,"
                "apad=whole_dur=30,aloop=loop=-1:size=480000,asetpts=N/SR/TB"
            ),
            visual="testsrc2=s=320x180:r=5",
        )
        self.raw = self.path.read_bytes()
        self.sha = hashlib.sha256(self.raw).hexdigest()
        super().setUp()

    def measure(self, windows):
        seconds = {}

        def instrument(name):
            original = getattr(video_pipeline, name)

            def measured(*args, **kwargs):
                tick = perf_counter()
                try:
                    return original(*args, **kwargs)
                finally:
                    seconds[name] = seconds.get(name, 0) + (perf_counter() - tick)

            self.enterContext(patch.object(video_pipeline, name, measured))

        for name in ("speech_window", "scan_window", "frame_png", "inspect_png"):
            instrument(name)
        start = perf_counter()
        status = self.run_job(self.submit())
        done = perf_counter()
        first = self.evidence()
        coverage = first["coverage"]
        print("F1_COLD", self.seconds, round(done - start, 3), coverage, flush=True)
        self.assertEqual(status["state"], "succeeded", coverage)
        self.asset(2)
        before = perf_counter()
        self.assertEqual(self.submit(2)["state"], "succeeded")
        rebound = perf_counter()
        second = self.evidence(2)
        end = perf_counter()
        print(
            "F1_TIMING",
            json.dumps(
                {
                    "seconds": self.seconds,
                    "first_s": round(done - start, 3),
                    "audio_s": round(seconds["speech_window"], 3),
                    "audio_rtf": round(seconds["speech_window"] / self.seconds, 4),
                    "frame_s_per_min": round(
                        (seconds["scan_window"] + seconds["frame_png"]) * 60 / self.seconds, 3
                    ),
                    "ocr_s": round(seconds["inspect_png"], 3),
                    "rebind_s": round(rebound - before, 3),
                    "read_s": round(end - rebound, 3),
                    "frames": coverage["frames"]["ocr_frames"],
                    "audio": coverage["audio"],
                    "state": status["state"],
                    "object_reads": self.get.call_count,
                }
            ),
            flush=True,
        )
        self.assertEqual(coverage["frames"]["sampled_windows"], windows)
        self.assertEqual(coverage["audio"]["speech_segments"], windows - (1 if windows == 2 else 0))
        self.assertEqual(coverage["subtitle_cues"], 2)
        self.assertGreater(coverage["sources"], 2)
        self.assertEqual(first["items"], second["items"])
        self.assertNotEqual(first["block_id"], second["block_id"])
        self.assertEqual(self.get.call_count, 1)

    def test_short(self):
        self.measure(2)

    def test_long(self):
        self.measure(19)

    def test_partial(self):
        with patch("app.video_audio._recognize", return_value=""):
            self.assertEqual(self.run_job(self.submit())["state"], "partial")
        self.assertGreater(self.evidence()["coverage"]["errors"], 0)
        self.asset(2)
        self.assertEqual(self.submit(2)["state"], "queued")
        self.assertEqual(self.get.call_count, 1)
