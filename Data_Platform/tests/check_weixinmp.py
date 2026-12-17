"""Incremental adapter and PostgreSQL/RustFS checks for the Windows exporter."""

import base64
import json
import os
import subprocess
import sys
import unittest
from io import BytesIO
from unittest.mock import patch
from uuid import uuid4

from app import object_store
from app.db import database
from app.listen_preparation import queue_media_summary, queue_summary_speech, queue_transcripts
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
    def test_import_keeps_exact_wechat_name_and_never_restores_a_cancellation(self):
        from app.auth import Actor
        from app.source_imports import ImportFile, import_file
        from app.sources import act, list_sources
        from scripts.persist_weixinmp import describe

        user, org = str(uuid4()), str(uuid4())
        actor = Actor(org, user, "admin")
        with database() as cur:
            cur.execute("INSERT INTO identity.users(id,name) VALUES(%s,'fixture')", (user,))
            cur.execute("INSERT INTO identity.organizations(id,name) VALUES(%s,%s)", (org, org))
            cur.execute(
                "INSERT INTO identity.memberships VALUES(%s,%s,'admin',%s)", (org, user, user)
            )

        def upload(rows, mode="confirm"):
            data = json.dumps({"平台": {"微信公众号": {"账号": rows}}}).encode()
            doc = ImportFile(
                filename="fixture.json",
                scope="organization",
                base64_data=base64.b64encode(data).decode(),
            )
            return import_file(mode, doc, actor)["rows"]

        label, exact = "样本 咖啡馆", "样本咖啡館"
        row = {"公众号名称": label, "采集名称": exact}
        data = [row, {"公众号名称": exact}, {"公众号名称": "测试", "采集名称": " "}]
        self.assertEqual(
            [r["action"] for r in upload(data, "preview")], ["new", "duplicate", "invalid"]
        )
        self.assertEqual(list_sources(actor), [])
        rows = upload(data)
        self.assertEqual([r["action"] for r in rows], ["imported", "duplicate", "invalid"])
        sid = rows[0]["source_id"]
        with database() as cur:
            for kind in ("body", "raw"):
                cur.execute(
                    """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,basis,changed_by)
                       VALUES(%s,%s,true,'fixture',%s)""",
                    (sid, kind, user),
                )
        self.assertEqual(describe(sid)["account"], exact)
        act(sid, "unsubscribe", actor)
        self.assertEqual(upload(data)[0]["action"], "existing")
        self.assertEqual(upload([row])[0]["action"], "duplicate")
        self.assertEqual(upload([{"公众号名称": label}])[0]["action"], "duplicate")
        self.assertEqual(upload([{"公众号名称": exact}])[0]["action"], "duplicate")
        (source,) = list_sources(actor)
        self.assertEqual(source["display_name"], label)
        self.assertFalse(source["subscribed"])
        with self.assertRaisesRegex(ValueError, "active_followed_wechat_source_required"):
            describe(sid)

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
            for kind in ("body", "raw", "image", "video"):
                cur.execute(
                    """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,basis,changed_by)
                       VALUES(%s,%s,true,'fixture',%s)""",
                    (source_id, kind, user),
                )
        process = subprocess.run(
            [sys.executable, "-m", "scripts.persist_weixinmp", "ingest", source_id, "--no-detail"],
            input=json.dumps(payload, ensure_ascii=False).encode(),
            capture_output=True,
            check=True,
            env={**os.environ, "PGOPTIONS": "-c role=dp_app"},
        )
        first = json.loads(process.stdout)
        self.assertEqual(first["body_chars"], len(payload["text"]))
        self.assertEqual(first["export_body_chars"], first["body_chars"])
        self.assertEqual(first["image_references"], 0)
        self.assertEqual(first["new_versions"], 1)
        self.assertEqual(first["ready"], {"raw": 1})
        with patch.dict(os.environ, {"PGOPTIONS": "-c role=dp_app"}):
            replay = ingest(source_id, payload, resolve_detail=False)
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
            skinny = ingest(
                source_id,
                {**payload, "url": existing["article_url"], "text": None},
                resolve_detail=False,
            )
            self.assertEqual(skinny["new_versions"], 0)
            video_ref = "https://v.qq.com/iframe/player.html?vid=fixture"
            html = f"""<a id="js_name">{ACCOUNT}</a><div id="js_content">
                <p>原文正文</p><img data-src="https://mmbiz.qpic.cn/fixture.png">
                <video src="https://mpvideo.qpic.cn/fixture.mp4"></video>
                <iframe src="{video_ref}"></iframe></div>"""

            def media_response(request, timeout):
                data = (
                    b"\x89PNG\r\n\x1a\nfixture"
                    if request.full_url.endswith(".png")
                    else b"\x00\x00\x00\x18ftypmp42fixture"
                )
                response = BytesIO(data)
                response.status = 200
                response.headers = {"Content-Length": str(len(data))}
                return response

            with (
                patch("scripts.wechat_article_detail.INDEX.fetch", return_value=html),
                patch("app.media_archive.build_opener") as opener,
            ):
                opener.return_value.open.side_effect = media_response
                linked = ingest(
                    source_id,
                    {**payload, "url": "https://mp.weixin.qq.com/s/MediaFixture", "text": None},
                )
            self.assertEqual(linked["ready"], {"raw": 1, "image": 1, "video": 1})
            self.assertEqual(linked["media_references"], 3)
            self.assertEqual(linked["export_body_chars"], 0)
            self.assertEqual(linked["body_chars"], len("原文正文"))
            self.assertEqual(linked["image_references"], 1)
            with database() as cur:
                cur.execute(
                    """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,basis,changed_by,deepseek_summary_allowed)
                       VALUES(%s,'summary',true,'fixture',%s,true)""",
                    (source_id, user),
                )
            page = f"""<h1 id="activity-name">测试文章</h1>
                var msg_link = "https://mp.weixin.qq.com/s/RepairFixture";
                var user_name = "{payload["accountId"]}";
                var ct = "1796801700";
                <a id="js_name">{ACCOUNT}</a>
                <div id="js_content"><p>补录正文</p></div>"""
            repair = {
                **payload,
                "publishedAt": "2026-12-09",
                "url": "https://mp.weixin.qq.com/s/RepairFixture",
                "readingPage": page,
            }
            with self.assertRaisesRegex(ValueError, "verified_reading_page_required"):
                ingest(source_id, payload, repair=True)
            with self.assertRaisesRegex(ValueError, "article_title_mismatch"):
                ingest(source_id, {**repair, "title": "不匹配"}, repair=True)
            unchanged = ingest(source_id, {**payload, "readingPage": "<html>未核验</html>"})
            self.assertEqual(unchanged["detail_error"], "article_title_mismatch")
            self.assertEqual(unchanged["new_versions"], 0)
            self.assertEqual(ingest(source_id, repair, repair=True)["new_versions"], 1)
            self.assertEqual(ingest(source_id, repair, repair=True)["new_versions"], 0)
            with database() as cur:
                # Include an eligible, explicitly authorized article. Both automatic
                # submission paths must still respect the repair marker.
                queue_transcripts(cur)
                queue_media_summary(cur)
                queue_summary_speech(cur)
                cur.execute(
                    """SELECT v.reading_repair, candidate.digest, r.id
                       FROM data.contents c
                       JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
                       CROSS JOIN LATERAL data.summary_candidate(c.id,c.version) candidate
                       LEFT JOIN data.content_processing_runs r ON r.content_id=c.id AND r.input_content_version=c.version
                       WHERE c.source_id=%s AND c.external_content_id='RepairFixture'""",
                    (source_id,),
                )
                repaired = cur.fetchone()
                self.assertTrue(repaired["reading_repair"])
                self.assertTrue(repaired["digest"])
                self.assertIsNone(repaired["id"])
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
            cur.execute(
                """SELECT c.source_url,c.body_text,o.status,o.source_url AS asset_url,o.object_key,o.sha256
                   FROM data.contents c JOIN data.content_objects o ON o.content_id=c.id
                   WHERE c.source_id=%s AND c.external_content_id='MediaFixture'""",
                (source_id,),
            )
            objects = cur.fetchall()
            self.assertEqual({row["source_url"] for row in objects}, {linked["article_url"]})
            self.assertEqual({row["body_text"] for row in objects}, {"原文正文"})
            self.assertEqual(
                [row["asset_url"] for row in objects if row["status"] == "reference"], [video_ref]
            )
            for row in objects:
                if row["status"] == "ready":
                    self.assertEqual(
                        object_hash(object_store.client(), row["object_key"], object_store.BUCKET),
                        row["sha256"],
                    )
