"""Verify the no-mouse path without launching or moving real desktop windows."""

import io
import json
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest.mock import Mock, call, patch

from scripts import collect_weixinmp, weixinmp_batch

TOOL = runpy.run_path(str(collect_weixinmp.PACKAGE / "WeixinMp.py"))
Win32 = TOOL["Win32"]
WeixinAutomation = TOOL["WeixinAutomation"]
ACCOUNT = "测试公众号"
URL = "https://mp.weixin.qq.com/s/test-no-mouse"


def forbidden() -> Mock:
    return Mock(side_effect=AssertionError("global input, clipboard or activation was attempted"))


class NativeInputTest(unittest.TestCase):
    def setUp(self):
        self.win = Win32.__new__(Win32)
        self.win.no_mouse = True
        self.win.SetCursorPos = forbidden()
        self.win.SendInput = forbidden()
        self.win.SetForegroundWindow = forbidden()
        self.win.IsWindow = Mock(return_value=True)
        self.win.process_id = Mock(return_value=100)
        self.win.IsChild = Mock(side_effect=lambda parent, child: (parent, child) == (10, 11))
        self.win.WindowFromPoint = Mock(return_value=99)
        self.win.ChildWindowFromPointEx = Mock(side_effect=lambda handle, point, flags: 11)
        self.win.PostMessageW = Mock(return_value=True)

        def screen_to_client(handle, pointer):
            pointer._obj.x -= 100 if handle == 10 else 110
            pointer._obj.y -= 200 if handle == 10 else 205
            return True

        def client_rect(handle, pointer):
            pointer._obj.right = 80
            pointer._obj.bottom = 50
            return True

        self.win.ScreenToClient = Mock(side_effect=screen_to_client)
        self.win.GetClientRect = Mock(side_effect=client_rect)

    def test_covered_window_receives_client_messages_without_moving_pointer(self):
        self.win.click(120, 220, 10)
        pos = 10 | (15 << 16)
        self.assertEqual(
            self.win.PostMessageW.call_args_list,
            [call(11, 0x0200, 0, pos), call(11, 0x0201, 1, pos), call(11, 0x0202, 0, pos)],
        )
        self.win.SetCursorPos.assert_not_called()
        self.win.SendInput.assert_not_called()

    def test_rejects_unrelated_target_and_out_of_bounds_without_posting(self):
        self.win.ChildWindowFromPointEx.side_effect = None
        self.win.ChildWindowFromPointEx.return_value = 99
        with self.assertRaisesRegex(RuntimeError, "不属于"):
            self.win.click(120, 220, 10)
        self.win.WindowFromPoint.return_value = 11
        with self.assertRaisesRegex(RuntimeError, "不在目标微信窗口内"):
            self.win.click(105, 203, 10)
        self.win.PostMessageW.assert_not_called()

    def test_global_input_and_activation_are_guarded(self):
        with self.assertRaisesRegex(RuntimeError, "全局键鼠输入"):
            self.win.send([])
        with self.assertRaisesRegex(RuntimeError, "主动激活"):
            self.win.activate(10)
        self.win.SendInput.assert_not_called()
        self.win.SetForegroundWindow.assert_not_called()


