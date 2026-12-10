"""Exercise real HTTP and PostgreSQL in an isolated Compose project with controlled collector responses."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4

from scripts import run_collectors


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

    def worker(self, output, response, code=0):
        fixture = subprocess.CompletedProcess([], code, json.dumps(response).encode(), b"")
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
            launch = self.worker(output, failed, 1)
            self.assertIn("scripts.persist_xiaohongshu_history", launch.call_args.args[0])
            self.assertIn(source, launch.call_args.args[0])
            self.assertEqual(self.api("GET", work)["status"], "retrying")
            history = self.api("GET", issues + "&platform=xiaohongshu")
            self.assertEqual(len(history), 1)
            self.assertEqual({e["stage"] for e in history[0]["errors"]}, {"detail", "archive"})
            self.assertIsNotNone(history[0]["retry_at"])
            self.assertIsNone(run_collectors.queue("claim", ["--platform", "xiaohongshu"]))
            self.clock_due("collector_jobs", "ready_at", "id", job_id)
            self.worker(output, {"failures": []}).assert_called_once()
            self.assertEqual(self.api("GET", work)["status"], "succeeded")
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


class WorkerDispatchTests(unittest.TestCase):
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
