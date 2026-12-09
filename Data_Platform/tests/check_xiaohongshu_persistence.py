"""Incremental checks for Xiaohongshu checkpoints and their media adapter."""

import io
import unittest
from email.message import Message
from unittest.mock import patch

from app.xiaohongshu_archive import download, is_media_url
from scripts.persist_xiaohongshu_history import media_ids, read_notes
from scripts.probe_xiaohongshu_http import AUTHOR, ORIGIN

NOTE = "6b12ea77000000000b039e75"
MEDIA = "https://sns-webpic-qc.xhscdn.com"


class PersistenceTests(unittest.TestCase):
    def test_archive_upgrades_platform_image_to_https(self):
        payload = b"\xff\xd8\xfffixture"
        response = io.BytesIO(payload)
        response.headers = Message()
        response.status = 200
        with patch("app.xiaohongshu_archive.build_opener") as opener:
            opener.return_value.open.return_value = response
            size, mime, _ = download(
                [MEDIA.replace("https:", "http:") + "/image"], "image", ORIGIN, io.BytesIO()
            )
        self.assertEqual((size, mime), (len(payload), "image/jpeg"))
        self.assertEqual(opener.return_value.open.call_args.args[0].full_url, MEDIA + "/image")
        self.assertFalse(is_media_url(MEDIA + ".example/image", "image"))

    def test_checkpoint_note_id_matches_its_url(self):
        note = {"source_url": f"{ORIGIN}/explore/{NOTE}", "images": [MEDIA + "/image"]}
        checkpoint = {
            "platform": "xiaohongshu",
            "author_id": AUTHOR,
            "posts": {NOTE: {"post_id": NOTE, "observations": {"xiaohongshu": note}}},
        }
        author, notes = read_notes(checkpoint)
        self.assertEqual(author, AUTHOR)
        self.assertEqual(notes[NOTE].images, note["images"])
        note["source_url"] = f"{ORIGIN}/explore/{'0' * 24}"
        with self.assertRaisesRegex(ValueError, "invalid_note_identity"):
            read_notes(checkpoint)

    def test_media_identity_excludes_expiring_url_parts(self):
        original = f"{MEDIA}/timestamp/signature/path/image!webp?a=1"
        refreshed = f"{MEDIA}/new-timestamp/new-signature/path/image!jpeg?a=2"
        self.assertEqual(media_ids([original]), media_ids([refreshed]))
