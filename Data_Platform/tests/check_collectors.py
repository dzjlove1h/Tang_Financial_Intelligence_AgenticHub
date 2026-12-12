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

from scripts import collect_weixinmp, run_collectors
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

    def worker(self, output, response, code=0, stderr=b"", *, platform="xiaohongshu"):
        fixture = subprocess.CompletedProcess([], code, json.dumps(response).encode(), stderr)
        with (
            patch.object(run_collectors, "run_command", return_value=fixture) as process,
            patch.object(
                sys,
                "argv",
                ["run_collectors", "--once", "--platform", platform, "--output", str(output)],
            ),
        ):
            run_collectors.main()
        return process

    def test_wechat_collector_selection_quality_and_retry_snapshot(self):
        settings = "/collectors/wechat/settings"
        old, new = "weixinmp_v1", "weixinmp_v2"
        self.assertEqual(self.api("GET", settings)["collector_type"], old)
        self.api("PUT", settings, {"enabled": True, "collector_type": "other"}, status=422)
        config = {"enabled": True, "collector_type": new}
        self.api("PUT", settings, config, token=self.member, status=403)
        self.api("PUT", "/collectors/x/settings", config, status=422)
        self.api("PUT", settings, {"enabled": True})
        source = self.api(
            "POST",
            "/sources",
            {
                "platform": "wechat",
                "display_name": "采集器切换验收",
                "scope": "personal",
            },
        )["id"]
        jobs = f"/sources/{source}/collection-jobs"
        issues = f"/collection-failures?source_id={source}"
        schedule = f"/sources/{source}/collection-schedule"
        request = {"operation_id": str(uuid4())}
        self.api("POST", jobs, {**request, "collector_type": "invalid"}, status=422)
        self.api("POST", jobs, request, token=self.member, status=404)
        first = self.api("POST", jobs, request, status=202)
        self.assertEqual(first["collector_type"], old)
        self.assertEqual(self.api("PUT", settings, config)["collector_type"], new)
        self.assertEqual(self.api("GET", settings, token=self.other_org)["collector_type"], old)
        self.api("PUT", settings, {"enabled": False})
        self.assertEqual(self.api("PUT", settings, {"enabled": True})["collector_type"], new)
        self.assertEqual(self.api("POST", jobs, request, status=202), first)
        self.api("POST", jobs, {**request, "collector_type": new}, status=409)
        missing = {
            "article_id": "fixture",
            "body_available": False,
            "export_body_chars": 0,
            "body_chars": 0,
            "image_references": 0,
            "media_references": 0,
            "ready": {"raw": 1},
            "media_status": "detail_unavailable",
            "detail_error": "detail_timeout",
            "text": "private body",
            "article_url": "private link",
        }
        successful = {
            **missing,
            "body_available": True,
            "export_body_chars": 30,
            "body_chars": 30,
            "media_status": "extracted",
            "media_references": 4,
            "image_references": 2,
            "ready": {"image": 2, "cover": 1, "raw": 1},
            "detail_error": None,
        }

        def dispatch(report, version, code=0):
            with tempfile.TemporaryDirectory() as output, patch.object(sys, "platform", "win32"):
                proc = self.worker(output, report, code, platform="wechat")
            cmd = proc.call_args.args[0]
            self.assertIn("--no-mouse", cmd)
            self.assertEqual(cmd[cmd.index("--collector-type") + 1], version)
            self.assertIn(source, cmd)

        dispatch(missing, old)
        work = jobs + "/" + first["id"]
        self.assertEqual(self.api("GET", work)["status"], "retrying")
        failure = self.api("GET", issues + "&collector_type=" + old)[0]
        self.assertEqual(failure["collector_type"], old)
        self.assertFalse(failure["quality"]["body_available"])
        self.assertEqual(failure["quality"]["detail_error"], "detail_timeout")
        self.assertNotIn("private", str(failure))
        self.assertEqual(self.api("GET", issues + "&collector_type=" + new), [])
        self.clock_due("collector_jobs", "ready_at", "id", first["id"])
        dispatch({"error": "weixinmp_login_required"}, old, 1)
        self.assertEqual(self.api("GET", work)["status"], "failed")
        self.assertEqual(self.api("POST", work + "/retry", status=202)["collector_type"], old)
        dispatch(successful, old)
        detail = self.api("GET", work)
        self.assertEqual(detail["status"], "succeeded")
        self.assertIsNone(detail["attempt_history"][1]["quality"])
        self.assertEqual(detail["attempt_history"][2]["quality"], detail["quality"])
        self.assertEqual(detail["quality"]["images_ready"], 2)
        self.assertEqual(detail["quality"]["image_references"], 2)
        self.assertEqual(detail["quality"]["body_chars"], 30)
        self.assertNotIn("private", str(detail))
        self.assertEqual(self.api("GET", issues, token=self.member), [])
        self.assertEqual(self.api("GET", jobs + "?collector_type=" + new), [])

        manual = self.api(
            "POST", jobs, {"operation_id": str(uuid4()), "collector_type": old}, status=202
        )
        self.assertEqual(manual["collector_type"], old)
        dispatch(successful, old)
        self.assertEqual(self.api("GET", settings)["collector_type"], new)
        self.api("PUT", schedule, {"enabled": True, "interval_seconds": 3600})
        self.clock_due("collector_schedules", "next_run_at", "source_id", source)
        dispatch(successful, new)
        listed = self.api("GET", f"/collection-jobs?source_id={source}&collector_type={new}")[
            "items"
        ]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["trigger"], "scheduled")
        self.assertEqual(listed[0]["quality"], detail["quality"])
        self.assertEqual(listed, self.api("GET", jobs + "?collector_type=" + new))
        self.api("GET", "/collection-jobs?collector_type=other", status=422)
        self.api("GET", issues + "&collector_type=other", status=422)
        observed = self.api("POST", jobs, {"operation_id": str(uuid4())}, status=202)
        desktop = {
            "samples": 30,
            "foreground_changes": 0,
            "window_changes": 0,
            "pointer_changes": 0,
            "wechat_foreground": False,
            "minimized_before": True,
            "minimized_after": True,
        }
        dispatch({"error": "weixinmp_profile_not_rendered", "desktop": desktop}, new, 1)
        blocked = self.api("GET", jobs + "/" + observed["id"])
        self.assertEqual(blocked["status"], "failed")
        self.assertEqual(blocked["quality"]["desktop"], desktop)
        self.assertIsNone(blocked["quality"]["body_chars"])
        self.assertEqual(
            self.api("GET", issues + "&collector_type=" + new)[0]["quality"]["desktop"], desktop
        )
        last = self.api("POST", jobs, {"operation_id": str(uuid4())}, status=202)
        self.assertEqual(last["collector_type"], new)
        legacy = subprocess.check_output(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "api",
                "python",
                "-m",
                "app.collector_queue",
                "claim",
                "--platform",
                "wechat",
            ],
            timeout=30,
        )
        self.assertIsNone(json.loads(legacy))
        claimed = run_collectors.queue("claim", ["--platform", "wechat"])
        self.assertEqual(claimed["id"], last["id"])
        run_collectors.queue("complete", [], {"job_id": last["id"], "attempt": 1})
        mismatch = self.api("GET", issues + "&collector_type=" + new)[0]
        self.assertEqual(mismatch["errors"][0]["reason"], "collector_type_mismatch")
        self.assertFalse(mismatch["errors"][0]["retryable"])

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
        self.api(
            "POST",
            jobs,
            {"operation_id": str(uuid4()), "collector_type": "weixinmp_v1"},
            status=422,
        )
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

    def test_verify_uses_only_visible_current_wechat_content(self):
        # A deliberately invalid stored URL must never cause a network request.
        for platform in ("wechat", "x"):
            source = self.api(
                "POST",
                "/sources",
                {
                    "platform": platform,
                    "display_name": "核验权限测试",
                    "scope": "personal",
                },
            )["id"]
            content = uuid4()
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
                    f"""INSERT INTO data.contents
                    (id,platform,source_id,identity_key,title,body_text,source_url,author_name,version,content_hash)
                    VALUES ('{content}','{platform}','{UUID(source)}','{content}','Test','',
                            'https://example.org/reject','Test',1,'test');
                    INSERT INTO data.source_contents(source_id,content_id)
                    VALUES ('{UUID(source)}','{content}')""",
                ],
                check=True,
                timeout=20,
            )
            path = f"/contents/{content}/verify"
            self.api("POST", path, token=self.member, status=404)
            self.api("POST", path, token=self.other_org, status=404)
            if platform == "wechat":
                result = self.api("POST", path, {"url": "https://mp.weixin.qq.com/s/ignored"})
                self.assertEqual(result["content_id"], str(content))
                self.assertEqual(result["version"], 1)
                self.assertEqual(result["status"], "invalid_url")
            else:
                self.api("POST", path, status=422)


