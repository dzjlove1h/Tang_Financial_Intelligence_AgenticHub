"""Exercise background controls without initializing Windows or accessing the user's session."""

import runpy
import subprocess
import sys
import threading
import unittest
from datetime import date
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

from scripts.collect_weixinmp import PACKAGES, _latest
from scripts.run_collectors import failure

with patch.object(sys, "path", [str(PACKAGES["weixinmp_v2"]), *sys.path]):
    TOOL = runpy.run_path(str(PACKAGES["weixinmp_v2"] / "WeixinMpBackground.py"))
    import WeixinMpRendered as rendered
Automation = TOOL["WeixinAutomation"]
ACCOUNT = "经纬创投"


def forbidden(*args, **kwargs):
    raise AssertionError("The background collector attempted to restore or activate a window")


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        self.app = a = Automation.__new__(Automation)
        a.background = True
        a.win = Obj(
            no_mouse=True,
            activate=forbidden,
            ShowWindowAsync=forbidden,
            SetForegroundWindow=forbidden,
            IsIconic=Mock(return_value=True),
            IsWindowVisible=Mock(return_value=False),
            click_window_point=forbidden,
            enter_query=forbidden,
        )
        a.process = Obj(
            GetProcessesByName=lambda _: [
                Obj(
                    MainWindowHandle=Obj(ToInt64=lambda: 10),
                    MainModule=Obj(FileVersionInfo=Obj(FileVersion=TOOL["WEIXIN_VERSION"])),
                )
            ]
        )
        a.root = Mock(return_value="main")
        a.ui = Obj(ValuePattern=Obj(Pattern="value"), InvokePattern=Obj(Pattern="invoke"))
        a.element = Obj(NameProperty="name", AutomationIdProperty="id")
        a.types = Obj(Button="button")
        a.find = Mock(return_value=None)
        a.wait = lambda read, message=None, **kwargs: read()

    def test_minimized_window_without_controls_is_left_alone(self):
        self.assertEqual(self.app.weixin_window(), 10)
        self.app.root.assert_not_called()
        for flags in ([], ["--no-mouse"], ["--background"]):
            args = TOOL["parse_args"](["latest", ACCOUNT, *flags])
            self.assertTrue(args.background and args.no_mouse)
        for name in ("activate", "enter_query", "click", "post_click", "click_window_point"):
            self.assertFalse(hasattr(TOOL["Win32"], name))

    def test_foreground_guard_stops_before_search(self):
        a = self.app
        a.win.GetForegroundWindow = Mock(return_value=12)
        a.win.process_id = Mock(return_value=42)
        a.win.visible_windows = Mock(return_value=[10])
        guard = rendered.WindowMonitor.__new__(rendered.WindowMonitor)
        guard.win, guard.ids, guard.failure = a.win, {42}, None
        guard.stats = {"wechat_foreground": False}
        with self.assertRaisesRegex(rendered.BackgroundError, "foreground_detected"):
            guard.check()
        self.assertTrue(guard.stats["wechat_foreground"])

    def test_missed_cursor_sample_does_not_count_as_a_move(self):
        monitor = rendered.WindowMonitor.__new__(rendered.WindowMonitor)
        monitor.stats = {"samples": 1, "pointer_changes": 0}
        monitor.user = Obj(GetPhysicalCursorPos=Mock(return_value=False))
        monitor.win = Obj(GetForegroundWindow=lambda: 100, visible_windows=lambda ids: [])
        monitor.ids = set()
        with self.assertRaisesRegex(rendered.BackgroundError, "weixinmp_monitor_failed"):
            monitor.sample()
        self.assertEqual(monitor.stats["pointer_changes"], 0)

    def test_one_monitor_thread_samples_before_and_after_actions_and_fails_closed(self):
        monitor = rendered.WindowMonitor.__new__(rendered.WindowMonitor)
        monitor.main = 10
        monitor.win = Obj(
            IsIconic=lambda h: True, GetForegroundWindow=lambda: 20, process_id=lambda h: 1
        )
        monitor.ids = {2}
        for success in (True, False):
            with (
                self.subTest(success=success),
                patch.object(rendered.time, "sleep"),
                patch("sys.stderr"),
            ):
                monitor.user = Obj(SetThreadDpiAwarenessContext=Mock(return_value=success))
                monitor.stop, monitor.ready = threading.Event(), threading.Event()
                monitor.stats, monitor.failure = {}, None
                samples = []
                monitor.sample = lambda: samples.append(threading.get_ident())
                if success:
                    with monitor.observe():
                        self.assertGreaterEqual(len(samples), 1)
                        during = len(samples)
                    self.assertGreater(len(samples), during)
                    self.assertEqual(len(set(samples)), 1)
                    self.assertNotIn(threading.get_ident(), samples)
                else:
                    with (
                        self.assertRaisesRegex(rendered.BackgroundError, "monitor_failed"),
                        monitor.observe(),
                    ):
                        forbidden()
                    self.assertEqual(samples, [])

    def test_no_fallback_to_desktop_on_missing_controls_or_old_package(self):
        for stderr, reason in (
            ("微信后台搜索控件不可用。", "weixinmp_background_unavailable"),
            ("unrecognized arguments: --background", "weixinmp_package_outdated"),
        ):
            result = subprocess.CompletedProcess([], 2, b"", stderr.encode())
            with patch("scripts.collect_weixinmp.subprocess.run", return_value=result) as launch:
                with self.assertRaisesRegex(RuntimeError, reason):
                    _latest(ACCOUNT, "", no_mouse=True, collector_type="weixinmp_v2")
            self.assertFalse(failure("discovery", reason)["retryable"])
            launch.assert_called_once()
            self.assertIn("--background", launch.call_args.args[0])

    def test_strict_mode_only_submits_a_confirmed_value(self):
        self.assertTrue(TOOL["parse_args"](["latest", ACCOUNT, "--no-mouse"]).background)
        controls = rendered.SearchControls.__new__(rendered.SearchControls)
        controls.ui = Obj(AutoSetFocus=False)
        controls.guard = Mock()
        field = Obj(CurrentIsReadOnly=False, CurrentValue="old")
        field.SetValue = Mock(side_effect=lambda value: setattr(field, "CurrentValue", value))
        button = Obj(Invoke=Mock())
        controls.controls = Mock(return_value=(field, button))
        with patch.object(rendered.time, "sleep"):
            controls.submit(ACCOUNT)
        field.SetValue.assert_called_once_with(ACCOUNT)
        button.Invoke.assert_called_once_with()
        controls.ui.AutoSetFocus = True
        with self.assertRaisesRegex(rendered.BackgroundError, "background_unavailable"):
            controls.submit(ACCOUNT)
        controls.ui.AutoSetFocus = False
        field.CurrentValue = "旧的关键词"
        with patch.object(rendered.time, "monotonic", side_effect=[0, 0, 9]):
            with self.assertRaisesRegex(rendered.BackgroundError, "input_not_applied"):
                controls.submit(ACCOUNT)
        button.Invoke.assert_called_once_with()

    def test_stale_result_resubmits_once_without_rewriting_or_using_another_page(self):
        controls = rendered.SearchControls.__new__(rendered.SearchControls)
        controls.handle = 10
        controls.ui = Obj(AutoSetFocus=False)
        controls.guard = Mock()
        field = Obj(CurrentIsReadOnly=False, CurrentValue=ACCOUNT, SetValue=forbidden)
        button = Obj(Invoke=Mock())
        controls.controls = Mock(return_value=(field, button))
        old = rendered.SEARCH + "?type=0&query=上一条"
        controls.search_page = Mock(return_value=(None, old))
        controls.locate = Mock(return_value=(None, old))
        controls.submit = Mock()
        self.app.wait = lambda f, message: [f() for _ in range(4)]
        with (
            patch.object(rendered, "SearchControls", return_value=controls),
            patch.object(rendered.time, "monotonic", side_effect=[0, 1, 6, 9, 11]),
        ):
            self.assertEqual(
                rendered.search(self.app, controls.guard, ACCOUNT, submit=True), [None] * 4
            )
        button.Invoke.assert_called_once_with()
        controls.submit.assert_called_once_with(ACCOUNT)
        controls.resubmit_if_stale(ACCOUNT, old + "changed")
        field.CurrentValue = "其他关键词"
        with self.assertRaisesRegex(rendered.BackgroundError, "input_not_applied"):
            controls.resubmit_if_stale(ACCOUNT, old)
        field.CurrentValue = ACCOUNT
        controls.guard.side_effect = rendered.BackgroundError("weixinmp_foreground_detected")
        with self.assertRaisesRegex(rendered.BackgroundError, "foreground_detected"):
            controls.resubmit_if_stale(ACCOUNT, old)
        button.Invoke.assert_called_once_with()

    def test_strict_search_reads_the_exact_card_and_stops_without_profile(self):
        a = self.app
        a.click = forbidden
        a.latest = forbidden
        cards = [
            Obj(CurrentName=ACCOUNT + " 小程序 账号描述: 另一个"),
            Obj(CurrentName=ACCOUNT + " 公众号 账号描述: 正确"),
        ]
        doc = Mock()
        doc.FindAll.return_value = Obj(Length=len(cards), GetElement=cards.__getitem__)
        pages = [(10, doc, rendered.SEARCH + "?type=0&query=" + ACCOUNT)]
        with (
            patch.object(rendered, "_documents", return_value=pages),
            patch.object(rendered, "read_profiles", return_value={}),
            patch.object(rendered, "WindowMonitor"),
            patch.object(rendered, "SearchControls") as controls,
        ):
            controls.return_value.locate.return_value = pages[0][1:]
            args = TOOL["parse_args"](["search", ACCOUNT, "--background"])
            self.assertEqual(rendered.run(a, args), [ACCOUNT + " 公众号 账号描述: 正确"])
            args = TOOL["parse_args"](["latest", ACCOUNT, "--background"])
            with self.assertRaisesRegex(rendered.BackgroundError, "profile_not_rendered"):
                rendered.run(a, args)
            controls.return_value.submit.assert_not_called()
        with patch.object(rendered, "SearchControls") as controls:
            controls.return_value.locate.side_effect = rendered.BackgroundError(
                "weixinmp_background_unavailable"
            )
            with self.assertRaisesRegex(rendered.BackgroundError, "background_unavailable"):
                rendered.search(a, forbidden, ACCOUNT)

    def test_rendered_latest_only_matches_same_publisher_and_title(self):
        a = self.app
        a.click = forbidden
        a.types.Hyperlink = "link"
        card = Obj(Current=Obj(Name="最新文章 阅读 123"))
        a.newest_card = Mock(return_value=(card, date(2026, 12, 9)))
        a.value = Mock(return_value="")
        a.elements = Mock(return_value=[])
        a.article_text = Mock(return_value="可读正文")
        a.find = lambda doc, _, key, **kwargs: Obj(Current=Obj(Name=doc[key]))
        url = "https://mp.weixin.qq.com/s/sample"
        profile = (10, Obj(), rendered.PROFILE + "?userName=gh_example&showName=" + ACCOUNT)
        old = (11, {"js_name": ACCOUNT, "activity-name": "上一条"}, url)
        different = (11, {"js_name": "同名文章", "activity-name": "最新文章"}, url)
        article = (11, {"js_name": ACCOUNT, "activity-name": "最新文章"}, url)
        with self.assertRaisesRegex(rendered.BackgroundError, "link_not_exposed"):
            rendered.latest(a, ACCOUNT, [profile, old, different])
        result = rendered.latest(a, ACCOUNT, [profile, article])
        self.assertEqual(
            (result["accountId"], result["text"], result["url"]), ("gh_example", "可读正文", url)
        )
        a.value.return_value = url
        with patch.object(
            rendered, "read_public_article", return_value={"status": "readable", "text": "原文"}
        ) as read:
            self.assertEqual(rendered.latest(a, ACCOUNT, [profile])["text"], "原文")
            read.assert_called_once_with(url, "最新文章")

    def test_desktop_diagnostics_are_retained_on_a_failed_job_without_window_ids(self):
        stderr = b'WEIXINMP_MONITOR {"samples":32,"foreground_changes":0,"window_changes":0,"pointer_changes":0,"wechat_foreground":false,"minimized_before":true,"minimized_after":true,"hwnd":123}\nweixinmp_profile_not_rendered\n'
        info = {}
        with patch(
            "scripts.collect_weixinmp.subprocess.run",
            return_value=subprocess.CompletedProcess([], 1, b"", stderr),
        ):
            with self.assertRaisesRegex(RuntimeError, "weixinmp_profile_not_rendered"):
                _latest(ACCOUNT, "", collector_type="weixinmp_v2", desktop=info)
        self.assertEqual(info["samples"], 32)
        self.assertTrue(info["minimized_after"])
        self.assertNotIn("hwnd", info)


if __name__ == "__main__":
    unittest.main()
