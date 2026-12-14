"""E1 feed, using isolated synthetic versions only."""

import os
from unittest.mock import patch
from uuid import uuid4

from fastapi import Response

from app import contents, fusion_worker
from app import evidence_api as api
from app import fusion_jobs as jobs
from app.storage import Retention, set_policy
from tests import check_fusion_d3 as base


class Feed(base.FusionFixture):
    def row(self):
        return contents.search(self.actor, limit=1)["items"][0]

    def test_read_only_labels_never_replace_published_summary(self):
        self.assertNotIn("analysis_preview", self.row())
        self.assertIsNone(api.status(self.cid, 1, self.actor, "summary")["generation"])
        plan = api.estimate(self.cid, 1, self.actor, "summary")
        req = jobs.FusionRequest(
            action="generate", operation_id=uuid4(), expected_plan_hash=plan["plan_hash"]
        )
        job = api.submit(self.cid, 1, req, self.actor, Response())
        self.assertTrue(fusion_worker.work_once(job["job_id"]))
        row = self.row()
        self.assertIsNone(row["summary_preview"])
        self.assertEqual(
            row["analysis_preview"]["revision_id"],
            api.status(self.cid, 1, self.actor, "summary")["published"]["revision_id"],
        )
        for settings in ({"DP_MM_FUSION": "off"}, {"DP_MM_ALLOWLIST": ""}):
            with patch.dict(os.environ, settings):
                self.assertNotIn("analysis_preview", self.row())
        set_policy(self.sid, "summary", Retention(storage_allowed=False, basis="test"), self.actor)
        self.assertNotIn("analysis_preview", self.row())
