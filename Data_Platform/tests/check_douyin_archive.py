"""Run inside the API image to check public media intake and checkpoint identity."""

import io
import unittest
from email.message import Message
from unittest.mock import patch

from app.douyin_archive import download, is_media_url
from scripts.archive_douyin_history import verified_works


class ArchiveTests(unittest.TestCase):
    def test_media_requires_a_complete_file_on_a_matching_host(self):
        self.assertFalse(is_media_url("https://img.douyinpic.com.evil.com/x", "image"))
        self.assertFalse(is_media_url("https://img.douyinpic.com/x", "video"))
        self.assertFalse(is_media_url("https://x@img.douyinpic.com/x", "image"))
        url = "https://cover.douyinpic.com/x"
        body = io.BytesIO(b"\xff\xd8\xff" + b"0" * 20)
        body.headers = Message()
        body.headers["Content-Length"] = "150"
        body.status = 200
        with patch("app.douyin_archive.build_opener") as opener:
            opener.return_value.open.return_value = body
            with self.assertRaises(ValueError):
                download([url], "image", "https://www.douyin.com", io.BytesIO())

    def test_other_authors_checkpoint_is_rejected(self):
        key = "7603568257806732585"
        work = {
            "post_id": key,
            "author_url": "https://www.douyin.com/user/another",
            "post_url": f"https://www.douyin.com/video/{key}",
        }
        state = {"profile_id": "expected", "posts": {key: {"observations": {"douyin": work}}}}
        with self.assertRaisesRegex(ValueError, "identity"):
            list(verified_works({"公开主页ID": "expected"}, state))
