"""G8. Release checks only. The four-platform fixtures require no live data or paid network."""

import os
import shutil
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app import ai_gateway, manual_api, manual_evidence, manual_jobs, manual_plan, manual_video
from app.analysis_manifest import build_manifest
from app.db import database
from app.fusion_inputs import assemble
from app.main import app
from app.storage import Retention, set_policy
from tests import review_g8
from tests.manual_samples import prepare


def sample(pages=20):
    from tests.check_local_evidence import sample as fixture

    return fixture(pages)


class Release(TestCase):
    def test_routes_and_codec(self):
        paths = app.openapi()["paths"]
        self.assertIn("/v1/contents/{content_id}/versions/{version}/processing", paths)
        self.assertIn("/v1/ai/media/completions", paths)
        self.assertEqual(len([p for p in paths if "/analysis/manual" in p]), 8)
        self.assertTrue(shutil.which("ffmpeg") and shutil.which("ffprobe"))
        self.assertIsNone(shutil.which("tesseract"))

    def test_review_rejects_writable_database_unlisted_version_or_paid_switch(self):
        with self.assertRaisesRegex(RuntimeError, "unknown_sample"):
            review_g8.identify(None, "*")
        with database() as db, self.assertRaisesRegex(RuntimeError, "read_only_required"):
            review_g8.identify(db, "3ac75d9a")
        with (
            patch.dict(os.environ, {"DP_MM_ALLOW_PAID": "true"}),
            self.assertRaisesRegex(RuntimeError, "cloud_must_be_off"),
        ):
            review_g8.review("3ac75d9a")

    def test_source_page_and_archive_index_must_refer_to_the_same_file(self):
        from types import SimpleNamespace

        oid = "3623e507" + "a" * 24
        ref = SimpleNamespace(object_id=oid, sha256="491f734dae27" + "b" * 52)
        seen = ["one", "two", "three", oid, "other"]
        self.assertIs(review_g8.verify_original("7b8a193b", [ref], seen), ref)
        self.assertEqual(review_g8.TARGETS["7b8a193b"][0], 9)
        with self.assertRaisesRegex(RuntimeError, "image_changed"):
            review_g8.verify_original("7b8a193b", [ref], list(reversed(seen)))
        with self.assertRaisesRegex(RuntimeError, "image_changed"):
            review_g8.verify_original(
                "7b8a193b", [SimpleNamespace(object_id=oid, sha256="e" * 64)], seen
            )
        with self.assertRaisesRegex(RuntimeError, "page_changed"):
            review_g8.verify_original("7b8a193b", [], seen)

    def test_gallery_original_order_and_one_page_only(self):
        row, objs = sample()
        m = build_manifest(row, list(reversed(objs)))
        ninth = m.blocks[8]
        self.assertEqual(ninth["object_id"], objs[8]["id"])
        page = {
            "manual": True,
            "id": "isolated",
            "result_sha256": "a" * 64,
            "result_meta": {"material": "evidence", "tiles": [[0, 0, 1, 1]]},
            "rows": [
                {
                    "seq": 1,
                    "text": "第九页公式为 2^128。",
                    "quality": "candidate",
                    "bbox": [0, 0, 1, 1],
                    "kind": "formula",
                    "structured": {"tile": 1},
                }
            ],
        }
        material = assemble(m, row["snapshot"], None, {("image", ninth["object_id"]): page})
        self.assertEqual(material.units[0]["location"]["page_no"], 9)
        self.assertEqual(len(material.coverage["gaps"]), 19)
        output = review_g8.verify_selectors(material)
        self.assertEqual(output["cited"], {"image": 1})
        self.assertEqual(output["state"], "partial")

    def test_conflicting_only_figures_do_not_produce_an_unqualified_summary(self):
        row, _ = sample(0)
        row.update(
            platform="wechat",
            snapshot={"body_text": "同一季度净利润100万元。\n同一季度净利润130万元。"},
        )
        data = assemble(build_manifest(row, []), row["snapshot"], None, {})
        candidates = review_g8.manual_summary.pack(data).candidates
        self.assertEqual([item["uncertainty"] for item in candidates.values()], ["来源冲突"] * 2)
        with self.assertRaisesRegex(ValueError, "no_verified_claims"):
            review_g8.verify_selectors(data)

    def test_wechat_long_structure_and_split(self):
        row, _ = sample(0)
        body = "\n".join(
            f"合成公司{chr(0x4E00 + i)}公布本年度经营情况，具体细节需要逐条核查。"
            for i in range(780)
        )
        row.update(platform="wechat", snapshot={"body_text": body})
        m = build_manifest(row, [])
        data = assemble(m, row["snapshot"], None, {})
        self.assertEqual(data.units[-1]["location"]["paragraph_id"], "p780")
        self.assertGreater(review_g8.manual_summary.pack(data).calls, 2)
        self.assertGreater(review_g8.verify_selectors(data)["sources"], 0)

    def test_douyin_legacy_reuse_without_any_new_visual_processing(self):
        row, _ = sample(0)
        row.update(
            platform="douyin",
            video_allowed=True,
            video_mode=True,
            snapshot={"douyin_media": [{"role": "video", "ref": "one"}], "body_text": "黄金行情。"},
        )
        obj = {
            "id": "fixture",
            "role": "video",
            "kind": "video",
            "ref": "one",
            "sha256": "c" * 64,
            "usable": True,
            "status": "ready",
        }
        m = build_manifest(row, [obj])
        events = [
            {
                "ref": str(i),
                "kind": k,
                "text": t,
                "start_ms": 0,
                "end_ms": end,
                "quality": "candidate",
                "origin": "legacy",
            }
            for i, (k, t, end) in enumerate(
                [("speech", "口播补充说明。", 548617), ("screen_text", "阶段走势图。", 41000)]
            )
        ]
        video = manual_video.merge(manual_video.Prior("prior", "legacy", events), [])
        data = assemble(m, row["snapshot"], None, {("video", "fixture"): {**video, "manual": True}})
        output = review_g8.verify_selectors(data)
        self.assertEqual(output["cited"], {"paragraph": 1, "speech": 1, "screen_text": 1})
        self.assertEqual(output["state"], "partial")
        coverage = data.coverage["videos"][0]["coverage"]
        self.assertFalse(coverage["duration_known"])
        self.assertEqual(coverage["last_visual_ms"], 41000)
        self.assertEqual(coverage["visual_windows"], [])


