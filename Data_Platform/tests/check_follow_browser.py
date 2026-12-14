"""Offline host checks. Never sign in, expose a browser window or request an external site."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from scripts import run_collectors
from scripts import xiaohongshu_session as red
from scripts.run_collectors import command_for


class LocalSessionTests(unittest.TestCase):
    def test_lost_receipt_does_not_redownload(self):
        leased = dict(id="id", attempt=1, platform="douyin")
        with (
            patch("sys.argv", ["worker", "--once", "--platform", "douyin"]),
            patch.object(
                run_collectors,
                "queue",
                side_effect=[
                    leased,
                    subprocess.TimeoutExpired("complete", 30),
                    {"status": "succeeded"},
                ],
            ) as queue,
            patch.object(run_collectors, "execute", return_value=([], {}, None)) as execute,
        ):
            run_collectors.main()
        execute.assert_called_once()
        self.assertEqual(
            [a.args[0] for a in queue.call_args_list], ["claim", "complete", "complete"]
        )
        self.assertEqual(queue.call_args_list[1], queue.call_args_list[2])

    def test_member_scope_and_no_implicit_login(self):
        org = str(uuid4())
        binding = org + "/" + str(uuid4())
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict("os.environ", LOCALAPPDATA=tmp),
            patch.object(red, "sync_playwright") as browser,
        ):
            path = red.profile_path(binding)
            self.assertNotEqual(path, red.profile_path(org + "/" + str(uuid4())))
            with self.assertRaisesRegex(ValueError, "login_required"), red._session(binding):
                self.fail()
            browser.assert_not_called()
            self.assertFalse(path.exists())

    def test_session_only_takes_latest_matched_work(self):
        uid = "1" * 24
        key = "2" * 24
        author = {"userId": uid}

        def row(id_, when):
            return dict(id=id_, xsecToken="local_only", noteCard=dict(user=author, time=when))

        state = dict(user={"notes": [[row("3" * 24, 1700000000000), row(key, 1750000000000)]]})
        note = dict(noteId=key, user=author, title="例", desc="测试", time=1750000000000)
        detail = dict(note=dict(noteDetailMap={key: dict(note=note)}))
        with (
            patch.object(red, "_profile", return_value=(state, {})),
            patch.object(red, "_state", return_value=detail) as fetch,
        ):
            report = red._latest(None, uid)
            self.assertEqual(list(report["posts"]), [key])
            self.assertNotIn("local_only", str(report))
            self.assertEqual(fetch.call_count, 1)
            note["user"] = {"userId": "5" * 24}
            with self.assertRaisesRegex(ValueError, "author_mismatch"):
                red._latest(None, uid)
            note.update(user=author, type="video")
            with self.assertRaisesRegex(ValueError, "video_unavailable"):
                red._latest(None, uid)

    def test_browser_jobs_cannot_launch_interactive_login(self):
        cmd = command_for(
            dict(
                platform="xiaohongshu",
                browser_member="org/member",
                external_account_id="user",
                source_id="s",
            ),
            Path("."),
            "test",
        )
        self.assertIn("scripts.xiaohongshu_session", cmd)
        self.assertNotIn("--login", cmd)
        self.assertNotIn("DP_XHS_COOKIE", cmd)

    def test_wechat_mouse_input_is_opt_in_for_v1(self):
        job = dict(platform="wechat", source_id="s")
        self.assertIn("--no-mouse", command_for(job, Path("."), "test"))
        with patch.dict("os.environ", {"DP_WEIXINMP_INPUT": "mouse"}):
            self.assertNotIn("--no-mouse", command_for(job, Path("."), "test"))
            v2 = command_for({**job, "collector_type": "weixinmp_v2"}, Path("."), "test")
        self.assertIn("--no-mouse", v2)

    def test_explicit_work_is_separate_from_latest(self):
        cmd = command_for(
            dict(platform="douyin", source_id="s", requested_work="url"), Path("."), "test"
        )
        self.assertEqual(cmd[-2:], ["--specified", "url"])
        self.assertNotIn("--latest-one", cmd)