class AutomationTest(unittest.TestCase):
    def setUp(self):
        self.automation = WeixinAutomation.__new__(WeixinAutomation)
        a = self.automation
        a.win = Obj(
            no_mouse=True,
            activate=forbidden(),
            SetCursorPos=forbidden(),
            SendInput=forbidden(),
            enter_query=forbidden(),
            foreground=Mock(return_value=999),
            IsIconic=Mock(side_effect=[True, False]),
            IsWindowVisible=Mock(return_value=True),
            ShowWindowAsync=Mock(return_value=True),
            click=forbidden(),
        )
        a.ui = Obj(ValuePattern=Obj(Pattern="value"), InvokePattern=Obj(Pattern="invoke"))
        a.element = Obj(NameProperty="name", AutomationIdProperty="id")
        a.types = Obj(Button="button", TabItem="tab", Text="text")
        a.root = Mock(return_value="main")
        a.process = Obj(
            GetProcessesByName=Mock(
                return_value=[
                    Obj(
                        MainWindowHandle=Obj(ToInt64=lambda: 10),
                        MainModule=Obj(FileVersionInfo=Obj(FileVersion="4.2.1.52")),
                    )
                ]
            ),
        )
        a.wait = lambda read, message=None, **_: read()
        a.ui_errors = (RuntimeError,)
        self.search_value = Obj(Current=Obj(IsReadOnly=False), SetValue=Mock())
        self.search_action = Obj(Invoke=Mock())
        self.field = Obj(patterns={"value": self.search_value}, SetFocus=forbidden())
        self.search_button = Obj(patterns={"invoke": self.search_action})
        self.card_action = Obj(Invoke=Mock())
        self.card = Obj(patterns={"invoke": self.card_action})
        a.open_search = Mock()
        a.search_input = Mock(return_value=self.field)
        a.account_search_selected = Mock(return_value=True)
        a.find_page = lambda window, prefix, **params: "results" if params.get("query") else None
        a.account_cards = Mock(return_value=[(self.card, ACCOUNT)])
        a.pattern = lambda item, name: item.patterns.get(name)
        a.find = Mock(return_value=self.search_button)
        a.copy_link = forbidden()

    def test_search_sets_value_and_invokes_search_without_focus(self):
        self.assertEqual(self.automation.search(ACCOUNT), (10, [(self.card, ACCOUNT)]))
        self.search_value.SetValue.assert_called_once_with(ACCOUNT)
        self.search_action.Invoke.assert_called_once_with()
        self.field.SetFocus.assert_not_called()
        self.automation.win.activate.assert_not_called()
        self.automation.win.ShowWindowAsync.assert_called_once_with(10, 4)

    def test_search_uses_account_card_from_general_results(self):
        a = self.automation
        a.find_page = lambda window, prefix, **query: (
            "general" if query == {"type": "0", "query": ACCOUNT} else None
        )
        with patch.object(TOOL["time"], "monotonic", side_effect=[0, 3]):
            self.assertEqual(a.search(ACCOUNT), (10, [(self.card, ACCOUNT)]))
        a.account_cards.assert_called_once_with("general")

    def test_general_results_ignore_mini_programs_with_the_same_name(self):
        a = self.automation
        label = "36氪 公众号 账号描述: 原创内容"
        official = Obj(Current=Obj(Name=label))
        miniapp = Obj(Current=Obj(Name="36氪 小程序 账号描述: 官方小程序"))
        a.elements = Mock(return_value=[official, miniapp])

        self.assertEqual(type(a).account_cards(a, "general"), [(official, label)])

    def test_latest_uses_existing_url_and_closes_only_owned_tabs(self):
        a = self.automation
        profile = Obj(patterns={"value": Obj(Current=Obj(Value="?userName=gh_test"))})
        article = Obj(patterns={"value": Obj(Current=Obj(Value=URL))})
        articles = Obj(patterns={"invoke": Obj(Invoke=Mock())})
        action = Obj(Invoke=Mock())
        newest = Obj(Current=Obj(Name="文章"), patterns={"invoke": action})
        a.newest_card = Mock(return_value=(newest, date(2026, 12, 9)))
        a.article_text = Mock(return_value="正文")
        a.elements = Mock(return_value=[])

        def find(root, key, value, *args, **kwargs):
            return {
                "搜索": self.search_button,
                "文章": articles,
                "activity-name": Obj(Current=Obj(Name="文章")),
                "js_name": Obj(Current=Obj(Name=ACCOUNT)),
            }.get(value)

        def pages(prefix, **_):
            if prefix == TOOL["PROFILE_PAGE"] and self.card_action.Invoke.called:
                return iter(((20, profile),))
            if prefix == TOOL["ARTICLE_PAGE"] and action.Invoke.called:
                return iter(((30, article),))
            return iter(())

        profile_tab = TOOL["BrowserTab"](20, (2,))
        article_tab = TOOL["BrowserTab"](30, (3,))
        a.browser_pages = pages
        a.browser_hosts = Mock(return_value=[10])
        a.browser_tabs = Mock(return_value=[])
        a.capture_new_tab = Mock(side_effect=[profile_tab, article_tab])
        a.close_tab = Mock(return_value=True)
        a.find = find
        a.win.foreground.return_value = 30
        result = a.latest(ACCOUNT, "")
        self.assertEqual((result["url"], result["text"]), (URL, "正文"))
        a.copy_link.assert_not_called()
        a.win.activate.assert_not_called()
        self.assertEqual(a.close_tab.call_args_list, [call(article_tab), call(profile_tab)])


