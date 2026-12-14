"""Loopback HTTP, real PostgreSQL, private worker stdio and controlled platform samples."""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from scripts import run_collection_batches as runner
from scripts import run_collectors, run_wechat_links
from tests.check_wechat_links import BODY, PAYLOAD

V1 = "weixinmp_v1"
V2 = "weixinmp_v2"
MODES = ["x", "douyin", "xiaohongshu", V1, V2]


def wait_for(read, timeout=35):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := read():
            return result
        time.sleep(0.15)
    raise AssertionError("Timed out waiting for collector progress")


@contextmanager
def loopback():
    """Run the actual FastAPI application on an ephemeral loopback port for this test only."""
    import uvicorn

    from app.main import app

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            wait_for(lambda: server.started)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(10)


@unittest.skipUnless(os.getenv("BATCH_TEST_DATABASE") == "1", "isolated Windows test only")
class BatchApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (
            not os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("dp-collector-api-check-")
            or os.getenv("DP_ENV") != "local"
            or os.getenv("PGHOST") != "127.0.0.1"
        ):
            raise RuntimeError("Requires an isolated Compose project and loopback database")
        cls.base = cls.enterClassContext(loopback())
        cls.store = cls.enterClassContext(runner.BatchStore())
        cls.output = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))

    def setUp(self):
        from app.identity import provision

        org = "Batch test " + str(uuid4())
        self.admin = provision(org, "admin", "admin")
        self.member = provision(org, "member", "member")
        self.other = provision(org + " other", "admin", "admin")
        self.enterContext(
            patch.dict(os.environ, PGUSER="dp_app", PGPASSWORD=os.environ["APP_DB_PASSWORD"])
        )

    def api(self, method, path, data=None, status=200, token=None):
        req = Request(
            self.base + "/v1" + path,
            method=method,
            headers={
                "Authorization": "Bearer " + (token or self.admin),
                "Content-Type": "application/json",
            },
            data=None if data is None else json.dumps(data).encode(),
        )
        try:
            response = urlopen(req, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            payload = json.load(response)
            self.assertEqual(response.code, status, payload)
            return payload

    def source(self, platform, scope="personal", token=None):
        return self.api(
            "POST",
            "/sources",
            {"platform": platform, "scope": scope, "display_name": str(uuid4())},
            token=token,
        )["id"]

    def enable(self, platform, on=True):
        self.api("PUT", f"/collectors/{platform}/settings", {"enabled": on})

    def create(self, platform, key=None, status=202, **body):
        return self.api(
            "POST",
            f"/collectors/{platform}/batches",
            {"operation_id": key or str(uuid4()), **body},
            status,
        )

    def done(self, initial):
        def check():
            row = self.api("GET", "/collection-batches/" + initial["batch_id"])
            return row if row["pending"] == 0 else None

        return wait_for(check, 65)

    def jobs(self, batch, token=None):
        return self.api("GET", "/collection-jobs?batch_id=" + batch["batch_id"], token=token)[
            "items"
        ]

    @contextmanager
    def online(self):
        worker_id = str(uuid4())
        self.store.call("poll", worker_id=worker_id, capabilities=MODES, busy=[])
        try:
            yield
        finally:
            self.store.call("disconnect", worker_id=worker_id)

    @contextmanager
    def consumer(self, execute):
        from app.db import database

        def ready():
            with database() as cur:
                cur.execute("SELECT count(*) AS n FROM data.collector_batch_workers")
                return cur.fetchone()["n"] == len(MODES)

        stop = threading.Event()
        with (
            patch.object(run_collectors, "execute", side_effect=execute),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            task = pool.submit(runner.consume, self.store, MODES, self.output, stop)
            try:
                wait_for(ready)
                yield
            finally:
                stop.set()
                task.result(timeout=45)

    @staticmethod
    def sample(job):
        from app.db import database
        from app.ingestion import save_detail
        from app.providers import ManualInput, import_manual

        sid = job["source_id"]
        content = "sample-" + sid
        item = ManualInput(
            platform=job["platform"],
            source_ref=sid,
            external_content_id=content,
            title="sample",
            body_text="local test",
            retention_basis="fixture",
        )
        with database() as cur:
            attempt = uuid4()
            import_manual(cur, item, attempt)
            save_detail(
                cur,
                {"id": str(attempt), "payload": item.model_dump(mode="json")},
                {"id": sid, "platform": job["platform"], "display_name": job["name"]},
            )
        return [], {"ingestion": 1}, {"result": "stored", "external_content_id": content}

    def test_01_guards_and_snapshot(self):
        self.enable("x", False)
        self.assertEqual(self.create("x", status=409)["detail"], "platform_disabled")
        self.enable("x")
        self.assertEqual(self.create("x", status=503)["detail"], "collection_worker_offline")
        self.create("x", status=422, collector_type=V1)
        self.create("x", status=422, max_pages=5)
        self.create("cls", status=422)
        self.assertFalse(self.api("GET", "/collection-batches")["items"])
        with self.online():
            self.assertEqual(self.create("x")["status"], "empty")
            busy = self.source("x")
            self.api(
                "POST", f"/sources/{busy}/collection-jobs", {"operation_id": str(uuid4())}, 202
            )
            paused = self.source("x")
            self.api("POST", f"/sources/{paused}/actions/pause")
            self.source("x", token=self.member)
            sid = self.source("x", "organization")
            self.api("POST", f"/sources/{sid}/actions/subscribe", token=self.member)
            key = str(uuid4())
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: self.create("x", key), range(4)))
            row = results[0]
            self.assertEqual(len({r["batch_id"] for r in results}), 1)
            self.assertEqual((row["total"], row["queued"], row["skipped"]), (3, 1, 2))
            self.assertEqual(
                {s["reason"] for s in row["skipped_sources"]}, {"already_active", "source_paused"}
            )
            self.assertEqual(self.create("x", status=409)["detail"]["batch_id"], row["batch_id"])
            self.create("douyin", key, status=409)
            path = "/collection-batches/" + row["batch_id"]
            for token in (self.member, self.other):
                self.api("GET", path, status=404, token=token)
                self.api("POST", path + "/retry", status=404, token=token)
                self.assertEqual(self.jobs(row, token), [])
            self.enable("x", False)
            self.assertEqual(self.api("GET", path)["status"], "paused")
            self.enable("x")
        self.assertEqual(self.api("GET", path)["status"], "worker_offline")
        self.api("POST", f"/sources/{sid}/actions/unsubscribe")
        self.assertTrue(self.jobs(row)[0]["stop_requested"])
        self.assertEqual(self.create("x", key)["failed"], 1)
        self.assertEqual(self.api("GET", f"/sources/{busy}/collection-jobs")[0]["status"], "queued")
        for source in (busy, paused):
            self.api("POST", f"/sources/{source}/actions/unsubscribe")

    def test_02_automatic_dispatch_retry_and_result(self):
        from app.db import database

        calls = Counter()
        expected = {}
        for platform in ("x", "douyin", "xiaohongshu", "wechat"):
            self.enable(platform)
            expected[platform] = [self.source(platform) for _ in range(2)]
        fail = expected["douyin"][0]
        transient = expected["x"][1]
        due = self.source("x", token=self.member)
        self.api(
            "PUT",
            f"/sources/{due}/collection-schedule",
            {"enabled": True, "interval_seconds": 60},
            token=self.member,
        )
        with database() as cur:
            cur.execute(
                "UPDATE data.collector_schedules SET next_run_at=now()-interval '1 minute' WHERE source_id=%s",
                (due,),
            )

        def execute(job, root, workspace=None):
            sid = job["source_id"]
            calls[sid] += 1
            if sid in (fail, transient) and calls[sid] == 1:
                return (
                    [{"stage": "discovery", "reason": "sample_timeout", "retryable": True}],
                    {},
                    None,
                )
            return self.sample(job)

        with self.consumer(execute):
            batches = {
                platform: self.create(
                    platform, **({"collector_type": V2} if platform == "wechat" else {})
                )
                for platform in expected
            }
            self.assertTrue(all(row["queued"] == 2 for row in batches.values()), batches)
            for platform, row in batches.items():
                final = self.done(row)
                self.assertEqual(final["stored"], 1 if platform == "douyin" else 2, final)
                self.assertEqual(final["pending"], 0)
                self.assertEqual({j["source_id"] for j in self.jobs(row)}, set(expected[platform]))
                self.assertIsNotNone(final["finished_at"])
                self.assertEqual(
                    final["status"], "partial" if platform == "douyin" else "succeeded"
                )
            self.assertEqual(calls[transient], 2)
            self.assertEqual(calls[fail], 1)
            batch = batches["douyin"]
            issues = "/collection-failures?batch_id=" + batch["batch_id"]
            self.assertEqual(
                self.api("GET", issues + "&unresolved_only=true")[0]["source_id"], fail
            )
            self.assertEqual(self.api("GET", issues, token=self.member), [])
            retry = "/collection-batches/" + batch["batch_id"] + "/retry"
            requeued = self.api("POST", retry, status=202)
            self.assertEqual(requeued["requeued"], 1)
            self.assertEqual(self.done(batch)["stored"], 2)
            self.assertEqual(len(self.api("GET", issues)), 1)
            self.assertFalse(self.api("GET", issues + "&unresolved_only=true"))
            self.api("POST", retry, status=409)
            self.assertEqual(calls[fail], 2)
            self.assertEqual(calls[expected["douyin"][1]], 1)
            self.assertEqual(
                self.api("GET", f"/sources/{due}/collection-jobs", token=self.member), []
            )
            self.assertEqual(
                len(self.api("GET", "/collection-batches?platform=douyin")["items"]), 1
            )
            self.assertEqual(
                len(
                    self.api(
                        "GET",
                        "/collection-jobs?batch_id=" + batch["batch_id"] + "&status=succeeded",
                    )["items"]
                ),
                2,
            )
        for ids in expected.values():
            for sid in ids:
                self.api("POST", f"/sources/{sid}/actions/unsubscribe")

    def test_03_v1_handoff_actual_archive_and_dedup(self):
        from app.db import database

        self.enable("wechat")
        sid = self.source("wechat")
        account = "gh_" + sid
        with database() as cur:
            cur.execute(
                """UPDATE data.source_accounts a SET external_account_id=%s
                          FROM data.sources s WHERE a.id=s.account_id AND s.id=%s RETURNING a.display_name""",
                (account, sid),
            )
            name = cur.fetchone()["display_name"]
            for kind in ("body", "raw", "image", "video"):
                cur.execute(
                    """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,basis,changed_by)
                           SELECT id,%s,true,'fixture',created_by FROM data.sources WHERE id=%s""",
                    (kind, sid),
                )
        link = {
            **PAYLOAD,
            "account": name,
            "accountId": account,
            "rendered": dict(text=BODY, publishedAt="2026年12月9日 13:35"),
        }
        with (
            patch.object(run_wechat_links, "v1_python", return_value="stub"),
            patch.object(run_wechat_links, "_latest", return_value=json.dumps(link)) as latest,
            patch.object(
                run_wechat_links,
                "reading_export",
                return_value={"readingError": "verification_required"},
            ),
            self.consumer(AssertionError("V1 must run with asynchronous handoff")),
        ):
            first = self.done(self.create("wechat", collector_type=V1))
            self.assertEqual(first["stored"], 1, self.jobs(first))
            self.assertEqual(self.jobs(first)[0]["quality"]["body_chars"], len(BODY))
            second = self.done(self.create("wechat", collector_type=V1))
            self.assertEqual(second["unchanged"], 1, self.jobs(second))
            self.assertEqual(latest.call_count, 2)
            self.assertTrue(
                all(c.kwargs["no_mouse"] and c.kwargs["rendered"] for c in latest.call_args_list)
            )
        with database() as cur:
            cur.execute("SELECT body_text,version FROM data.contents WHERE source_id=%s", (sid,))
            self.assertEqual(cur.fetchall(), [dict(body_text=BODY, version=1)])
        self.api("POST", f"/sources/{sid}/actions/unsubscribe")

    def test_04_restart_reclaims_expired_lease_only(self):
        from app.collector_queue import claim
        from app.db import database

        self.enable("xiaohongshu")
        source = self.source("xiaohongshu")
        with self.online():
            first = self.create("xiaohongshu")
            self.assertIsNone(claim(["xiaohongshu"]))
            key = self.jobs(first)[0]["id"]
            leased = self.store.call("claim", platform="xiaohongshu", ids=[key])["job"]
            self.assertEqual(leased["attempt"], 1)
        with database() as cur:
            cur.execute(
                "UPDATE data.collector_jobs SET lease_until=now()-interval '1 second' WHERE id=%s",
                (key,),
            )
        calls = []

        def execute(job, root, workspace=None):
            calls.append(job["id"])
            return self.sample(job)

        with self.consumer(execute):
            self.assertEqual(self.done(first)["succeeded"], 1)
            self.assertEqual(calls, [key])
            details = self.api("GET", f"/sources/{source}/collection-jobs/{key}")
            self.assertEqual(details["attempts"], 2)
            self.assertEqual(
                details["attempt_history"][0]["errors"][0]["reason"], "worker_lease_expired"
            )

    def test_05_all_follows_paginated_and_no_schedule(self):
        from app.db import database

        self.enable("x")
        first = self.source("x")
        with database() as cur:
            cur.execute(
                """WITH accounts AS (
                    INSERT INTO data.source_accounts(platform,candidate_key,display_name)
                    SELECT 'x',gen_random_uuid()::text,'sample-'||n FROM generate_series(1,56) AS n
                    RETURNING id
                ), added AS (
                    INSERT INTO data.sources(org_id,account_id,scope,created_by,owner_id)
                    SELECT s.org_id,a.id,'personal',s.owner_id,s.owner_id
                    FROM accounts a CROSS JOIN data.sources s WHERE s.id=%s
                    RETURNING org_id,owner_id,id
                ) INSERT INTO data.source_subscriptions(org_id,user_id,source_id)
                    SELECT org_id,owner_id,id FROM added""",
                (first,),
            )
        with self.consumer(lambda job, *a, **kw: self.sample(job)):
            start = time.monotonic()
            batch = self.create("x")
            submit_ms = round((time.monotonic() - start) * 1000)
            self.assertEqual(batch["queued"], 57)
            self.source("x")
            done = self.done(batch)
            self.assertEqual((done["total"], done["succeeded"], done["stored"]), (57, 57, 57))
            url = "/collection-jobs?batch_id=" + batch["batch_id"]
            page = self.api("GET", url)
            tail = self.api("GET", url + "&cursor=" + page["next_cursor"])
            self.assertEqual(len(page["items"]), 50)
            self.assertEqual(len(tail["items"]), 7)
            self.assertEqual(len({j["source_id"] for j in page["items"] + tail["items"]}), 57)
            print(
                f"57 local samples submitted in {submit_ms} ms, completed in {done['elapsed_ms']} ms"
            )


