"""Container checks for scoped result sets, exact links and stable video archives."""

import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app import browser_lookups as lookups
from app.follow_adapters import Unavailable, browser_locator
from scripts import persist_xiaohongshu_history as store

UID = "1" * 24
KEY = "2" * 24
HOME = "https://www.xiaohongshu.com/user/profile/" + UID
NOTE = "https://www.xiaohongshu.com/explore/" + KEY


class CandidateTests(unittest.TestCase):
    def test_scoped_locators_never_pass_share_parameters(self):
        for term in ["金融", "香港证监会", "63046352968"]:
            self.assertEqual(browser_locator("xiaohongshu", term), "xhs-search:" + term)
        self.assertEqual(browser_locator("xiaohongshu", UID), HOME)
        for url in [HOME, HOME + "/" + KEY, NOTE]:
            self.assertEqual(
                browser_locator("xiaohongshu", "分享 " + url + "?xsec_token=secret"), url
            )
        for value in ["x" * 65, "file:///x", "http://bad.test", "xsec_token=private", "two\nlines"]:
            with self.assertRaises(Unavailable):
                browser_locator("xiaohongshu", value)

    def test_search_card_does_not_confer_profile_evidence(self):
        reply = dict(
            uid=UID,
            name="作者",
            avatar="https://sns-avatar-qc.xhscdn.com/photo?xsec_token=secret",
            cookie="secret",
        )

        def check(url, **fields):
            return lookups._profile(dict(platform="xiaohongshu", url=url), dict(reply, **fields))

        item = check("xhs-search:作者")
        self.assertEqual(item["reason_code"], "profile_check_required")
        self.assertEqual(item["home_url"], HOME)
        self.assertNotIn("secret", str(item))
        self.assertNotIn("avatar_url", check(HOME, avatar="https://example.com/photo"))
        self.assertEqual(check(NOTE, note_id=KEY)["evidence_kind"], "note_and_profile")
        with self.assertRaisesRegex(Unavailable, "author_mismatch"):
            check(NOTE, note_id=UID)
        with self.assertRaisesRegex(Unavailable, "author_mismatch"):
            check(HOME, uid=KEY)

    def test_ids_preserve_order_and_member_scope(self):
        actor = MagicMock()
        scope = (str(uuid4()), str(uuid4()))
        ids = [str(uuid4()), str(uuid4())]
        with (
            patch.object(lookups, "_mailbox") as queue,
            patch.object(lookups, "database") as database,
            patch.object(lookups, "_scope", return_value=scope),
            patch.object(lookups, "authorized", return_value=True),
        ):
            queue.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (
                dict(state="ok", candidate=",".join(ids))
            )
            db = database.return_value.__enter__.return_value
            db.fetchall.return_value = [{"id": i} for i in reversed(ids)]
            rows, state = lookups.request_profiles(actor, "xiaohongshu", "xhs-search:作者")
            self.assertEqual((state, [r["id"] for r in rows]), ("ok", ids))
            self.assertEqual(db.execute.call_args.args[1], (ids, *scope, "xiaohongshu"))
            db.fetchall.return_value = [rows[0]]
            self.assertEqual(
                lookups.request_profiles(actor, "xiaohongshu", "xhs-search:作者"),
                ([], "candidate_expired"),
            )

    def test_rotated_renditions_reuse_the_same_version_after_partial_failure(self):
        source = {"id": str(uuid4())}
        cur = MagicMock()
        note = store.Note(
            source_url=NOTE,
            has_video_player=True,
            video_id="8800",
            videos=["https://sns-video-v4.xhscdn.com/first.mp4"],
        )
        current = dict(
            id=str(uuid4()),
            version=1,
            status="active",
            body_visible=True,
            body_erased_at=None,
            content_hash=None,
        )
        cur.fetchone.return_value = current
        with patch.object(store, "import_manual") as intake, patch.object(store, "save_detail"):
            store.stage_note(cur, source, KEY, note, "test")
            values = intake.call_args.args[1].model_dump(mode="json")
            current["content_hash"] = store.checksum(
                {
                    **{
                        k: values[k]
                        for k in (
                            "title",
                            "body_text",
                            "source_url",
                            "published_at",
                            "external_content_id",
                        )
                    },
                    "xiaohongshu_media": {
                        "images": [],
                        "videos": ["video:8800"],
                        "has_video_player": True,
                    },
                }
            )
            note.videos = ["https://sns-video-v4.xhscdn.com/second.mp4"]
            self.assertIsNone(store.stage_note(cur, source, KEY, note, "test")[1])
            note.video_id = "9900"
            self.assertIsNotNone(store.stage_note(cur, source, KEY, note, "test")[1])
            self.assertEqual(intake.call_count, 2)
