"""Incremental checks for the Xiaohongshu HTTPS probe."""

import io
import json
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import uuid4

from scripts import probe_xiaohongshu_http as http
from scripts.prepare_xiaohongshu_import import prepare

NOTE = http.SAMPLE.rsplit("/", 1)[1]
PROFILE = f"{http.ORIGIN}/user/profile/{http.AUTHOR}"


class HttpProbeTests(unittest.TestCase):
    @patch.object(http, "build_opener")
    def test_redirect_is_reported_without_following_or_exporting_headers(self, build_opener):
        headers = Message()
        headers["Location"] = "https://www.xiaohongshu.com/404/example?errorCode=300031"
        opener = build_opener.return_value
        opener.open.side_effect = HTTPError(http.SAMPLE, 302, "Found", headers, io.BytesIO())
        self.assertEqual(
            http.probe(http.SAMPLE, http.AUTHOR, "fixture=private"),
            {"state": "platform_error", "platform_code": "300031", "http_status": 302},
        )
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header("Cookie"), "fixture=private")
        opener.open.assert_called_once()
        with self.assertRaises(ValueError):
            http.request_page("https://unrelated.example/", "fixture=private")
        opener.open.assert_called_once()

    @patch.object(http, "build_opener")
    def test_cross_origin_redirect_stops(self, build_opener):
        headers = Message()
        headers["Location"] = "https://www.rednote.com/explore/" + NOTE
        opener = build_opener.return_value
        opener.open.side_effect = HTTPError(http.SAMPLE, 302, "Found", headers, io.BytesIO())
        self.assertEqual(
            http.probe(http.SAMPLE, http.AUTHOR, "fixture=private"),
            {"state": "cross_origin_redirect", "http_status": 302},
        )
        opener.open.assert_called_once()

    def test_profile_lists_unique_note_ids(self):
        page = {"user": {"notes": [[{"id": NOTE}, {"noteId": NOTE}]]}}
        with patch.object(http, "request_page", return_value=(page, 200)):
            self.assertEqual(http.probe(PROFILE, http.AUTHOR, "")["note_ids"], [NOTE])

    def test_note_output_can_be_read_by_existing_importer(self):
        note = {
            "title": "Example",
            "desc": "undefined and new Set([]) are plain text",
            "user": {"userId": http.AUTHOR},
            "imageList": [{"urlDefault": "//example.invalid/pic"}],
            "video": {
                "media": {"stream": {"h264": [{"masterUrl": "https://example.invalid/clip"}]}}
            },
        }
        state = json.dumps({"note": {"noteDetailMap": {NOTE: {"note": note}}}})
        html = (
            '<script>window.__INITIAL_STATE__={"unused":undefined,"emptySet":new Set([]),'
            + state[1:]
            + ";</script>"
        )
        parsed = http.page_state(html)
        with tempfile.TemporaryDirectory() as tmp, patch.object(http, "ROOT", Path(tmp)):
            with patch.object(http, "request_page", return_value=(parsed, 200)):
                result = http.probe(http.SAMPLE, http.AUTHOR, "fixture=private", save=True)
                self.assertEqual((result["image_urls"], result["video_urls"]), (1, 1))
                export = json.loads((Path(tmp) / result["file"]).read_text(encoding="utf-8"))
                self.assertNotIn("fixture=private", json.dumps(export))
                path = Path(tmp) / "import"
                self.assertEqual(prepare(export, uuid4(), "test record", path), 1)
                [file] = path.glob("*.json")
                [doc] = json.loads(file.read_text(encoding="utf-8"))["documents"]
                self.assertEqual(doc["body_text"], "undefined and new Set([]) are plain text")
                self.assertEqual(doc["external_content_id"], NOTE)
                other = "0" * 24
                self.assertEqual(
                    http.probe(http.SAMPLE, other, "", save=True)["state"], "author_mismatch"
                )
