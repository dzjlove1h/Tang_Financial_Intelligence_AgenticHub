"""Offline checks for explicit candidate selection. Do not initialize a real WeChat client."""

import io
import os
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import run_wechat_desktop as host
from scripts.wechat_locator import NATIVE_PAGE, native_profile, profile_key
from tests.check_wechat_refresh_once import LABEL, NAME, NEW, OWNER, UID

JOB = dict(action="select", query="财经", name=NAME, issuer=OWNER)


class DesktopTests(unittest.TestCase):
    def test_no_flag_or_switch_never_polls(self):
        with (
            patch.object(host, "_command") as claim,
            patch.dict(os.environ, {}, clear=True),
            redirect_stderr(io.StringIO()),
        ):
            for args in ([], ["--allow-d"], ["--allow-desktop"]):
                with self.assertRaises(SystemExit):
                    host.main(args)
            claim.assert_not_called()

    def test_search_waits_for_real_cards_and_submits_exactly_once(self):
        ui = Mock()
        ui.search.return_value = (9, [])

        def wait(read, *args, **kwargs):
            for _ in range(3):
                value = read()
                if value is not None:
                    return value
            raise AssertionError("not stable")

        ui.wait.side_effect = wait
        rows = [("other", "另一财经 其他机构 帐号描述： 其他"), ("wanted", LABEL)]
        with (
            patch.object(host.time, "monotonic", side_effect=[0, 0, 0.2, 2.5]),
            patch.object(host.manual, "_cards", side_effect=[rows[:1], rows, rows]),
        ):
            self.assertEqual([c["name"] for c in host._search(ui, "财经")], ["另一财经", NAME])
        ui.search.assert_called_once_with("财经", reuse_exact=False)
        ui.click.assert_not_called()

    def test_uncached_account_requires_exact_page_and_new_identity(self):
        ui = Mock()
        ui.browser_pages.return_value = []
        ui.weixin_window.return_value = (1, 2)
        reader = Mock()
        reader.read_profiles.side_effect = [{}, {NAME: NEW}]
        head = SimpleNamespace(identifier=UID, observed=201)
        reader.article_head.return_value = head
        result = dict(uid=UID, name=NAME, observed=201, published="verified")

        def verify(ui, reader, name, uid, old, window, target):
            self.assertEqual((uid, old, window), (None, {}, 1))
            self.assertEqual(target(), "second")
            return head

        cards = [("first", LABEL.replace(OWNER, "别的机构")), ("second", LABEL)]
        with (
            patch.object(host.manual, "_cards", return_value=cards),
            patch.object(host.manual, "_open_profile", side_effect=verify),
            patch.object(host, "_read", return_value=result),
        ):
            self.assertEqual(host._select(ui, reader, JOB)["issuer"], OWNER)
        ui.search.assert_not_called()

    def test_tampered_or_ambiguous_cards_never_research_or_click(self):
        for rows in ([], [(1, LABEL.replace(OWNER, "其他机构"))], [(1, LABEL), (2, LABEL)]):
            ui, reader = Mock(), Mock()
            ui.browser_pages.return_value = []
            ui.weixin_window.return_value = (1, 2)
            reader.read_profiles.return_value = {}
            with (
                patch.object(host.manual, "_cards", return_value=rows),
                patch.object(host.manual, "_open_profile", side_effect=lambda *a: a[-1]()),
                self.assertRaisesRegex(RuntimeError, "ambiguous|stale"),
            ):
                host._select(ui, reader, JOB)
            ui.search.assert_not_called()
            ui.click.assert_not_called()

    def test_busy_login_and_restrictions_stop_without_resubmit(self):
        codes = {
            "已有一个 WeixinMp 命令在运行。": "wechat_desktop_busy",
            "请先启动并登录电脑微信。": "weixinmp_login_required",
            "weixinmp_search_limited": "weixinmp_search_limited",
            "weixinmp_verification_required": "weixinmp_verification_required",
            "unexpected sensitive input": "weixinmp_refresh_failed",
        }
        for text, code in codes.items():
            log = io.StringIO()
            with (
                patch.object(
                    host.manual.v1, "WeixinAutomation", side_effect=RuntimeError(text)
                ) as init,
                redirect_stderr(log),
            ):
                self.assertEqual(host._process(JOB, Mock()), dict(state=code))
                init.assert_called_once_with(no_mouse=True)
                self.assertNotIn("sensitive input", log.getvalue())

    def test_new_profile_missing_or_stale_does_not_imply_success(self):
        reader = Mock()
        reader.read_profiles.side_effect = [{}, {NAME: NEW}]
        self.assertIsNone(host.manual._fresh(reader, NAME, UID, {}, 200000))
        with self.assertRaisesRegex(RuntimeError, "identity_mismatch"):
            host.manual._fresh(reader, NAME, "gh_different", {}, 200000)
        reader.article_head.assert_not_called()

    def test_identity_locators_never_open_a_site(self):
        url = NATIVE_PAGE + "?userName=" + UID + "&showName=" + NAME
        self.assertEqual(native_profile(url), (UID, NAME))
        self.assertIsNone(native_profile(url + "&userName=gh_other"))
        self.assertIsNone(native_profile(url.replace("resourceid", "invalid")))
        home = "https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=abc%3D%3D"
        lead = "https://mp.weixin.qq.com/s?mid=12&idx=1&__biz=abc==&sn=xyz"
        self.assertIsNotNone(profile_key(home))
        self.assertEqual(profile_key(home), profile_key(lead, from_lead=True))
        for invalid in (
            home + "&__biz=abc",
            home + "&action=home",
            home.replace("https", "http"),
            home.replace("mp.weixin.qq.com", "mp.weixin.qq.com.invalid"),
            lead,
        ):
            self.assertIsNone(profile_key(invalid))
