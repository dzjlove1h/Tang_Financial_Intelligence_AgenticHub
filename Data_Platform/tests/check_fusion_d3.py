"""D3 isolation checks. Real transactions and synthetic balances only."""

import os
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException

from app import fusion_ledger as ledger
from app import fusion_store as store
from app.db import database
from app.fusion_engine import fuse, plan_hash, simulate
from app.fusion_inputs import material
from app.storage import Retention, set_policy
from tests import check_deepseek_summary as fixture


class FusionFixture(TestCase):
    def setUp(self):
        if os.getenv("DP_FUSION_TEST_ISOLATED") != "1" or os.getenv("PGHOST") != "db":
            raise RuntimeError("Use isolated check-fusion.ps1")
        self.doc = fixture.SummaryTest()
        self.doc.setUp()
        self.actor = self.doc.actor
        self.cid = self.doc.content
        self.sid = self.doc.source
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "PGUSER": "dp_app",
                    "DP_MM_MODE": "manual_allowlist",
                    "DP_MM_ALLOWLIST": f"{self.sid}/{self.cid}/1",
                },
            )
        )
        with database() as db:
            self.source = material(db, self.actor, self.cid, 1)
        self.output = fuse(self.source, simulate)

    def _expire_fixture_lease(self, task_id, lease):
        # A deliberately unfinished accounting case must not take the global worker slot
        # from the next test. Released, revoked or reassigned tasks stay untouched.
        with database() as db:
            db.execute(
                """UPDATE data.analysis_tasks SET lease_until=now()
                   WHERE id=%s AND lease_id=%s AND state='running' AND lease_until>now()""",
                (task_id, lease),
            )

    def running(self):
        with database() as db:
            job = store.new_job(
                db, self.source, self.actor, plan_hash(self.source), "generate", True
            )
            lease = str(uuid4())
            db.execute(
                """UPDATE data.analysis_tasks SET lease_id=%s,lease_until=now()+interval '5 min',
                       attempts=1,state='running' WHERE id=%s""",
                (lease, job["id"]),
            )
            self.addCleanup(self._expire_fixture_lease, job["id"], lease)
            return {**job, "attempts": 1, "lease_id": lease}


class Ledger(FusionFixture):
    def test_zero_budget_never_sends(self):
        job = self.running()
        self.assertEqual(ledger.quote(self.source)["cost_ceiling_cny"], "0.00")
        for key in ("ORG", "SOURCE", "ARTICLE"):
            with (
                patch.dict(os.environ, {"DP_MM_SIM_" + key: "0"}),
                self.assertRaises(HTTPException) as error,
                database() as db,
            ):
                ledger.reserve(db, job, {1: "extract"})
            self.assertEqual(error.exception.status_code, 429)
        with database() as db:
            self.assertEqual(ledger.receipt(db, job["id"])["counts"], {})

    def test_settlement_cached_tokens_and_replay(self):
        job = self.running()
        with database() as db:
            ledger.reserve(db, job, {1: "extract", 2: "synthesize"})
            uid = ledger.dispatch(db, job, 1)
            args = (uid, str(uuid4()), 100, 30, 11, 50, 20)
            ledger.settle(db, *args)
            ledger.settle(db, *args)
            self.assertFalse(ledger.release(db, job["id"], "rejected"))
            receipt = ledger.receipt(db, job["id"])
            self.assertEqual(Decimal(receipt["simulation_settled_cny"]), Decimal("0.000115"))
            self.assertEqual(receipt["counts"], {"settled": 1, "released": 1})
            with self.assertRaises(HTTPException):
                ledger.settle(db, uid, "different", 1, 0, 4)

    def test_unknown_charge_keeps_budget_and_prevents_publish(self):
        job = self.running()
        with database() as db:
            ledger.reserve(db, job, {1: "extract", 2: "synthesize"})
            uid = ledger.dispatch(db, job, 1)
            self.assertTrue(ledger.release(db, job["id"], "timeout"))
            self.assertEqual(
                Decimal(ledger.receipt(db, job["id"])["simulation_held_cny"]), ledger.HOLD
            )
            with self.assertRaises(HTTPException):
                store.publish(db, job, self.source, self.output)
            ledger.settle(db, uid, str(uuid4()), 1, 1, 2)
            self.assertEqual(Decimal(ledger.receipt(db, job["id"])["simulation_held_cny"]), 0)

    def test_revision_pointer_citations_and_old_lease(self):
        first = self.running()
        with database() as db:
            rid = store.publish(db, first, self.source, self.output)
            rev = store.revision(db, self.source)
            self.assertEqual(rid, rev["revision_id"])
            item = store.citations(db, self.source, rid, rev["claims"][0]["claim_id"], 0, 10)
            self.assertEqual(item["items"][0]["location"]["paragraph_id"], "p1")
            with self.assertRaises(HTTPException):
                store.citations(db, self.source, rid, "foreign", 0, 10)
        older = self.running()
        newer = self.running()
        with database() as db:
            for bad in (older, dict(newer, lease_id=str(uuid4()))):
                with self.assertRaises(HTTPException):
                    store.publish(db, bad, self.source, self.output)
            self.assertEqual(store.revision(db, self.source)["revision_id"], rid)
            latest = store.publish(db, newer, self.source, self.output)
            self.assertEqual(store.revision(db, self.source)["revision_id"], latest)
            self.assertEqual(store.revision(db, self.source, rid)["revision_id"], rid)
        self.assertEqual(self.doc.read()["processing_status"], "unprocessed")

    def test_revoke_deletes_sensitive_outputs_and_releases_holds(self):
        first = self.running()
        with database() as db:
            store.publish(db, first, self.source, self.output)
        second = self.running()
        with database() as db:
            ledger.reserve(db, second, {1: "extract", 2: "synthesize"})
            uid = ledger.dispatch(db, second, 1)
        set_policy(
            self.sid, "summary", Retention(storage_allowed=False, basis="withdrawal"), self.actor
        )
        with database() as db:
            self.assertIsNone(store.revision(db, self.source))
            db.execute("SELECT task_id,state FROM data.analysis_usage WHERE id=%s", (uid,))
            self.assertEqual(db.fetchone(), {"task_id": None, "state": "unknown_charge"})
