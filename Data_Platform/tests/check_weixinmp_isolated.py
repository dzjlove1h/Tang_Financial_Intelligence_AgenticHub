"""Exercise isolated mode's interlocks without activating or launching a WeChat client."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from scripts.collect_weixinmp import PACKAGES

if sys.platform != "win32":
    raise unittest.SkipTest("The isolated desktop collector runs on Windows")

ROOT = Path(__file__).resolve().parents[1]
with patch.object(
    sys, "path", [str(ROOT / "tools/weixinmp_isolated"), str(PACKAGES["weixinmp_v2"]), *sys.path]
):
    import isolated_collector as collector
    import isolated_desktop as windows
    import probe_form
    import weixinmp_v3 as cli

ACCOUNT = "创业邦"
ID = "gh_example"
CLIENT = Path("D:/software/Weixin.exe")


def profile(updated=101000, server=101):
    return {
        "AccountInfo": {"NickName": ACCOUNT, "UserName": ID},
        "updateTime": updated,
        "TimeNow": server,
    }


class InterlockTests(unittest.TestCase):
    def test_existing_desktop_client_blocks_both_commands_before_worker(self):
        monitor = Mock()
        with patch.object(cli, "preflight", return_value={"client_on_work_desktop": True}):
            for mode in ("latest", "search"):
                args = cli.parse_args([mode, ACCOUNT, "--start", str(CLIENT)])
                with self.assertRaisesRegex(windows.Blocked, "existing_client"):
                    cli.execute(args, monitor, [])
        monitor.run.assert_not_called()

    def test_no_start_if_process_exists_without_windows(self):
        desk = Mock(probe=False)
        desk.private_clients.return_value = {}
        args = cli.parse_args(["latest", ACCOUNT, "--start", str(CLIENT)])
        with patch.object(collector, "client_ids", return_value={55: "weixin.exe"}):
            with self.assertRaisesRegex(windows.Blocked, "existing_client"):
                collector.collect(desk, args, [])
        desk.launch_client.assert_not_called()

    def test_client_start_is_opt_in(self):
        desk = Mock(probe=False)
        desk.private_clients.return_value = {}
        with patch.object(collector, "client_ids", return_value={}):
            with self.assertRaisesRegex(windows.Blocked, "isolated_client_not_started"):
                collector.collect(desk, cli.parse_args(["latest", ACCOUNT]), [])
        desk.launch_client.assert_not_called()

    def test_probe_cannot_start_real_wechat(self):
        desk = windows.PrivateDesktop(Mock(), True)
        with patch.object(desk, "_launch") as launch:
            with self.assertRaises(windows.Blocked):
                desk.launch_client(CLIENT)
            launch.assert_not_called()
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            cli.parse_args(["probe", ACCOUNT, "--start", str(CLIENT)])

    def test_client_race_during_signature_check(self):
        desk = windows.PrivateDesktop(Mock(), False)
        with (
            patch.object(windows, "client_ids", side_effect=[{}, {55: "weixin.exe"}]),
            patch.object(windows, "_verify_client"),
            patch.object(desk, "_launch") as launch,
        ):
            with self.assertRaisesRegex(windows.Blocked, "existing_client"):
                desk.launch_client(CLIENT)
            launch.assert_not_called()

    def test_unapproved_binary_cannot_start(self):
        desk = windows.PrivateDesktop(Mock(), False)
        with (
            patch.object(windows, "client_ids", return_value={}),
            patch.object(windows.subprocess, "run", return_value=Mock(returncode=1)),
            patch.object(Path, "is_file", return_value=True),
            patch.object(desk, "_launch") as launch,
        ):
            with self.assertRaisesRegex(windows.Blocked, "client_signature_or_version"):
                desk.launch_client(CLIENT)
            launch.assert_not_called()

    def test_no_test_window_on_input_desktop(self):
        with (
            patch.dict("os.environ", {"DP_PROBE_TOKEN": "sample"}),
            patch.object(probe_form, "thread_desktop", return_value=windows.PROBE),
            patch.object(probe_form, "input_desktop", return_value=windows.PROBE),
            patch.object(probe_form.gui, "CreateWindow") as create,
        ):
            with self.assertRaisesRegex(windows.Blocked, "test_desktop_required"):
                probe_form.run_test_window()
            create.assert_not_called()

    def test_lookalike_window_is_not_accepted_on_work_desktop(self):
        desk = windows.PrivateDesktop(Mock(work="Default"), False)
        with (
            patch.object(windows, "thread_desktop", return_value=windows.DESKTOP),
            patch.object(windows, "input_desktop", return_value="Default"),
            patch.object(windows.proc, "GetWindowThreadProcessId", return_value=(1, 55)),
            patch.object(windows.gui, "GetAncestor", return_value=22),
            patch.object(windows, "top_windows", return_value=[33]),
            patch.object(windows, "client_ids", return_value={55: "weixin.exe"}),
        ):
            with self.assertRaisesRegex(windows.Blocked, "cross_desktop_target"):
                desk.require_window(22)

    def test_switched_input_desktop_stops_work(self):
        desk = windows.PrivateDesktop(Mock(work="Default"), False)
        with (
            patch.object(windows, "thread_desktop", return_value=windows.DESKTOP),
            patch.object(windows, "input_desktop", return_value=windows.DESKTOP),
        ):
            with self.assertRaisesRegex(windows.Blocked, "desktop_not_isolated"):
                desk.check()

    def test_brief_client_popup_and_focus_fail_even_between_polls(self):
        for focus, code in [(True, "work_desktop_focus"), (False, "work_desktop_popup")]:
            with (
                patch.object(windows, "thread_desktop", return_value="Default"),
                patch.object(windows, "client_ids", return_value={55: "weixin.exe"}),
                patch.object(windows, "_owner", return_value=55),
            ):
                monitor = windows.WorkMonitor()
                monitor._unexpected(1, focus)
                with self.assertRaisesRegex(windows.Blocked, code):
                    monitor.check()

    def test_unrelated_user_activity_does_not_count_as_a_wechat_popup(self):
        with (
            patch.object(windows, "thread_desktop", return_value="Default"),
            patch.object(windows, "client_ids", return_value={55: "weixin.exe"}),
            patch.object(windows, "_owner", return_value=77),
        ):
            monitor = windows.WorkMonitor()
            monitor._unexpected(1, True)
            monitor._unexpected(2, False)
            monitor.check()
            self.assertEqual(monitor.stats["client_popups"], 0)
            self.assertFalse(monitor.stats["wechat_foreground"])

    def test_sampling_failure_blocks_launch(self):
        with (
            patch.object(windows, "thread_desktop", return_value="Default"),
            patch.object(windows, "client_ids", return_value={}),
            patch.object(
                windows.WorkMonitor, "sample", side_effect=windows.Blocked("monitor_failed")
            ),
        ):
            action = Mock()
            with self.assertRaisesRegex(windows.Blocked, "monitor_failed"):
                windows.WorkMonitor().run(action)
            action.assert_not_called()


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.controls = collector.ClientControls.__new__(collector.ClientControls)
        self.controls.desk = Mock()
        self.controls.locate_search = Mock(side_effect=[False, False, True])
        win = self.win = collector.Win32.__new__(collector.Win32)
        win.no_mouse = True
        win.GetDpiForWindow = Mock(return_value=96)
        win.DwmGetWindowAttribute = Mock(return_value=0)
        win.IsWindow = Mock(return_value=True)
        win.WindowFromPoint = Mock(return_value=11)
        win.GetAncestor = Mock(return_value=10)
        win.ScreenToClient = Mock(return_value=True)

        def bounds(hwnd, rect):
            rect._obj.right, rect._obj.bottom = 1000, 800
            return True

        win.GetClientRect = bounds
        self.post = win.PostMessageW = Mock(return_value=True)
        win.SetForegroundWindow = win.SetCursorPos = win.SendInput = Mock(
            side_effect=AssertionError("unexpected global input")
        )

    def navigate(self, root):
        with (
            patch.object(collector, "Win32", return_value=self.win) as build,
            patch.object(collector.gui, "GetAncestor", return_value=root),
            patch.object(collector.time, "sleep"),
        ):
            self.controls.open_search(10)
            build.assert_called_once_with(no_mouse=True)

    def test_search_navigation_only_posts_to_checked_child(self):
        self.navigate(10)
        self.assertEqual(
            self.post.call_args_list,
            [
                call(11, message, flags, x | (y << 16))
                for x, y in ((31, 255), (125, 200))
                for message, flags in ((0x200, 0), (0x201, 1), (0x202, 0))
            ],
        )
        self.assertEqual(self.controls.desk.require_window.call_args_list.count(call(11)), 6)
        self.win.SendInput.assert_not_called()

    def test_changed_window_owner_blocks_first_message(self):
        with self.assertRaisesRegex(windows.Blocked, "unexpected_search_target"):
            self.navigate(44)
        self.post.assert_not_called()


class DiscoveryTests(unittest.TestCase):
    def test_no_similar_or_ambiguous_names(self):
        correct = (1, "创业邦 公众号 账号描述: 甲方")
        partial = (2, "创业邦投资 公众号 账号描述: 乙方")
        other = (3, "创业邦 公众号 帐号描述: 乙方")
        self.assertIsNone(collector._matching([partial], ACCOUNT, ""))
        self.assertEqual(collector._matching([partial, correct], ACCOUNT, ""), correct)
        self.assertEqual(collector._matching([correct, other], ACCOUNT, "乙方"), other)
        with self.assertRaisesRegex(windows.Blocked, "ambiguous"):
            collector._matching([correct, other], ACCOUNT, "")

    def test_old_or_rewritten_cache_never_qualifies(self):
        old = profile(100000, 100)
        with patch.object(collector, "article_head") as parse:
            for record in [
                None,
                old,
                profile(100100, 100),
                profile(100001, 102),
                profile(101001, 92),
            ]:
                self.assertIsNone(collector._fresh_head(record, ACCOUNT, ID, old, 100500))
            parse.assert_not_called()
            self.assertIs(
                collector._fresh_head(profile(), ACCOUNT, ID, old, 100500), parse.return_value
            )

    def test_name_and_identifier_are_both_required(self):
        for name, identifier in [("其他", ID), (ACCOUNT, "gh_other")]:
            with self.assertRaisesRegex(windows.Blocked, "identity_mismatch"):
                collector._fresh_head(profile(), name, identifier, {}, 100000)

    def test_new_index_is_allowed_only_after_click_and_matching_article(self):
        args = cli.parse_args(["latest", ACCOUNT, "--account-id", ID])
        desk = Mock(probe=False)
        stages = []
        with (
            patch.object(collector, "_main_window", return_value=5),
            patch.object(collector, "ClientControls") as web,
            patch.object(
                collector,
                "_profile",
                side_effect=[
                    collector.ProfileError("weixinmp_profile_cache_unavailable"),
                    profile(),
                ],
            ),
            patch.object(collector.time, "time", return_value=100.5),
            patch.object(collector, "article_head") as head,
        ):
            controls = web.return_value
            controls.match.return_value = (21, "匹配")
            controls.open_profile.return_value = (22, ID)
            head.return_value.fetch.return_value = {"text": "测试正文"}
            result = collector.collect(desk, args, stages)
            controls.submit.assert_called_once_with(ACCOUNT)
            controls.open_profile.assert_called_once_with(21, ACCOUNT)
            head.return_value.fetch.assert_called_once_with(confirmed=True)
            self.assertEqual(result["freshness"], "profile_refreshed")
            self.assertEqual(stages[-2:], ["profile_refreshed", "public_article_verified"])

    def test_stale_live_profile_times_out_without_replaying_probe(self):
        args = cli.parse_args(["latest", ACCOUNT])
        stages = []

        def once(desk, read, code, *_):
            val = read()
            if not val:
                raise windows.Blocked(code)
            return val

        with (
            patch.object(collector, "_main_window", return_value=5),
            patch.object(collector, "_wait", side_effect=once),
            patch.object(collector, "ClientControls") as web,
            patch.object(collector, "_profile", return_value=profile()),
            patch.object(collector, "article_head") as head,
            patch.object(collector, "probe") as probe,
        ):
            web.return_value.match.return_value = (21, "匹配")
            web.return_value.open_profile.return_value = (22, ID)
            with self.assertRaisesRegex(windows.Blocked, "profile_not_refreshed"):
                collector.collect(Mock(probe=False), args, stages)
            head.assert_not_called()
            probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
