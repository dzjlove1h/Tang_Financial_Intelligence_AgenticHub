"""Offline checks for the host login tools. No real profiles, network or visible windows."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from playwright.sync_api import sync_playwright

from scripts import collect_douyin_history as dy
from scripts import platform_session as session
from scripts import run_browser_lookup as lookup
from scripts import run_collectors as worker
from scripts import x_session

MEMBER = f"{uuid4()}/{uuid4()}"
OTHER = f"{uuid4()}/{uuid4()}"


class RenderedSessionTests(unittest.TestCase):
    def test_people_uses_selected_search_and_never_sidebar_recommendations(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                real = browser.new_page()
                real.route("**/*", lambda route: route.abort())
                origin = "https://x.com/search?q=Finance+Team&f=user"
                page = SimpleNamespace(
                    url=origin,
                    title=real.title,
                    locator=real.locator,
                    goto=MagicMock(return_value=SimpleNamespace(status=200)),
                )
                real.set_content(f'''<base href="https://x.com/"><main>
                   <aside><div data-testid="UserCell">Other<br><a href="/Outside">@Outside</a>
                   <button data-testid="999-follow">Follow</button></div></aside>
                   <div data-testid="primaryColumn">
                   <input data-testid="SearchBox_Search_Input" value="Finance Team">
                   <a role="tab" aria-selected="true" href="{origin}">People</a>
                   <div data-testid="UserCell">Finance Team<br><a href="/Fin">@Fin</a><br>
                   <button data-testid="123-follow">Follow</button><br>Research</div>
                   </div></main>''')
                with patch.object(x_session, "reader_page") as read:
                    read.return_value.__enter__.return_value = page
                    result = x_session.search_accounts(MEMBER, "Finance Team")
                    self.assertEqual([r["uid"] for r in result], ["123"])
                    self.assertEqual(result[0]["bio"], "Research")
                    real.locator("input").fill("different query")
                    with self.assertRaisesRegex(session.SessionError, "search_unconfirmed"):
                        x_session.search_accounts(MEMBER, "Finance Team")
                self.assertEqual(real.url, "about:blank")
            finally:
                browser.close()

    def test_people_deduplicates_and_rejects_conflicting_ids(self):
        item = dict(handle="Fin", uid="123", path="/fin", name="Finance")
        self.assertEqual(len(x_session._people([item, item])), 1)
        for conflict in (dict(item, uid="124"), dict(item, path="/Other", handle="Other")):
            with self.assertRaisesRegex(session.SessionError, "author_mismatch"):
                x_session._people([item, conflict])
        for bad in (dict(item, uid=""), dict(item, path="/someone"), dict(item, path=None)):
            with self.assertRaisesRegex(session.SessionError, "search_unconfirmed"):
                x_session._people([bad])

    def test_offline_rendered_navigation_and_visible_tweet(self):
        # The browser stays on about:blank. Supply a synthetic origin to the assertions only.
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                real = browser.new_page()
                real.route("**/*", lambda route: route.abort())
                page = SimpleNamespace(
                    url="https://www.douyin.com/", title=real.title, locator=real.locator
                )
                real.set_content('<header><a href="/user/MS4w123456789">public</a></header>')
                self.assertFalse(session._signed_in("douyin", page))
                real.set_content('<a data-e2e="top-avatar" href="/user/MS4w123456789">me</a>')
                self.assertTrue(session._signed_in("douyin", page))
                real.set_content("<title>安全验证</title>")
                with self.assertRaisesRegex(session.SessionError, "verification_required"):
                    session._signed_in("douyin", page)
                key = (1681008000000 - 1288834974657) << 22
                stamp = datetime.fromtimestamp(1681008000, UTC).isoformat()
                real.set_content(f'''<button data-testid="SideNav_AccountSwitcher_Button">me</button>
                <a data-testid="AppTabBar_Profile_Link" href="/owner">me</a>
                <main><article data-testid="tweet"><div data-testid="User-Name">
                <a href="/alice/status/{key}"><time datetime="{stamp}">published</time></a>
                </div><a href="/other/status/123"><time>quoted</time></a></article></main>''')
                page.url = "https://x.com/alice"
                page.goto = MagicMock(return_value=SimpleNamespace(status=200))
                self.assertTrue(session._signed_in("x", page))
                with patch.object(x_session, "reader_page") as read:
                    read.return_value.__enter__.return_value = page
                    self.assertEqual(x_session.visible_latest(MEMBER, "@Alice"), str(key))
                self.assertEqual(real.url, "about:blank")
            finally:
                browser.close()


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, LOCALAPPDATA=str(self.root), DP_BROWSER_LOOKUP_MEMBER=MEMBER)
        )
        self.launch = self.enterContext(patch.object(session, "sync_playwright"))
        self.enterContext(patch.object(session, "WINDOWS_CHROME", False))
        self.persistent = (
            self.launch.return_value.__enter__.return_value.chromium.launch_persistent_context
        )

    def cli(self, platform, action):
        with (
            patch.object(sys, "argv", ["session", "--platform", platform, action]),
            redirect_stdout(io.StringIO()) as out,
        ):
            result = session.main()
        message = json.loads(out.getvalue())
        self.assertEqual(set(message), {"platform", "state"})
        return result, message["state"]

    def test_no_profile_check_does_not_launch_or_create(self):
        for platform in ("x", "douyin"):
            self.assertEqual(self.cli(platform, "--status"), (0, "profile_missing"))
            self.assertEqual(self.cli(platform, "--check"), (1, "login_required"))
            with (
                self.assertRaisesRegex(session.SessionError, "not_configured"),
                session.reader_page(platform, OTHER),
            ):
                self.fail()
        self.launch.assert_not_called()
        self.assertFalse(list(self.root.iterdir()))

    def test_separate_member_profiles_and_invalid_binding(self):
        directories = {session.profile_path(p, m) for p in session.SITES for m in [MEMBER, OTHER]}
        self.assertEqual(len(directories), 4)
        for path in directories:
            self.assertTrue(path.is_relative_to(self.root))
            self.assertNotIn(MEMBER.split("/")[0], str(path))
        with self.assertRaises(session.SessionError):
            session.profile_path("x", "../default")

    def test_only_explicit_login_is_visible_and_uses_fixed_site(self):
        page = self.persistent.return_value.pages[0]
        page.goto.return_value.status = 200
        page.is_closed.return_value = False
        with patch.object(session, "_signed_in", return_value=True):
            for platform, (_, check_url, login_url) in session.SITES.items():
                self.assertEqual(self.cli(platform, "--login"), (0, "signed_in"))
                self.assertFalse(self.persistent.call_args.kwargs["headless"])
                page.goto.assert_called_with(login_url, wait_until="domcontentloaded")
                (session.profile_path(platform, MEMBER) / "Default").mkdir(parents=True)
                self.assertEqual(self.cli(platform, "--status"), (0, "profile_present"))
                self.assertEqual(self.cli(platform, "--check"), (0, "signed_in"))
                self.assertTrue(self.persistent.call_args.kwargs["headless"])
                page.goto.assert_called_with(check_url, wait_until="domcontentloaded")
        self.assertEqual(self.persistent.return_value.close.call_count, 4)

    def test_native_login_is_not_controlled_or_counted_as_signed_in(self):
        with (
            patch.object(session, "WINDOWS_CHROME", True),
            patch.object(session, "_chrome_binary", return_value=Path("chrome.exe")),
            patch.object(os, "startfile", create=True) as launch,
            patch.object(session, "_signed_in", return_value=True),
        ):
            for platform, (_, check_url, login_url) in session.SITES.items():
                path = session.profile_path(platform, MEMBER)
                self.assertEqual(path.parent.name, "Chrome")
                self.assertEqual(self.cli(platform, "--login"), (0, "login_window_opened"))
                args = launch.call_args.args[2]
                self.assertIn(str(path), args)
                self.assertTrue(args.endswith(login_url))
                self.assertNotIn("debugging", args)
                self.assertNotIn("automation", args)
                self.assertNotIn(MEMBER, args)
                self.launch.assert_not_called()
                (path / "Default").mkdir(parents=True)
                page = self.persistent.return_value.pages[0]
                page.goto.return_value.status = 200
                page.is_closed.return_value = False
                self.assertEqual(self.cli(platform, "--check"), (0, "signed_in"))
                self.assertEqual(self.persistent.call_args.args[0], str(path))
                self.assertEqual(self.persistent.call_args.kwargs["executable_path"], "chrome.exe")
                self.assertTrue(self.persistent.call_args.kwargs["headless"])
                page.goto.assert_called_with(check_url, wait_until="domcontentloaded")
                self.launch.reset_mock()
            self.assertEqual(launch.call_count, 2)

    def test_in_use_profile_never_receives_an_automated_second_window(self):
        with (
            patch.object(session, "WINDOWS_CHROME", True),
            patch.object(
                session, "_chrome_binary", side_effect=session.SessionError("session_busy")
            ),
            patch.object(os, "startfile", create=True) as launch,
        ):
            (session.profile_path("x", MEMBER) / "Default").mkdir(parents=True)
            self.assertEqual(self.cli("x", "--check"), (1, "session_busy"))
            self.assertEqual(self.cli("x", "--login"), (1, "session_busy"))
            launch.assert_not_called()
            self.launch.assert_not_called()

    def test_unavailable_chrome_never_falls_back_to_another_login_browser(self):
        with (
            patch.object(session, "WINDOWS_CHROME", True),
            patch.object(
                session, "_chrome_binary", side_effect=session.SessionError("browser_unavailable")
            ),
            patch.object(os, "startfile", create=True) as launch,
        ):
            self.assertEqual(self.cli("x", "--login"), (1, "browser_unavailable"))
            launch.assert_not_called()
            self.launch.assert_not_called()

    def test_verification_foreign_site_and_public_profile_do_not_prove_login(self):
        page = MagicMock()
        page.url = "https://www.douyin.com/user/MS4w123456789"
        page.locator.return_value.count.return_value = 0
        page.locator.return_value.all.return_value = []
        self.assertFalse(session._signed_in("douyin", page))
        page.url = "https://x.com/i/flow/login"
        with self.assertRaisesRegex(session.SessionError, "login_required"):
            session._signed_in("x", page)
        page.url = "https://x.com.invalid/home"
        with self.assertRaisesRegex(session.SessionError, "cross_origin_redirect"):
            session._signed_in("x", page)
        page.url = "https://x.com/home"
        page.locator.return_value.count.return_value = 1
        with self.assertRaisesRegex(session.SessionError, "verification_required"):
            session._signed_in("x", page)

    def test_signed_in_challenge_stops_without_public_retry(self):
        item = dict(
            platform="douyin",
            member=MEMBER,
            use_session=True,
            url="https://www.douyin.com/user/MS4w123456789",
        )
        with patch.object(lookup, "sync_playwright") as anonymous:
            self.assertEqual(lookup.resolve(item), {"state": "login_required"})
            anonymous.assert_not_called()
        with patch.object(dy, "sync_playwright") as anonymous:
            with self.assertRaisesRegex(session.SessionError, "login_required"), dy._page(MEMBER):
                self.fail()
            anonymous.assert_not_called()

    def test_manual_douyin_only_and_safe_failure(self):
        base = dict(platform="douyin", source_id="s", browser_member=MEMBER)
        cmd = worker.command_for(base, self.root, "unused")
        self.assertIn("--local-session", cmd)
        self.assertIn("--latest-one", cmd)
        self.assertNotIn(MEMBER, cmd)
        cmd = worker.command_for(
            dict(base, requested_work="https://www.douyin.com/video/1234567890123456789"),
            self.root,
            "unused",
        )
        self.assertIn("--specified", cmd)
        self.assertNotIn("--latest-one", cmd)
        result = subprocess.CompletedProcess([], 1, b"", b"session_error:login_required\r\n")
        err = worker.douyin_errors(self.root, result)[0]
        self.assertEqual(err["reason"], "login_required")
        self.assertFalse(err["retryable"])
        with self.assertRaisesRegex(session.SessionError, "not_configured"):
            dy.collect_selected([None, None], MagicMock(member=MEMBER), [])

    def test_uncertain_session_and_wrong_member_never_start_the_x_importer(self):
        job = dict(
            platform="x",
            source_id="s",
            browser_member=MEMBER,
            handle="alice",
            id="j",
            attempt=1,
            follow_flow=True,
        )
        with patch.object(worker, "run_command") as run:
            errors, _, _ = worker.execute(job, self.root)
            self.assertEqual(errors[0]["reason"], "login_required")
            errors, _, _ = worker.execute(dict(job, browser_member=OTHER), self.root)
            self.assertEqual(errors[0]["reason"], "browser_reader_not_configured")
            run.assert_not_called()
        cmd = worker.command_for(job, self.root, "unused")
        self.assertIn("DP_X_COOKIE=", cmd)
        self.assertNotIn(MEMBER, cmd)
        self.launch.assert_not_called()

    def test_pinned_or_other_authors_and_uncertain_dates(self):
        def row(handle, ms):
            key = (ms - 1288834974657) << 22
            return dict(
                href=f"/{handle}/status/{key}",
                published=datetime.fromtimestamp(ms / 1000, UTC).isoformat(),
            )

        old = row("alice", 1681001000000)
        latest = row("Alice", 1681008000000)
        other = row("bob", 1681018000000)
        self.assertEqual(
            x_session._latest_visible("alice", [old, other, latest]), latest["href"].split("/")[-1]
        )
        for invalid in ([other], [old, {}], [old, dict(latest, published=old["published"])]):
            with self.assertRaisesRegex(session.SessionError, "latest_unconfirmed"):
                x_session._latest_visible("alice", invalid)