class WorkerDispatchTests(unittest.TestCase):
    def test_collector_selection_is_a_fixed_package_not_an_executable_path(self):
        self.assertEqual(set(collect_weixinmp.PACKAGES), {"weixinmp_v1", "weixinmp_v2"})
        self.assertEqual(len(set(collect_weixinmp.PACKAGES.values())), 2)
        for version, package in collect_weixinmp.PACKAGES.items():
            with (
                self.subTest(collector=version),
                patch(
                    "scripts.collect_weixinmp.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, b"{}", b""),
                ) as launch,
            ):
                collect_weixinmp._latest("经纬创投", "", no_mouse=True, collector_type=version)
                background = ["--background"] if version == "weixinmp_v2" else []
                self.assertEqual(
                    launch.call_args.args[0],
                    [
                        str(
                            package
                            / ("WeixinMp-Background.exe" if background else "WeixinMp-Python.exe")
                        ),
                        "latest",
                        "--no-mouse",
                        *background,
                        "经纬创投",
                    ],
                )
                self.assertEqual(launch.call_args.kwargs["cwd"], package)
        with patch("scripts.collect_weixinmp.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(RuntimeError, "weixinmp_package_missing"):
                collect_weixinmp._latest("经纬创投", "", collector_type="weixinmp_v2")
        with self.assertRaises(KeyError):
            collect_weixinmp._latest("经纬创投", "", collector_type="../untrusted")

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
