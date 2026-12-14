"""Incremental local evidence checks. Isolated DB fixtures only. No external services."""

import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Response
from psycopg2.extras import Json
from pydantic import ValidationError

from app import enrichment, evidence_api, evidence_worker
from app.analysis_manifest import build_manifest
from app.content_archive import content_asset_id
from app.db import database
from app.evidence_ocr import local_ocr, normalized_words
from app.storage import Retention, set_policy
from tests import check_deepseek_summary as fixture

TSV = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
    "5\t1\t1\t1\t2\t1\t0\t1\t20\t10\t64.0\t2¹²⁸\n"
    "5\t1\t1\t1\t2\t2\t20\t1\t20\t10\t96.0\t-3.8%\n"
)


def sample(page_count=20):
    row = {
        "id": str(uuid4()),
        "version": 1,
        "source_id": str(uuid4()),
        "platform": "xiaohongshu",
        "content_hash": "f" * 64,
        "policy_revision": "v1",
        "expires_at": None,
        "author_name": "作者",
        "snapshot": {"body_text": "", "xiaohongshu_media": {"images": list(range(page_count))}},
        "image_allowed": True,
    }
    objs = [
        {
            "id": content_asset_id("xiaohongshu", row["id"], 1, "image", i),
            "role": "image",
            "kind": "image",
            "ref": None,
            "sha256": f"{i:064x}",
            "usable": True,
            "status": "ready",
        }
        for i in range(page_count)
    ]
    return row, objs


def ocr_result(key, sha):
    return {
        "width": 40,
        "height": 20,
        "words": 1,
        "uncertain": 0,
        "no_text": False,
    }, normalized_words(TSV, 40, 20)[1:]


class LayoutChecks(TestCase):
    def test_declared_page_gap_and_order(self):
        row, objs = sample()
        full = build_manifest(row, list(reversed(objs)))
        self.assertEqual([b["object_id"] for b in full.blocks], [o["id"] for o in objs])
        missing = build_manifest(row, objs[:8] + objs[9:])
        self.assertEqual(missing.blocks[8]["availability"], "missing")
        self.assertEqual(missing.blocks[9:], full.blocks[9:])
        self.assertNotEqual(missing.fingerprint, full.fingerprint)
        self.assertNotEqual(full.plan("recipe1"), full.plan("recipe2"))

    def test_repeated_image_cover_and_paragraphs(self):
        row, objs = sample(16)
        row["platform"] = "wechat"
        for i, o in enumerate(objs):
            o["ref"] = str(i)
        objs[-1]["role"] = "cover"
        slots = [{"line": 1}] + [{"ref": str(i)} for i in range(15)] + [{"line": 2}, {"ref": "0"}]
        row["snapshot"] = {
            "body_text": "第一段\n下一段",
            "reading_layout": {"schema": 1, "blocks": slots},
        }
        doc = build_manifest(row, objs)
        self.assertEqual(doc.layout, "original")
        self.assertEqual(len(doc.images), 15)
        self.assertEqual(doc.blocks[16]["paragraph_id"], "p2")
        self.assertEqual(doc.blocks[1]["object_id"], doc.blocks[17]["object_id"])
        self.assertEqual(doc.blocks[-1]["availability"], "excluded")
        self.assertEqual(doc.metadata["pages"], 16)

    def test_normalized_boxes_no_digit_repair(self):
        words = normalized_words(TSV, 40, 20)
        self.assertEqual(words[0]["text"], "2¹²⁸")
        self.assertEqual(words[0]["quality"], "uncertain")
        self.assertEqual(words[1]["bbox"], [0.5, 0.05, 1.0, 0.55])
        self.assertEqual(words[1]["text"], "-3.8%")
        with self.assertRaises(ValueError):
            normalized_words(TSV, 10, 10)
        raw = fixture.sample_image()
        with (
            patch("app.evidence_ocr.object_store.client") as storage,
            patch("app.evidence_ocr.recognize_png", return_value=words) as engine,
        ):
            storage.return_value.get_object.side_effect = lambda **kw: {"Body": io.BytesIO(raw)}
            with self.assertRaisesRegex(ValueError, "checksum_mismatch"):
                local_ocr("local", "0" * 64)
            engine.assert_not_called()
            self.assertEqual(local_ocr("local", hashlib.sha256(raw).hexdigest())[0]["uncertain"], 1)

    def test_routes_and_local_only(self):
        app = FastAPI()
        app.include_router(enrichment.router)
        paths = app.openapi()["paths"]
        self.assertEqual(
            set(paths["/v1/contents/{content_id}/versions/{version}/processing"]), {"get", "post"}
        )
        root = "/v2/contents/{content_id}/versions/{version}/analysis"
        local = {
            "": "get",
            "/estimate": "get",
            "/jobs": "post",
            "/jobs/{job_id}": "get",
            "/jobs/{job_id}/cancel": "post",
            "/revisions/{revision_id}/evidence": "get",
            "/evidence/{ordinal}": "get",
        }
        manual = {
            "": "get",
            "/estimate": "post",
            "/jobs": "post",
            "/jobs/{job_id}": "get",
            "/jobs/{job_id}/cancel": "post",
            "/revisions/{revision_id}/evidence": "get",
            "/revisions/{revision_id}/speech": "post",
            "/revisions/{revision_id}/speech/{job_id}": "get",
        }
        self.assertEqual(
            {
                path.removeprefix(root): set(methods)
                for path, methods in paths.items()
                if path.startswith(root)
            },
            {suffix: {method} for suffix, method in local.items()}
            | {"/manual" + suffix: {method} for suffix, method in manual.items()},
        )
        for field in [{"max_cost_cny": "0.01"}, {"execution": "cloud"}, {"model": "glm-5.3-flash"}]:
            with self.assertRaises(ValidationError):
                evidence_api.EvidenceRequest(
                    operation_id=uuid4(), expected_plan_hash="a" * 64, **field
                )


