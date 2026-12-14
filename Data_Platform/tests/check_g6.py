"""G6. Isolated object store and PostgreSQL, metered provider double, no external model."""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, HTTPException, Response

from app import manual_api as api
from app import manual_budget as budget
from app import manual_jobs as jobs
from app import manual_worker as worker
from app.ai_media import Usage
from app.db import database
from app.manual_plan import Options, Submit
from tests import check_ai_gateway as http
from tests.check_g2 import item, page
from tests.check_g5 import pick
from tests.manual_samples import allow, prepare


class Jobs(TestCase):
    def setUp(self):
        prepare(self)
        self.actor = self.case.actor
        self.addCleanup(self.finish_abandoned)
        self.cid = self.case.content
        self.send.side_effect = [
            page(item("核心数据为120万元。")),
            pick((1, "key_metric"), (3, "key_metric")),
        ]

    def finish_abandoned(self):
        with database() as db:
            db.execute(
                """UPDATE data.analysis_tasks SET state='revoked', lease_id=NULL,lease_until=NULL
                WHERE source_id=%s AND checkpoint->>'kind'='manual_v1' AND state IN ('queued','running')""",
                (str(self.case.source),),
            )

    def quote(self, **kwargs):
        return api.estimate(self.cid, 1, Options(**kwargs), self.actor)

    def body(self, **kwargs):
        q = self.quote(**kwargs)
        return Submit(
            operation_id=uuid4(),
            options=Options(**kwargs),
            expected_plan_hash=q["plan_hash"],
            confirm_paid=True,
            max_cost_cny=q["cost_ceiling_cny"],
        )

    def launch(self, request=None, *, execute=True):
        background = BackgroundTasks()
        response = Response()
        start = api.start(self.cid, 1, request or self.body(), self.actor, background, response)
        self.assertEqual(len(background.tasks), int(response.status_code == 202))
        if execute and background.tasks:
            worker.run(self.actor, self.cid, 1, start["job_id"])
        return api.read_job(self.cid, 1, UUID(start["job_id"]), self.actor)

    def state(self):
        return api.read_status(self.cid, 1, self.actor)

    def test_manual_estimate_flow_cache_and_legacy_publication_unchanged(self):
        self.assertIsNone(self.state()["job"])
        q = self.quote()
        self.assertEqual(q["actions"], ["image", "summary"])
        self.assertEqual(q["cached_images"], 0)
        self.assertEqual(q["blocked"], None)
        request = self.body()
        self.send.assert_not_called()
        result = self.launch(request)
        self.assertEqual(result["state"], "succeeded", result)
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(result["usage"]["calls"], 2)
        self.assertEqual(Decimal(result["usage"]["estimated_cny"]), Decimal("0.000968"))
        self.assertEqual(self.launch(request)["job_id"], result["job_id"])
        self.assertEqual(self.launch()["job_id"], result["job_id"])
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.quote()["actions"], [])
        self.assertEqual(self.quote()["cost_ceiling_cny"], "0")
        self.assertEqual(self.quote(action="refresh_summary")["actions"], ["summary"])
        self.assertIsNone(self.case.read()["summary"])
        rev = self.state()["revision"]
        self.assertEqual(rev["revision_id"], result["job_id"])
        self.assertEqual(rev["citations"][-1]["sources"][0]["page_no"], 1)
        self.assertFalse(rev["official"])
        self.assertNotIn("fixture", str(rev))
        self.send.side_effect = [pick((1, "key_metric"))]
        refreshed = self.launch(self.body(action="refresh_summary"))
        self.assertEqual(refreshed["state"], "succeeded")
        self.assertNotEqual(result["job_id"], refreshed["job_id"])
        self.assertEqual(self.send.call_count, 3)

    def test_ten_concurrent_operations_single_dispatch(self):
        request = self.body()

        def run(_):
            return jobs.submit(
                self.actor, self.cid, 1, request.model_copy(update={"operation_id": uuid4()})
            )

        with ThreadPoolExecutor(10) as pool:
            replies = list(pool.map(run, range(10)))
        self.assertEqual(sum(int(new) for _, new in replies), 1)
        self.assertEqual(len({r["job_id"] for r, _ in replies}), 1)
        job = replies[0][0]["job_id"]
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _: worker.run(self.actor, self.cid, 1, job), range(2)))
        self.assertEqual(self.state()["job"]["state"], "succeeded")
        self.assertEqual(self.send.call_count, 2)

    def test_zero_cost_off_and_plan_mismatch_never_send(self):
        request = self.body()
        for field, value in (
            ("confirm_paid", False),
            ("max_cost_cny", "0.01"),
            ("expected_plan_hash", "a" * 64),
        ):
            with self.assertRaises(HTTPException):
                self.launch(request.model_copy(update={field: value}))
        for key in (
            "DP_MM_ARTICLE_CNY",
            "DP_MM_DAILY_CNY",
            "DP_MM_MAX_CALLS",
            "DP_MM_ALLOW_PAID",
            "DEEPSEEK_API_KEY",
        ):
            with patch.dict(os.environ, {key: "" if key == "DEEPSEEK_API_KEY" else "0"}):
                self.assertTrue(self.quote()["blocked"])
                with self.assertRaises(HTTPException):
                    self.launch()
        self.assertIsNone(self.state()["job"])
        self.send.assert_not_called()

    def test_rate_limit_explicit_retry_resumes_cached_page(self):
        self.send.side_effect = [page(item("核心数据为120万元。")), HTTPException(429, "secret")]
        result = self.launch()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["error_code"], "rate_limited")
        self.assertNotIn("secret", str(result))
        self.assertTrue(result["can_retry"])
        self.assertEqual(self.quote(action="retry_failed")["actions"], ["summary"])
        self.send.side_effect = [pick((1, "key_metric"))]
        retry = self.launch(self.body(action="retry_failed"))
        self.assertEqual(retry["state"], "succeeded")
        self.assertEqual(self.send.call_count, 3)

    def test_timeout_unknown_charge_prevents_retry(self):
        self.send.side_effect = HTTPException(504, "upstream text")
        result = self.launch()
        self.assertEqual(result["error_code"], "settlement_pending", result)
        self.assertFalse(result["can_retry"])
        self.assertEqual(Decimal(result["usage"]["pending_cny"]), Decimal(budget.HOLDS["image"]))
        self.assertEqual(self.quote()["blocked"], "settlement_pending")
        with self.assertRaises(HTTPException):
            self.launch(self.body(action="retry_failed"))
        self.send.assert_called_once()

    def test_cancel_and_expired_lease_cannot_publish(self):
        job = self.launch(execute=False)
        self.assertEqual(
            api.cancel(self.cid, 1, UUID(job["job_id"]), self.actor)["state"], "revoked"
        )
        worker.run(self.actor, self.cid, 1, job["job_id"])
        job = self.launch(execute=False)
        fake = worker.Work(self.actor, self.cid, 1, job["job_id"])
        with fake.guard(claim=True):
            pass
        with database() as db:
            db.execute(
                "UPDATE data.analysis_tasks SET lease_until=now() WHERE id=%s", (job["job_id"],)
            )
        with self.assertRaises(worker.Stop):
            with fake.guard():
                pass
        self.assertEqual(self.state()["job"]["error_code"], "lease_expired")
        self.assertIsNone(self.state()["revision"])
        self.send.assert_not_called()

    def test_cancellation_during_request_accounts_for_usage(self):
        job = self.launch(execute=False)

        def cancel(*args):
            api.cancel(self.cid, 1, UUID(job["job_id"]), self.actor)
            return page(item("测试。"))

        self.send.side_effect = cancel
        worker.run(self.actor, self.cid, 1, job["job_id"])
        current = self.state()
        self.assertEqual(current["job"]["state"], "revoked")
        self.assertEqual(current["job"]["usage"]["calls"], 1)
        self.assertIsNone(current["revision"])
        self.assertFalse(current["images"][0]["cached"])

    def test_revoke_during_send_deletes_task_preserves_estimate_record(self):
        def revoke(*args):
            allow(self.case, "image", False)
            return page(item("测试。"))

        self.send.side_effect = revoke
        job = self.launch(execute=False)
        worker.run(self.actor, self.cid, 1, job["job_id"])
        self.assertIsNone(self.state()["revision"])
        self.assertIsNone(self.state()["job"])
        with database() as db:
            db.execute(
                """SELECT count(*) AS n FROM data.provider_usage_records
             WHERE provider_id='manual-ai-deepseek' AND source_ref=%s AND is_billable""",
                (str(self.case.source),),
            )
            self.assertEqual(db.fetchone()["n"], 1)
        self.send.assert_called_once()

    def test_partial_material_with_recoverable_bad_image(self):
        self.send.side_effect = [pick((1, "key_metric"))]
        with patch("app.manual_image.read_image", side_effect=ValueError("bad")):
            result = self.launch()
        self.assertEqual(result["state"], "partial", result)
        self.assertEqual(result["usage"]["calls"], 1)
        self.assertEqual(result["failures"][0]["code"], "image_unreadable")
        self.assertEqual(self.state()["revision"]["coverage_detail"]["state"], "partial")
        self.assertEqual(self.quote(action="retry_failed")["new_images"], 1)

    def test_existing_revision_survives_failed_refresh_and_revision_change_hides_it(self):
        original = self.launch()
        self.send.side_effect = [pick((999, "risk"))]
        failed = self.launch(self.body(action="refresh_summary"))
        self.assertEqual(failed["error_code"], "foreign_claim")
        self.assertEqual(self.state()["revision"]["revision_id"], original["job_id"])
        with patch.dict(os.environ, {"DP_MM_SUMMARY_REVISION": "next"}):
            self.assertIsNone(self.state()["revision"])

    def test_duplicate_operation_different_input_and_invalid_scope(self):
        request = self.body()
        self.launch(request, execute=False)
        with self.assertRaises(HTTPException) as conflict:
            self.launch(request.model_copy(update={"max_cost_cny": "1"}))
        self.assertEqual(conflict.exception.status_code, 409)
        with patch.dict(os.environ, {"DP_MM_ALLOWLIST": ""}), self.assertRaises(HTTPException):
            self.state()
        self.send.assert_not_called()

    def test_long_manual_retry_skips_completed_extraction(self):
        from app import manual_summary
        from tests import check_g5

        source = check_g5.material("\n".join(["甲" * 100 + "。", "乙" * 100 + "。", "尾段风险。"]))
        with (
            patch.object(manual_summary, "MAX_INPUT", 500),
            patch("app.manual_evidence.collect", return_value=source),
        ):
            self.send.side_effect = [pick((1, "reported_fact")), HTTPException(429)]
            initial = self.launch(self.body(pages=[]))
            self.assertEqual(initial["error_code"], "rate_limited", initial)
            q = self.quote(action="retry_failed", pages=[])
            self.assertEqual(q["reused_batches"], 1)
            self.assertEqual(q["estimated_calls"], initial["estimated_calls"] - 1)
            import json

            def reply(provider, path, payload):
                entries = json.loads(payload["messages"][0]["content"].split("\n")[-1])["evidence"]
                return pick((entries[-1]["n"], "reported_fact"))

            self.send.side_effect = reply
            final = self.launch(self.body(pages=[], action="retry_failed"))
            self.assertEqual(final["state"], "succeeded", final)
            self.assertEqual(final["usage"]["calls"], q["estimated_calls"])

    def test_revision_changed_before_claim_fails_without_waiting_for_lease(self):
        prior = self.launch(execute=False)
        with patch.dict(os.environ, {"DP_MM_SUMMARY_REVISION": "changed"}):
            worker.run(self.actor, self.cid, 1, prior["job_id"])
        job = self.state()["job"]
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["error_code"], "material_changed")
        self.send.assert_not_called()

    def test_clip_is_opt_in_and_local_voice_remains_source(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from tests.check_g3 import cue
        from tests.manual_samples import archive, response
        from tests.video_samples import render

        with TemporaryDirectory() as tmp:
            raw = render(Path(tmp) / "c.mp4", audio="sine=frequency=220").read_bytes()
        video = archive(self.case, raw, "video")
        with database() as db:
            db.execute(
                """INSERT INTO data.content_transcripts(object_id,model_name,input_content_version,
                processing_status,transcript) VALUES (%s,'paraformer-test',1,'succeeded','原口播。') RETURNING id""",
                (video["object_id"],),
            )
            db.execute(
                """INSERT INTO data.content_transcript_segments(transcript_id,kind,start_ms,end_ms,text)
                VALUES (%s,'speech',0,1000,'原口播。')""",
                (db.fetchone()["id"],),
            )
        q = self.quote(pages=[])
        self.assertEqual(q["reused_videos"], 1)
        self.assertNotIn("video", q["actions"])
        clip = video | {"start_ms": 0, "end_ms": 1500}
        request = self.body(pages=[], clips=[clip])
        self.send.side_effect = [
            response(json.dumps({"events": [cue("原口播"), cue("曲线上升", 500, 1100, "scene")]})),
            pick((1, "key_metric"), (3, "reported_fact"), (4, "reported_fact")),
        ]
        job = self.launch(request)
        self.assertEqual(job["state"], "partial", job)
        rev = self.state()["revision"]
        self.assertEqual(rev["summary"].count("原口播"), 1)
        self.assertEqual([r["model"] for r in job["calls"]], ["glm-5.3-flash", "deepseek-flash"])
        self.assertIn("曲线上升", rev["summary"])
        self.assertEqual(rev["coverage_detail"]["videos"][0]["coverage"]["speech_segments"], 1)
        with database() as db:
            db.execute(
                "SELECT 1 FROM data.media_analyses WHERE source_id=%s", (str(self.case.source),)
            )
            self.assertIsNone(db.fetchone())
        allow(self.case, "video", False)
        with self.assertRaises(HTTPException):
            self.quote(pages=[], clips=[clip])

    def test_tariff_cache_discount_and_fail_closed_config(self):
        amount = budget.price(
            "glm-5.3-flash",
            Usage(prompt_tokens=1000, prompt_cache_hit_tokens=100, completion_tokens=500),
        )
        self.assertEqual(amount, Decimal("0.002143"))
        with patch.dict(os.environ, {"DP_MM_ARTICLE_CNY": "NaN"}), self.assertRaises(HTTPException):
            self.quote()


class ManualHttp(TestCase):
    setUpClass = classmethod(http.ArticleChatTest.setUpClass.__func__)
    stop = classmethod(http.ArticleChatTest.stop.__func__)
    setUp = http.ArticleChatTest.setUp
    call = http.ArticleChatTest.call

    def test_auth_csrf_manual_scope_and_endpoint(self):
        import time

        from tests.manual_samples import ENV

        root = f"/v2/contents/{self.fixture.content}/versions/1/analysis/manual"
        self.call(root, 401, drop=("Cookie",))
        self.call(root + "/estimate", 403, {}, drop=("X-CSRF-Token",))
        with patch.dict(os.environ, ENV):
            self.call(root, 403)
            os.environ["DP_MM_ALLOWLIST"] = f"{self.fixture.source}/{self.fixture.content}/1"
            with patch(
                "app.ai_media.request_json", return_value=pick((1, "key_metric"))
            ) as provider:
                self.call(root + "/estimate", 422, {"url": "https://bad.invalid"})
                estimate = self.call(root + "/estimate", 200, {})
                self.assertEqual(estimate["estimated_calls"], 1)
                body = {
                    "expected_plan_hash": estimate["plan_hash"],
                    "operation_id": str(uuid4()),
                    "max_cost_cny": estimate["cost_ceiling_cny"],
                    "confirm_paid": True,
                }
                self.call(root + "/jobs", 403, body, drop=("X-CSRF-Token",))
                provider.assert_not_called()
                job = self.call(root + "/jobs", 202, body)
                for _ in range(45):
                    current = self.call(root + "/jobs/" + job["job_id"], 200)
                    if current["state"] == "succeeded":
                        break
                    time.sleep(0.04)
                self.assertEqual(current["state"], "succeeded", current)
                self.assertTrue(self.call(root, 200)["revision"]["citations"])
                self.call(root + "/jobs", 200, body)
                provider.assert_called_once()
        self.send.assert_not_called()
