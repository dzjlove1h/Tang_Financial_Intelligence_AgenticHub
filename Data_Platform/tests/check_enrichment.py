"""Run with model service ready using 'docker compose run ... migrate python -'."""

from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.security import HTTPAuthorizationCredentials

from app.auth import current_actor
from app.contents import read, search
from app.enrichment import enqueue, process_one, result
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
job = enqueue(article, 1, actor)
if job["processing_status"] == "queued":
    with patch("app.enrichment.analyze", side_effect=TimeoutError):
        assert process_one(job["id"])
    assert result(article, 1, actor)["processing_status"] == "failed"
    assert read(article, actor, 1)["body_text"] == body
job = enqueue(article, 1, actor, refresh=True)
assert process_one(job["id"])
report = result(article, 1, actor)
assert report["processing_status"] == "succeeded", report
assert report["input_content_version"] == 1 and report["summary"] and report["processed_at"]
assert read(article, actor, 1)["summary_status"] == "succeeded"
print(
    "PASS versioned local inference and independent retry",
    job["id"],
    report["model_name"],
    report["summary"],
)
