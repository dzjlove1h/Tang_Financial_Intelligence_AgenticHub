"""Run in the isolated data-platform acceptance environment using 'docker compose run ... migrate python -'."""

from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.auth import current_actor
from app.contents import read, search
from app.db import database
from app.enrichment import Analysis, CloudAnalysis, enqueue, process_one, result
from app.identity import provision
from app.ingestion import ManualSubmission, SyncInput, submit, sync
from app.providers import ManualInput
from app.sources import SourceInput, create_source
from app.storage import Retention, set_policy

token = provision(f"acceptance-{uuid4()}", "AI test", "member")
actor = current_actor(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
sid = UUID(
    create_source(SourceInput(platform="x", display_name="自有材料", scope="personal"), actor)["id"]
)
set_policy(sid, "body", Retention(storage_allowed=True, basis="自有测试文章"), actor)
set_policy(
    sid, "summary", Retention(storage_allowed=True, retention_days=7, basis="自有测试文章"), actor
)
body = "某公司公布季度业绩，收入从一百万元增加至一百二十万元。公司表示增长来自国内订单，下一季度计划增加研发投入。"
doc = ManualInput(
    platform="x",
    source_ref=str(sid),
    title="企业季度经营简报",
    body_text=body,
    retention_basis="自有测试材料",
)
submit(sid, ManualSubmission(operation_id=uuid4(), document=doc), actor)
sync(sid, SyncInput(operation_id=uuid4()), actor)
article = UUID(search(actor, limit=5)["items"][0]["id"])
assert result(article, 1, actor)["can_generate"] is False
try:
    enqueue(article, 1, actor)
except HTTPException as error:
    assert error.status_code == 404
else:
    raise AssertionError("Content without DeepSeek permission could be queued")
set_policy(
    sid,
    "summary",
    Retention(storage_allowed=True, deepseek_summary_allowed=True, basis="同意用 DeepSeek 摘要"),
    actor,
)
with database() as cursor:
    cursor.execute(
        "SELECT count(*) AS exported FROM data.retention_policies WHERE source_id=%s AND export_allowed",
        (str(sid),),
    )
    assert cursor.fetchone()["exported"] == 0
job = enqueue(article, 1, actor)
with patch("app.enrichment.analyze_deepseek", side_effect=HTTPException(402)):
    assert process_one(job["id"])
assert result(article, 1, actor)["processing_status"] == "failed"
assert read(article, actor, 1)["body_text"] == body
job = enqueue(article, 1, actor, refresh=True)
summary = Analysis(summary=body, keywords=[], category="其他", tags=[], entities=[], viewpoints=[])
with patch(
    "app.enrichment.analyze_deepseek", return_value=CloudAnalysis(summary, "synthetic", 100)
):
    assert process_one(job["id"])
report = result(article, 1, actor)
assert report["processing_status"] == "succeeded", report
assert report["input_content_version"] == 1 and report["summary"] and report["processed_at"]
assert report["model_name"] == "deepseek-flash"
assert read(article, actor, 1)["summary_status"] == "succeeded"
set_policy(
    sid,
    "summary",
    Retention(storage_allowed=True, deepseek_summary_allowed=False, basis="撤销 DeepSeek 授权"),
    actor,
)
assert result(article, 1, actor)["summary"] is None
print(
    "PASS DeepSeek-only summary authorization, model routing and retry",
    job["id"],
    report["model_name"],
    report["summary"],
)