class Rollback(TestCase):
    def setUp(self):
        prepare(self)
        self.cid = self.case.content
        self.actor = self.case.actor

    def test_candidate_reuses_image_and_preserves_original(self):
        from uuid import UUID, uuid4

        from app import manual_worker
        from tests.check_g2 import item, page
        from tests.manual_samples import response

        self.send.side_effect = [
            page(item("仅供模拟验收的示例文本。")),
            response('{"points":[{"n":3,"type":"reported_fact"}]}'),
        ]
        options = manual_plan.Options(pages=[1])
        q = manual_api.estimate(self.cid, 1, options, self.actor)
        request = manual_plan.Submit(
            operation_id=uuid4(),
            options=options,
            expected_plan_hash=q["plan_hash"],
            max_cost_cny=q["cost_ceiling_cny"],
            confirm_paid=True,
        )
        job, fresh = manual_jobs.submit(self.actor, self.cid, 1, request)
        self.assertTrue(fresh)
        manual_worker.run(self.actor, self.cid, 1, job["job_id"])
        status = manual_api.read_status(self.cid, 1, self.actor)
        self.assertEqual(status["job"]["state"], "succeeded", status["job"]["error_code"])
        self.assertFalse(status["revision"]["official"])
        self.assertEqual(manual_api.estimate(self.cid, 1, options, self.actor)["actions"], [])
        ref = manual_api.citation(self.cid, 1, UUID(job["job_id"]), 1, self.actor)
        self.assertEqual(ref["items"][0]["location"]["page_no"], 1)
        self.assertIsNone(self.case.read()["summary"])
        self.assertEqual(self.send.call_count, 2)

    def test_x_revoked_before_objects_and_estimate(self):
        set_policy(
            self.case.source,
            "summary",
            Retention(storage_allowed=False, export_allowed=False, basis="合成拒绝用例"),
            self.actor,
        )
        with patch("app.object_store.client") as store:
            with self.assertRaises(HTTPException) as e:
                manual_api.estimate(self.cid, 1, manual_plan.Options(), self.actor)
            self.assertEqual(e.exception.status_code, 403)
            store.assert_not_called()
        self.send.assert_not_called()

    def test_ready_page_references_match_the_objects_selected_for_analysis(self):
        with database() as db:
            scope = manual_evidence.capture(db, self.actor, self.cid, 1)
            info = manual_jobs.status(db, scope)
            choice = manual_plan.estimate(db, scope, manual_plan.Options(pages=[1]))
            self.assertEqual(len(choice.images), 1)
            picture = next(i for i in info["images"] if i["page_no"] == 1)
            self.assertEqual(picture["object_id"], str(choice.images[0].object_id))
            self.assertNotIn("sha256", picture)
            self.assertNotIn("url", picture)
            self.assertNotIn("object_key", picture)
        self.send.assert_not_called()

    def test_standby_cost_visibility_and_no_dispatched_job(self):
        q = manual_api.estimate(self.cid, 1, manual_plan.Options(), self.actor)
        self.assertEqual(q["actions"], ["image", "summary"])
        with patch.dict(os.environ, {"DP_MM_ALLOW_PAID": "false", "DP_MM_AUTO_UPGRADE": "false"}):
            quote = manual_api.estimate(self.cid, 1, manual_plan.Options(), self.actor)
            self.assertEqual(quote["blocked"], "manual_cloud_disabled")
            self.assertEqual(q["actions"], quote["actions"])
            with database() as db:
                scope = manual_evidence.capture(db, self.actor, self.cid, 1)
                self.assertIsNone(manual_jobs.find(db, scope))
            self.assertFalse(manual_api.read_status(self.cid, 1, self.actor)["automatic"])
            self.assertIsNotNone(ai_gateway.list_models().default_model)
        with patch.dict(os.environ, {"DP_MM_MODE": "off"}), self.assertRaises(HTTPException):
            manual_api.read_status(self.cid, 1, self.actor)
        self.assertIsNone(self.case.read()["summary"])
        self.send.assert_not_called()
