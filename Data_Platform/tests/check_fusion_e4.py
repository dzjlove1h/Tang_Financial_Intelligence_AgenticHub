"""E4. Only the internal PG fixture and a synthetic Qwen-compatible loopback service."""

import asyncio
import hashlib
import io
import json
import os
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, HTTPException, Response

from app import evidence_api, speech
from app import fusion_store as store
from app import fusion_voice as voice
from app.db import database
from app.storage import Retention, set_policy
from tests import check_fusion_d3 as base


def provider(sent, deleted):
    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, data):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/tts/tasks":
                return self.send_error(404)
            sent.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.reply(json.dumps({"task_id": str(uuid4())}).encode())

        def do_GET(self):
            if self.path.endswith("/audio"):
                raw = io.BytesIO()
                with wave.open(raw, "wb") as stream:
                    stream.setnchannels(1)
                    stream.setsampwidth(2)
                    stream.setframerate(16000)
                    stream.writeframes(bytes(3200))
                self.reply(raw.getvalue())
            else:
                self.reply(b'{"status":"completed"}')

        def do_DELETE(self):
            deleted.append(self.path)
            self.reply(b"{}")

    return Mock


class Audio(base.FusionFixture):
    def setUp(self):
        super().setUp()
        self.sent, self.deleted = [], []
        server = ThreadingHTTPServer(("127.0.0.1", 0), provider(self.sent, self.deleted))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DP_MM_PREVIEW_TTS": "local_qwen",
                    "DP_TTS_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                },
            )
        )
        set_policy(self.sid, "audio", Retention(storage_allowed=True, basis="fixture"), self.actor)
        self.publish()
        self.addCleanup(voice._cache.clear)

    def publish(self):
        job = self.running()
        with database() as db:
            self.rid = UUID(store.publish(db, job, self.source, self.output))
        self.args = (self.cid, 1, self.rid)
        self.req = voice.PreviewSpeech(
            voice="Serena",
            expected_revision_id=self.rid,
            expected_summary_sha256=hashlib.sha256(self.output["summary"].encode()).hexdigest(),
        )

    def create(self, req=None):
        tasks = BackgroundTasks()
        row = voice.submit(*self.args, req or self.req, self.actor, tasks, Response())
        return row, tasks

    def read(self, row):
        return voice.play(*self.args, row["job_id"], self.actor)

    def test_qwen_mock_wav_same_input_coalesces_voice_change_misses(self):
        self.assertTrue(
            evidence_api.status(self.cid, 1, self.actor, "summary")["capabilities"][
                "preview_speech"
            ]
        )
        first, tasks = self.create()
        self.assertEqual(self.read(first).status_code, 202)
        self.assertEqual(self.create()[0]["job_id"], first["job_id"])
        asyncio.run(tasks())
        self.assertEqual(self.read(first).body[:4], b"RIFF")
        self.assertTrue(self.create()[0]["cached"])
        other, jobs = self.create(self.req.model_copy(update={"voice": "Vivian"}))
        asyncio.run(jobs())
        self.assertNotEqual(first["job_id"], other["job_id"])
        self.assertEqual(self.read(other).media_type, "audio/wav")
        self.assertEqual([r["speaker"] for r in self.sent], ["Serena", "Vivian"])
        self.assertEqual(len(self.deleted), 2)
        self.assertEqual(self.doc.read()["processing_status"], "unprocessed")
        with database() as db:
            db.execute("SELECT id FROM data.speech_assets WHERE content_id=%s", (str(self.cid),))
            self.assertIsNone(db.fetchone())

    def test_partial_leads_changed_script_and_stale_revision(self):
        first, tasks = self.create()
        asyncio.run(tasks())
        previous = self.args
        self.output["coverage_detail"]["state"] = "partial"
        self.output["summary"] = "第二次合成稿。"
        self.publish()
        with self.assertRaises(HTTPException) as stale:
            voice.play(*previous, first["job_id"], self.actor)
        self.assertEqual(stale.exception.status_code, 409)
        second, jobs = self.create()
        asyncio.run(jobs())
        self.read(second)
        text = self.sent[-1]["text"]
        self.assertLess(text.index("仅部分覆盖"), text.index("第二次合成稿"))
        self.assertNotIn(str(self.rid), text)
        self.assertEqual(len(self.sent), 2)

    def test_revocation_after_ready_or_before_dispatch(self):
        first, tasks = self.create()
        asyncio.run(tasks())
        self.read(first)
        _, other = self.create(self.req.model_copy(update={"voice": "Dylan"}))
        set_policy(self.sid, "audio", Retention(storage_allowed=False, basis="revoked"), self.actor)
        asyncio.run(other())
        with self.assertRaises(HTTPException) as denied:
            self.read(first)
        self.assertEqual(denied.exception.status_code, 403)
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(
            evidence_api.status(self.cid, 1, self.actor, "summary")["capabilities"][
                "preview_speech"
            ]
        )

    def test_pin_switch_url_and_legacy_defenses(self):
        for bad in ({"expected_revision_id": uuid4()}, {"expected_summary_sha256": "0" * 64}):
            with self.assertRaises(HTTPException) as err:
                self.create(self.req.model_copy(update=bad))
            self.assertEqual(err.exception.status_code, 409)
        for flag in (
            {"DP_MM_PREVIEW_TTS": "off"},
            {"DP_MM_FUSION": "off"},
            {"DP_TTS_BASE_URL": "https://invalid.example:8008"},
        ):
            with patch.dict(os.environ, flag), self.assertRaises(HTTPException) as err:
                self.create()
            self.assertEqual(err.exception.status_code, 503)
        with self.assertRaises(HTTPException) as err:
            speech.request_speech(
                self.cid,
                1,
                speech.SpeechRequest(text_source="summary", expected_revision_id=self.rid),
                self.actor,
                Response(),
            )
        self.assertEqual(err.exception.status_code, 409)
        self.assertFalse(self.sent)

    def test_wrong_member_expiry_and_model_switch(self):
        row, tasks = self.create()
        asyncio.run(tasks())
        with self.assertRaises(HTTPException) as err:
            voice.play(
                *self.args, row["job_id"], voice.Actor(self.actor.org_id, str(uuid4()), "member")
            )
        self.assertEqual(err.exception.status_code, 404)
        with patch.object(voice, "TTL", 0), self.assertRaises(HTTPException):
            self.read(row)
        with database() as db:
            db.execute(
                """INSERT INTO data.speech_model_settings(org_id,enabled)
                  VALUES(%s,false) ON CONFLICT(org_id) DO UPDATE SET enabled=false""",
                (self.actor.org_id,),
            )
        with self.assertRaises(HTTPException):
            self.create()

    def test_main_application_routes_and_no_provider_fallback(self):
        from app.main import app

        paths = app.openapi()["paths"]
        base_path = (
            "/v2/contents/{content_id}/versions/{version}/analysis/revisions/{revision_id}/speech"
        )
        self.assertEqual(set(paths[base_path]), {"post"})
        self.assertEqual(set(paths[base_path + "/{job_id}"]), {"get"})
        with patch.object(voice.qwen_tts, "render", side_effect=OSError("mock transport failure")):
            job, tasks = self.create()
            asyncio.run(tasks())
            with self.assertRaises(HTTPException) as err:
                self.read(job)
            self.assertEqual(err.exception.status_code, 503)
            self.assertFalse(self.sent)
