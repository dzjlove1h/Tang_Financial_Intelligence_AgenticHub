"""Focused tests for re-running failed WeixinMp discoveries."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from unittest.mock import call, patch
from uuid import UUID

from scripts.weixinmp_batch import _discover, run

FAILED = {"status": "failed", "error": "weixinmp_exit_1"}


class WeixinMpRetryTests(unittest.TestCase):
    def test_retry_only_touches_failed_accounts_and_saves_recovery(self):
        existing = {"status": "stored", "article_url": "https://mp.weixin.qq.com/s/old"}
        payload = {
            "account": "待重试",
            "accountId": "gh_sample",
            "title": "样本",
            "publishedAt": "2026-12-09",
            "url": "https://mp.weixin.qq.com/s/new",
        }
        with (
            TemporaryDirectory() as temporary,
            redirect_stdout(io.StringIO()),
            patch(
                "scripts.weixinmp_batch.followed_accounts",
                return_value={"已完成": "已完成", "待重试": "待重试", "未运行": "未运行"},
            ),
            patch("scripts.weixinmp_batch._pipeline", return_value={}),
            patch(
                "scripts.weixinmp_batch._latest",
                side_effect=[TimeoutExpired("collector", 10), json.dumps(payload).encode()],
            ) as collect,
            patch("scripts.weixinmp_batch.time.sleep") as pause,
        ):
            folder = Path(temporary)
            path = folder / "collection.json"
            path.write_text(json.dumps({"已完成": existing, "待重试": FAILED}), encoding="utf-8")
            run(folder, replay=False, discover_only=False, retry_failed=True)
            saved = json.loads(path.read_bytes())
            self.assertEqual(saved["已完成"], existing)
            self.assertNotIn("未运行", saved)
            self.assertEqual(saved["待重试"]["discovery_attempts"], 2)
            self.assertEqual(saved["待重试"]["article_url"], payload["url"])
            self.assertEqual(collect.call_args_list, [call("待重试", "", no_mouse=False)] * 2)
            pause.assert_called_once_with(1)

    def test_discovery_attempts_are_bounded(self):
        for code, expected in (("weixinmp_exit_1", 3), ("weixinmp_account_not_found", 1)):
            with (
                self.subTest(code=code),
                patch("scripts.weixinmp_batch._latest", side_effect=RuntimeError(code)) as collect,
                patch("scripts.weixinmp_batch.time.sleep") as pause,
            ):
                result = {}
                with self.assertRaisesRegex(RuntimeError, code):
                    _discover("账号", result, 3)
                self.assertEqual(collect.call_count, expected)
                self.assertEqual(result["discovery_attempts"], expected)
                self.assertEqual(pause.call_count, expected - 1)

    def test_desktop_error_pauses_with_remaining_failures_eligible(self):
        with (
            TemporaryDirectory() as temporary,
            redirect_stdout(io.StringIO()),
            patch(
                "scripts.weixinmp_batch.followed_accounts",
                return_value={"第一个": "第一个", "第二个": "第二个"},
            ),
            patch("scripts.weixinmp_batch._pipeline", return_value={}),
            patch(
                "scripts.weixinmp_batch._latest",
                side_effect=RuntimeError("weixinmp_window_obstructed"),
            ) as collect,
            patch("scripts.weixinmp_batch.time.sleep") as pause,
        ):
            folder = Path(temporary)
            path = folder / "collection.json"
            path.write_text(json.dumps({"第一个": FAILED, "第二个": FAILED}), encoding="utf-8")
            self.assertEqual(run(folder, replay=False, discover_only=False, retry_failed=True), 1)
            saved = json.loads(path.read_bytes())
            self.assertEqual(saved["第一个"]["error"], "weixinmp_window_obstructed")
            self.assertEqual(saved["第二个"], FAILED)
            collect.assert_called_once_with("第一个", "", no_mouse=False)
            pause.assert_not_called()

    def test_missing_report_does_not_start_discovery(self):
        with (
            TemporaryDirectory() as temporary,
            patch("scripts.weixinmp_batch._pipeline") as pipeline,
        ):
            with self.assertRaisesRegex(ValueError, "existing collection.json"):
                run(Path(temporary), replay=False, discover_only=False, retry_failed=True)
            pipeline.assert_not_called()

    def test_exact_search_name_preserves_the_existing_report_key(self):
        original = "港股IPO咖啡馆"
        searched = "港股IPO咖啡館"
        payload = {
            "account": searched,
            "accountId": "gh_sample",
            "title": "样本",
            "publishedAt": "2026-12-09",
            "url": "https://mp.weixin.qq.com/s/example",
        }
        with (
            TemporaryDirectory() as temporary,
            redirect_stdout(io.StringIO()),
            patch("scripts.weixinmp_batch.followed_accounts", return_value={original: searched}),
            patch(
                "scripts.weixinmp_batch._latest", return_value=json.dumps(payload).encode()
            ) as collect,
        ):
            folder = Path(temporary)
            path = folder / "collection.json"
            path.write_text(json.dumps({original: FAILED}), encoding="utf-8")
            self.assertEqual(run(folder, replay=False, discover_only=True, retry_failed=True), 0)
            collect.assert_called_once_with(searched, "", no_mouse=False)
            saved = json.loads(path.read_bytes())
            self.assertEqual(list(saved), [original])
            self.assertEqual(saved[original]["searched_name"], searched)
            self.assertEqual(saved[original]["article_url"], payload["url"])

    def test_replay_matches_only_one_source_and_keeps_the_account_id(self):
        label, exact = "样本 号", "样本号"
        sid = UUID(int=1)
        payload = {
            "account": exact,
            "accountId": "gh_sample",
            "title": "样本",
            "publishedAt": "2026-12-09",
            "url": "https://mp.weixin.qq.com/s/example",
        }
        with (
            TemporaryDirectory() as temporary,
            redirect_stdout(io.StringIO()),
            patch("scripts.weixinmp_batch.followed_accounts", return_value={label: exact}),
            patch(
                "scripts.weixinmp_batch._latest", return_value=json.dumps(payload).encode()
            ) as live,
            patch("scripts.weixinmp_batch._pipeline") as pipeline,
        ):
            folder = Path(temporary)
            self.assertEqual(run(folder, replay=False, discover_only=True), 0)
            for name in (exact, label):
                pipeline.side_effect = [{name: str(sid)}, {"failures": [], "detail_error": None}]
                self.assertEqual(run(folder, replay=True, discover_only=False), 0)
                op, source, _, data = pipeline.call_args.args
                self.assertEqual((op, source), ("ingest", sid))
                self.assertEqual(json.loads(data), {**payload, "account": name})
            pipeline.reset_mock()
            pipeline.side_effect = [{exact: str(sid), label: str(UUID(int=2))}]
            self.assertEqual(run(folder, replay=True, discover_only=False), 1)
            pipeline.assert_called_once_with("followed", None, None)
            live.assert_called_once_with(exact, "", no_mouse=False)
