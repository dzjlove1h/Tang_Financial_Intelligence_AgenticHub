"""C6: real temporary PostgreSQL, an isolated archive double, and local video tools."""

import hashlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Response
from pydantic import ValidationError

from app import evidence_api as api
from app import evidence_worker as worker
from app import video_pipeline
from app.db import database
from app.storage import Retention, set_policy
from app.video_timeline import align
from tests import check_deepseek_summary as fixture
from tests.video_samples import render

# Simulate abrupt process loss while the second scan is in flight, after committing window one.
STOP_WORKER = """
import io,os,sys
from pathlib import Path
from unittest.mock import patch
from app import video_pipeline as pipeline, evidence_worker
scan=pipeline.scan_window
def interrupt(path,mime,info,start,end):
    if start>0:
        os._exit(73)
    return scan(path,mime,info,start,end)
with patch("app.video_probe.object_store.client") as client,patch.object(pipeline,"scan_window",interrupt):
    client.return_value.get_object.return_value={"Body":io.BytesIO(Path(sys.argv[1]).read_bytes())}
    evidence_worker.work_once(sys.argv[2])
"""


class VideoJobs(TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("DP_VIDEO_TEST_ISOLATED") != "1" or os.environ.get("PGHOST") != "db":
            raise RuntimeError("Use the C6 isolation script")
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.path = render(
            Path(tmp.name) / "local.mp4", duration=32, subs=True, audio="anullsrc=r=16000:cl=mono"
        )
        cls.raw = cls.path.read_bytes()
        cls.sha = hashlib.sha256(cls.raw).hexdigest()

    def setUp(self):
        self.doc = fixture.SummaryTest()
        provision = fixture.provision

        def capture(*args, **kwargs):
            self.token = provision(*args, **kwargs)
            return self.token

        with patch.object(fixture, "provision", capture):
            self.doc.setUp()
        self.source = self.doc.source
        self.cid = self.doc.content
        self.actor = self.doc.actor
        for kind in ["video", "transcript"]:
            set_policy(
                self.source,
                kind,
                Retention(storage_allowed=True, retention_days=30, basis="synthetic"),
                self.actor,
            )
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DP_MM_MODE": "manual_allowlist",
                    "PGUSER": "dp_app",
                    "DP_MM_ALLOWLIST": ",".join(f"{self.source}/{self.cid}/{v}" for v in [1, 2]),
                    "DP_MM_LOCAL_VIDEO": "true",
                },
            )
        )
        self.client = self.enterContext(patch("app.video_probe.object_store.client"))
        self.get = self.client.return_value.get_object
        self.get.side_effect = lambda **kw: {"Body": io.BytesIO(self.raw)}
        self.asset()

    def asset(self, version=1):
        with database() as db:
            if version == 2:
                db.execute(
                    """INSERT INTO data.content_versions(content_id,version,input_id,snapshot,content_hash)
                SELECT content_id,2,input_id,snapshot||'{"body_text":"New version"}'::jsonb,repeat('f',64)
                FROM data.content_versions WHERE content_id=%s AND version=1""",
                    (str(self.cid),),
                )
            db.execute(
                """INSERT INTO data.content_objects(content_id,version,kind,object_key,sha256,media_type,status,presentation)
                VALUES (%s,%s,'video',%s,%s,'video/mp4','ready','{"role":"video"}')""",
                (str(self.cid), version, str(uuid4()), self.sha),
            )

    def plan(self, v=1):
        return api.estimate(self.cid, v, self.actor, target="video")

    def submit(self, v=1, retry=False, request=None):
        request = request or api.EvidenceRequest(
            operation_id=uuid4(),
            target="video",
            expected_plan_hash=self.plan(v)["plan_hash"],
            action="retry_failed" if retry else "prepare_evidence",
        )
        return api.submit(self.cid, v, request, self.actor, Response())

    def run_job(self, job):
        self.assertTrue(worker.work_once(str(job["job_id"])))
        return api.job_status(self.cid, 1, UUID(str(job["job_id"])), self.actor)

    def evidence(self, v=1, after=0, limit=100):
        return api.evidence(self.cid, v, 2, self.actor, after=after, limit=limit, target="video")

    def test_manual_only_x_reference_and_legacy_image_default(self):
        self.assertEqual(self.plan()["ready_files"], 1)
        default = api.estimate(self.cid, 1, self.actor)
        self.assertEqual(default["ready_files"], 0)
        self.assertNotEqual(self.plan()["plan_hash"], default["plan_hash"])
        self.assertIsNone(api.status(self.cid, 1, self.actor, target="video")["job"])
        with (
            patch.dict(os.environ, {"DP_MM_LOCAL_VIDEO": "false"}),
            self.assertRaises(HTTPException) as denied,
        ):
            self.plan()
        self.assertEqual(denied.exception.status_code, 403)
        with database() as db:
            db.execute(
                """UPDATE data.content_objects SET status='reference',object_key=NULL,sha256=NULL,
                source_url='https://example.invalid/video' WHERE content_id=%s""",
                (str(self.cid),),
            )
        self.assertEqual(self.plan()["blocks"][0]["availability"], "reference_only")
        with self.assertRaises(HTTPException) as conflict:
            self.submit()
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertNotIn("example.invalid", json.dumps(self.plan(), default=str))
        self.client.assert_not_called()
        self.assertFalse(worker.work_once())

    def test_concurrent_post_real_decode_and_version_reuse(self):
        req = api.EvidenceRequest(
            operation_id=uuid4(), target="video", expected_plan_hash=self.plan()["plan_hash"]
        )
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = list(pool.map(lambda _: self.submit(request=req), range(4)))
        self.assertEqual(len({j["job_id"] for j in jobs}), 1)
        with (
            patch.object(video_pipeline, "inspect_png", side_effect=AssertionError) as ocr,
            patch.object(video_pipeline, "frame_png", side_effect=AssertionError) as decode,
        ):
            done = self.run_job(jobs[0])
            self.assertEqual(done["state"], "succeeded", done)
            ocr.assert_not_called()
            decode.assert_not_called()
        first = self.evidence(limit=1)
        self.assertEqual(first["items"][0]["text"], "EPS 1.20")
        self.assertEqual(self.evidence(after=first["next_after"])["items"][0]["text"], "EPS 1.50")
        self.assertEqual(first["coverage"]["frames"]["sampled_windows"], 2)
        self.assertEqual(first["coverage"]["frames"]["ocr_frames"], 0)
        self.assertGreater(first["coverage"]["frames"]["ocr_unavailable_frames"], 0)
        self.assertTrue(all(t["ocr"] == "unavailable" for t in first["frame_times"]))
        self.assertEqual(first["coverage"]["audio"]["silent_windows"], 2)
        self.assertEqual(first["coverage"]["frames"]["visual_model_frames"], 0)
        self.asset(2)
        self.assertEqual(self.plan(2)["cached_files"], 1)
        self.assertEqual(self.submit(2)["state"], "succeeded")
        self.assertNotEqual(first["block_id"], self.evidence(2)["block_id"])
        self.assertEqual(self.get.call_count, 1)
        self.assertEqual(self.doc.read()["processing_status"], "unprocessed")

    def test_abrupt_exit_then_resume_expired_lease(self):
        job = self.submit()
        stopped = subprocess.run(
            [sys.executable, "-c", STOP_WORKER, str(self.path), str(job["job_id"])], timeout=70
        )
        self.assertEqual(stopped.returncode, 73)
        self.assertFalse(worker.work_once(str(job["job_id"])))
        with database() as db:
            db.execute(
                """UPDATE data.analysis_tasks SET lease_until=now()-interval '1 second' WHERE id=%s""",
                (str(job["job_id"]),),
            )
        with (
            patch.object(video_pipeline, "scan_window", wraps=video_pipeline.scan_window) as scan,
            patch.object(
                video_pipeline, "inspect_png", side_effect=AssertionError("unexpected OCR")
            ),
        ):
            done = self.run_job(job)
            self.assertEqual(done["state"], "succeeded", done)
            self.assertEqual(done["attempts"], 2)
            self.assertEqual(scan.call_count, 1)
            self.assertEqual(scan.call_args.args[3], 30000)

    def test_partial_timeout_manual_retry(self):
        job = self.submit()
        with patch.object(
            video_pipeline, "read_subtitles", side_effect=subprocess.TimeoutExpired("private", 1)
        ):
            self.assertEqual(self.run_job(job)["state"], "partial")
        result = self.evidence()
        self.assertEqual(result["issues"][0]["code"], "timeout")
        self.assertNotIn("private", json.dumps(result, default=str))
        with patch.object(video_pipeline, "scan_window", side_effect=AssertionError("repeat")):
            done = self.run_job(self.submit(retry=True))
        self.assertEqual(done["state"], "succeeded")
        self.assertEqual(self.evidence()["coverage"]["subtitle_cues"], 2)

    def test_policy_revocation_cascades_and_reads_are_blocked(self):
        self.run_job(self.submit())
        set_policy(
            self.source, "video", Retention(storage_allowed=False, basis="withdrawal"), self.actor
        )
        with self.assertRaises(HTTPException):
            self.evidence()
        with database() as db:
            db.execute(
                "SELECT count(*) AS n FROM data.media_analyses WHERE source_id=%s",
                (str(self.source),),
            )
            self.assertEqual(db.fetchone()["n"], 0)

    def test_hash_mismatch_scope_and_model_revision(self):
        job = self.submit()
        self.get.side_effect = lambda **kw: {"Body": io.BytesIO(b"wrong bytes")}
        with patch.dict(os.environ, {"DP_MM_ALLOWLIST": ""}):
            self.assertFalse(worker.work_once(str(job["job_id"])))
            with self.assertRaises(HTTPException):
                self.plan()
        done = self.run_job(job)
        self.assertEqual(done["state"], "failed")
        self.assertEqual(done["checkpoint"]["videos"][0]["error_code"], "checksum_mismatch")
        self.get.side_effect = lambda **kw: {"Body": io.BytesIO(self.raw)}
        self.assertEqual(self.run_job(self.submit(retry=True))["state"], "succeeded")
        old = self.plan()
        with patch.dict(os.environ, {"DP_MM_VIDEO_REVISION": "changed"}):
            self.assertNotEqual(old["plan_hash"], self.plan()["plan_hash"])
            self.assertEqual(self.plan()["cached_files"], 0)
            with self.assertRaises(HTTPException):
                self.evidence()

    def test_http_authenticated_video_target_and_local_budget(self):
        app = FastAPI()
        app.include_router(api.router)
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
                    prefix + suffix,
                    json.dumps(body) if body else None,
                    headers,
                )
                result = conn.getresponse()
                self.assertEqual(result.status, status)
                if status < 300:
                    self.assertIn("no-store", result.getheader("Cache-Control"))
                return json.loads(result.read())
            finally:
                conn.close()

        call("/estimate?target=video", 401, auth=False)
        plan = call("/estimate?target=video")
        req = {
            "target": "video",
            "operation_id": str(uuid4()),
            "expected_plan_hash": plan["plan_hash"],
        }
        call("/jobs", 422, {**req, "execution": "cloud"})
        call("/jobs", 409, {**req, "target": "images"})
        job = call("/jobs", 202, req)
        self.client.assert_not_called()
        self.assertTrue(worker.work_once(job["job_id"]))
        self.assertEqual(call("/jobs/" + job["job_id"])["state"], "succeeded")
        self.assertEqual(call("?target=video")["cached_files"], 1)
        result = call("/evidence/2?target=video&limit=1")
        self.assertEqual(result["verification"], "unverified")
        self.assertEqual(result["next_after"], 1)
        self.assertNotIn("object_key", json.dumps(result))

    def test_inflight_withdrawal_discards_just_decoded_frame(self):
        job = self.submit()

        def withdraw(png):
            set_policy(
                self.source, "video", Retention(storage_allowed=False, basis="withdraw"), self.actor
            )
            return {"lines": [], "no_text": True, "chart_candidate": False}

        with (
            patch("app.evidence_ocr.recognize_png", return_value=[]),
            patch.object(video_pipeline, "inspect_png", side_effect=withdraw),
        ):
            self.assertTrue(worker.work_once(str(job["job_id"])))
        with database() as db:
            db.execute("SELECT 1 FROM data.media_analyses WHERE source_id=%s", (str(self.source),))
            self.assertIsNone(db.fetchone())
        with self.assertRaises(HTTPException):
            self.evidence()

    def test_other_source_same_video_has_no_cache_grant(self):
        self.run_job(self.submit())
        other = fixture.SummaryTest()
        with patch.dict(os.environ, {"PGUSER": "postgres"}):
            other.setUp()
            for kind in ["video", "transcript"]:
                set_policy(
                    other.source,
                    kind,
                    Retention(storage_allowed=True, retention_days=30, basis="other"),
                    other.actor,
                )
        with self.assertRaises(HTTPException):
            api.evidence(self.cid, 1, 2, other.actor, target="video")
        self.cid, self.source, self.actor = other.content, other.source, other.actor
        with patch.dict(os.environ, {"DP_MM_ALLOWLIST": f"{self.source}/{self.cid}/1"}):
            self.asset()
            self.assertEqual(self.plan()["cached_files"], 0)
            self.assertEqual(self.submit()["state"], "queued")

    def test_reference_player_even_if_object_marked_ready(self):
        with database() as db:
            db.execute(
                """UPDATE data.content_objects SET presentation='{"role":"player"}' WHERE content_id=%s""",
                (str(self.cid),),
            )
        self.assertEqual(self.plan()["blocks"][0]["availability"], "reference_only")
        with self.assertRaises(HTTPException):
            self.submit()
        self.client.assert_not_called()

    def test_adjacent_numeric_columns_are_not_a_single_literal(self):
        rows = [
            {
                "start_ms": 1,
                "end_ms": 2,
                "ref": text,
                "kind": "screen_text",
                "text": text,
                "quality": "candidate",
            }
            for text in ["EPS 1 20", "EPS 120", "EPS 1，20"]
        ]
        self.assertEqual(len(align(rows, 3000)), 2)

    def test_contract_rejects_external_execution(self):
        app = FastAPI()
        app.include_router(api.router)
        routes = app.openapi()["paths"]
        self.assertEqual(len(routes), 7)
        estimate = next(v for k, v in routes.items() if k.endswith("/estimate"))
        self.assertTrue(any(p["name"] == "target" for p in estimate["get"]["parameters"]))
        for invalid in ({"execution": "cloud"}, {"max_cost_cny": "1.00"}, {"target": "all"}):
            with self.assertRaises(ValidationError):
                api.EvidenceRequest(operation_id=uuid4(), expected_plan_hash="a" * 64, **invalid)