class CommandTest(unittest.TestCase):
    def test_search_and_latest_parse_no_mouse_and_leave_default_unchanged(self):
        parse = TOOL["parse_args"]
        for command in ("search", "latest"):
            with self.subTest(command=command):
                self.assertTrue(parse([command, "--no-mouse", ACCOUNT]).no_mouse)
                self.assertFalse(parse([command, ACCOUNT]).no_mouse)

    def test_bundled_program_uses_legacy_arguments_by_default(self):
        with patch.object(
            collect_weixinmp.subprocess,
            "run",
            return_value=Obj(returncode=0, stdout=b"{}", stderr=b""),
        ) as launch:
            self.assertEqual(collect_weixinmp._latest(ACCOUNT, "机构"), b"{}")
        self.assertEqual(launch.call_args.args[0][1:], ["latest", ACCOUNT, "机构"])

    def test_single_source_cli_passes_no_mouse_to_bundled_program(self):
        argv = [
            "collect_weixinmp",
            "--source-id",
            "033dd381-7161-48ec-ad18-2969ab52e413",
            "--run-weixinmp",
            "--no-mouse",
            "--subject",
            "机构",
        ]
        with (
            patch.object(sys, "argv", argv),
            patch.object(sys, "platform", "win32"),
            patch.object(collect_weixinmp, "_pipeline", side_effect=[{"account": ACCOUNT}, {}]),
            patch(
                "scripts.collect_weixinmp.subprocess.run",
                return_value=Obj(returncode=0, stdout=b"{}", stderr=b""),
            ) as launch,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(collect_weixinmp.main(), 0)
        self.assertEqual(launch.call_args.args[0][1:], ["latest", "--no-mouse", ACCOUNT, "机构"])

    def test_batch_cli_passes_no_mouse_to_each_launch(self):
        payload = {
            "account": ACCOUNT,
            "accountId": "gh_test",
            "title": "文章",
            "url": URL,
            "publishedAt": "2026-12-09",
        }
        with (
            TemporaryDirectory() as temporary,
            patch.object(
                sys,
                "argv",
                [
                    "weixinmp_batch",
                    "--checkpoint",
                    temporary,
                    "--no-mouse",
                    "--discover-only",
                ],
            ),
            patch.object(sys, "platform", "win32"),
            patch.object(weixinmp_batch, "followed_accounts", return_value={ACCOUNT: ACCOUNT}),
            patch(
                "scripts.collect_weixinmp.subprocess.run",
                return_value=Obj(returncode=0, stdout=json.dumps(payload).encode(), stderr=b""),
            ) as launch,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(weixinmp_batch.main(), 0)
            report = json.loads((Path(temporary) / "collection.json").read_bytes())
            self.assertEqual(report[ACCOUNT]["article_url"], URL)
        self.assertEqual(launch.call_args.args[0][1:], ["latest", "--no-mouse", ACCOUNT])
