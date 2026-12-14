"""F3: grounded citations from a temporary media object and local upstream doubles."""

import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException, Response
from pydantic import ValidationError

from app import agent_tools as tools
from app import evidence_api as api
from app import evidence_worker, video_pipeline
from app.db import database
from app.evidence_search import EvidenceReference, EvidenceSearch
from app.storage import Retention, set_policy
from tests import check_fusion_f2 as base
from tests.check_local_evidence import ocr_result
from tests.video_samples import render


def reference(row):
    return EvidenceReference.model_validate({k: row[k] for k in EvidenceReference.model_fields})


def resolve(actor, row):
    response = Response()
    result = tools.get_evidence(reference(row), actor, response)
    assert "no-store" in response.headers["cache-control"]
    return result


class Bot(base.Enabled):
    def bot(self, q):
        return tools.search_bot_evidence(EvidenceSearch(query=q), self.actor, Response())["items"]

    def allow_bot(self):
        os.environ["DP_MM_EVIDENCE_GRANTS"] = base.grant(self.actor, self.sid, "bot")

    def unavailable(self, row):
        with self.assertRaises(HTTPException) as denied:
            resolve(self.actor, row)
        self.assertEqual(denied.exception.status_code, 404)

    def test_purposes_and_stale_citation(self):
        (row,) = self.find()
        self.assertEqual(self.bot("营业收入"), [])
        self.unavailable(row)
        self.allow_bot()
        self.assertEqual(self.find(), [])
        self.assertEqual(self.bot("营业收入"), [row])
        self.assertEqual(resolve(self.actor, row), row)
        for changes in (
            {"version": 2},
            {"content_id": str(uuid4())},
            {"evidence_id": "a" * 64},
            {"excerpt_offset": 1999},
        ):
            self.unavailable(row | changes)
        for bad in ("../foo", "b" * 65, "x" * 64):
            with self.assertRaises(ValidationError):
                reference(row | {"evidence_id": bad})
        os.environ["DP_MM_ALLOWLIST"] = ""
        self.unavailable(row)

    def test_recheck_source_during_resolution(self):
        self.allow_bot()
        (row,) = self.bot("营业收入")
        with patch.object(base.lookup, "_load", side_effect=[self.source, None]):
            self.unavailable(row)

    def prepare(self):
        os.environ["DP_MM_LOCAL_VIDEO"] = "true"
        for kind in ("image", "video", "transcript"):
            set_policy(
                self.sid,
                kind,
                Retention(storage_allowed=True, retention_days=30, basis="fixture"),
                self.actor,
            )
        with TemporaryDirectory() as tmp:
            raw = render(
                Path(tmp) / "local.mp4", audio="sine=frequency=330", subs=True
            ).read_bytes()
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
        with (
            patch("app.evidence_ocr.recognize_png", return_value=[]),
            patch.object(evidence_worker, "local_ocr", side_effect=ocr_result),
            patch("app.video_probe.object_store.client") as client,
            patch("app.video_audio._recognize", return_value="利润增长三成"),
            patch.object(
                video_pipeline,
                "inspect_png",
                return_value={
                    "no_text": False,
                    "chart_candidate": True,
                    "lines": [
                        {
                            "kind": "screen_text",
                            "bbox": [0.1, 0.2, 0.3, 0.4],
                            "quality": "uncertain",
                            "text": "净资产450万元",
                        }
                    ],
                },
            ),
        ):
            client.return_value.get_object.side_effect = lambda **kw: {"Body": io.BytesIO(raw)}
            for target in ("images", "video"):
                plan = api.estimate(self.cid, 1, self.actor, target)
                request = api.EvidenceRequest(
                    operation_id=uuid4(), target=target, expected_plan_hash=plan["plan_hash"]
                )
                task = api.submit(self.cid, 1, request, self.actor, Response())
                self.assertTrue(evidence_worker.work_once(str(task["job_id"])))

    def test_ocr_asr_caption_screen_and_policy(self):
        self.allow_bot()
        self.prepare()
        with (
            patch("app.video_probe.object_store.client") as archive,
            patch.object(evidence_worker, "work_once") as work,
        ):
            (image,) = self.bot("-3.8%")
            self.assertEqual(image["kind"], "image")
            self.assertIn("bbox", image["location"])
            self.assertEqual(image["location"]["page_no"], 1)
            (speech,) = self.bot("利润增长")
            self.assertEqual(speech["kind"], "speech")
            self.assertEqual(speech["location"]["start_ms"], 0)
            self.assertGreater(speech["location"]["end_ms"], 0)
            screen = self.bot("净资产")[0]
            self.assertEqual(screen["kind"], "screen_text")
            self.assertEqual(screen["quality"], "uncertain")
            captions = self.bot("EPS")
            self.assertEqual([r["location"]["start_ms"] for r in captions], [100, 1500])
            for row in captions:
                self.assertEqual(row["quality"], "conflict")
            for row in [image, speech, screen, *captions]:
                self.assertEqual(resolve(self.actor, row), row)
                self.assertNotIn("analysis_id", json.dumps(row))
                self.assertIn("unverified_values", row["gaps"])
            set_policy(
                self.sid,
                "transcript",
                Retention(storage_allowed=False, basis="withdrawn"),
                self.actor,
            )
            self.assertEqual(self.bot("EPS"), [])
            self.unavailable(speech)
            self.unavailable(image)
            self.assertEqual(self.bot("营业收入")[0]["kind"], "paragraph")
            archive.assert_not_called()
            work.assert_not_called()
