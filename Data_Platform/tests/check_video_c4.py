"""C4: real WebVTT and Tesseract paths plus deterministic coordinate cases."""

import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from app.video_frames import scan_window
from app.video_probe import probe
from app.video_text import frame_png, inspect_png, parse_cues, read_subtitles
from tests.video_samples import render


class VideoTextCheck(TestCase):
    def test_real_track_and_exact_frame(self):
        with TemporaryDirectory() as tmp:
            path = render(Path(tmp) / "cues.mp4", subs=True)
            info = probe(path, "video/mp4")
            track = info["tracks"][1]
            cues = read_subtitles(path, "video/mp4", track, info["duration_ms"])
            self.assertEqual([s["text"] for s in cues], ["EPS 1.20", "EPS 1.50"])
            self.assertEqual([s["start_ms"] for s in cues], [100, 1500])
            frames = scan_window(path, "video/mp4", info, 0, 3000)["frames"]
            images = [frame_png(path, "video/mp4", 0, f["at_ms"]) for f in frames]
            self.assertEqual(images[0], images[-1])
            self.assertTrue(inspect_png(images[0])["no_text"])

    def test_language_html_and_out_of_bounds(self):
        raw = "WEBVTT\n\n00:01.100 --> 00:02.000\n<b>-3.8%</b> &amp; USD"
        track = {"index": 7, "language": "eng"}
        (cue,) = parse_cues(raw, track, 1800)
        self.assertEqual(
            (cue["language"], cue["end_ms"], cue["text"]), ("eng", 1800, "-3.8% & USD")
        )
        with self.assertRaisesRegex(ValueError, "invalid_cue"):
            parse_cues(raw, track, 1000)

    def test_low_confidence_number_retains_word_and_box(self):
        buffer = io.BytesIO()
        Image.new("RGB", (100, 100), "white").save(buffer, "PNG")
        words = [
            {
                "bbox": [0.1, 0.7, 0.7, 0.9],
                "text": "-3.8%",
                "confidence": 0.41,
                "quality": "uncertain",
                "structured": {"line": [1, 1, 1]},
            }
        ]
        with patch("app.video_text.recognize_png", return_value=words):
            result = inspect_png(buffer.getvalue())
        (line,) = result["lines"]
        self.assertEqual(line["kind"], "burned_caption_candidate")
        self.assertEqual(line["quality"], "uncertain")
        self.assertEqual(line["words"], words)
        self.assertTrue(result["chart_candidate"])
        self.assertFalse(result["verified_financial_data"])

    def test_real_local_screen_ocr(self):
        image = Image.new("RGB", (750, 360), "white")
        draw = ImageDraw.Draw(image)
        draw.text((70, 70), "EPS 12345", fill="black", font=ImageFont.load_default(size=68))
        buf = io.BytesIO()
        image.save(buf, "PNG")
        result = inspect_png(buf.getvalue())
        self.assertIn(
            "12345", "".join(w["text"] for line in result["lines"] for w in line["words"])
        )
