"""G4. Verify reuse and invalidation on the real isolated PostgreSQL constraints."""

import os
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app import manual_evidence as evidence
from app import manual_image
from app.ai_media import ImageRef, get_asset
from app.db import database
from app.evidence_store import save_manifest
from app.manual_call import send
from app.storage import Retention, set_policy
from tests.check_deepseek_summary import sample_image
from tests.check_g2 import item, page
from tests.manual_samples import allow, archive, prepare


class CacheTest(TestCase):
    def setUp(self):
        prepare(self)
        self.image = ImageRef(**self.ref)
        self.send.return_value = page(item("营业收入 | 120万元"), item("另一列 | [不清]"))
        os.environ["DP_MM_ALLOWLIST"] += f",{self.case.source}/{self.case.content}/2"

    def scope(self, db, version=1):
        return evidence.capture(db, self.case.actor, self.case.content, version, write=True)

    def save(self):
        with database() as db:
            scope = self.scope(db)
            mid = save_manifest(db, scope.manifest)
            asset = get_asset(db, scope.manifest, self.image)
        result = manual_image.analyze(asset, send)
        with database() as db:
            scope = self.scope(db)
            first = evidence.store(db, scope, mid, self.image, result)
            self.assertEqual(evidence.store(db, scope, mid, self.image, result), first)
            return first

    def test_version_reuses_one_file_and_preserves_every_page(self):
        first = self.save()
        with database() as db:
            db.execute(
                """INSERT INTO data.content_versions(content_id,version,input_id,snapshot,content_hash)
                   SELECT content_id,2,input_id,snapshot||'{"body_text":"仅改正文"}'::jsonb,repeat('a',64)
                   FROM data.content_versions WHERE content_id=%s AND version=1""",
                (str(self.case.content),),
            )
            db.execute(
                """INSERT INTO data.content_objects(content_id,version,kind,object_key,sha256,media_type,status)
                 SELECT content_id,2,kind,object_key||gen_random_uuid()::text,sha256,media_type,status FROM data.content_objects
                 CROSS JOIN generate_series(1,2) WHERE id=%s""",
                (self.ref["object_id"],),
            )
            scope = self.scope(db, 2)
            found = evidence.hits(db, scope)
            self.assertEqual(str(found[self.image.sha256]["id"]), first)
            mid = save_manifest(db, scope.manifest)
            evidence.attach(db, scope, mid, found)
            data = evidence.collect(db, scope)
            self.assertEqual(data.units[0]["text"], "仅改正文")
            self.assertEqual([u["location"]["page_no"] for u in data.units[1:]], [1, 1, 2, 2])
            self.assertEqual(data.coverage["state"], "partial")
            self.assertEqual(data.coverage["visual_semantics"], "image")
            self.assertEqual(data.units[1]["location"]["evidence_type"], "table_row")
            db.execute(
                "SELECT count(*) AS n FROM data.analysis_bindings WHERE analysis_id=%s AND use_kind='image_vision'",
                (first,),
            )
            self.assertEqual(db.fetchone()["n"], 3)
        self.send.assert_called_once()

    def test_recipe_changed_object_and_expiry(self):
        aid = self.save()
        with database() as db:
            scope = self.scope(db)
            with patch.dict(os.environ, {"DP_MM_IMAGE_REVISION": "changed"}):
                self.assertFalse(evidence.hits(db, scope))
            db.execute(
                "UPDATE data.analysis_manifests SET expires_at=now() WHERE source_id=%s",
                (str(self.case.source),),
            )
            self.assertFalse(evidence.hits(db, scope))
            db.execute(
                "UPDATE data.content_objects SET sha256=repeat('b',64) WHERE id=%s",
                (self.ref["object_id"],),
            )
            self.assertFalse(evidence.hits(db, self.scope(db)))
            db.execute("SELECT 1 FROM data.media_analyses WHERE id=%s", (aid,))
            self.assertIsNone(db.fetchone())

    def test_denied_external_video_and_invalidated_cache(self):
        aid = self.save()
        allow(self.case, "image", False)
        allow(self.case, "video", False)
        with database() as db:
            db.execute("SELECT 1 FROM data.media_analyses WHERE id=%s", (aid,))
            self.assertIsNone(db.fetchone())
            scope = self.scope(db)
            self.assertFalse(scope.allow_native)
            self.assertFalse(scope.allow_images)
            self.assertEqual(evidence.collect(db, scope).coverage["state"], "partial")
        set_policy(
            self.case.source,
            "summary",
            Retention(
                storage_allowed=True,
                export_allowed=False,
                deepseek_summary_allowed=True,
                basis="专用于摘要",
            ),
            self.case.actor,
        )
        with database() as db:
            scope = self.scope(db)
            self.assertTrue(scope.allow_images)
            self.assertFalse(scope.allow_native)
        set_policy(
            self.case.source,
            "summary",
            Retention(
                storage_allowed=True,
                export_allowed=False,
                deepseek_summary_allowed=False,
                basis="已撤销",
            ),
            self.case.actor,
        )
        with database() as db, self.assertRaises(HTTPException) as error:
            self.scope(db)
        self.assertEqual(error.exception.status_code, 403)

    def test_different_source_never_reuses(self):
        self.save()
        os.environ["PGUSER"] = "postgres"  # Provision only. prepare switches back to dp_app.
        prepare(self, image=False)
        self.ref = archive(self.case, sample_image())
        with database() as db:
            self.assertFalse(evidence.hits(db, self.scope(db)))

    def test_cache_tamper_is_not_a_hit(self):
        aid = self.save()
        with database() as db:
            db.execute(
                "UPDATE data.analysis_segments SET text='非原结果' WHERE analysis_id=%s", (aid,)
            )
            with self.assertRaises(HTTPException):
                evidence.collect(db, self.scope(db))

    def test_empty_decorative_and_unreadable_have_distinct_coverage(self):
        self.send.return_value = page(material="non_content")
        self.save()
        with database() as db:
            data = evidence.collect(db, self.scope(db))
            self.assertEqual(data.coverage["state"], "complete")
            self.assertEqual(data.coverage["images"][0]["availability"], "excluded")
        with patch.dict(os.environ, {"DP_MM_IMAGE_REVISION": "new"}):
            self.send.return_value = page(material="unreadable")
            self.save()
            with database() as db:
                data = evidence.collect(db, self.scope(db))
                self.assertEqual(data.coverage["state"], "partial")
                self.assertEqual(data.coverage["gaps"][0]["reason"], "image_unreadable")
