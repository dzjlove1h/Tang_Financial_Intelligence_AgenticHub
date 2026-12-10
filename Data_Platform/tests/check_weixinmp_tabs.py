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


class PublicationHeaderTest(unittest.TestCase):
    def test_reads_the_time_between_title_and_body_without_a_named_time_control(self):
        automation = WeixinAutomation.__new__(WeixinAutomation)
        automation.element = SimpleNamespace(AutomationIdProperty="id")
        automation.ui = SimpleNamespace(TextPattern=SimpleNamespace(Pattern="text"))
        automation.text_endpoints = SimpleNamespace(Start="start", End="end")
        title, body, document = object(), object(), object()
        header = Mock()
        header.GetText.return_value = "数字生命卡兹克\n2026年12月9日 08:04\n北京"
        start, end = Mock(), Mock()
        start.Clone.return_value = header
        start.CompareEndpoints.return_value = -1
        text_pattern = Mock()
        text_pattern.RangeFromChild.side_effect = [start, end]
        automation.find = lambda doc, key, value, **_: {
            "activity-name": title,
            "js_content": body,
        }.get(value)
        automation.pattern = Mock(return_value=text_pattern)

        self.assertEqual(
            automation.article_publication(document, with_time=True), "2026年12月9日 08:04"
        )
        self.assertEqual(
            header.MoveEndpointByRange.call_args_list,
            [
                call("end", end, "start"),
                call("start", start, "end"),
            ],
        )

    def test_exact_time_comes_from_the_header_even_if_the_day_appears_first(self):
        automation = WeixinAutomation.__new__(WeixinAutomation)
        automation.element = SimpleNamespace(AutomationIdProperty="id")
        automation.types = SimpleNamespace(Text="text")
        day = SimpleNamespace(Current=SimpleNamespace(Name="2026年12月9日"))
        minute = SimpleNamespace(Current=SimpleNamespace(Name="12:09"))
        location = SimpleNamespace(Current=SimpleNamespace(Name="北京"))
        automation.find = Mock(
            side_effect=lambda doc, key, value, **options: day if value == "publish_time" else None
        )
        automation.elements = Mock(return_value=[day, minute, location])

        document = object()
        self.assertEqual(
            automation.article_publication(document, with_time=True), "2026年12月9日 12:09"
        )
        automation.elements.return_value = []
        self.assertIsNone(automation.article_publication(document, with_time=True))
        self.assertEqual(automation.article_publication(document, with_time=False), "2026年12月9日")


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
