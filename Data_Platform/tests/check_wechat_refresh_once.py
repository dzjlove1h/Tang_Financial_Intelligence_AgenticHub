"""Offline checks for the attended one-shot reader. No desktop or network access."""

import io
import unittest
from contextlib import nullcontext, redirect_stderr
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from scripts import refresh_wechat_once as refresh

NAME = "示例财经"
OWNER = "示例报社"
UID = "gh_demo"
OLD = dict(AccountInfo=dict(NickName=NAME, UserName=UID), TimeNow=100, updateTime=100000)
NEW = dict(OLD, TimeNow=201, updateTime=201020)
LABEL = NAME + " " + OWNER + " 账号描述: 公开内容"


def _wait(read, error, **kwargs):
    for _ in range(3):
        found = read()
        if found is not None:
            return found
    raise RuntimeError(error)


class AttendedRefreshTests(unittest.TestCase):
    def setUp(self):
        self.ui = ui = Mock()
        ui.wait.side_effect = _wait
        ui.exclusive.return_value = nullcontext()
        ui.browser_pages.side_effect = [[], [(2, "profile")]]
        ui.search.return_value = (1, [])
        ui.find_page.return_value = "search"
        ui.value.side_effect = {
            "search": refresh.v1.SEARCH_PAGE + "?type=51&query=" + NAME,
            "profile": refresh.v1.PROFILE_PAGE + "?showName=" + NAME + "&userName=" + UID,
        }.__getitem__
        ui.elements.return_value = []
        ui.account_cards.side_effect = [
            [("old", "其他机构 账号描述: 示例财经")],
            [("match", LABEL)],
        ]
        ui.find.return_value = "articles"

        def open_tab(click, locate, message, owned):
            click()
            owned.append("created")
            return locate()

        ui.open_tab.side_effect = open_tab
        self.reader = Mock()
        self.reader.read_profiles.side_effect = [{NAME: OLD}] + [{NAME: NEW}] * 5
        self.reader.article_head.return_value = SimpleNamespace(identifier=UID, observed=201)
        clock = patch.object(refresh.time, "time_ns", return_value=200500000000)
        clock.start()
        self.addCleanup(clock.stop)

    def test_late_target_refreshes_once_and_releases_before_detail(self):
        def verify(reader, name, identifier):
            self.ui.close_tabs.assert_called_once_with(["created"])
            self.assertEqual((name, identifier), (NAME, UID))
            return dict(text="真实正文")

        with patch.object(refresh, "read_latest", side_effect=verify) as detail:
            row = refresh._collect(self.ui, self.reader, NAME, OWNER)
        self.assertEqual(row["freshness"], "profile_refreshed")
        self.ui.search.assert_called_once_with(NAME, reuse_exact=False)
        self.assertEqual(self.ui.click.call_args_list, [call("match", 1), call("articles", 2)])
        detail.assert_called_once()

    def test_old_server_or_local_time_cannot_pass(self):
        for profile in (OLD, dict(NEW, TimeNow=100), dict(NEW, updateTime=200499)):
            self.reader.read_profiles.side_effect = None
            self.reader.read_profiles.return_value = {NAME: profile}
            self.assertIsNone(refresh._fresh(self.reader, NAME, UID, OLD, 200500))
        self.reader.article_head.assert_not_called()

    def test_mismatch_cannot_trigger_detail(self):
        self.ui.value.side_effect = (
            lambda d: refresh.v1.SEARCH_PAGE + "?type=51&query=" + NAME
            if d == "search"
            else refresh.v1.PROFILE_PAGE + "?showName=" + NAME + "&userName=other"
        )
        with (
            patch.object(refresh, "read_latest") as detail,
            self.assertRaisesRegex(RuntimeError, "identity_mismatch"),
        ):
            refresh._collect(self.ui, self.reader, NAME, OWNER)
        detail.assert_not_called()
        self.ui.close_tabs.assert_called_once_with(["created"])

    def test_ambiguous_or_gated_search_never_clicks(self):
        self.ui.account_cards.side_effect = None
        self.ui.account_cards.return_value = [("first", LABEL), ("second", LABEL)]
        with self.assertRaisesRegex(RuntimeError, "ambiguous"):
            refresh._target(self.ui, 1, NAME, OWNER)
        self.ui.elements.return_value = [
            SimpleNamespace(Current=SimpleNamespace(Name="请完成验证"))
        ]
        with self.assertRaisesRegex(RuntimeError, "verification_required"):
            refresh._target(self.ui, 1, NAME, OWNER)
        self.ui.click.assert_not_called()

    def test_no_desktop_permission_no_client(self):
        with redirect_stderr(io.StringIO()), patch.object(refresh.v1, "WeixinAutomation") as client:
            with self.assertRaises(SystemExit):
                refresh.main([NAME])
            client.assert_not_called()

    def test_existing_profile_is_untouched(self):
        self.ui.browser_pages.side_effect = [[(2, "profile")]]
        with self.assertRaisesRegex(RuntimeError, "already_open"):
            refresh._refresh(self.ui, self.reader, NAME, OWNER)
        self.ui.search.assert_not_called()
        self.ui.close_tabs.assert_not_called()

    def test_head_changed_after_refresh_rejects_detail(self):
        self.reader.article_head.side_effect = [
            SimpleNamespace(identifier=UID, observed=201),
            SimpleNamespace(identifier=UID, observed=240),
        ]
        with (
            patch.object(refresh, "read_latest", return_value={"text": "发生变更"}),
            self.assertRaisesRegex(RuntimeError, "latest_unconfirmed"),
        ):
            refresh._collect(self.ui, self.reader, NAME, OWNER)
