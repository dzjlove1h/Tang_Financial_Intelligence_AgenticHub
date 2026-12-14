"""D4: synthetic local requests, opaque test identities, no external transports."""

import hashlib
import io
import json
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Response

from app import evidence_api as api
from app import evidence_worker
from app import fusion_jobs as jobs
from app import fusion_worker as worker
from app.db import database
from app.fusion_engine import simulate
from app.storage import Retention, set_policy
from tests import check_fusion_d3 as base
from tests.check_local_evidence import ocr_result
from tests.video_samples import render


class Jobs(base.FusionFixture):
    def setUp(self):
        provision = base.fixture.provision

        def capture(*args, **kwargs):
            self.token = provision(*args, **kwargs)
            return self.token

        with patch.object(base.fixture, "provision", capture):
            super().setUp()

    def estimate(self, partial=True, action="generate"):
        return api.estimate(
            self.cid, 1, self.actor, "summary", allow_partial=partial, action=action
        )

    def request(self, action="generate", estimate=None):
        estimate = estimate or self.estimate(action=action)
        return jobs.FusionRequest(
            action=action,
            operation_id=uuid4(),
            expected_plan_hash=estimate["plan_hash"],
            allow_partial=estimate["allow_partial"],
        )

    def submit(self, req):
        return api.submit(self.cid, 1, req, self.actor, Response())

    def state(self):
        return api.status(self.cid, 1, self.actor, "summary")

    def lookup(self, jid):
        return api.job_status(self.cid, 1, UUID(jid), self.actor)

    def cancel(self, jid, req):
        return api.cancel(
            self.cid, 1, UUID(jid), jobs.CancelRequest(operation_id=req.operation_id), self.actor
        )

    def assert_error(self, status, code, callback, *args):
        with self.assertRaises(HTTPException) as error:
            callback(*args)
        self.assertEqual((error.exception.status_code, error.exception.detail), (status, code))

    def test_authenticated_http_preview_and_citation(self):
        app = FastAPI()
        from app import enrichment

        app.include_router(enrichment.router)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(5)

        self.addCleanup(stop)
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        self.assertTrue(server.started)
        prefix = f"/v2/contents/{self.cid}/versions/1/analysis"

        def call(suffix, status=200, body=None, auth=True):
            conn = HTTPConnection("127.0.0.1", port, timeout=15)
            headers = {"Content-Type": "application/json"}
            if auth:
                headers["Authorization"] = "Bearer " + self.token
            try:
                conn.request(
                    "POST" if body else "GET",
                    suffix if suffix.startswith("/v1/") else prefix + suffix,
                    json.dumps(body) if body else None,
                    headers,
                )
                result = conn.getresponse()
                self.assertEqual(result.status, status)
                if status < 300:
                    if not suffix.startswith("/v1/"):
                        self.assertIn("no-store", result.getheader("Cache-Control"))
                return json.loads(result.read())
            finally:
                conn.close()

        call("/estimate?target=summary", 401, auth=False)
        preview = call("/estimate?profile=balanced")
        self.assertEqual(preview["external_calls"], 0)
        self.assertEqual(preview["cost_ceiling_cny"], "0.00")
        self.assertIsNone(call("?target=summary")["generation"])
        body = self.request(estimate=preview).model_dump(mode="json")
        for obj in (
            {"model": "glm-5.3-flash"},
            {"execution": "cloud"},
            {"max_cost_cny": "0.01"},
            {"target": "video"},
            {"allow_partial": "true"},
        ):
            call("/jobs", 422, {**body, **obj})
        job = call("/jobs", 202, body)
        self.assertEqual(job["state"], "queued")
        self.assertTrue(worker.work_once(job["job_id"]))
        result = call("/jobs/" + job["job_id"])
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["usage"]["counts"], {"settled": 2})
        current = call("?target=summary")
        self.assertFalse(current["capabilities"]["cloud"])
        revision = current["published"]
        self.assertEqual(revision["origin"], "simulation")
        self.assertEqual(revision["revision_id"], result["revision_id"])
        uri = "/revisions/" + revision["revision_id"] + "/evidence?claim_id="
        call(uri + "a" * 64, 404)
        claim = revision["claims"][0]
        items = call(uri + claim["claim_id"] + "&limit=1")["items"]
        self.assertEqual(items[0]["id"], claim["evidence_ids"][0])
        self.assertNotIn("object_key", json.dumps(items))
        queue = call(
            "/jobs",
            202,
            self.request("refresh_summary").model_dump(mode="json")
            | {"operation_id": (op := str(uuid4()))},
        )
        self.assertEqual(
            call("/jobs/" + queue["job_id"] + "/cancel", 200, {"operation_id": op})["state"],
            "cancelled",
        )
        self.assertEqual(
            call("?target=summary")["published"]["revision_id"], revision["revision_id"]
        )

        if os.getenv("DP_MEASURE_026") == "1":
            # Compare legacy GET with new queue admission on the same local HTTP server.
            old = enrichment.enqueue(self.cid, 1, self.actor)
            with patch.object(
                enrichment, "analyze_deepseek", return_value=base.fixture.report("旧版摘要")
            ):
                self.assertTrue(enrichment.process_one(old["id"]))
            readings, submissions = [], []
            for _ in range(20):
                begin = time.perf_counter()
                self.assertEqual(
                    call(f"/v1/contents/{self.cid}/versions/1/processing")["summary"], "旧版摘要"
                )
                readings.append((time.perf_counter() - begin) * 1000)
                req = self.request("refresh_summary").model_dump(mode="json")
                begin = time.perf_counter()
                fresh = call("/jobs", 202, req)
                submissions.append((time.perf_counter() - begin) * 1000)
                self.assertEqual(fresh["state"], "queued")
                cancelled = call(
                    "/jobs/" + fresh["job_id"] + "/cancel",
                    200,
                    {"operation_id": req["operation_id"]},
                )
                self.assertEqual(cancelled["state"], "cancelled")
            print(
                "P95_MS n=20",
                dict(get=round(sorted(readings)[18], 1), post=round(sorted(submissions)[18], 1)),
                flush=True,
            )

    def test_concurrent_generate_and_refresh_idempotent(self):
        plan = self.estimate()
        requests = [self.request(estimate=plan) for _ in range(10)]
        with ThreadPoolExecutor(max_workers=10) as pool:
            rows = list(pool.map(self.submit, requests))
        self.assertEqual(len({r["job_id"] for r in rows}), 1)
        jid = rows[0]["job_id"]
        self.assertEqual(self.lookup(jid)["usage"]["counts"], {"reserved": 2})
        self.assertFalse(evidence_worker.work_once(jid))
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(sum(pool.map(worker.work_once, [jid] * 3)), 1)
        rid = self.lookup(jid)["revision_id"]
        self.assertTrue(rid)
        self.assertEqual(self.estimate()["calls_estimate"], 0)
        self.assertEqual(self.submit(self.request())["revision_id"], rid)
        preview = self.estimate(action="refresh_summary")
        self.assertTrue(preview["reuses_claims"])
        self.assertEqual(preview["calls_estimate"], 1)
        self.assertEqual(preview["route"][0]["stage"], "synthesize")
        self.assert_error(
            409, "plan_changed", self.submit, self.request("refresh_summary", self.estimate())
        )
        req = self.request("refresh_summary")
        new = self.submit(req)
        self.assertNotEqual(jid, new["job_id"])
        self.assertEqual(new["job_id"], self.submit(req)["job_id"])
        self.assertTrue(worker.work_once(new["job_id"]))
        fresh = self.submit(req)
        self.assertEqual(fresh["usage"]["counts"], {"settled": 1})
        self.assertNotEqual(rid, fresh["revision_id"])
        self.assertEqual(self.state()["published"]["revision_id"], fresh["revision_id"])
        self.assertEqual(self.doc.read()["processing_status"], "unprocessed")
        self.assert_error(
            409,
            "operation_reused",
            self.submit,
            self.request().model_copy(update={"operation_id": req.operation_id}),
        )

    def test_cancel_only_own_subscription_and_release(self):
        a, b = self.request(), self.request()
        jid = self.submit(a)["job_id"]
        self.submit(b)
        self.assertIn(
            self.state()["capabilities"]["cancel_operation_id"],
            [str(a.operation_id), str(b.operation_id)],
        )
        self.assert_error(404, "operation_unavailable", self.cancel, jid, self.request())
        self.assertEqual(self.cancel(jid, a)["state"], "queued")
        self.assertEqual(self.state()["capabilities"]["cancel_operation_id"], str(b.operation_id))
        self.assertTrue(self.submit(a)["subscription_cancelled"])
        self.assertEqual(self.cancel(jid, b)["state"], "cancelled")
        self.assertIsNone(self.state()["capabilities"]["cancel_operation_id"])
        self.assertEqual(self.cancel(jid, b)["usage"]["counts"], {"released": 2})
        self.assertFalse(worker.work_once(jid))

    def test_disabled_changed_scope_and_budget_stop_before_work(self):
        req = self.request()
        for flag in ({"DP_MM_FUSION": "off"}, {"DP_ENV": "production"}):
            with patch.dict(os.environ, flag):
                self.assert_error(503, "local_summary_unavailable", self.submit, req)
                self.assertFalse(worker.work_once())
        with patch.dict(os.environ, {"DP_MM_ALLOWLIST": ""}), self.assertRaises(HTTPException):
            self.submit(req)
        with patch.dict(os.environ, {"DP_MM_SIM_ORG": "0"}):
            self.assertEqual(self.estimate()["blocked"], ["simulation_budget_org"])
            self.assert_error(409, "plan_changed", self.submit, req)
            self.assert_error(429, "simulation_budget_org", self.submit, self.request())
            self.assertIsNone(self.state()["generation"])
        jid = self.submit(req)["job_id"]
        with patch.dict(os.environ, {"DP_MM_SIM_SOURCE": "10"}):
            self.assertTrue(worker.work_once(jid))
        self.assertEqual(self.lookup(jid)["usage"]["counts"], {"released": 2})
        self.assertIsNone(self.state()["published"])

    def ready(self, jid):
        with database() as db:
            db.execute(
                """UPDATE data.summary_generations SET retry_at=now()-interval '1 second'
                WHERE task_id=%s RETURNING task_id""",
                (jid,),
            )
            self.assertTrue(db.fetchone())

    def test_retry_after_resumes_synthesis_only(self):
        calls = []

        def rate_limit(stage, payload):
            calls.append(stage)
            if len(calls) == 2:
                raise worker.Rejected(429, 45)
            return simulate(stage, payload)

        jid = self.submit(self.request())["job_id"]
        self.assertTrue(worker.work_once(jid, upstream=rate_limit))
        waiting = self.lookup(jid)
        self.assertEqual(waiting["state"], "retry_wait")
        self.assertEqual(waiting["checkpoint"]["completed_calls"], 1)
        self.assertFalse(worker.work_once(jid))
        with database() as db:
            db.execute(
                "SELECT retry_at>now()+interval '30 seconds' AS future FROM data.summary_generations WHERE task_id=%s",
                (jid,),
            )
            self.assertTrue(db.fetchone()["future"])
        self.ready(jid)
        self.assertTrue(worker.work_once(jid, upstream=rate_limit))
        self.assertEqual(calls, ["extract", "synthesize", "synthesize"])
        self.assertEqual(self.lookup(jid)["usage"]["counts"], {"released": 1, "settled": 2})
        self.assertEqual(self.lookup(jid)["state"], "succeeded")

    def test_max_attempts_and_manual_retry(self):
        def reject(stage, payload):
            if stage == "extract":
                return simulate(stage, payload)
            raise worker.Rejected(503)

        self.assert_error(409, "nothing_to_retry", self.submit, self.request("retry_failed"))
        jid = self.submit(self.request())["job_id"]
        for _ in range(3):
            self.ready(jid)
            self.assertTrue(worker.work_once(jid, upstream=reject))
        self.assertEqual(self.lookup(jid)["state"], "failed")
        self.assertTrue(self.state()["capabilities"]["retry_failed"])
        self.assertFalse(worker.work_once(jid))
        self.assertEqual(self.estimate(action="retry_failed")["calls_estimate"], 1)
        new = self.submit(self.request("retry_failed"))
        self.assertTrue(worker.work_once(new["job_id"]))
        self.assertEqual(self.lookup(new["job_id"])["usage"]["counts"], {"settled": 1})
        self.assertEqual(self.lookup(new["job_id"])["state"], "succeeded")

    def test_wrong_revision_cannot_be_selected_and_refresh_failure_isolated(self):
        first = self.submit(self.request())["job_id"]
        worker.work_once(first)
        rid = self.lookup(first)["revision_id"]
        jid = self.submit(self.request("refresh_summary"))["job_id"]

        def invalid(stage, payload):
            self.assertEqual(stage, "synthesize")
            return {"category": "其他", "claim_ids": ["untrusted-id"]}

        worker.work_once(jid, upstream=invalid)
        self.assertEqual(self.lookup(jid)["error_code"], "foreign_claim")
        self.assertEqual(self.state()["published"]["revision_id"], rid)
        self.assert_error(
            404, "claim_unavailable", api.citations, self.cid, 1, uuid4(), self.actor, "a" * 64
        )

    def test_cancel_during_dispatch_preserves_unknown_hold(self):
        req = self.request()
        jid = self.submit(req)["job_id"]

        def cancel(stage, payload):
            self.cancel(jid, req)
            return simulate(stage, payload)

        worker.work_once(jid, upstream=cancel)
        self.assertEqual(self.lookup(jid)["state"], "cancelled")
        self.assertEqual(self.lookup(jid)["usage"]["counts"], {"unknown_charge": 1, "released": 1})
        self.assertIsNone(self.state()["published"])
        self.assertIn("unknown_charge", self.estimate()["blocked"])

    def test_timeout_preserves_preview_blocks_replay(self):
        def lost(stage, payload):
            raise TimeoutError("untrusted payload")

        first = self.submit(self.request())["job_id"]
        worker.work_once(first)
        rid = self.lookup(first)["revision_id"]
        jid = self.submit(self.request("refresh_summary"))["job_id"]
        self.assertTrue(worker.work_once(jid, upstream=lost))
        last = self.state()
        self.assertEqual(last["published"]["revision_id"], rid)
        self.assertEqual(last["generation"]["error_code"], "unknown_charge")
        self.assertTrue(last["capabilities"]["unknown_charge"])
        self.assertFalse(last["capabilities"]["generate"])
        self.assertNotIn("untrusted payload", str(last))
        self.assertFalse(worker.work_once(jid))
        self.assert_error(409, "unknown_charge", self.submit, self.request("retry_failed"))

    def test_expired_lease_with_sent_call_never_redelivers(self):
        class Crash(BaseException):
            pass

        def crash(stage, payload):
            raise Crash

        jid = self.submit(self.request())["job_id"]
        with self.assertRaises(Crash):
            worker.work_once(jid, upstream=crash)
        with database() as db:
            db.execute(
                "UPDATE data.analysis_tasks SET lease_until=now()-interval '1 second' WHERE id=%s",
                (jid,),
            )
        self.assertFalse(worker.work_once(jid))
        self.assertEqual(self.lookup(jid)["error_code"], "unknown_charge")
        self.assertEqual(self.lookup(jid)["usage"]["counts"], {"released": 1, "unknown_charge": 1})

    def test_different_version_cannot_use_job_estimate_or_citation(self):
        req = self.request()
        first = self.submit(req)["job_id"]
        with database() as db:
            db.execute(
                """INSERT INTO data.content_versions(content_id,version,input_id,snapshot,content_hash)
               SELECT content_id,2,input_id,snapshot||'{"body_text":"二版独有收入30万元。"}'::jsonb,repeat('a',64)
               FROM data.content_versions WHERE content_id=%s AND version=1""",
                (str(self.cid),),
            )
        with patch.dict(
            os.environ, {"DP_MM_ALLOWLIST": ",".join(f"{self.sid}/{self.cid}/{v}" for v in (1, 2))}
        ):
            self.assertTrue(worker.work_once(first))
            original = self.state()["published"]
            second = api.estimate(self.cid, 2, self.actor, "summary")
            self.assertNotEqual(second["plan_hash"], req.expected_plan_hash)
            self.assert_error(
                409, "plan_changed", api.submit, self.cid, 2, req, self.actor, Response()
            )
            self.assert_error(
                404, "job_unavailable", api.job_status, self.cid, 2, UUID(first), self.actor
            )
            self.assert_error(
                404,
                "claim_unavailable",
                api.citations,
                self.cid,
                2,
                UUID(original["revision_id"]),
                self.actor,
                original["claims"][0]["claim_id"],
            )
            new = api.submit(self.cid, 2, self.request(estimate=second), self.actor, Response())
            self.assertTrue(worker.work_once(new["job_id"]))
            current = api.status(self.cid, 2, self.actor, "summary")
            self.assertIn("二版独有", current["published"]["summary"])
            self.assertNotIn("二版独有", self.state()["published"]["summary"])

    def test_crash_after_checkpoint_resumes_only_missing_step(self):
        class Interrupted(BaseException):
            pass

        def interrupt(source, invoke, allow_partial):
            from app.fusion_inputs import chunks

            invoke("extract", {"header": source.header, "units": chunks(source.units)[0]})
            raise Interrupted

        jid = self.submit(self.request())["job_id"]
        with patch.object(worker, "fuse", interrupt), self.assertRaises(Interrupted):
            worker.work_once(jid)
        with database() as db:
            db.execute(
                "UPDATE data.analysis_tasks SET lease_until=now()-interval '1 second' WHERE id=%s",
                (jid,),
            )
        calls = []

        def resume(stage, payload):
            calls.append(stage)
            return simulate(stage, payload)

        self.assertTrue(worker.work_once(jid, upstream=resume))
        self.assertEqual(calls, ["synthesize"])
        self.assertEqual(self.lookup(jid)["state"], "succeeded")
        self.assertEqual(self.lookup(jid)["usage"]["counts"], {"released": 1, "settled": 2})

    def test_revoke_during_inference_discards_output(self):
        jid = self.submit(self.request())["job_id"]

        def revoke(stage, payload):
            set_policy(
                self.sid, "summary", Retention(storage_allowed=False, basis="test"), self.actor
            )
            return simulate(stage, payload)

        self.assertTrue(worker.work_once(jid, upstream=revoke))
        with self.assertRaises(HTTPException):
            self.state()
        with database() as db:
            db.execute("SELECT count(*) AS n FROM data.summary_revisions WHERE task_id=%s", (jid,))
            self.assertEqual(db.fetchone()["n"], 0)

    def test_b_c_to_d_partial_then_mixed_citations(self):
        self.enterContext(patch.dict(os.environ, {"DP_MM_LOCAL_VIDEO": "true"}))
        for kind in ("image", "video", "transcript"):
            set_policy(
                self.sid,
                kind,
                Retention(storage_allowed=True, retention_days=30, basis="synthetic"),
                self.actor,
            )
        with TemporaryDirectory() as tmp:
            raw = render(Path(tmp) / "synthetic.mp4", subs=True).read_bytes()
        with database() as db:
            for kind, mime, sha in [
                ("image", "image/png", "a" * 64),
                ("video", "video/mp4", hashlib.sha256(raw).hexdigest()),
            ]:
                db.execute(
                    """INSERT INTO data.content_objects(content_id,version,kind,object_key,sha256,media_type,status,presentation)
                    VALUES (%s,1,%s,%s,%s,%s,'ready',jsonb_build_object('role',%s::text))""",
                    (str(self.cid), kind, str(uuid4()), sha, mime, kind),
                )
        strict = self.estimate(False)
        self.assertIn("partial_not_allowed", strict["blocked"])
        self.assert_error(409, "partial_not_allowed", self.submit, self.request(estimate=strict))
        req = self.request()
        jid = self.submit(req)["job_id"]
        self.assertTrue(worker.work_once(jid))
        self.assertEqual(self.state()["published"]["coverage_detail"]["state"], "partial")
        with (
            patch("app.evidence_ocr.recognize_png", return_value=[]),
            patch.object(evidence_worker, "local_ocr", side_effect=ocr_result) as ocr,
            patch("app.video_probe.object_store.client") as client,
        ):
            get = client.return_value.get_object
            get.side_effect = lambda **kw: {"Body": io.BytesIO(raw)}
            for target in ("images", "video"):
                plan = api.estimate(self.cid, 1, self.actor, target)
                task = self.submit(
                    api.EvidenceRequest(
                        operation_id=uuid4(), target=target, expected_plan_hash=plan["plan_hash"]
                    )
                )
                self.assertTrue(evidence_worker.work_once(str(task["job_id"])))
            self.assertTrue(self.state()["published"]["upgrade_available"])
            self.assert_error(409, "plan_changed", self.submit, req)
            new = self.submit(self.request())
            self.assertTrue(worker.work_once(new["job_id"]))
            current = self.state()["published"]
            self.assertEqual(current["job_id"], new["job_id"])
            anchors = []
            for claim in current["claims"]:
                page = api.citations(
                    self.cid, 1, UUID(current["revision_id"]), self.actor, claim["claim_id"]
                )
                anchors.extend(page["items"])
            self.assertTrue(any(r["kind"] == "paragraph" for r in anchors))
            self.assertTrue(any(r["kind"] == "image" and r["text"] == "-3.8%" for r in anchors))
            self.assertTrue(
                any(r["text"] == "EPS 1.20" and r["location"]["start_ms"] == 100 for r in anchors)
            )
            self.assertTrue(any(r["text"] == "EPS 1.50" for r in anchors))
            self.assertEqual(ocr.call_count, 1)
            self.assertEqual(get.call_count, 1)
