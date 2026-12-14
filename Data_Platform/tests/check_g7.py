"""G7. Version-bound manual evidence, separate Bot/search grants and local Qwen preview."""

import asyncio
import os
import threading
from http.server import ThreadingHTTPServer
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, HTTPException, Request, Response

from app import evidence_search as search
from app import fusion_voice as voice
from app import manual_api as api
from app.auth import current_actor
from app.db import database
from app.main import app
from tests import check_ai_gateway as http
from tests import check_g6
from tests.check_fusion_e4 import provider
from tests.check_g2 import item, page
from tests.check_g5 import pick
from tests.manual_samples import allow


class Reading(TestCase):
    setUp = check_g6.Jobs.setUp
    finish_abandoned = check_g6.Jobs.finish_abandoned
    quote = check_g6.Jobs.quote
    launch = check_g6.Jobs.launch
    state = check_g6.Jobs.state
    body = check_g6.Jobs.body

    def publish(self):
        self.send.side_effect = [
            page(item("景气度订单指数120。")),
            pick((1, "key_metric"), (3, "key_metric")),
        ]
        self.launch()
        rev = self.state()["revision"]
        self.args = (self.cid, 1, UUID(rev["revision_id"]))
        return rev

    def test_citation_and_staleness(self):
        self.publish()
        found = api.citation(*self.args, 2, self.actor)
        self.assertEqual(found["items"][0]["excerpt"], "景气度订单指数120。")
        self.assertEqual(found["items"][0]["location"]["object_id"], self.ref["object_id"])
        self.assertNotIn("object_key", str(found))
        with self.assertRaises(HTTPException):
            api.citation(*self.args, 77, self.actor)
        with self.assertRaises(HTTPException):
            api.citation(self.cid, 1, uuid4(), 2, self.actor)
        allow(self.case, "image", False)
        with self.assertRaises(HTTPException):
            api.citation(*self.args, 2, self.actor)
        self.assertEqual(self.send.call_count, 2)

    def test_bot_and_search_grants_are_independent(self):
        self.publish()
        tag = f"{self.actor.org_id}/{self.actor.user_id}/{self.case.source}"
        request = search.EvidenceSearch(query="景气度", content_id=self.cid, version=1)
        with patch.dict(
            os.environ,
            {
                "DP_MM_EVIDENCE_TOOLS": "allowlist",
                "DP_MM_SEARCH_MANUAL": "true",
                "DP_MM_EVIDENCE_GRANTS": tag + "/search",
            },
        ):
            found = search.search_units(self.actor, request)["items"]
            self.assertEqual(found[0]["location"]["page_no"], 1)
            self.assertNotIn("object_id", str(found))
            self.assertFalse(search.search_units(self.actor, request, purpose="bot")["items"])
            ref = search.EvidenceReference(
                content_id=self.cid, version=1, evidence_id=found[0]["evidence_id"]
            )
            with self.assertRaises(HTTPException):
                search.resolve_unit(self.actor, ref)
            os.environ["DP_MM_EVIDENCE_GRANTS"] = tag + "/bot"
            self.assertEqual(search.resolve_unit(self.actor, ref)["excerpt"], found[0]["excerpt"])
            os.environ["DP_MM_SEARCH_MANUAL"] = "false"
            self.assertFalse(search.search_units(self.actor, request, purpose="bot")["items"])
        self.assertEqual(self.send.call_count, 2)

    def test_local_qwen_scope_no_official_asset_and_audio_revoke(self):
        sent, deleted = [], []
        server = ThreadingHTTPServer(("127.0.0.1", 0), provider(sent, deleted))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(voice._cache.clear)
        allow(self.case, "audio", False)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DP_MM_PREVIEW_TTS": "local_qwen",
                    "DP_MM_FUSION": "off",
                    "DP_TTS_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                },
            )
        )
        rev = self.publish()
        self.assertTrue(self.state()["speech_available"])
        req = voice.PreviewSpeech(
            expected_revision_id=self.args[2],
            expected_summary_sha256=rev["summary_sha256"],
            voice="Serena",
        )
        background = BackgroundTasks()
        with self.assertRaises(HTTPException):
            api.voice(
                *self.args,
                req.model_copy(update={"expected_summary_sha256": "0" * 64}),
                self.actor,
                background,
                Response(),
            )
        job = api.voice(*self.args, req, self.actor, background, Response())
        self.assertEqual(job["origin"], "manual")
        asyncio.run(background())
        self.assertIn("手动分析预览", str(sent))
        self.assertNotIn("模拟摘要", str(sent))
        self.assertEqual(len(deleted), 1)
        self.assertEqual(api.play(*self.args, job["job_id"], self.actor).media_type, "audio/wav")
        self.assertTrue(
            api.voice(*self.args, req, self.actor, BackgroundTasks(), Response())["cached"]
        )
        with self.assertRaises(HTTPException):
            voice.play(*self.args, job["job_id"], self.actor)
        with database() as db:
            db.execute("SELECT 1 FROM data.speech_assets WHERE content_id=%s", (str(self.cid),))
            self.assertIsNone(db.fetchone())
            db.execute(
                "UPDATE data.retention_policies SET storage_allowed=false WHERE source_id=%s AND kind='audio'",
                (str(self.case.source),),
            )
        with self.assertRaises(HTTPException):
            api.play(*self.args, job["job_id"], self.actor)
        self.assertEqual(self.send.call_count, 2)


class ExplicitAuth(TestCase):
    setUpClass = classmethod(http.ArticleChatTest.setUpClass.__func__)
    stop = classmethod(http.ArticleChatTest.stop.__func__)
    setUp = http.ArticleChatTest.setUp
    call = http.ArticleChatTest.call

    def test_implicit_local_identity_denied_before_input_or_provider(self):
        def local(request: Request):
            request.state.actor_kind = "local"
            return self.actor

        path = f"/v2/contents/{self.fixture.content}/versions/1/analysis/manual"
        with patch.dict(app.dependency_overrides, {current_actor: local}):
            for route, body in (
                (path, None),
                (path + "/estimate", {}),
                (path + "/jobs", {}),
                ("/v1/ai/media/completions", {}),
            ):
                result = self.call(route, 403, body, drop=("Cookie", "X-CSRF-Token"))
                self.assertEqual(result["detail"], "member_login_required")
        self.send.assert_not_called()
