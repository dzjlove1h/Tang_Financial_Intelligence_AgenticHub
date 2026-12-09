"""Exercise WeixinMp tab ownership and cleanup without a desktop session."""

import io
import runpy
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from scripts.collect_weixinmp import PACKAGE, _latest

MODULE = runpy.run_path(str(PACKAGE / "WeixinMp.py"))
BrowserTab = MODULE["BrowserTab"]
WeixinAutomation = MODULE["WeixinAutomation"]


class UiError(RuntimeError):
    pass


class TabCleanupTest(unittest.TestCase):
    def setUp(self):
        self.automation = WeixinAutomation.__new__(WeixinAutomation)
        self.automation.ui_errors = (UiError,)
        self.original = BrowserTab(1, (5,))
        self.profile = BrowserTab(1, (6,))
        self.article = BrowserTab(1, (7,))

    def test_success_closes_new_tabs_in_reverse_order(self):
        def read_latest(account, subject, opened):
            opened.extend((self.profile, self.article))
            return {"account": account}

        self.automation.read_latest = read_latest
        self.automation.close_tab = Mock(return_value=True)
        self.assertEqual(self.automation.latest("公众号", ""), {"account": "公众号"})
        self.assertEqual(
            self.automation.close_tab.call_args_list, [call(self.article), call(self.profile)]
        )

    def test_failure_closes_profile_without_suppressing_original_error(self):
        def read_latest(account, subject, opened):
            opened.append(self.profile)
            raise RuntimeError("missing article")

        self.automation.read_latest = read_latest
        self.automation.close_tab = Mock(side_effect=UiError("cannot close"))
        with (
            redirect_stderr(io.StringIO()) as warning,
            self.assertRaisesRegex(RuntimeError, "missing article"),
        ):
            self.automation.latest("公众号", "")
        self.automation.close_tab.assert_called_once_with(self.profile)
        self.assertIn("微信页签未能全部关闭", warning.getvalue())

    def test_article_close_failure_does_not_skip_profile(self):
        self.automation.close_tab = Mock(side_effect=[False, True])
        with redirect_stderr(io.StringIO()):
            self.automation.close_tabs([self.profile, self.article])
        self.assertEqual(
            self.automation.close_tab.call_args_list, [call(self.article), call(self.profile)]
        )

    def test_ownership_uses_previous_tab_ids_and_selected_tab(self):
        previous_node = SimpleNamespace(Current=SimpleNamespace(IsSelected=True))
        new_node = SimpleNamespace(Current=SimpleNamespace(IsSelected=False))
        self.automation.browser_hosts = Mock(return_value=[1])
        self.automation.browser_tabs = Mock(
            side_effect=[
                [(self.original, previous_node)],
                [(self.original, previous_node), (self.profile, new_node)],
            ]
        )
        self.automation.ui = SimpleNamespace(SelectionItemPattern=SimpleNamespace(Pattern="select"))
        self.automation.pattern = lambda tab, _: tab
        self.automation.tab_button = Mock(return_value=None)

        def click():
            previous_node.Current.IsSelected = False
            new_node.Current.IsSelected = True

        opened = []
        page = (1, object())
        self.assertEqual(
            self.automation.open_tab(click, lambda: page, "missing profile", opened), page
        )
        self.assertEqual(opened, [self.profile])
        self.automation.browser_tabs = Mock(return_value=[(self.original, previous_node)])
        previous_node.Current.IsSelected = True
        self.assertIsNone(self.automation.capture_new_tab(1, {self.original}))

    def test_no_claim_when_old_tab_strip_is_unavailable(self):
        self.automation.browser_hosts = Mock(return_value=[1])
        self.automation.browser_tabs = Mock(return_value=None)
        self.automation.capture_new_tab = Mock()
        opened = []
        page = (1, object())
        self.automation.open_tab(Mock(), lambda: page, "missing profile", opened)
        self.assertEqual(opened, [])
        self.automation.capture_new_tab.assert_not_called()

    def test_click_error_can_still_record_a_tab_that_opened(self):
        self.automation.browser_hosts = Mock(return_value=[1])
        self.automation.browser_tabs = Mock(return_value=[(self.original, object())])
        self.automation.capture_new_tab = Mock(return_value=self.profile)
        opened = []
        page = (1, object())
        with self.assertRaisesRegex(RuntimeError, "click interrupted"):
            self.automation.open_tab(
                Mock(side_effect=RuntimeError("click interrupted")),
                lambda: page,
                "missing profile",
                opened,
            )
        self.assertEqual(opened, [self.profile])
        self.automation.capture_new_tab.assert_called_once_with(1, {self.original})

    def test_pipeline_keeps_valid_results_and_surfaces_cleanup_warning(self):
        process = SimpleNamespace(
            returncode=0, stdout=b"{}", stderr="本次采集打开的微信页签未能全部关闭。".encode()
        )
        with (
            patch("scripts.collect_weixinmp.subprocess.run", return_value=process),
            redirect_stderr(io.StringIO()) as warning,
        ):
            self.assertEqual(_latest("公众号", ""), b"{}")
        self.assertIn("本次采集仍有未关闭的微信页签", warning.getvalue())
