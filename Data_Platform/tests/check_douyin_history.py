"""Incremental checks for Douyin attribution, discovery and durable checkpoints."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from scripts.collect_douyin_history import collect
from scripts.douyin_public import (
    BASE,
    merge_media,
    newest_visible,
    profile_pages,
    read_work,
    work_author,
    work_url,
)
from scripts.douyin_sources import DouyinSource, resolve_accounts

PROFILE = "MS4wSampleAuthor"
POST = "7603568257806732585"
URL = f"{BASE}/video/{POST}"


class DouyinHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def page_with(self, html, *, status=200):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.route(
            "**/*",
            lambda route: route.fulfill(
                status=status, content_type="text/html; charset=utf-8", body=html
            ),
        )
        return page

    def test_detail_requires_work_and_stable_author(self):
        page = self.page_with(f"""
            <div data-e2e="detail-video-info" data-e2e-aweme-id="{POST}">
            <h1>作品说明<img alt="💡"><br>#标签</h1><span data-e2e="detail-video-publish-time">
            发布时间：2025-10-10 20:52</span></div>
            <div data-e2e="user-info"><a href="/user/{PROFILE}">作者</a></div>
            <meta name="lark:url:video_cover_image_url" content="https://cover.douyinpic.com/abc">
            <div data-e2e="player-container" class="video_{POST}"><video>
            <source src="https://v1.douyinvod.com/original"></video></div>
            <div data-e2e="player-container" class="video_unrelated"><video>
            <source src="https://v1.douyinvod.com/unrelated"></video></div>
            <footer>推荐作品和评论</footer>""")
        self.assertEqual(work_author(page, URL)["uid"], PROFILE)
        work = read_work(page, URL, PROFILE)
        self.assertEqual(work["public_text"], "作品说明💡\n#标签")
        self.assertEqual(work["published_at"], "2025-10-10T20:52:00+08:00")
        self.assertEqual(
            work["assets"],
            [
                {"role": "video", "urls": ["https://v1.douyinvod.com/original"]},
                {"role": "poster", "urls": ["https://cover.douyinpic.com/abc"]},
            ],
        )
        with self.assertRaisesRegex(ValueError, "mismatch"):
            read_work(page, URL, "MS4wOther")
        for bad in (URL.replace("www.", "other."), f"{BASE}/video/foo"):
            with self.assertRaisesRegex(ValueError, "invalid_work_url"):
                work_url(bad)

    def test_index_only_yields_links_inside_work_list(self):
        page = self.page_with(f"""
            <a href="/video/1111111111111111">推荐</a>
            <div data-e2e="user-post-list"><a href="{URL}?src=share">作品</a>
            <a href="{URL}">重复</a><p>没有更多</p></div>""")
        self.assertEqual(list(profile_pages(page, PROFILE, 2)), [([URL], "list_end_reported")])
        failed = self.page_with('<div data-e2e="user-post-list">服务异常</div>')
        self.assertEqual(list(profile_pages(failed, PROFILE, 2)), [([], "list_unavailable")])

    def test_work_area_restrictions_never_use_recommended_links(self):
        for label, code in (
            ("服务异常，重新刷新拉取数据", "list_unavailable"),
            ("请先登录", "login_required"),
            ("登录后即可查看作品", "login_required"),
            ("安全验证", "verification_required"),
            ("访问受限", "access_denied"),
        ):
            page = self.page_with(
                f'<a href="{URL}">推荐</a><div data-e2e="user-post-list">'
                f'{label}<a href="{URL}">旧卡片</a></div>'
            )
            self.assertEqual(list(profile_pages(page, PROFILE, 1)), [([], code)])

    def test_public_http_failures_apply_to_profile_and_work(self):
        for status, code in (
            (401, "login_required"),
            (403, "access_denied"),
            (429, "rate_limited"),
            (503, "page_unavailable"),
        ):
            with self.subTest(status=status):
                page = self.page_with("blocked", status=status)
                with self.assertRaisesRegex(ValueError, code):
                    list(profile_pages(page, PROFILE, 1))
                with self.assertRaisesRegex(ValueError, code):
                    work_author(page, URL)

    def test_public_navigation_failure_is_not_a_login_request(self):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        page.route("**/*", lambda route: route.abort("internetdisconnected"))
        with self.assertRaisesRegex(ValueError, "^network_error$"):
            read_work(page, URL, PROFILE)

    def test_public_access_stops_at_a_visible_gate_but_not_a_sign_in_link(self):
        listing = f'<div data-e2e="user-post-list"><a href="{URL}">作品</a></div>'
        for html, code in (
            ("<title>安全验证</title>", "verification_required"),
            ('<div class="login-mask">请登录</div>', "login_required"),
            ('<div id="captcha">请验证</div>', "verification_required"),
        ):
            page = self.page_with(html + listing)
            with self.assertRaisesRegex(ValueError, code):
                list(profile_pages(page, PROFILE, 1))
        page = self.page_with('<button data-e2e="top-login-button">登录</button>' + listing)
        self.assertEqual(list(profile_pages(page, PROFILE, 1)), [([URL], "page_limit")])

    def test_player_response_preserves_cover_and_gallery_order(self):
        cover = {"role": "poster", "urls": ["https://cover.douyinpic.com/a"]}
        work = {"assets": [cover]}
        video = "https://cdn.zjcdn.com/a"
        merge_media(work, {"video": {"download_addr": {"url_list": [video, video]}}})
        self.assertEqual(work["assets"], [cover, {"role": "video", "urls": [video]}])
        images = [{"url_list": [f"https://gallery.douyinpic.com/{i}"]} for i in range(2)]
        merge_media(work, {"images": images})
        self.assertEqual(
            work["assets"], [cover, *({"role": "image", "urls": i["url_list"]} for i in images)]
        )

    def test_second_batch_retains_only_new_work_ids(self):
        second = f"{BASE}/video/7559575182231211299"
        page = self.page_with(f"""
            <div data-e2e="user-post-list"><a href="{URL}">第一条</a></div>
            <script>window.addEventListener('wheel', () => {{
              document.querySelector('[data-e2e="user-post-list"]').insertAdjacentHTML(
                'beforeend','<a href="{second}">第二条</a>');
            }}, {{once:true}});</script>""")
        self.assertEqual(
            list(profile_pages(page, PROFILE, 2)), [([URL], "more"), ([second], "page_limit")]
        )

    def test_resume_and_failed_refresh_preserve_verified_work(self):
        account = DouyinSource("source", "作者", PROFILE, (POST,))
        args = SimpleNamespace(post_url=[URL], max_pages=1, max_posts=1, resume=True)
        with (
            tempfile.TemporaryDirectory() as folder,
            patch(
                "scripts.collect_douyin_history.profile_pages",
                return_value=[([], "list_unavailable")],
            ),
            patch(
                "scripts.collect_douyin_history.read_work",
                return_value={"public_text": "原文", "assets": [{"role": "video"}]},
            ) as read,
        ):
            path = Path(folder)
            for _ in range(2):
                result = collect(None, account, path, args)
                self.assertEqual(result["distinct_post_ids"], 1)
                self.assertFalse(result["full_history_verified"])
            read.assert_called_once()
            args.resume = False
            read.side_effect = ValueError("author_or_work_mismatch")
            self.assertEqual(collect(None, account, path, args)["failed_last_read"], 1)
            state = json.loads((path / f"{PROFILE}.json").read_text(encoding="utf-8"))
            self.assertEqual(state["posts"][POST]["observations"]["douyin"]["public_text"], "原文")


class DouyinFollowTests(unittest.TestCase):
    def test_specified_skips_profile_history_and_seeds(self):
        args = SimpleNamespace(specified=URL, post_url=[], resume=False, max_posts=1)
        account = DouyinSource("s", "name", PROFILE, ("8888888888888888888",))
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("scripts.collect_douyin_history.profile_pages") as profile,
            patch("scripts.collect_douyin_history.latest_page") as latest,
            patch(
                "scripts.collect_douyin_history.read_work",
                return_value={"published_at": "2026-12-12T14:00:00Z", "assets": []},
            ) as work,
        ):
            summary = collect(None, account, Path(tmp), args)
            self.assertEqual(summary["discovered"], 1)
            self.assertEqual(summary["indexes"]["douyin_profile"]["result"], "specified")
            profile.assert_not_called()
            latest.assert_not_called()
            work.assert_called_once_with(None, URL, PROFILE)
            with self.assertRaisesRegex(ValueError, "fresh_output_required"):
                collect(None, account, Path(tmp), args)

    def test_latest_one_checks_every_visible_card_and_rejects_wrong_author(self):
        second = str(int(POST) + 1)
        links = [URL, f"{BASE}/video/{second}"]
        works = [
            {"aweme_id": POST, "author": {"sec_uid": PROFILE}, "create_time": 10},
            {"aweme_id": second, "author": {"sec_uid": PROFILE}, "create_time": 20},
        ]
        self.assertEqual(newest_visible(links, works, PROFILE), links[1])
        with self.assertRaisesRegex(ValueError, "latest_unconfirmed"):
            newest_visible(links, works[:1], PROFILE)
        works[1]["author"]["sec_uid"] = "MS4wAnotherAuthor"
        with self.assertRaisesRegex(ValueError, "author_mismatch"):
            newest_visible(links, works, PROFILE)

    def test_database_homepage_adds_a_creator_and_does_not_inherit_another_authors_samples(self):
        source = {
            "id": "new-source",
            "name": "自定义名称",
            "display_name": "钱途迷经",
            "home_url": f"{BASE}/user/{PROFILE}/?from=share",
            "external_account_id": None,
            "handle": None,
        }
        self.assertEqual(
            resolve_accounts([source]), [DouyinSource("new-source", "自定义名称", PROFILE)]
        )
        self.assertEqual(
            resolve_accounts([{**source, "home_url": "https://example.com/user/" + PROFILE}]), []
        )

    def test_unique_legacy_name_keeps_the_initial_profile_and_samples(self):
        source = {
            "id": "legacy-source",
            "name": "自定义名称",
            "display_name": "钱途迷经",
            "home_url": None,
            "external_account_id": None,
            "handle": None,
        }
        (legacy,) = resolve_accounts([source])
        self.assertEqual(legacy.name, "自定义名称")
        self.assertTrue(legacy.sample_ids)
        self.assertEqual(resolve_accounts([source, {**source, "id": "ambiguous"}]), [])


if __name__ == "__main__":
    unittest.main()
