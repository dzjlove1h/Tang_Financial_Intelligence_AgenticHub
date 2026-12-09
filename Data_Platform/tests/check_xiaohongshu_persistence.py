"""Incremental checks for Xiaohongshu checkpoints and their media adapter."""

import io
import unittest
from email.message import Message
from unittest.mock import call, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from app.content_archive import content_asset_id
from app.xiaohongshu_archive import download, is_media_url
from scripts import persist_xiaohongshu_history as history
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


class AccountCollectionTests(unittest.TestCase):
    def setUp(self):
        self.source_id = uuid4()
        self.retry = "1" * 24
        self.new = "2" * 24
        self.profile = f"{ORIGIN}/user/profile/{AUTHOR}"
        self.page = {
            "user": {
                "userPageData": {"basicInfo": {"redId": "johndotcom"}},
                "notes": [
                    [{"id": NOTE}, {"noteCard": {"noteId": self.retry}}],
                    [
                        {"id": self.retry, "xsecToken": "valid+token"},
                        {"id": self.new, "xsecToken": "link-token"},
                    ],
                ],
            }
        }

    @patch.object(history, "database")
    def test_lookup_rejects_duplicate_sources(self, database):
        cursor = database.return_value.__enter__.return_value
        cursor.fetchall.return_value = [{"id": uuid4()}, {"id": uuid4()}]
        with self.assertRaisesRegex(ValueError, "ambiguous_source"):
            history.resolve_account("扯谈艺术家", None)

    @patch.object(history, "database")
    def test_requires_exact_archive_slots_and_skips_erased_notes(self, database):
        cursor = database.return_value.__enter__.return_value
        content_id = str(uuid4())
        raw = content_asset_id("xiaohongshu", content_id, 1, "raw", 0)
        wrong_image = content_asset_id("xiaohongshu", content_id, 1, "image", 1)
        row = {
            "id": content_id,
            "external_content_id": self.retry,
            "version": 1,
            "status": "active",
            "body_erased_at": None,
            "body_visible": True,
            "media": {"images": ["asset"], "videos": []},
            "finished_objects": [raw, wrong_image],
        }
        cursor.fetchall.return_value = [
            row,
            {**row, "external_content_id": NOTE, "media": None},
            {**row, "external_content_id": self.new, "body_visible": False},
        ]
        self.assertEqual(
            history.existing_notes(self.source_id, [NOTE, self.retry, self.new]),
            {NOTE: "stored", self.new: "withdrawn"},
        )

    @patch.object(history, "persist")
    @patch.object(history, "fetch_note")
    @patch.object(history, "existing_notes")
    @patch.object(history, "checked_page")
    @patch.object(history, "resolve_account")
    def test_skips_ready_notes_retries_missing_archive_and_limits_details(
        self, resolve, page, existing, fetch, persist
    ):
        resolve.return_value = (self.source_id, AUTHOR, "johndotcom")
        page.return_value = (self.page, {"http_status": 200})
        existing.return_value = {NOTE: "stored"}
        observation = {"source_url": f"{ORIGIN}/explore/{self.retry}", "title": "Sample"}
        fetch.return_value = ({"note_id": self.retry}, observation)
        persist.return_value = {"new_versions": 0, "failures": []}
        result = history.collect_account("扯谈艺术家", None, "fixture=private", 1)
        page.assert_called_once_with(self.profile, "fixture=private")
        existing.assert_called_once_with(self.source_id, [NOTE, self.retry, self.new])
        fetch.assert_called_once()
        url, author, cookie = fetch.call_args.args
        self.assertEqual(urlsplit(url).path, f"/user/profile/{AUTHOR}/{self.retry}")
        self.assertEqual(parse_qs(urlsplit(url).query)["xsec_token"], ["valid+token"])
        self.assertEqual((author, cookie), (AUTHOR, "fixture=private"))
        report = persist.call_args.args[0]
        self.assertEqual(history.read_notes(report)[1][self.retry].title, "Sample")
        self.assertEqual((result["already_stored"], result["attempted"]), (1, 1))
        self.assertNotIn("valid+token", str(result))
        self.assertNotIn("fixture=private", str(result))

        existing.return_value = dict.fromkeys([NOTE, self.retry, self.new], "stored")
        fetch.reset_mock()
        persist.reset_mock()
        result = history.collect_account("扯谈艺术家", None, "fixture=private", 5)
        self.assertEqual((result["already_stored"], result["attempted"]), (3, 0))
        fetch.assert_not_called()
        persist.assert_not_called()

    @patch.object(history, "persist")
    @patch.object(history, "fetch_note")
    @patch.object(history, "existing_notes", return_value={NOTE: "stored"})
    @patch.object(history, "checked_page")
    @patch.object(history, "resolve_account")
    def test_session_restriction_stops_after_saving_successes(
        self, resolve, page, existing, fetch, persist
    ):
        resolve.return_value = (self.source_id, AUTHOR, "johndotcom")
        self.page["user"]["notes"][1].append({"id": "3" * 24, "xsecToken": "another-token"})
        page.return_value = (self.page, {"http_status": 200})
        observation = {"source_url": f"{ORIGIN}/explore/{self.retry}"}
        fetch.side_effect = [
            ({"note_id": self.retry}, observation),
            ({"state": "rate_limited"}, None),
        ]
        persist.return_value = {"new_versions": 1, "failures": []}
        result = history.collect_account("扯谈艺术家", None, "fixture=private", 5)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(result["failures"], [{"note_id": self.new, "state": "rate_limited"}])
        self.assertEqual(
            persist.call_args,
            call(history.checkpoint(AUTHOR, {self.retry: observation}), self.source_id, None),
        )
