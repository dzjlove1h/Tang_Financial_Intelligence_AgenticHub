"""Offline evidence and policy tests for local subscriptions. No real session is used."""

import json
import unittest
from unittest.mock import patch

from app import follow_adapters as adapter
from scripts import probe_xiaohongshu_http as red
from scripts import run_collectors as worker
from scripts import x_direct

USER = "MS4wLjABAAAAxx"
WORK = "7616911949053447487"
NOTE = "69f80c0100000000380353f0"


class FollowAdapterTests(unittest.TestCase):
    def test_exact_aliases(self):
        for value in [
            "Alias",
            "@Alias",
            "https://x.com/ALIAS/",
            "https://twitter.com/Alias?lang=zh",
        ]:
            self.assertEqual(adapter.x_locator(value), ("alias", None))
        self.assertEqual(
            adapter.x_locator(f"https://x.com/Alias/status/{WORK}?s=12"), ("alias", WORK)
        )

    def test_untrusted_or_ambiguous_links_never_launch_reads(self):
        for value in [
            "https://x.com@127.0.0.1/a",
            "https://x.com:8000/a",
            "https://127.1/a",
            "http://x.com/a",
            "https://x.com/intent",
            "https://x.com/a https://x.com/b",
            "https://www.douyin.com/video/" + WORK,
            "https://x.com/a/../b",
        ]:
            with self.subTest(value=value), patch.object(x_direct, "profile") as profile:
                with self.assertRaises(adapter.Unavailable):
                    adapter.lookup("x", value)
                profile.assert_not_called()

    def test_share_redirect_is_checked_again(self):
        with patch.object(adapter, "_page", return_value="https://127.0.0.1/") as fetch:
            with self.assertRaisesRegex(adapter.Unavailable, "invalid_platform_url"):
                adapter.lookup("douyin", "分享 https://v.douyin.com/shareABC/")
            fetch.assert_called_once_with("https://v.douyin.com/shareABC/", redirect=True)

    def test_post_requires_same_id_even_if_handle_matches(self):
        user = {"rest_id": "2", "core": {"screen_name": "alias"}}
        post = {"__typename": "Tweet", "rest_id": WORK, "core": {"user_results": {"result": user}}}
        profile = x_direct.Profile("alias", "1", "Alias", WORK)
        data = {"tweet_result_by_rest_id": {"result": post}}
        with (
            patch.object(x_direct, "profile", return_value=profile),
            patch.object(x_direct, "_read", return_value=""),
            patch.object(x_direct, "_data", return_value=[data]),
        ):
            with self.assertRaisesRegex(adapter.Unavailable, "x_author_mismatch"):
                adapter.lookup("x", profile.url + "/status/" + WORK)

    def test_xhs_requires_profile_identity(self):
        profile = {"nickname": "作者"}
        page = {"user": {"userPageData": {"basicInfo": profile}}}
        with patch.object(red, "checked_page", return_value=(page, {})):
            with self.assertRaisesRegex(adapter.Unavailable, "author_identity_unverified"):
                adapter.lookup("xiaohongshu", red.ORIGIN + "/user/profile/" + red.AUTHOR)

    def test_xhs_note_owner_and_session_are_not_guessed(self):
        page = {
            "note": {
                "noteDetailMap": {NOTE: {"note": {"noteId": NOTE, "user": {"userId": "a" * 24}}}}
            }
        }
        with patch.object(red, "checked_page", return_value=(page, {})) as read:
            with self.assertRaisesRegex(adapter.Unavailable, "author_mismatch"):
                adapter.lookup(
                    "xiaohongshu",
                    red.ORIGIN + "/user/profile/" + red.AUTHOR + "/" + NOTE + "?trace=private",
                )
            self.assertNotIn("trace", read.call_args.args[0])

    def test_xhs_no_fallthrough_to_historical_note(self):
        row = {"id": NOTE, "noteCard": {"time": 1700000001000}}
        pinned = {"id": "b" * 24, "noteCard": {"time": 1700000000}}
        page = {"user": {"notes": [[pinned, row]]}}
        self.assertEqual(red.latest_note(page, red.AUTHOR), NOTE)
        self.assertEqual(
            red.note_observation(row["noteCard"], NOTE)["published_at"],
            "2023-11-14T22:13:21.000+00:00",
        )
        row["noteCard"].clear()
        with self.assertRaisesRegex(ValueError, "latest_unconfirmed"):
            red.latest_note(page, red.AUTHOR)

    def test_wechat_only_accepts_verified_identity_and_no_desktop_path(self):
        page = '<a id="js_name">媒体甲</a>\nvar user_name = "gh_123";'
        with (
            patch.object(
                adapter.verify, "public_article_url", return_value="https://mp.weixin.qq.com/s/test"
            ),
            patch.object(adapter.verify, "parse_reply", return_value={"status": "readable"}),
            patch.object(adapter, "_page", return_value=page) as fetch,
        ):
            record = adapter.lookup("wechat", "https://mp.weixin.qq.com/s/test")
            self.assertEqual(record["external_account_id"], "gh_123")
            self.assertEqual(record["reason_code"], "background_check_required")
            fetch.return_value = page + '\nvar user_name = "gh_456";'
            with self.assertRaisesRegex(adapter.Unavailable, "author_identity_unverified"):
                adapter.lookup("wechat", "https://mp.weixin.qq.com/s/test")

    def test_douyin_work_uses_selected_author_only(self):
        creator = {"secUid": USER, "nickname": "作者"}
        doc = {"page": {"awemeDetail": {"awemeId": WORK, "author": creator}}}
        html = '<script id="RENDER_DATA">' + json.dumps(doc) + "</script>"
        with patch.object(adapter, "_page", return_value=html):
            url = "https://www.douyin.com/video/"
            record = adapter.lookup("douyin", url + WORK)
            self.assertEqual(record["external_account_id"], USER)
            self.assertEqual(record["reason_code"], "manual_only")
            with self.assertRaisesRegex(adapter.Unavailable, "author_identity_unverified"):
                adapter.lookup("douyin", url + str(int(WORK) + 1))

    def test_worker_latest_only(self):
        from pathlib import Path

        for platform in ["douyin", "xiaohongshu"]:
            cmd = worker.command_for(
                {"source_id": "1", "platform": platform, "name": "A", "follow_flow": True},
                Path("."),
                "unit",
            )
            self.assertIn("--latest-one", cmd)
            self.assertNotIn("--resume", cmd)
        self.assertFalse(worker.failure("detail", "rate_limited")["retryable"])
