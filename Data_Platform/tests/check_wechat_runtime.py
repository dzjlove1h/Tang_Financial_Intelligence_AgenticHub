"""Offline tests. Never start Docker, WeChat, a live queue or a network request."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, call, patch
from uuid import uuid4

from scripts import collect_weixinmp as collector
from scripts import run_collectors as worker
from scripts import wechat_runtime as runtime
from scripts import weixinmp_fast as fast
from scripts.collector_timing import WECHAT_STAGES, stage_durations_ms

CID = "a" * 64


def response(out: bytes = b"{}", err: bytes = b"", code: int = 0):
    return subprocess.CompletedProcess([], code, out, err)


class RuntimeTests(unittest.TestCase):
    def test_lease_to_receipt_via_worker_command_with_fake_io(self):
        source = str(uuid4())
        job = dict(
            id="job",
            attempt=1,
            source_id=source,
            platform="wechat",
            collector_type="weixinmp_v1",
            timeout_seconds=900,
        )
        article = dict(
            article_id="post",
            new_versions=1,
            body_chars=10,
            export_body_chars=10,
            image_references=1,
            media_references=1,
            ready={"image": 1},
            media_status="extracted",
        )
        commands = []

        def boundary(args, **options):
            commands.append(args)
            if args[:3] == ["docker", "compose", "run"]:
                return response(CID.encode())
            if args[:2] == ["docker", "stop"]:
                return response()
            if args[:3] == ["cached-python", "-m", "scripts.weixinmp_fast"]:
                self.assertEqual(args[3:], ["latest", "--no-mouse", "test"])
                return response(b'{"account":"test"}', b"DP_STAGE_NS wechat_search 40000000")
            self.assertEqual(args[:4], ["docker", "exec", "-i", CID])
            if args[-2:] == ["describe", source]:
                return response(b'{"account":"test"}')
            self.assertEqual(args[-2:], ["ingest", source])
            self.assertEqual(json.loads(options["input"]), {"account": "test"})
            return response(json.dumps(article).encode(), b"DP_STAGE_NS ingestion 8000000")

        def run_child(args, **options):
            output, trace = io.StringIO(), io.StringIO()
            with (
                patch.object(sys, "argv", args[2:]),
                patch.dict(os.environ, options["env"]),
                redirect_stdout(output),
                redirect_stderr(trace),
            ):
                code = collector.main()
            result = Mock(returncode=code)
            result.communicate.return_value = output.getvalue().encode(), trace.getvalue().encode()
            return nullcontext(result)

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(sys, "platform", "win32"),
            patch.dict(os.environ, DP_WEIXINMP_INPUT="no-mouse"),
            patch.object(
                sys, "argv", ["worker", "--once", "--platform", "wechat", "--output", temp]
            ),
            patch.object(worker, "queue", side_effect=[job, {"status": "succeeded"}]) as queue,
            patch.object(worker, "v1_python", return_value="cached-python"),
            patch.object(subprocess, "Popen", side_effect=run_child),
            patch.object(subprocess, "run", side_effect=boundary),
            patch("scripts.wechat_reading_export.reading_export", side_effect=lambda doc: doc),
            self.assertLogs(worker.log, level="INFO") as trace,
        ):
            worker.main()
        self.assertEqual(len(commands), 5)
        self.assertIn("wechat_search", str(trace.output))
        receipt = queue.call_args.args[2]
        self.assertEqual(receipt["errors"], [])
        self.assertEqual(receipt["quality"]["result"], "stored")
        self.assertEqual(receipt["quality"]["images_ready"], 1)
        self.assertEqual(receipt["stage_durations_ms"]["ingestion"], 8)
        self.assertNotIn("wechat_search", receipt["stage_durations_ms"])

    def test_serial_work_uses_one_workspace_and_checks_every_source(self):
        workspace = runtime.WechatRuntime()
        ids = [uuid4(), uuid4()]
        with (
            patch.object(sys, "platform", "win32"),
            patch("scripts.wechat_reading_export.reading_export", side_effect=lambda doc: doc),
            patch.object(
                subprocess,
                "run",
                side_effect=[
                    response(CID.encode()),
                    response(),
                    response(),
                    response(),
                    response(),
                    response(),
                ],
            ) as run,
        ):
            for source in ids:
                container = workspace.acquire(900)
                collector._pipeline("describe", source, None, workspace=container)
                collector._pipeline(
                    "ingest",
                    source,
                    "gh_example",
                    b'{"readingPage":"stale"}',
                    reading_repair=True,
                    workspace=container,
                )
                workspace.release()
            workspace.close()
        commands = [c.args[0] for c in run.call_args_list]
        self.assertIn(f"{runtime.ROOT}:/workspace:ro", commands[0])
        self.assertEqual(commands[0][:5], ["docker", "compose", "run", "--rm", "--no-deps"])
        self.assertEqual(commands[-1], ["docker", "stop", "-t", "1", CID])
        for i, source in enumerate(ids):
            first = i * 2 + 1
            self.assertEqual(commands[first][:4], ["docker", "exec", "-i", CID])
            self.assertEqual(commands[first][-2:], ["describe", str(source)])
            self.assertEqual(
                commands[first + 1][-5:],
                ["ingest", str(source), "--reading-repair", "--account-id", "gh_example"],
            )
            self.assertEqual(json.loads(run.call_args_list[first + 1].kwargs["input"]), {})

    def test_runtime_rotation_idle_reap_and_invalid_target(self):
        workspace = runtime.WechatRuntime()
        now = 1000
        with (
            patch.object(runtime.time, "monotonic", side_effect=lambda: now),
            patch.object(subprocess, "run", return_value=response(CID.encode())) as run,
        ):
            workspace.acquire(900)
            workspace.release()
            now += 59
            workspace.expire_idle()
            self.assertEqual(run.call_count, 1)
            now += 1
            workspace.expire_idle()
            self.assertFalse(workspace.container_id)
            workspace.acquire(900)
            now += runtime.LIFETIME_SECONDS - 900
            workspace.acquire(900)
            self.assertEqual(run.call_count, 5)
            workspace.release(discard=True)
            run.return_value = response(b"api")
            with self.assertRaises(ValueError):
                workspace.acquire(900)
            with self.assertRaises(ValueError):
                collector._pipeline("describe", uuid4(), None, workspace="api")
            self.assertEqual(run.call_count, 7)

    def test_ca_and_original_replay_are_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "reader.pem"
            with (
                patch.object(sys, "platform", "win32"),
                patch.dict(os.environ, DP_WECHAT_CA_FILE=str(path)),
            ):
                with self.assertRaises(ValueError):
                    runtime.compose_command(reader=True)
                path.touch()
                cmd = runtime.compose_command(reader=True)
                self.assertIn(f"{path.resolve()}:/tmp/reader-ca.pem:ro", cmd)
                self.assertIn("SSL_CERT_FILE=/tmp/reader-ca.pem", cmd)
                with patch.object(subprocess, "run", return_value=response()) as run:
                    collector._pipeline("followed", None, None)
                    self.assertEqual(run.call_args.args[0][:3], ["docker", "compose", "run"])

    def test_claim_again_immediately_then_back_off_only_while_idle(self):
        a = dict(id="first", attempt=1, platform="wechat")
        b = dict(a, id="second")
        with (
            patch.object(sys, "argv", ["worker", "--platform", "wechat"]),
            patch.object(
                worker,
                "queue",
                side_effect=[
                    a,
                    {"status": "retrying"},
                    b,
                    {"status": "succeeded"},
                    None,
                    None,
                    None,
                    None,
                    KeyboardInterrupt,
                ],
            ) as queue,
            patch.object(worker, "execute", return_value=([], {}, None)) as execute,
            patch.object(worker.time, "sleep") as sleep,
            self.assertRaises(KeyboardInterrupt),
        ):
            worker.main()
        self.assertEqual([c.args[0] for c in execute.call_args_list], [a, b])
        self.assertIs(
            execute.call_args_list[0].kwargs["workspace"], execute.call_args.kwargs["workspace"]
        )
        self.assertEqual(
            [c.args[0] for c in queue.call_args_list[:5]],
            ["claim", "complete", "claim", "complete", "claim"],
        )
        self.assertEqual(sleep.call_args_list, [call(1), call(2), call(4), call(5)])

    def test_lost_ack_retries_only_completion_and_once_exits(self):
        job = dict(id="job", attempt=1, platform="wechat")
        with (
            patch.object(sys, "argv", ["worker", "--platform", "wechat", "--once"]),
            patch.object(
                worker,
                "queue",
                side_effect=[job, subprocess.TimeoutExpired("ack", 30), {"status": "succeeded"}],
            ) as queue,
            patch.object(worker, "execute", return_value=([], {}, None)) as execute,
            patch.object(runtime.WechatRuntime, "close") as close,
        ):
            worker.main()
        execute.assert_called_once()
        self.assertEqual(queue.call_args_list[1], queue.call_args_list[2])
        close.assert_called_once()

    def test_missing_runtime_before_discovery_does_not_open_wechat(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(sys, "platform", "win32"),
            patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, "docker")),
            patch.object(subprocess, "Popen") as popen,
        ):
            errors, _, _ = worker.execute(
                dict(
                    id="job",
                    attempt=1,
                    platform="wechat",
                    collector_type="weixinmp_v2",
                    source_id="source",
                    timeout_seconds=900,
                ),
                Path(temp),
                workspace=runtime.WechatRuntime(),
            )
        popen.assert_not_called()
        self.assertEqual(errors, [worker.failure("launch", "collector_runtime_unavailable")])

    def test_v1_only_and_no_second_search_after_failure(self):
        diagnostics = b"secret\nDP_STAGE_NS wechat_search 22000000\nDP_STAGE_NS detail 1000000\n"
        with (
            patch.dict(os.environ, {runtime.V1_PYTHON_ENV: "cached-python"}),
            patch.object(subprocess, "run", return_value=response(b"", diagnostics, 1)) as run,
            redirect_stderr(io.StringIO()) as log,
        ):
            with self.assertRaisesRegex(RuntimeError, "weixinmp_exit_1"):
                collector._latest("sample", "", no_mouse=True)
            run.assert_called_once()
            self.assertEqual(
                run.call_args.args[0],
                ["cached-python", "-m", "scripts.weixinmp_fast", "latest", "--no-mouse", "sample"],
            )
            run.return_value = response()
            collector._latest("sample", "", collector_type="weixinmp_v2")
            self.assertIn("--background", run.call_args.args[0])
            self.assertTrue(run.call_args.args[0][0].endswith("WeixinMp-Background.exe"))
            collector._latest("sample", "")
            self.assertTrue(run.call_args.args[0][0].endswith("WeixinMp-Python.exe"))
        data = log.getvalue().encode()
        self.assertNotIn(b"secret", data)
        self.assertEqual(stage_durations_ms(data), {})
        self.assertEqual(stage_durations_ms(data, stages=WECHAT_STAGES), {"wechat_search": 22})


class ControlsTests(unittest.TestCase):
    def setUp(self):
        self.reader = r = fast.SerialReader.__new__(fast.SerialReader)
        r.ui_errors = (LookupError,)
        r.element = Obj(
            NameProperty="name", ControlTypeProperty="kind", IsEnabledProperty="enabled"
        )
        r.types = Obj(Text="text", Button="button", TabItem="tab")
        r.scope = Obj(Descendants="descendants")
        r.ui = Mock()
        r.condition = Mock()

    def test_fast_poll_readiness_and_deadline(self):
        clock = [0.0]

        def advance(seconds):
            clock[0] += seconds

        with (
            patch.object(fast.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(fast.time, "sleep", side_effect=advance) as sleep,
        ):
            ready = Mock(side_effect=[LookupError, None, []])
            self.assertEqual(self.reader.wait(ready), [])
            self.assertEqual(sleep.call_args_list, [call(0.04), call(0.08)])
            with self.assertRaisesRegex(RuntimeError, "timeout"):
                self.reader.wait(lambda: None, "timeout", seconds=0.5)
            self.assertAlmostEqual(clock[0], 0.62)

    def test_search_and_profile_do_not_read_properties_across_processes_per_item(self):
        def row(label, kind="button", enabled=True):
            return Obj(Cached=Obj(Name=label, ControlType=kind, IsEnabled=enabled))

        doc = Mock()
        match = row("品牌 公众号 账号描述: 机构")
        doc.FindAll.return_value = [row("品牌 小程序 账号描述: 示例"), match]
        self.assertEqual(self.reader.account_cards(doc), [(match, match.Cached.Name)])
        latest = row("头条")
        old = row("往期")
        doc.FindAll.return_value = [
            row("昨天", "text"),
            old,
            row("今天", "text"),
            row("更多"),
            row("灰色", enabled=False),
            latest,
            row("次条"),
        ]
        self.assertEqual(self.reader.newest_card(doc), (latest, date.today()))
        self.assertIs(self.reader.newest_card(doc, "往期")[0], old)
        self.assertEqual(doc.FindAll.call_count, 3)
        doc.FindAll.side_effect = LookupError
        with self.assertRaises(LookupError):
            self.reader.account_cards(doc)
        self.assertEqual(self.reader.ui.CacheRequest().Activate().Dispose.call_count, 4)

    def test_tab_selection_never_uses_pointer(self):
        pattern = Mock()
        pattern.Current.IsSelected = False
        self.reader.pattern = Mock(return_value=pattern)
        tab = Obj(Current=Obj(ControlType="tab"))
        with patch.object(fast.v1.WeixinAutomation, "click") as click:
            self.reader.click(tab, 1)
            pattern.Select.assert_called_once()
            click.assert_not_called()
            self.reader.pattern.return_value = None
            self.reader.click(tab, 1)
            click.assert_called_once_with(tab, 1)
