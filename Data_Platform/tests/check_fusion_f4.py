"""F4: release drills against the API with synthetic members, sources and speech."""

import asyncio
import json
import os
import socket
import threading
import time
from http.client import HTTPConnection
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import uvicorn
from fastapi import HTTPException, Request, Response

from app import agent_tools as tools
from app import evidence_api
from app.auth import current_actor
from app.contents import read
from app.db import database
from app.evidence_search import EvidenceSearch
from app.main import app
from app.sources import act
from tests import check_deepseek_summary as fixture
from tests import check_fusion_e4 as audio
from tests import check_fusion_f2 as base
from tests import check_fusion_f3 as bot


class Release(TestCase):
    def setUp(self):
        if os.getenv("DP_FUSION_TEST_ISOLATED") != "1" or os.getenv("PGHOST") != "db":
            raise RuntimeError("Use check-fusion.ps1 -Stage F4")
        org = f"synthetic-{uuid4()}"
        original = fixture.provision
        self.tokens = []

        def issue(group, name, role):
            token = original(org if len(self.tokens) < 2 else group, name, role)
            self.tokens.append(token)
            return token

        self.docs = []
        with patch.object(fixture, "provision", issue):
            for _ in range(3):
                doc = fixture.SummaryTest()
                doc.setUp()
                self.docs.append(doc)
        self.assertEqual(self.docs[0].actor.org_id, self.docs[1].actor.org_id)
        self.assertNotEqual(self.docs[0].actor.org_id, self.docs[2].actor.org_id)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "PGUSER": "dp_app",
                    "DP_MM_MODE": "manual_allowlist",
                    "DP_MM_ALLOWLIST": ",".join(f"{d.source}/{d.content}/1" for d in self.docs),
                    "DP_MM_EVIDENCE_TOOLS": "allowlist",
                    "DP_MM_EVIDENCE_GRANTS": ",".join(
                        base.grant(d.actor, s.source, p)
                        for d in self.docs
                        for s in self.docs
                        for p in ("search", "bot")
                    ),
                },
            )
        )

    def start_server(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()

        def stop():
            server.should_exit = True
            thread.join(5)

        self.addCleanup(stop)
        for _ in range(100):
            if server.started:
                return
            time.sleep(0.05)
        self.fail("API not ready")

    def call(self, index, route, body, status=200):
        headers = {"Content-Type": "application/json"}
        if index is not None:
            headers["Authorization"] = "Bearer " + self.tokens[index]
        client = HTTPConnection("127.0.0.1", self.port, timeout=12)
        try:
            client.request("POST", "/v1/tools/" + route, json.dumps(body), headers)
            result = client.getresponse()
            self.assertEqual(result.status, status)
            self.assertIn("no-store", result.getheader("Cache-Control"))
            return json.loads(result.read())
        finally:
            client.close()

    def test_member_isolation_http_and_revocation(self):
        self.start_server()
        body = {"query": "营业收入"}
        self.call(None, "search_evidence", body, 401)

        def shared_preview(request: Request):
            request.state.actor_kind = "local"
            return self.docs[0].actor

        with patch.dict(app.dependency_overrides, {current_actor: shared_preview}):
            self.call(None, "search_evidence", body, 403)
            self.call(None, "search_bot_evidence", body, 403)
        self.call(0, "search_evidence", body | {"user_id": self.docs[1].actor.user_id}, 422)
        rows = []
        for i, doc in enumerate(self.docs):
            (row,) = self.call(i, "search_evidence", body)["items"]
            self.assertEqual(row["content_id"], str(doc.content))
            self.assertEqual(self.call(i, "search_bot_evidence", body)["items"], [row])
            ref = bot.reference(row).model_dump(mode="json")
            self.assertEqual(self.call(i, "get_evidence", ref), row)
            rows.append(ref)
        for i in (1, 2):
            self.assertEqual(
                self.call(i, "search_evidence", body | {"content_id": rows[0]["content_id"]})[
                    "items"
                ],
                [],
            )
            denied = self.call(i, "get_evidence", rows[0], 404)
            self.assertNotIn("营业收入", str(denied))
            with database() as db:
                db.execute(
                    "SELECT status FROM data.agent_tool_calls WHERE id=%s AND user_id=%s",
                    (denied["request_id"], self.docs[i].actor.user_id),
                )
                self.assertEqual(db.fetchone()["status"], 404)
        with patch.dict(os.environ, {"PGUSER": "postgres"}), database() as db:
            db.execute(
                "UPDATE identity.memberships SET status='disabled' WHERE user_id=%s",
                (self.docs[0].actor.user_id,),
            )
        self.call(0, "get_evidence", rows[0], 401)
        self.assertTrue(self.call(1, "search_evidence", body)["items"])

    def test_shared_article_distinct_grants_and_rollback(self):
        self.start_server()
        first, second, outsider = self.docs
        with patch.dict(os.environ, {"PGUSER": "postgres"}), database() as db:
            db.execute(
                "UPDATE data.sources SET scope='organization', owner_id=NULL WHERE id=%s",
                (str(first.source),),
            )
        body = {"query": "营业收入", "content_id": str(first.content), "version": 1}
        for member in (first, second):
            self.assertEqual(read(first.content, member.actor, 1)["body_text"], fixture.BODY)
        grants = [
            base.grant(first.actor, first.source, "bot"),
            base.grant(second.actor, first.source, "search"),
            base.grant(outsider.actor, first.source, "search"),
        ]
        os.environ["DP_MM_EVIDENCE_GRANTS"] = ",".join(grants)
        self.assertEqual(self.call(0, "search_evidence", body)["items"], [])
        self.assertEqual(self.call(1, "search_bot_evidence", body)["items"], [])
        self.assertEqual(self.call(2, "search_evidence", body)["items"], [])
        (row,) = self.call(0, "search_bot_evidence", body)["items"]
        self.assertEqual(self.call(1, "search_evidence", body)["items"], [row])
        ref = bot.reference(row).model_dump(mode="json")
        self.call(1, "get_evidence", ref, 404)
        self.assertEqual(self.call(0, "get_evidence", ref), row)
        os.environ["DP_MM_EVIDENCE_GRANTS"] = grants[1]
        self.call(0, "get_evidence", ref, 404)
        self.assertEqual(self.call(1, "search_evidence", body)["items"], [row])
        os.environ["DP_MM_EVIDENCE_TOOLS"] = "off"
        self.call(1, "search_evidence", body, 403)
        self.assertEqual(read(first.content, second.actor, 1)["body_text"], fixture.BODY)

    def test_rollout_off_and_reopen_history(self):
        doc = self.docs[0]
        with database() as db:
            db.execute(
                """INSERT INTO data.content_versions(content_id,version,input_id,snapshot,content_hash)
                  SELECT content_id,2,input_id,snapshot||'{"body_text":"新版本"}'::jsonb,repeat('f',64)
                  FROM data.content_versions WHERE content_id=%s AND version=1""",
                (str(doc.content),),
            )
            db.execute(
                "UPDATE data.contents SET version=2,body_text='新版本',content_hash=repeat('f',64) WHERE id=%s",
                (str(doc.content),),
            )
        original = read(doc.content, doc.actor, 1)
        self.assertEqual(read(doc.content, doc.actor)["version"], 2)

        def find():
            return tools.search_evidence(EvidenceSearch(query="营业收入"), doc.actor, Response())[
                "items"
            ]

        (row,) = find()
        self.assertEqual(row["version"], 1)
        with patch.dict(os.environ, {"DP_MM_EVIDENCE_TOOLS": "off"}):
            for fn in (find, lambda: bot.resolve(doc.actor, row)):
                with self.assertRaises(HTTPException) as exc:
                    fn()
                self.assertEqual(exc.exception.status_code, 403)
            self.assertEqual(read(doc.content, doc.actor, 1), original)
            self.assertEqual(read(doc.content, doc.actor)["body_text"], "新版本")
        self.assertEqual(find(), [row])
        with database() as db:
            db.execute(
                "SELECT count(*) n FROM data.analysis_tasks WHERE source_id=%s", (str(doc.source),)
            )
            self.assertEqual(db.fetchone()["n"], 0)


class Unlink(audio.Audio):
    def test_approved_unlink_invalidates_all_read_paths(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DP_MM_EVIDENCE_TOOLS": "allowlist",
                    "DP_MM_EVIDENCE_GRANTS": ",".join(
                        base.grant(self.actor, self.sid, p) for p in ("search", "bot")
                    ),
                },
            )
        )

        def find():
            return tools.search_evidence(EvidenceSearch(query="营业收入"), self.actor, Response())[
                "items"
            ]

        def legacy():
            return tools.search_contents(tools.SearchRequest(query="营业收入"), self.actor)["items"]

        def preview():
            return evidence_api.status(self.cid, 1, self.actor, "summary")["published"]

        first, tasks = self.create()
        asyncio.run(tasks())
        self.assertEqual(self.read(first).body[:4], b"RIFF")
        self.assertEqual(act(self.sid, "request-delete", self.actor)["status"], "review_requested")
        (row,) = find()
        self.assertEqual(bot.resolve(self.actor, row), row)
        self.assertTrue(legacy())
        claim = preview()["claims"][0]["claim_id"]

        def citations():
            return evidence_api.citations(self.cid, 1, self.rid, self.actor, claim)

        self.assertTrue(citations()["items"])
        with patch.dict(os.environ, {"DP_MM_EVIDENCE_TOOLS": "off"}):
            self.assertEqual(preview()["revision_id"], str(self.rid))
            self.assertEqual(self.read(first).body[:4], b"RIFF")
            self.assertEqual(len(self.sent), 1)
        # Simulate the post-review source/content unlink inside this disposable database.
        with patch.dict(os.environ, {"PGUSER": "postgres"}), database() as db:
            db.execute(
                "DELETE FROM data.source_contents WHERE source_id=%s AND content_id=%s",
                (str(self.sid), str(self.cid)),
            )
            self.assertEqual(db.rowcount, 1)
        self.assertEqual(find(), [])
        self.assertEqual(legacy(), [])
        for fn in (
            lambda: bot.resolve(self.actor, row),
            lambda: read(self.cid, self.actor, 1),
            preview,
            citations,
            self.doc.read,
            lambda: self.read(first),
        ):
            with self.assertRaises(HTTPException) as denied:
                fn()
            self.assertEqual(denied.exception.status_code, 404)
        self.assertEqual(len(self.sent), 1)
        with database() as db:
            for table in ("analysis_manifests", "summary_publications", "summary_revisions"):
                db.execute(f"SELECT 1 FROM data.{table} WHERE content_id=%s", (str(self.cid),))
                self.assertIsNone(db.fetchone())