class BatchDispatchTests(unittest.TestCase):
    def test_latest_only_and_no_wechat_fallback(self):
        job = {
            "platform": "xiaohongshu",
            "source_id": str(uuid4()),
            "name": "sample",
            "batch_id": str(uuid4()),
        }
        self.assertIn("--latest-one", run_collectors.command_for(job, Path("."), "sample"))
        job.pop("batch_id")
        self.assertNotIn("--latest-one", run_collectors.command_for(job, Path("."), "sample"))
        with (
            patch.object(runner.sys, "platform", "win32"),
            patch.object(runner, "v1_python", return_value=None),
        ):
            self.assertEqual(runner.capabilities(["wechat"]), [V2])

    def test_lost_ack_does_not_repeat_collection(self):
        from unittest.mock import Mock

        store = Mock()
        job = {
            "platform": "douyin",
            "id": str(uuid4()),
            "batch_id": str(uuid4()),
            "attempt": 1,
            "collector_type": None,
        }
        group = dict(
            platform="douyin", ids=[job["id"]], batch_id=job["batch_id"], collector_type=None
        )
        store.call.side_effect = [{"job": job}, TimeoutError(), {"status": "succeeded"}]
        with (
            patch.object(run_collectors, "execute", return_value=([], {}, None)) as execute,
            patch("scripts.collector_transport.time.sleep"),
        ):
            runner._drain(store, group, Path("."))
        execute.assert_called_once()
        self.assertEqual(store.call.call_args_list[-1], store.call.call_args_list[-2])
