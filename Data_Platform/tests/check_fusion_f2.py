"""F2: metadata-only audit and member-bound full-text retrieval against temporary PostgreSQL."""

import json
import os
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException, Response
from pydantic import ValidationError

from app import agent_tools as tools
from app import evidence_search as lookup
from app.db import database
from tests import check_fusion_d3 as base


def grant(actor, sid, purpose):
    return f"{actor.org_id}/{actor.user_id}/{sid}/{purpose}"


class Enabled(base.FusionFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DP_MM_EVIDENCE_TOOLS": "allowlist",
                    "DP_MM_EVIDENCE_GRANTS": grant(self.actor, self.sid, "search"),
                },
            )
        )

    def find(self, query="营业收入", **params):
        response = Response()
        result = tools.search_evidence(
            lookup.EvidenceSearch(query=query, **params), self.actor, response
        )
        self.assertIn("no-store", response.headers["cache-control"])
        return result["items"]


class Search(Enabled):
    def test_chinese_amount_and_provenance(self):
        (row,) = self.find("  营业收入  ", limit=1)
        self.assertEqual(self.find("120万元", content_id=self.cid, version=1), [row])
        self.assertEqual(row["evidence_id"], self.source.units[0]["id"])
        self.assertEqual(row["content_id"], str(self.cid))
        self.assertEqual(row["version"], 1)
        self.assertEqual(row["platform"], "x")
        self.assertEqual(row["quality"], "source")
        self.assertIn("120万元", row["excerpt"])
        self.assertEqual(row["location"]["paragraph_id"], "p1")
        self.assertEqual(self.find("不存在"), [])
        self.assertEqual(self.find(content_id=uuid4()), [])
        self.assertEqual(self.find(version=2), [])
        self.assertNotIn("object_key", json.dumps(row))
        self.assertEqual(self.doc.read()["processing_status"], "unprocessed")
        with database() as db:
            db.execute("SELECT id FROM data.analysis_tasks WHERE source_id=%s", (str(self.sid),))
            self.assertIsNone(db.fetchone())

    def test_fulltext_literal_and_payload_bounds(self):
        with database() as db:
            sample = self.source
            sample.units[0]["text"] = "Annual adjusted Revenue growth"
            ranked = lookup._rank(db, sample, lookup.EvidenceSearch(query="annual revenue"))
            self.assertEqual(ranked[0]["pos"], 0)
            self.assertGreater(ranked[0]["rank"], 0)
        for args in [
            {"query": " "},
            {"query": "x" * 121},
            {"query": "a\\b\x00c"},
            {"query": "q", "limit": True},
            {"query": "a", "purpose": "bot"},
            {"query": "a", "model": "anything"},
        ]:
            with self.assertRaises(ValidationError):
                lookup.EvidenceSearch(**args)
        self.assertEqual(self.find("%' OR TRUE --"), [])

    def test_switch_scope_and_audit(self):
        with (
            patch.dict(os.environ, {"DP_MM_EVIDENCE_TOOLS": "off"}),
            self.assertRaises(HTTPException) as denied,
        ):
            self.find()
        self.assertEqual(denied.exception.status_code, 403)
        for env in [
            {"DP_MM_EVIDENCE_GRANTS": ""},
            {"DP_MM_EVIDENCE_GRANTS": grant(self.actor, self.sid, "bot")},
            {"DP_MM_ALLOWLIST": "*"},
            {"DP_MM_ALLOWLIST": f"{uuid4()}/{self.cid}/1"},
        ]:
            with patch.dict(os.environ, env):
                self.assertEqual(self.find(), [])
        with database() as db:
            db.execute(
                "SELECT * FROM data.agent_tool_calls WHERE user_id=%s AND tool='search_evidence'",
                (self.actor.user_id,),
            )
            rows = db.fetchall()
            self.assertCountEqual([r["status"] for r in rows], [403, 200, 200, 200, 200])
            self.assertNotIn("营业收入", str(rows))

    def test_recheck_before_return(self):
        original = lookup._rank

        def change(*args):
            rows = original(*args)
            os.environ["DP_MM_EVIDENCE_GRANTS"] = ""
            return rows

        with patch.object(lookup, "_rank", change):
            self.assertEqual(self.find(), [])

    def test_legacy_tools_remain_available_when_off(self):
        with patch.dict(os.environ, {"DP_MM_EVIDENCE_TOOLS": "off"}):
            (row,) = tools.search_contents(tools.SearchRequest(query="营业收入"), self.actor)[
                "items"
            ]
            self.assertEqual(str(row["id"]), str(self.cid))
            doc = tools.get_content(
                tools.ContentRequest(content_id=self.cid, version=1), self.actor
            )
            self.assertEqual(doc["citations"][0]["paragraph_id"], "p1")
            self.assertTrue(tools.index_health(self.actor)["ready"])
