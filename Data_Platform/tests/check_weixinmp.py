"""Incremental adapter and PostgreSQL/RustFS checks for the Windows exporter."""

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import object_store
from app.db import database
from app.media_archive import object_hash
from scripts.persist_wechat_history import persist
from scripts.persist_weixinmp import ingest
from scripts.weixinmp_adapter import observation

ACCOUNT = "集成测试公众号"
PAYLOAD = {
    "account": ACCOUNT,
    "accountId": "gh_test_weixinmp",
    "title": "测试文章",
    "url": "https://mp.weixin.qq.com/s/TestEntry?scene=1",
    "publishedAt": "2026年12月9日 15:35",
    "text": "测试正文",
}


class AdapterTest(unittest.TestCase):
    def test_normalization(self):
        result = observation(PAYLOAD, ACCOUNT, PAYLOAD["accountId"])
        self.assertEqual(result["article_url"], "https://mp.weixin.qq.com/s/TestEntry")
        self.assertEqual(result["published_at"], "2026-12-09T07:35:00+00:00")
        day = observation({**PAYLOAD, "publishedAt": "2026-12-09", "text": None}, ACCOUNT, None)
        self.assertEqual((day["published_precision"], day["public_text"]), ("day", ""))
        self.assertEqual(day["media_status"], "not_provided")

    def test_identity_and_canonical_link_are_enforced(self):
        for changes in (
            {"account": "同名之外"},
            {"accountId": "gh_different"},
            {"url": None},
            {"url": "https://mp.weixin.qq.com.evil.test/s/Another"},
            {"url": "https://mp.weixin.qq.com/s?__biz=abc&mid=1&idx=1&idx=2"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                observation({**PAYLOAD, **changes}, ACCOUNT, PAYLOAD["accountId"])


@unittest.skipUnless(
    os.getenv("WEIXINMP_TEST_DATABASE") == "1", "requires isolated Compose database"
)
class PipelineTest(unittest.TestCase):
    def test_cli_archive_replay_and_existing_media(self):
        source_id, user, org, account = (str(uuid4()) for _ in range(4))
        payload = {**PAYLOAD, "accountId": "gh_" + account}
        with database() as cur:
            cur.execute("INSERT INTO identity.users(id,name) VALUES(%s,'fixture')", (user,))
            cur.execute("INSERT INTO identity.organizations(id,name) VALUES(%s,%s)", (org, org))
            cur.execute(
                "INSERT INTO identity.memberships VALUES(%s,%s,'admin',%s)", (org, user, user)
            )
            cur.execute(
                """INSERT INTO data.source_accounts(id,platform,candidate_key,display_name,external_account_id)
                   VALUES(%s,'wechat',%s,%s,%s)""",
                (account, account, ACCOUNT, payload["accountId"]),
            )
            cur.execute(
                """INSERT INTO data.sources(id,org_id,account_id,scope,created_by)
                   VALUES(%s,%s,%s,'organization',%s)""",
                (source_id, org, account, user),
            )
            cur.execute(
                "INSERT INTO data.source_subscriptions(org_id,user_id,source_id) VALUES(%s,%s,%s)",
                (org, user, source_id),
            )
            cur.execute(
                "INSERT INTO data.collection_configs(source_id,provider_id) VALUES(%s,'manual-wechat')",
                (source_id,),
            )
            for kind in ("body", "raw"):
                cur.execute(
                    """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,basis,changed_by)
                       VALUES(%s,%s,true,'fixture',%s)""",
                    (source_id, kind, user),
                )
        process = subprocess.run(
            [sys.executable, "-m", "scripts.persist_weixinmp", "ingest", source_id],
            input=json.dumps(payload, ensure_ascii=False).encode(),
            capture_output=True,
            check=True,
            env={**os.environ, "PGOPTIONS": "-c role=dp_app"},
        )
        first = json.loads(process.stdout)
        self.assertEqual(first["new_versions"], 1)
        self.assertEqual(first["ready"], {"raw": 1})
        with patch.dict(os.environ, {"PGOPTIONS": "-c role=dp_app"}):
            replay = ingest(source_id, payload)
            self.assertEqual(replay["new_versions"], 0)
            self.assertEqual(replay["run_id"], first["run_id"])
            existing = observation(
                {**payload, "url": "https://mp.weixin.qq.com/s/Existing"}, ACCOUNT, None
            )
            existing["assets"] = [
                {
                    "role": "player",
                    "kind": "video",
                    "url": "https://v.qq.com/play",
                    "marker": "player",
                    "downloadable": False,
                }
            ]
            persist(
                {"account": ACCOUNT, "articles": {"Existing": {"observations": {"rss": existing}}}},
                False,
                source_id=source_id,
            )
            skinny = ingest(source_id, {**payload, "url": existing["article_url"], "text": None})
            self.assertEqual(skinny["new_versions"], 0)
        with database() as cur:
            cur.execute(
                """SELECT c.body_text,c.version,o.object_key,o.sha256
                   FROM data.contents c JOIN data.content_objects o ON o.object_key=c.raw_object_key
                   WHERE c.source_id=%s AND c.external_content_id='TestEntry' AND o.status='ready'""",
                (source_id,),
            )
            row = cur.fetchone()
            self.assertEqual((row["body_text"], row["version"]), (payload["text"], 1))
            self.assertEqual(
                object_hash(object_store.client(), row["object_key"], object_store.BUCKET),
                row["sha256"],
            )
            cur.execute(
                """SELECT v.snapshot->'wechat_media' AS media,c.body_text FROM data.contents c
                   JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
                   WHERE c.source_id=%s AND c.external_content_id='Existing'""",
                (source_id,),
            )
            row = cur.fetchone()
            self.assertEqual(row["body_text"], payload["text"])
            self.assertEqual(row["media"], existing["assets"])
