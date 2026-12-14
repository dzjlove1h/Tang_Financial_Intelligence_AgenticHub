"""Incremental 020-A tests. Use an isolated fixture database, no workers or cloud."""

import hashlib
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException, Response

from app import enrichment, mobile_listen, speech
from app.analysis_config import AnalysisSettings
from app.db import database
from app.storage import Retention, set_policy
from tests import check_deepseek_summary as fixture


class SummaryAccess(TestCase):
    def test_scope_defaults_closed(self):
        source, content = uuid4(), uuid4()
        with patch.dict("os.environ", {"GLM_API_KEY": "fake-value"}, clear=True):
            settings = AnalysisSettings.from_env()
            self.assertFalse(settings.glm_enabled)
            self.assertFalse(settings.permits(source, content, 1))
            self.assertNotIn("fake-value", repr(settings))
        with patch.dict(
            "os.environ",
            {"DP_MM_MODE": "manual_allowlist", "DP_MM_ALLOWLIST": f"{source}/{content}/1"},
        ):
            settings = AnalysisSettings.from_env()
            self.assertTrue(settings.permits(source, content, 1))
            self.assertFalse(settings.permits(source, content, 2))
            self.assertFalse(settings.permits(uuid4(), content, 1))

    def test_preview_read_only_and_speech_pin(self):
        item = fixture.SummaryTest()
        item.setUp()
        key = item.content, item.version
        paths = [r.methods for r in mobile_listen.app.routes if r.path.endswith("/processing")]
        self.assertEqual(paths, [{"GET"}])
        with database() as db:
            db.execute(
                "SELECT count(*) AS n FROM data.retention_policies WHERE source_id=%s",
                (str(item.source),),
            )
            n = db.fetchone()["n"]
        mobile_listen.prepare_media(*key, item.actor)
        with self.assertRaises(HTTPException):
            mobile_listen.preview_speech(
                *key, speech.SpeechRequest(text_source="summary"), item.actor, Response()
            )
        with database() as db:
            db.execute(
                "SELECT count(*) AS n FROM data.retention_policies WHERE source_id=%s",
                (str(item.source),),
            )
            self.assertEqual(n, db.fetchone()["n"])
        self.assertEqual(item.read()["processing_status"], "unprocessed")
        job = enrichment.enqueue(*key, item.actor)
        with patch.object(enrichment, "analyze_deepseek", return_value=fixture.report("稿" * 271)):
            self.assertTrue(enrichment.process_one(job["id"]))
        text = item.read()["summary"]
        self.assertEqual(len(text), 271)
        set_policy(
            item.source, "audio", Retention(storage_allowed=True, basis="合成音频测试"), item.actor
        )
        req = speech.SpeechRequest(
            text_source="summary", format="with_intro", expected_summary_sha256="0" * 64
        )
        with self.assertRaises(HTTPException) as mismatch:
            mobile_listen.preview_speech(*key, req, item.actor, Response())
        self.assertEqual(mismatch.exception.status_code, 409)
        req.expected_summary_sha256 = hashlib.sha256(text.encode()).hexdigest()
        jobs = [mobile_listen.preview_speech(*key, req, item.actor, Response()) for _ in range(2)]
        self.assertEqual(jobs[0]["job_id"], jobs[1]["job_id"])
