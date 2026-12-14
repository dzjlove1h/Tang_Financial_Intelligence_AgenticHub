"""Offline evidence and policy tests for local subscriptions. No real session is used."""

import json
import unittest
from unittest.mock import patch

from app import browser_lookups, wechat_lookups
from app import follow_adapters as adapter
from scripts import probe_xiaohongshu_http as red
from scripts import run_collectors as worker
from scripts import x_direct

USER = "MS4wLjABAAAAxx"
WORK = "7616911949053447487"
NOTE = "69f80c0100000000380353f0"


class FollowAdapterTests(unittest.TestCase):
    def test_wechat_lead_cache_misses_and_invalid_inputs_never_fetch_in_cached_mode(self):
        from app import follows

        url = "https://mp.weixin.qq.com/s?__biz=abc&mid=1&idx=1&sn=xyz"
        with (
            patch.object(follows, "lookup", side_effect=AssertionError("unexpected network")),
            patch.object(
                wechat_lookups, "request_profile", return_value=(None, "wechat_not_found")
            ) as req,
        ):
            self.assertEqual(
                follows._external(None, "wechat", url, cached_article=True),
                ([], "wechat_not_found"),
            )
            key = req.call_args.args[1]
            self.assertTrue(wechat_lookups._identity_matches(key, "gh_one", "名字", key))
            self.assertFalse(
                wechat_lookups._identity_matches(key, "gh_one", "名字", "lead:" + "a" * 64)
            )
            for bad in (
                url + "&sn=different",
                url.replace("idx=1", "idx=2"),
                url + " " + url,
                key,
                url.replace("mp.weixin.qq.com", "example.com"),
            ):
                self.assertEqual(
                    follows._external(None, "wechat", bad, cached_article=True),
                    ([], "invalid_platform_url"),
                )
            self.assertEqual(req.call_count, 1)

    def test_wechat_original_id_requires_authoritative_id_and_display_name(self):
        matches = wechat_lookups._identity_matches
        self.assertTrue(matches("gh_one", "gh_one", "新名字"))
        self.assertTrue(matches("新名字", "gh_one", "新名字"))
        self.assertFalse(matches("gh_one", "gh_two", "gh_one"))
        self.assertFalse(matches("新名字", "gh_one", "其他人"))
        self.assertFalse(matches("gh_one", "gh_one", "  "))
        self.assertFalse(matches("gh_one", "gh_one", "含\n换行"))

    def test_x_people_preserves_exact_handle_and_limits_accepted_candidates(self):
        for locator in ("Sonders", "@Sonders", "https://x.com/Sonders"):
            self.assertIsNone(adapter.browser_locator("x", locator))
        self.assertEqual(adapter.browser_locator("x", "Finance Team"), "x-search:Finance Team")
        self.assertEqual(adapter.browser_locator("x", "Finance", nickname=True), "x-search:Finance")
        for invalid in ("A" * 65, "https://example.org/", "from:Alice", "@alice"):
            with self.assertRaises(adapter.Unavailable):
                adapter.browser_locator("x", invalid, nickname=True)
        request = dict(platform="x", url="x-search:Finance")
        row = dict(
            uid="123",
            handle="Fin",
            name="Finance",
            avatar="https://example.org/avatar",
            cookie="ignored",
        )
        candidate = browser_lookups._profile(request, row)
        self.assertEqual(candidate["home_url"], "https://x.com/Fin")
        self.assertEqual(candidate["reason_code"], "profile_check_required")
        self.assertNotIn("cookie", candidate)
        self.assertNotIn("avatar_url", candidate)
        for invalid in (dict(row, uid="foo"), dict(row, handle="../../home")):
            with self.assertRaises(adapter.Unavailable):
                browser_lookups._profile(request, invalid)

    def test_author_binding_rejects_substituted_handles_and_profiles(self):
        x = dict(
            platform="x",
            handle="Finance",
            home_url="https://x.com/Finance",
            external_account_id="123",
        )
        dy = dict(
            platform="douyin",
            home_url="https://www.douyin.com/user/" + USER,
            external_account_id=USER,
        )
        for item in (x, dy):
            platform, uid = item["platform"], item["external_account_id"]
            self.assertTrue(adapter.matches_identity(platform, uid, item))
            self.assertFalse(adapter.matches_identity(platform, uid + "8", item))
            self.assertFalse(
                adapter.matches_identity(platform, uid, dict(item, home_url=item["home_url"] + "8"))
            )
            self.assertFalse(adapter.matches_identity(platform, uid, dict(item, platform="wechat")))
        self.assertFalse(adapter.matches_identity("x", "123", dict(x, handle="Other")))

    def test_browser_locators_strip_query_and_reject_mixed_links(self):
        video = f"https://www.douyin.com/video/{WORK}"
        self.assertEqual(adapter.browser_locator("douyin", f"分享 {video}?extra=private"), video)
        profile = f"{red.ORIGIN}/user/profile/{NOTE}"
        self.assertEqual(
            adapter.browser_locator("xiaohongshu", profile + "?xsec_token=private"), profile
        )
        for value in (video + " " + video, "https://www.douyin.com.evil.example/video/" + WORK):
            with self.assertRaises(adapter.Unavailable):
                adapter.browser_locator("douyin", value)
        self.assertIsNone(adapter.browser_locator("douyin", "抖音号"))

    def test_browser_result_bound_to_original_locator(self):
        home = "https://www.douyin.com/user/" + USER
        req = dict(platform="douyin", url=home)
        reply = dict(uid=USER, name="作者", url="https://example.com", cookie="no")
        result = browser_lookups._profile(req, reply)
        self.assertEqual(result["home_url"], home)
        self.assertNotIn("cookie", result)
        self.assertNotIn("work_url", result)
        with self.assertRaisesRegex(adapter.Unavailable, "author_mismatch"):
            browser_lookups._profile(req, dict(reply, uid=USER + "a"))
        video = f"https://www.douyin.com/video/{WORK}"
        result = browser_lookups._profile(dict(req, url=video), reply)
        self.assertEqual(result["work_url"], video)
        self.assertEqual(result["reason_code"], "manual_only")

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
