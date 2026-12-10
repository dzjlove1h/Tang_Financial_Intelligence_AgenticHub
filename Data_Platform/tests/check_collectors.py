"""Exercise real HTTP and PostgreSQL in an isolated Compose project with controlled collector responses."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from scripts import run_collectors
from scripts.collector_timing import TIMING_ENV, forward_timings, measure_stage, stage_durations_ms


class CollectorApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = os.environ["TEST_BASE_URL"]
        project = os.environ.get("COMPOSE_PROJECT_NAME", "")
        if not project.startswith(("tang-acceptance-", "dp-collector-api-check")):
            raise RuntimeError("Use an isolated Compose acceptance project")
        org = f"Collector test {uuid4()}"
        cls.admin = cls.identity(org, "admin")
        cls.member = cls.identity(org, "member")
        cls.other_org = cls.identity(org + " other", "admin")

    @staticmethod
    def identity(org, role):
        return (
            subprocess.check_output(
                [
                    "docker",
                    "compose",
                    "run",
                    "--rm",
                    "--no-deps",
                    "-T",
                    "migrate",
                    "python",
                    "-m",
                    "app.identity",
                    "--org",
                    org,
                    "--name",
                    role,
                    "--role",
                    role,
                ],
                timeout=45,
            )
            .decode()
            .strip()
        )

    def api(self, method, path, data=None, *, status=200, token=None):
        request = Request(
            self.base + "/v1" + path,
            method=method,
            data=json.dumps(data).encode() if data is not None else None,
            headers={
                "Authorization": f"Bearer {token or self.admin}",
                "Content-Type": "application/json",
            },
        )
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            payload = json.load(response)
            self.assertEqual(response.code, status, payload)
            return payload

    def clock_due(self, table, column, key, identity):
        # Tests advance only their own rows so they can check delays without waiting for the full schedule.
        target = str(UUID(identity))
        subprocess.run(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "db",
                "psql",
                "-Xq",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "postgres",
                "-d",
                "platform",
                "-c",
                f"UPDATE data.{table} SET {column}=now()-interval '1 second' WHERE {key}='{target}'",
            ],
            check=True,
            timeout=20,
        )

    def worker(self, output, response, code=0, stderr=b""):
        fixture = subprocess.CompletedProcess([], code, json.dumps(response).encode(), stderr)
        with (
            patch.object(run_collectors, "run_command", return_value=fixture) as process,
            patch.object(
                sys,
                "argv",
                ["run_collectors", "--once", "--platform", "xiaohongshu", "--output", str(output)],
            ),
        ):
            run_collectors.main()
        return process

    def test_http_configuration_retry_recovery_and_failure_history(self):
        platform = "/collectors/xiaohongshu/settings"
        self.assertFalse(self.api("GET", platform)["enabled"])
        self.api("PUT", platform, {"enabled": True}, token=self.member, status=403)
        source = self.api(
            "POST",
            "/sources",
            {"platform": "xiaohongshu", "display_name": "Collector fixture", "scope": "personal"},
        )["id"]
        path = f"/sources/{source}"
        jobs = path + "/collection-jobs"
        schedule = path + "/collection-schedule"
        issues = f"/collection-failures?source_id={source}"
        self.api("POST", jobs, {"operation_id": str(uuid4())}, status=409)
        self.api("PUT", platform, {"enabled": True})
        self.assertFalse(self.api("GET", platform, token=self.other_org)["enabled"])
        self.assertFalse(self.api("GET", schedule)["enabled"])
        self.api("PUT", schedule, {"enabled": True, "interval_seconds": 1}, status=422)
        config = {"enabled": True, "interval_seconds": 3600}
        scheduled = self.api("PUT", schedule, config)
        self.assertEqual(self.api("GET", schedule), scheduled)
        self.assertEqual(self.api("PUT", schedule, config), scheduled)
        self.api("GET", schedule, token=self.member, status=404)

        request = {"operation_id": str(uuid4())}
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, duplicate = pool.map(
                lambda _: self.api("POST", jobs, request, status=202), range(2)
            )
        self.assertEqual(first["id"], duplicate["id"])
        self.api("POST", jobs, {"operation_id": str(uuid4())}, status=409)
        job_id = first["id"]
        work = jobs + "/" + job_id
        self.api("PUT", platform, {"enabled": False})
        self.assertIsNone(run_collectors.queue("claim", ["--platform", "xiaohongshu"]))
        self.assertEqual(self.api("GET", work)["status"], "queued")
        self.api("PUT", platform, {"enabled": True})
        with tempfile.TemporaryDirectory() as output:
            failed = {
                "failures": [
                    {"state": "network_error", "note_id": "6b1234"},
                    {"role": "raw", "status": "archive_timeout", "note_id": "6b5678"},
                ]
            }
            launch = self.worker(
                output,
                failed,
                1,
                b"DP_STAGE_NS discovery 4000000\nDP_STAGE_NS detail 5000000\n"
                b"DP_STAGE_NS detail 2000000\n",
            )
            self.assertIn("scripts.persist_xiaohongshu_history", launch.call_args.args[0])
            self.assertIn(source, launch.call_args.args[0])
            self.assertEqual(self.api("GET", work)["status"], "retrying")
            history = self.api("GET", issues + "&platform=xiaohongshu")
            self.assertEqual(len(history), 1)
            self.assertEqual({e["stage"] for e in history[0]["errors"]}, {"detail", "archive"})
            self.assertIsNotNone(history[0]["retry_at"])
            self.assertEqual(history[0]["stage_durations_ms"], {"discovery": 4, "detail": 7})
            self.assertGreaterEqual(history[0]["execution_ms"], 0)
            self.assertIsNone(run_collectors.queue("claim", ["--platform", "xiaohongshu"]))
            self.clock_due("collector_jobs", "ready_at", "id", job_id)
            self.worker(
                output,
                {"failures": []},
                stderr=b"DP_STAGE_NS ingestion 3000000\nDP_STAGE_NS archive 11000000\n",
            ).assert_called_once()
            finished = self.api("GET", work)
            self.assertEqual(finished["status"], "succeeded")
            attempts = finished["attempt_history"]
            self.assertEqual(attempts[1]["stage_durations_ms"], {"ingestion": 3, "archive": 11})
            self.assertEqual(finished["execution_ms"], sum(row["execution_ms"] for row in attempts))
            self.assertGreaterEqual(finished["elapsed_ms"], finished["execution_ms"])
            listed = self.api("GET", jobs)[0]
            self.assertEqual(listed["elapsed_ms"], finished["elapsed_ms"])
            self.assertEqual(listed["execution_ms"], finished["execution_ms"])
            across_sources = self.api(
                "GET", f"/collection-jobs?source_id={source}&status=succeeded"
            )["items"][0]
            self.assertEqual(across_sources, listed)
            self.assertEqual(len(self.api("GET", issues)), 1)
            self.assertEqual(self.api("GET", issues + "&unresolved_only=true"), [])
            self.assertEqual(self.api("GET", issues, token=self.member), [])
            self.assertEqual(self.api("GET", issues, token=self.other_org), [])

            self.clock_due("collector_schedules", "next_run_at", "source_id", source)
            self.worker(output, {"failures": []}).assert_called_once()
            self.assertEqual(self.api("GET", jobs)[0]["trigger"], "scheduled")
            self.assertNotEqual(self.api("GET", schedule)["next_run_at"], scheduled["next_run_at"])
            self.worker(output, {"failures": []}).assert_not_called()

            second = self.api("POST", jobs, {"operation_id": str(uuid4())}, status=202)["id"]
            second_path = jobs + "/" + second
            with ThreadPoolExecutor(max_workers=2) as pool:
                leases = list(
                    pool.map(
                        lambda _: run_collectors.queue("claim", ["--platform", "xiaohongshu"]),
                        range(2),
                    )
                )
            self.assertEqual([lease["id"] for lease in leases if lease], [second])
            self.clock_due("collector_jobs", "lease_until", "id", second)
            self.assertIsNone(run_collectors.queue("claim", ["--platform", "xiaohongshu"]))
            self.assertEqual(
                self.api("GET", second_path)["attempt_history"][0]["errors"][0]["reason"],
                "worker_lease_expired",
            )
            expired = self.api("GET", second_path)
            self.assertIsNone(expired["execution_ms"])
            self.assertIsNone(expired["attempt_history"][0]["execution_ms"])
            self.assertEqual(expired["attempt_history"][0]["stage_durations_ms"], {})
            for _ in range(2):
                self.clock_due("collector_jobs", "ready_at", "id", second)
                self.worker(output, failed, 1).assert_called_once()
            self.assertEqual(self.api("GET", second_path)["status"], "failed")
            unresolved = self.api("GET", issues + "&unresolved_only=true")
            self.assertEqual(sorted(entry["attempt"] for entry in unresolved), [1, 2, 3])
            self.assertIsNone(
                run_collectors.queue("complete", [], {"job_id": second, "attempt": 1})
            )
            self.api("POST", second_path + "/retry", status=202)
            self.worker(output, {"failures": []}).assert_called_once()
            details = self.api("GET", second_path)
            self.assertEqual(
                [entry["status"] for entry in details["attempt_history"]],
                ["failed", "failed", "failed", "succeeded"],
            )
            self.assertEqual(len(self.api("GET", issues)), 4)

            denied = self.api("POST", jobs, {"operation_id": str(uuid4())}, status=202)["id"]
            self.worker(output, {"failures": [{"state": "login_required"}]}, 1).assert_called_once()
            details = self.api("GET", jobs + "/" + denied)
            self.assertEqual(details["status"], "failed")
            self.assertEqual(details["attempts"], 1)
            self.assertFalse(details["attempt_history"][0]["errors"][0]["retryable"])

            self.api("POST", path + "/actions/unsubscribe", {})
            self.api("POST", jobs, {"operation_id": str(uuid4())}, status=409)
            self.clock_due("collector_schedules", "next_run_at", "source_id", source)
            self.worker(output, {"failures": []}).assert_not_called()

    def test_cross_source_job_filters_cursor_and_visibility(self):
        def submit(platform, scope):
            self.api("PUT", f"/collectors/{platform}/settings", {"enabled": True})
            source = self.api(
                "POST",
                "/sources",
                {"platform": platform, "display_name": f"Jobs {scope}", "scope": scope},
            )["id"]
            return self.api(
                "POST",
                f"/sources/{source}/collection-jobs",
                {"operation_id": str(uuid4())},
                status=202,
            )

        private = submit("x", "personal")
        public = submit("x", "organization")
        other_platform = submit("douyin", "organization")
        path = "/collection-jobs"
        first = self.api("GET", path + "?platform=x&status=queued&limit=1")
        self.assertEqual([j["id"] for j in first["items"]], [public["id"]])
        self.assertEqual(first["items"][0]["display_name"], "Jobs organization")
        self.assertEqual(first["items"][0]["platform"], "x")
        self.assertIsNone(first["items"][0]["execution_ms"])
        self.assertEqual(first["next_cursor"], public["id"])
        second = self.api(
            "GET", path + f"?platform=x&status=queued&limit=1&cursor={first['next_cursor']}"
        )
        self.assertEqual([j["id"] for j in second["items"]], [private["id"]])
        self.assertIsNone(second["next_cursor"])

        window = urlencode(
            {"created_from": public["created_at"], "created_to": other_platform["created_at"]}
        )
        self.assertEqual(
            [j["id"] for j in self.api("GET", path + "?" + window)["items"]], [public["id"]]
        )
        for key, value in (
            ("platform", "invalid"),
            ("limit", "201"),
            ("status", "invalid"),
            ("created_from", "2026-12-10T00:00:00"),
        ):
            self.api("GET", path + "?" + urlencode({key: value}), status=422)
        invalid = urlencode(
            {"created_from": public["created_at"], "created_to": private["created_at"]}
        )
        self.api("GET", path + "?" + invalid, status=422)

        visible = self.api("GET", path + "?platform=x", token=self.member)
        self.assertEqual([j["id"] for j in visible["items"]], [public["id"]])
        self.assertEqual(self.api("GET", path + "?platform=x", token=self.other_org)["items"], [])
        self.assertEqual(
            self.api("GET", path + f"?source_id={private['source_id']}", token=self.member)[
                "items"
            ],
            [],
        )
        self.api("GET", path + f"?cursor={private['id']}", token=self.member, status=422)
        self.api("GET", path + f"?cursor={uuid4()}", status=422)


class WorkerDispatchTests(unittest.TestCase):
    def test_failed_stage_timing_survives_nested_collector_capture(self):
        captured = io.StringIO()
        with (
            patch.dict(os.environ, {TIMING_ENV: "1"}),
            patch("scripts.collector_timing.perf_counter_ns", side_effect=[1_000_000, 6_000_000]),
            redirect_stderr(captured),
            self.assertRaises(TimeoutError),
            measure_stage("detail"),
        ):
            raise TimeoutError
        forwarded = io.StringIO()
        with redirect_stderr(forwarded):
            forward_timings(b"ignored stderr\n" + captured.getvalue().encode())
        self.assertEqual(stage_durations_ms(forwarded.getvalue().encode()), {"detail": 5})
        self.assertNotIn("ignored stderr", forwarded.getvalue())

    def test_each_platform_uses_its_local_script_and_the_exact_source(self):
        source = str(uuid4())
        expected = {
            "x": "scripts.collect_x_incremental",
            "wechat": "scripts.collect_weixinmp",
            "douyin": "scripts.collect_douyin_history",
            "xiaohongshu": "scripts.persist_xiaohongshu_history",
        }
        for platform, script in expected.items():
            command = run_collectors.command_for(
                {"platform": platform, "source_id": source, "name": "Same display name"},
                Path(".local") / source,
                "collector-test",
            )
            self.assertIn(script, command)
            self.assertIn(source, command)


if __name__ == "__main__":
    unittest.main()
