"""C3: bounded clips including the original 548.617-second regression duration."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.video_frames import MAX_PICKS, frame_coverage, scan_window, windows
from app.video_probe import probe
from tests.video_samples import render


class FrameCheck(TestCase):
    def test_long_static_video_has_actual_tail(self):
        duration = 548617
        with TemporaryDirectory() as tmp:
            path = render(
                Path(tmp) / "long.mp4", duration=548.617, visual="color=blue:s=160x90:r=5"
            )
            info = probe(path, "video/mp4")
            self.assertLess(abs(info["duration_ms"] - duration), 201)
            spans = windows(duration)
            self.assertEqual(len(spans), 19)
            self.assertEqual(spans[-1], (540000, 548617))
            scans = [scan_window(path, "video/mp4", info, *span) for span in spans]
            coverage = frame_coverage(duration, scans)
            self.assertTrue(coverage["sampled_throughout"])
            self.assertEqual(coverage["sampled_windows"], 19)
            self.assertGreater(coverage["last_frame_ms"], 548000)
            self.assertGreater(coverage["frames"], 12)
            print("synthetic long scan", coverage)

    def test_scene_and_lower_strip_change(self):
        with TemporaryDirectory() as tmp:
            visual = (
                "color=black:s=320x180:r=10,drawbox=x=0:y=140:w=320:h=40:c=white:t=fill:enable='gte(t,1)',"
                "drawbox=x=0:y=0:w=320:h=180:c=white:t=fill:enable='gte(t,2)'"
            )
            path = render(Path(tmp) / "cuts.mp4", visual=visual)
            scan = scan_window(path, "video/mp4", probe(path, "video/mp4"), 0, 3000)
            reasons = {r for p in scan["frames"] for r in p["reasons"]}
            self.assertEqual(reasons, {"scene", "caption_change", "first", "last"})
            self.assertLessEqual(len(scan["frames"]), MAX_PICKS)

    def test_window_gap_and_tail_are_distinct(self):
        with patch("app.video_frames._preview", return_value=[]):
            empty = scan_window(Path("."), "video/mp4", {"video": 0}, 30000, 32000)
        early = dict(empty, start_ms=0, end_ms=30000, frames=[{"at_ms": 4000}])
        stats = frame_coverage(32000, [early, empty])
        self.assertEqual(stats["gaps_ms"], [[30000, 32000]])
        self.assertFalse(stats["tail_sampled"])
        self.assertFalse(frame_coverage(30000, [early])["sampled_throughout"])

    def test_dense_changes_keep_both_endpoints(self):
        rows = [(i * 500, bytes([255 * (i % 2)]) * (128 * 72)) for i in range(60)]
        with patch("app.video_frames._preview", return_value=rows):
            scan = scan_window(Path("."), "video/mp4", {"video": 0}, 0, 30000)
        self.assertTrue(scan["capped"])
        self.assertEqual(len(scan["frames"]), MAX_PICKS)
        self.assertEqual([scan["frames"][i]["at_ms"] for i in (0, -1)], [0, 29500])
