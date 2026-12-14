"""Exercise versioned DeepSeek summaries against an isolated database."""

import base64
import json
import os
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.auth import current_actor
from app.contents import search
from app.db import database
from app.enrichment import (
    Analysis,
    CloudAnalysis,
    SummaryRequest,
    analyze_deepseek,
    enqueue,
    process_one,
    result,
)
from app.identity import provision
from app.ingestion import ManualSubmission, SyncInput, submit, sync
from app.providers import ManualInput
from app.sources import SourceInput, create_source
from app.storage import Asset, Retention, put_object, set_policy

BODY = "测试甲公司在第三季度公布营业收入120万元，同比增长20%。公司表示增长来自国内订单。"


def actor():
    token = provision(f"summary-test-{uuid4()}", "Synthetic summary", "member")
    return current_actor(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))


def report(text: str) -> CloudAnalysis:
    return CloudAnalysis(
        Analysis(summary=text, category="其他", keywords=[], tags=[], entities=[], viewpoints=[]),
        "synthetic-provider-id",
        10,
    )


def sample_image() -> bytes:
    return (Path(__file__).parent / "fixtures" / "summary-chart.png").read_bytes()


class SummaryTest(TestCase):
    def setUp(self) -> None:
        self.actor = actor()
        self.source = UUID(
            create_source(
                SourceInput(platform="x", display_name="自有摘要测试", scope="personal"), self.actor
            )["id"]
        )
        for kind in ("body", "summary"):
            set_policy(
                self.source,
                kind,
                Retention(
                    storage_allowed=True, export_allowed=True, basis="自有合成验收数据可送 DeepSeek"
                ),
                self.actor,
            )
        document = ManualInput(
            platform="x",
            source_ref=str(self.source),
            title="经营数据测试",
            body_text=BODY,
            retention_basis="自有合成验收材料",
        )
        submit(self.source, ManualSubmission(operation_id=uuid4(), document=document), self.actor)
        sync(self.source, SyncInput(operation_id=uuid4()), self.actor)
        item = search(self.actor, limit=5)["items"][0]
        self.content = UUID(item["id"])
        self.version = item["version"]
        self.assertEqual(item["summary_status"], "unprocessed")

    def read(self):
        return result(self.content, self.version, self.actor)

    def test_overlong_flash_summary_ends_at_a_complete_sentence(self):
        sentence = "公司第三季度营收120万元，增长来自国内订单。"
        content = report(BODY).analysis.model_dump()
        content["summary"] = sentence * 20
        response = {
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}]
        }
        with patch("app.enrichment.request_deepseek", return_value=response):
            summary = analyze_deepseek(BODY).analysis.summary
        self.assertLessEqual(len(summary), 300)
        self.assertEqual(summary, sentence * (300 // len(sentence)))

    def test_text_manual_enqueue_and_publish(self):
        operation = enqueue(self.content, self.version, self.actor)
        self.assertEqual(operation, enqueue(self.content, self.version, self.actor))
        if os.getenv("SUMMARY_TEST_LIVE") == "1":
            self.assertTrue(process_one(operation["id"]))
        else:
            with patch("app.enrichment.analyze_deepseek", return_value=report(BODY)) as provider:
                self.assertTrue(process_one(operation["id"]))
                self.assertIn(BODY, provider.call_args.args[0])
        reading = self.read()
        self.assertEqual(reading["model_name"], "deepseek-flash", reading)
        self.assertIn("120万元", reading["summary"].replace(" ", ""))
        self.assertEqual(
            search(self.actor, limit=5)["items"][0]["summary_preview"], reading["summary"]
        )

    def test_refresh_preserves_publication_and_is_idempotent(self):
        first = enqueue(self.content, self.version, self.actor)
        with patch("app.enrichment.analyze_deepseek", return_value=report("第一版摘要")):
            self.assertTrue(process_one(first["id"]))
        request = SummaryRequest(operation_id=uuid4())
        job = enqueue(self.content, self.version, self.actor, refresh=True, request=request)
        self.assertEqual(self.read()["summary"], "第一版摘要")
        self.assertEqual(self.read()["generation_status"], "queued")
        with database() as cursor:
            cursor.execute(
                "SELECT data.speech_text(%s,%s,'summary') AS text",
                (str(self.content), self.version),
            )
            self.assertEqual(cursor.fetchone()["text"], "第一版摘要")
        with patch(
            "app.enrichment.analyze_deepseek",
            side_effect=HTTPException(429, headers={"Retry-After": "45"}),
        ):
            self.assertTrue(process_one(job["id"]))
        self.assertFalse(process_one(job["id"]))
        self.assertEqual(self.read()["summary"], "第一版摘要")
        with database() as cursor:
            cursor.execute(
                "UPDATE data.content_processing_runs SET ready_at=now() WHERE id=%s", (job["id"],)
            )
        with patch("app.enrichment.analyze_deepseek", side_effect=HTTPException(402)):
            self.assertTrue(process_one(job["id"]))
        self.assertEqual(self.read()["generation_status"], "failed")
        self.assertEqual(self.read()["summary"], "第一版摘要")
        replay = enqueue(self.content, self.version, self.actor, refresh=True, request=request)
        self.assertEqual(replay["processing_status"], "failed")
        job = enqueue(
            self.content,
            self.version,
            self.actor,
            refresh=True,
            request=SummaryRequest(operation_id=uuid4()),
        )
        with patch("app.enrichment.analyze_deepseek", return_value=report("更新后摘要")):
            self.assertTrue(process_one(job["id"]))
        self.assertEqual(search(self.actor, limit=5)["items"][0]["summary_preview"], "更新后摘要")
        self.assertEqual(self.read()["summary"], "更新后摘要")
        with database() as cursor:
            cursor.execute(
                "SELECT data.speech_text(%s,%s,'summary') AS text",
                (str(self.content), self.version),
            )
            self.assertEqual(cursor.fetchone()["text"], "更新后摘要")

    def test_text_and_image_share_one_request(self):
        set_policy(
            self.source,
            "image",
            Retention(storage_allowed=True, export_allowed=True, basis="自有图文验收素材"),
            self.actor,
        )
        image = base64.b64encode(sample_image()).decode()
        asset = Asset(
            content_id=self.content,
            version=self.version,
            kind="image",
            media_type="image/png",
            data=image,
        )
        put_object(self.source, asset, self.actor)
        put_object(self.source, asset, self.actor)
        job = enqueue(self.content, self.version, self.actor)
        if os.getenv("SUMMARY_TEST_LIVE") == "1":
            self.assertTrue(process_one(job["id"]))
            self.assertIn("7842", self.read()["summary"].replace(",", ""))
        else:
            with patch(
                "app.enrichment.analyze_deepseek", return_value=report("正文和配图共同解读")
            ) as provider:
                self.assertTrue(process_one(job["id"]))
                provider.assert_called_once_with(BODY, (f"data:image/png;base64,{image}",))
        self.assertEqual(self.read()["coverage"], "complete")

    def test_visibility_and_export_revocation(self):
        job = enqueue(self.content, self.version, self.actor)
        with patch("app.enrichment.analyze_deepseek", return_value=report(BODY)):
            self.assertTrue(process_one(job["id"]))
        with self.assertRaises(HTTPException) as unauthorized:
            result(self.content, self.version, actor())
        self.assertEqual(unauthorized.exception.status_code, 404)
        set_policy(
            self.source,
            "summary",
            Retention(storage_allowed=True, export_allowed=False, basis="撤销云端处理"),
            self.actor,
        )
        self.assertIsNone(self.read()["summary"])
        self.assertIsNone(search(self.actor, limit=5)["items"][0]["summary_preview"])

    def test_flash_image_rejection_retries_the_readable_body(self):
        set_policy(
            self.source,
            "image",
            Retention(storage_allowed=True, export_allowed=True, basis="自有配图"),
            self.actor,
        )
        image = base64.b64encode(sample_image()).decode()
        put_object(
            self.source,
            Asset(
                content_id=self.content,
                version=self.version,
                kind="image",
                media_type="image/png",
                data=image,
            ),
            self.actor,
        )
        job = enqueue(self.content, self.version, self.actor)
        with patch(
            "app.enrichment.analyze_deepseek", side_effect=[HTTPException(400), report(BODY)]
        ) as provider:
            self.assertTrue(process_one(job["id"]))
            self.assertEqual(provider.call_count, 2)
            self.assertEqual(provider.call_args.args, (BODY,))
        self.assertEqual(self.read()["coverage"], "body_only")

    def test_image_only_article_can_be_summarized(self):
        set_policy(
            self.source,
            "image",
            Retention(storage_allowed=True, export_allowed=True, basis="自有纯图片验收素材"),
            self.actor,
        )
        document = ManualInput(
            platform="x",
            source_ref=str(self.source),
            title="纯图片测试",
            body_text="",
            source_url=f"https://example.org/{uuid4()}",
            retention_basis="自有合成验收材料",
        )
        submit(self.source, ManualSubmission(operation_id=uuid4(), document=document), self.actor)
        sync(self.source, SyncInput(operation_id=uuid4()), self.actor)
        content = UUID(
            next(
                item["id"]
                for item in search(self.actor, limit=5)["items"]
                if item["title"] == "纯图片测试"
            )
        )
        image = base64.b64encode(sample_image()).decode()
        put_object(
            self.source,
            Asset(content_id=content, version=1, kind="image", media_type="image/png", data=image),
            self.actor,
        )
        job = enqueue(content, 1, self.actor)
        if os.getenv("SUMMARY_TEST_LIVE") == "1":
            self.assertTrue(process_one(job["id"]))
        else:
            with patch(
                "app.enrichment.analyze_deepseek", return_value=report("图中收入为7842。")
            ) as provider:
                self.assertTrue(process_one(job["id"]))
                provider.assert_called_once_with("", (f"data:image/png;base64,{image}",))
        self.assertIn("7842", result(content, 1, self.actor)["summary"].replace(",", ""))

    def test_unreadable_image_uses_only_authorized_ocr(self):
        for kind in ("image", "transcript"):
            set_policy(
                self.source,
                kind,
                Retention(storage_allowed=True, export_allowed=True, basis="自有 OCR 回退素材"),
                self.actor,
            )
        invalid = base64.b64encode(
            b"an unavailable real image is simulated by corrupt bytes"
        ).decode()
        image = put_object(
            self.source,
            Asset(
                content_id=self.content,
                version=self.version,
                kind="image",
                media_type="image/png",
                data=invalid,
            ),
            self.actor,
        )
        with database() as cursor:
            cursor.execute(
                """INSERT INTO data.content_transcripts(object_id,model_name,input_content_version,
                            processing_status,transcript) VALUES (%s,'ocr-test',%s,'succeeded','画面收入为7842。')""",
                (image["id"], self.version),
            )
        job = enqueue(self.content, self.version, self.actor)
        with patch(
            "app.enrichment.analyze_deepseek", return_value=report("OCR 识别收入为7842。")
        ) as provider:
            self.assertTrue(process_one(job["id"]))
            self.assertIn("7842", provider.call_args.args[0])
            self.assertEqual(len(provider.call_args.args), 1)
        self.assertEqual(self.read()["summary"], "OCR 识别收入为7842。")
        set_policy(
            self.source,
            "transcript",
            Retention(storage_allowed=True, export_allowed=False, basis="撤销 OCR 云端处理"),
            self.actor,
        )
        self.assertIsNone(self.read()["summary"])


if __name__ == "__main__":
    main()
