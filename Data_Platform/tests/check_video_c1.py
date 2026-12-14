"""C1: verified local video probing only."""

import hashlib
import io
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.video_probe import archived_video, describe, probe
from tests.video_samples import render


class ProbeCheck(TestCase):
    def test_tracks_and_language(self):
        with TemporaryDirectory() as tmp:
            path = render(Path(tmp) / "sample.mp4", audio="sine=frequency=440", subs=True)
            info = probe(path, "video/mp4")
            self.assertEqual(
                (info["duration_ms"], info["video"], info["audio"], info["subtitles"]),
                (3000, 0, 1, [2]),
            )
            self.assertEqual(info["tracks"][2]["language"], "eng")
            self.assertEqual(info["tracks"][0]["width"], 320)
            self.assertTrue(all(t["time_base"] for t in info["tracks"]))

    def test_video_only_and_corrupt(self):
        with TemporaryDirectory() as tmp:
            path = render(Path(tmp) / "silent.mp4")
            info = probe(path, "video/mp4")
            self.assertIsNone(info["audio"])
            self.assertEqual(info["subtitles"], [])
            path.write_bytes(b"invalid")
            with self.assertRaises(subprocess.CalledProcessError):
                probe(path, "video/mp4")

    def test_origin_rotation_and_limits(self):
        fmt = {"format_name": "mov", "start_time": "2.125", "duration": "548.617"}
        video = {
            "index": 1,
            "codec_type": "video",
            "width": 1920,
            "height": 1080,
            "start_time": "2.225",
            "start_pts": 321,
            "side_data_list": [{"rotation": -90}],
        }
        info = {
            "format": fmt,
            "streams": [video, dict(video, index=2, disposition={"attached_pic": 1})],
        }
        (track,) = describe(info)["tracks"]
        self.assertEqual(
            (track["start_ms"], track["rotation"], track["start_pts"]), (100, 270, 321)
        )
        with self.assertRaisesRegex(ValueError, "no_video_track"):
            describe(dict(info, streams=[]))
        fmt["duration"] = "14401"
        with self.assertRaisesRegex(ValueError, "invalid_duration"):
            describe(info)

    def test_checksum_and_no_remote_fallback(self):
        raw = b"fixture"
        with patch("app.video_probe.object_store.client") as storage:
            storage.return_value.get_object.side_effect = lambda **k: {"Body": io.BytesIO(raw)}
            with (
                self.assertRaises(ValueError),
                archived_video("local", "0" * 64, "application/x-mpegURL"),
            ):
                self.fail()
            storage.assert_not_called()
            with self.assertRaises(ValueError), archived_video("local", "0" * 64, "video/mp4"):
                self.fail()
            with archived_video("local", hashlib.sha256(raw).hexdigest(), "video/mp4") as path:
                self.assertEqual(path.read_bytes(), raw)
            self.assertFalse(path.exists())