class EvidenceChecks(TestCase):
    def setUp(self):
        # Exercise legacy cache and lease behaviour with the fixture adapter only.
        self.enterContext(patch("app.evidence_ocr.recognize_png", side_effect=AssertionError))
        self.doc = fixture.SummaryTest()
        self.doc.setUp()
        self.id, self.source, self.actor = self.doc.content, self.doc.source, self.doc.actor
        for kind in ["transcript", "image"]:
            set_policy(
                self.source,
                kind,
                Retention(storage_allowed=True, retention_days=30, basis="合成样本"),
                self.actor,
            )
        self.scope = patch.dict(
            os.environ,
            {
                "DP_MM_MODE": "manual_allowlist",
                "DP_MM_ALLOWLIST": ",".join(f"{self.source}/{self.id}/{v}" for v in [1, 2]),
            },
        )
        self.scope.start()
        self.addCleanup(self.scope.stop)
        self.assets(1)
        self.dbrole = patch.dict(os.environ, {"PGUSER": "dp_app"})
        self.dbrole.start()
        self.addCleanup(self.dbrole.stop)

    def assets(self, version):
        with database() as db:
            if version == 2:
                db.execute(
                    """INSERT INTO data.content_versions(content_id,version,input_id,snapshot,content_hash)
                   SELECT content_id,2,input_id,snapshot||'{"body_text":"仅改正文"}'::jsonb,repeat('a',64)
                   FROM data.content_versions WHERE content_id=%s AND version=1""",
                    (str(self.id),),
                )
            for n, sha in enumerate(["a", "b", "a"]):
                db.execute(
                    """INSERT INTO data.content_objects(content_id,version,kind,object_key,sha256,media_type,status,presentation)
                 VALUES (%s,%s,'image',%s,%s,'image/png','ready',%s)""",
                    (
                        str(self.id),
                        version,
                        f"{self.id}/{version}/{n}",
                        sha * 64,
                        Json({"role": "image", "position": n}),
                    ),
                )

    def estimate(self, v=1):
        return evidence_api.estimate(self.id, v, self.actor)

    def request(self, v=1, action="prepare_evidence"):
        return evidence_api.EvidenceRequest(
            operation_id=uuid4(), expected_plan_hash=self.estimate(v)["plan_hash"], action=action
        )

    def submit(self, request, v=1):
        return evidence_api.submit(self.id, v, request, self.actor, Response())

    def run_job(self, job):
        self.assertTrue(evidence_worker.work_once(str(job["job_id"])))
        return evidence_api.job_status(self.id, 1, UUID(str(job["job_id"])), self.actor)

    def test_cache_only_never_queues_or_reads_unrecognized_pages(self):
        with (
            patch("app.evidence_ocr.recognize_png", None),
            patch("app.evidence_ocr.object_store.client") as storage,
        ):
            plan = self.estimate()
            self.assertFalse(plan["local_ocr_available"])
            self.assertEqual((plan["ocr_files"], plan["uncached_files"]), (0, 2))
            result = self.submit(self.request())
            self.assertEqual(result["state"], "partial")
            self.assertEqual(result["checkpoint"]["pending"], [])
            self.assertEqual(
                result["checkpoint"]["failed"],
                [{"page": i, "reason": "local_ocr_removed"} for i in (1, 2, 3)],
            )
            self.assertFalse(evidence_worker.work_once(str(result["job_id"])))
            with self.assertRaises(HTTPException) as blocked:
                self.submit(self.request(action="retry_failed"))
            self.assertEqual(blocked.exception.detail, "local_ocr_removed")
            with self.assertRaisesRegex(ValueError, "local_ocr_removed"):
                local_ocr("unopened", "0" * 64)
            storage.assert_not_called()

    def test_previously_bound_images_remain_readable_without_engine(self):
        with patch.object(evidence_worker, "local_ocr", side_effect=ocr_result):
            self.run_job(self.submit(self.request()))
        self.assets(2)
        with patch("app.evidence_ocr.recognize_png", None):
            self.assertEqual(self.estimate(2)["cached_files"], 2)
            rebound = self.submit(self.request(2), 2)
            self.assertEqual(rebound["state"], "succeeded")
            page = evidence_api.evidence(self.id, 2, 2, self.actor, after=0, limit=10)
            self.assertEqual(page["words"][0]["text"], "-3.8%")

    def test_physical_delete_removes_only_the_requested_occurrence(self):
        job = self.submit(self.request())
        with patch.object(evidence_worker, "local_ocr", side_effect=ocr_result):
            self.assertEqual(self.run_job(job)["state"], "succeeded")
        with database() as db:
            db.execute(
                """DELETE FROM data.content_objects
                   WHERE content_id=%s AND version=1 AND presentation->>'position'='0'
                   RETURNING id""",
                (str(self.id),),
            )
            self.assertEqual(db.rowcount, 1)
            removed = db.fetchone()["id"]
            db.execute("SELECT 1 FROM data.analysis_blocks WHERE object_id=%s", (removed,))
            self.assertIsNone(db.fetchone())
            db.execute("SELECT 1 FROM data.analysis_tasks WHERE id=%s", (job["job_id"],))
            self.assertIsNone(db.fetchone())
        # The first and last pages share a hash. Both surviving hashes must stay available.
        current = self.estimate()
        self.assertEqual(current["ready_files"], 2)
        self.assertEqual(current["cached_files"], 2)
        self.assertEqual(self.submit(self.request())["state"], "succeeded")

    def test_no_writes_on_estimate_and_concurrent_reuse(self):
        req = self.request()
        self.assertEqual(self.estimate()["ocr_files"], 2)
        self.assertIsNone(evidence_api.status(self.id, 1, self.actor)["job"])
        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs = list(pool.map(self.submit, [req] * 10))
        self.assertEqual(len({j["job_id"] for j in jobs}), 1)
        with patch.object(evidence_worker, "local_ocr", side_effect=ocr_result) as engine:
            state = self.run_job(jobs[0])
            self.assertEqual(state["state"], "succeeded")
            self.assertEqual(state["checkpoint"]["ocr_pages"], [1, 2, 3])
            self.assertEqual(self.submit(req)["state"], "succeeded")
            self.assets(2)
            self.assertEqual(self.estimate(2)["cached_files"], 2)
            self.assertEqual(self.submit(self.request(2), 2)["state"], "succeeded")
            self.assertEqual(engine.call_count, 2)
        page = evidence_api.evidence(self.id, 1, 2, self.actor)
        self.assertEqual(page["words"][0]["text"], "-3.8%")
        self.assertNotEqual(
            page["block_id"], evidence_api.evidence(self.id, 2, 2, self.actor)["block_id"]
        )
        self.assertNotEqual(
            page["block_id"], evidence_api.evidence(self.id, 1, 4, self.actor)["block_id"]
        )
        self.assertEqual(self.doc.read()["processing_status"], "unprocessed")

    def test_only_failed_file_retries_and_withdrawal_erases(self):
        job = self.submit(self.request())
        with patch.object(
            evidence_worker, "local_ocr", side_effect=[ocr_result(None, None), ValueError("secret")]
        ):
            state = self.run_job(job)
        self.assertEqual(state["state"], "partial")
        self.assertEqual(state["checkpoint"]["failed"], [{"page": 2, "reason": "ocr_failed"}])
        retry = self.submit(self.request(action="retry_failed"))
        with patch.object(evidence_worker, "local_ocr", side_effect=ocr_result) as engine:
            self.assertEqual(self.run_job(retry)["state"], "succeeded")
            self.assertEqual(engine.call_count, 1)
        set_policy(
            self.source,
            "transcript",
            Retention(storage_allowed=False, basis="撤回本地识别"),
            self.actor,
        )
        with self.assertRaises(HTTPException):
            evidence_api.evidence(self.id, 1, 2, self.actor)
        with database() as db:
            db.execute("SELECT 1 FROM data.media_analyses WHERE source_id=%s", (str(self.source),))
            self.assertIsNone(db.fetchone())

    def test_scope_changed_inputs_and_operation_conflicts(self):
        req = self.request()
        with (
            patch.dict(os.environ, {"DP_MM_MODE": "off"}),
            self.assertRaises(HTTPException) as denied,
        ):
            self.submit(req)
        self.assertEqual(denied.exception.status_code, 403)
        self.submit(req)
        with self.assertRaises(HTTPException) as conflict:
            self.submit(req.model_copy(update={"action": "retry_failed"}))
        self.assertEqual(conflict.exception.status_code, 409)
        with database() as db:
            db.execute(
                "UPDATE data.content_objects SET sha256=repeat('c',64) WHERE content_id=%s",
                (str(self.id),),
            )
        with self.assertRaises(HTTPException) as stale:
            self.submit(req)
        self.assertEqual(stale.exception.status_code, 409)

    def test_one_changed_file_and_paragraph_provenance(self):
        with patch.object(evidence_worker, "local_ocr", side_effect=ocr_result) as engine:
            self.run_job(self.submit(self.request()))
            self.assertEqual(evidence_api.evidence(self.id, 1, 1, self.actor)["text"], fixture.BODY)
            with database() as db:
                db.execute(
                    """UPDATE data.content_objects SET sha256=repeat('c',64)
                    WHERE content_id=%s AND presentation->>'position'='1'""",
                    (str(self.id),),
                )
            self.assertEqual(self.estimate()["ocr_files"], 1)
            self.run_job(self.submit(self.request()))
            self.assertEqual(engine.call_count, 3)

    def test_resume_expired_lease_at_next_unfinished_file(self):
        job = self.submit(self.request())
        with patch.object(
            evidence_worker, "local_ocr", side_effect=[ocr_result(None, None), SystemExit()]
        ):
            with self.assertRaises(SystemExit):
                self.run_job(job)
        self.assertEqual(self.estimate()["cached_files"], 1)
        self.assertFalse(evidence_worker.work_once(str(job["job_id"])))
        with database() as db:
            db.execute(
                "UPDATE data.analysis_tasks SET lease_until=now()-interval '1 second' WHERE id=%s",
                (job["job_id"],),
            )
        with patch.object(evidence_worker, "local_ocr", side_effect=ocr_result) as engine:
            self.assertEqual(self.run_job(job)["attempts"], 2)
            self.assertEqual(engine.call_count, 1)

    def test_recheck_before_store(self):
        job = self.submit(self.request())

        def revoke(key, sha):
            set_policy(
                self.source, "image", Retention(storage_allowed=False, basis="撤回图片"), self.actor
            )
            return ocr_result(key, sha)

        with patch.object(evidence_worker, "local_ocr", side_effect=revoke) as engine:
            self.assertTrue(evidence_worker.work_once(str(job["job_id"])))
            self.assertEqual(engine.call_count, 1)
        with database() as db:
            db.execute("SELECT 1 FROM data.media_analyses WHERE source_id=%s", (str(self.source),))
            self.assertIsNone(db.fetchone())

    def test_two_sources_same_hash_and_member_visibility(self):
        with patch.object(evidence_worker, "local_ocr", side_effect=ocr_result):
            self.run_job(self.submit(self.request()))
        other = fixture.SummaryTest()
        with patch.dict(os.environ, {"PGUSER": "postgres"}):
            other.setUp()
        with self.assertRaises(HTTPException) as invisible:
            evidence_api.evidence(self.id, 1, 2, other.actor)
        self.assertEqual(invisible.exception.status_code, 404)
        for kind in ("image", "transcript"):
            set_policy(
                other.source, kind, Retention(storage_allowed=True, basis="独立来源"), other.actor
            )
        with database() as db:
            db.execute(
                """INSERT INTO data.content_objects(content_id,version,kind,object_key,sha256,media_type,status,presentation)
              SELECT %s,1,kind,object_key||'-other',sha256,media_type,status,presentation
              FROM data.content_objects WHERE content_id=%s""",
                (str(other.content), str(self.id)),
            )
        with patch.dict(os.environ, {"DP_MM_ALLOWLIST": f"{other.source}/{other.content}/1"}):
            estimate = evidence_api.estimate(other.content, 1, other.actor)
        self.assertEqual(estimate["cached_files"], 0)
        self.assertEqual(estimate["ocr_files"], 2)

    def test_expiry_and_unreadable_numbers_never_count_as_verified(self):
        def uncertain(key, sha):
            return {
                "width": 40,
                "height": 20,
                "words": 2,
                "no_text": False,
                "uncertain": 1,
            }, normalized_words(TSV, 40, 20)

        with patch.object(evidence_worker, "local_ocr", side_effect=uncertain):
            done = self.run_job(self.submit(self.request()))
        self.assertEqual(done["state"], "partial")
        self.assertFalse(done["checkpoint"]["verified_financial_data"])
        self.assertEqual(done["checkpoint"]["unverified_pages"], [1, 2, 3])
        first = evidence_api.evidence(self.id, 1, 2, self.actor, limit=1)
        self.assertEqual(first["next_after"], 1)
        self.assertEqual(first["words"][0]["quality"], "uncertain")
        self.assertEqual(
            evidence_api.evidence(self.id, 1, 2, self.actor, after=1)["words"][0]["seq"], 2
        )
        with database() as db:
            db.execute(
                "UPDATE data.analysis_manifests SET expires_at=now()-interval '1 second' WHERE content_id=%s",
                (str(self.id),),
            )
        self.assertEqual(self.estimate()["cached_files"], 0)
        with self.assertRaises(HTTPException):
            evidence_api.evidence(self.id, 1, 2, self.actor)
        self.assertGreaterEqual(evidence_worker.purge_expired(), 1)
