"""Offline host checks for the member's search, author confirmation and latest-only reader."""

import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from scripts import xiaohongshu_session as xhs

UID = "1" * 24
KEY = "2" * 24
OTHER = "3" * 24
HOME = xhs.red.ORIGIN + "/user/profile/" + UID
STAMP = 1750000000000


def profile():
    basic = {"nickname": "示例", "redId": "600"}
    row = dict(id=KEY, xsecToken="only-in-page", noteCard=dict(time=STAMP, user=dict(userId=UID)))
    return dict(user=dict(userPageData=dict(basicInfo=basic), notes=[[row]]))


class BrowserAccountTests(unittest.TestCase):
    def test_header_without_id_requires_all_card_owners(self):
        state = profile()
        self.assertEqual(xhs._checked_profile(state, UID)["redId"], "600")
        state["user"]["notes"][0].append(dict(id=OTHER, noteCard={}))
        with self.assertRaisesRegex(ValueError, "author_identity_unverified"):
            xhs._checked_profile(state, UID)
        state["user"]["notes"][0][1]["noteCard"]["user"] = dict(userId=OTHER)
        with self.assertRaisesRegex(ValueError, "author_mismatch"):
            xhs._checked_profile(state, UID)
        state["user"]["notes"] = []
        with self.assertRaisesRegex(ValueError, "author_identity_unverified"):
            xhs._checked_profile(state, UID)
        state["user"]["userPageData"]["basicInfo"]["userId"] = OTHER
        with self.assertRaisesRegex(ValueError, "author_mismatch"):
            xhs._checked_profile(state, UID)

    def test_result_is_bound_to_the_visible_users_search(self):
        page = MagicMock()
        page.locator.return_value.count.return_value = 0
        page.get_by_text.return_value.count.return_value = 0
        page.url = xhs.red.ORIGIN + "/search_result_ai?keyword=" + quote(quote("证券"))
        with patch.object(xhs, "_signed_in", return_value=True):
            xhs._check_search(page, "证券")
            with self.assertRaisesRegex(ValueError, "search_unconfirmed"):
                xhs._check_search(page, "基金")
            page.url = page.url.replace(xhs.red.ORIGIN, "https://example.org")
            with self.assertRaisesRegex(ValueError, "search_unconfirmed"):
                xhs._check_search(page, "证券")
        page.locator.return_value.count.return_value = 1
        with self.assertRaisesRegex(ValueError, "verification_required"):
            xhs._check_search(page, "证券")

    def test_only_official_user_cards_and_exact_counts(self):
        row = dict(
            name="证券",
            href=HOME + "?xsec_token=private",
            text="小红书号：abc\n粉丝・2.3万\n笔记・10",
            avatar="https://sns-avatar-qc.xhscdn.com/a?sign=private",
        )
        data = xhs._search_item(row)
        self.assertEqual((data["uid"], data["handle"], data["followers"]), (UID, "abc", None))
        self.assertNotIn("private", str(data))
        self.assertEqual(xhs._search_item(dict(row, text="粉丝・234"))["followers"], 234)
        for href in [HOME + "/" + KEY, HOME.replace("com", "com.bad")]:
            with self.assertRaisesRegex(ValueError, "author_identity_unverified"):
                xhs._search_item(dict(row, href=href))

    def test_note_identity_time_and_renditions(self):
        video = {
            "videoId": 9876,
            "stream": {
                "EF4": [{"videoCodec": "h264", "masterUrl": "https://cdn.xhscdn.com/one"}],
                "EF5": [{"masterUrl": "https://cdn.xhscdn.com/two"}],
            },
        }
        note = dict(noteId=KEY, user={"userId": UID}, time=STAMP, video=dict(media=video))
        with (
            patch.object(xhs, "_profile", return_value=(profile(), {})),
            patch.object(
                xhs, "_state", return_value=dict(note=dict(noteDetailMap={KEY: {"note": note}}))
            ),
        ):
            report = xhs._latest(None, UID)
            entry = report["posts"][KEY]["observations"]["xiaohongshu"]
            self.assertEqual(
                (entry["video_id"], entry["videos"]), ("9876", ["https://cdn.xhscdn.com/one"])
            )
            self.assertNotIn("only-in-page", str(report))
            note["time"] += 1
            with self.assertRaisesRegex(ValueError, "publication_time_mismatch"):
                xhs._latest(None, UID)
            note["noteId"] = OTHER
            with self.assertRaisesRegex(ValueError, "author_mismatch"):
                xhs._latest(None, UID)

    def test_shared_note_does_not_supply_the_latest(self):
        state = profile()
        with (
            patch.object(xhs, "_session"),
            patch.object(xhs, "_profile", return_value=(state, {"nickname": "示例"})),
        ):
            with self.assertRaisesRegex(ValueError, "missing_profile_note_link"):
                xhs.resolve_profile("", HOME + "/" + OTHER)
            state["user"]["notes"][0].append(
                dict(
                    id=OTHER,
                    xsecToken="second",
                    noteCard=dict(user=dict(userId=UID), time=STAMP - 1000),
                )
            )
            with patch.object(
                xhs,
                "_state",
                return_value=dict(
                    note=dict(
                        noteDetailMap={OTHER: {"note": dict(noteId=OTHER, user=dict(userId=UID))}}
                    )
                ),
            ):
                p = xhs.resolve_profile("", HOME + "/" + OTHER)
                self.assertEqual(
                    (p["uid"], p["note_id"], p["published"]),
                    (UID, OTHER, xhs.red.publication_time(STAMP)),
                )
