"""Run with the migration service in an isolated acceptance organization."""

from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.auth import current_actor
from app.db import database
from app.identity import provision
from app.ingestion import ManualSubmission, SyncInput, discover, submit, sync
from app.providers import ManualInput
from app.run_history import details, redrive
from app.sources import SourceInput, create_source

token = provision(f"acceptance-{uuid4()}", "Recovery test", "member")
actor = current_actor(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
source = UUID(
    create_source(SourceInput(platform="x", display_name="Recovery", scope="personal"), actor)["id"]
)


def wait_success(run_id):
    deadline = monotonic() + 25
    while monotonic() < deadline:
        report = details(source, UUID(run_id), actor)
        if report["status"] == "succeeded":
            return report
        sleep(0.3)
    raise AssertionError("Scheduled retry timed out")


def stage(label: str) -> None:
    document = ManualInput(
        platform="x",
        source_ref=str(source),
        external_content_id=label,
        body_text=label,
        retention_basis="Self-owned paging fixture",
    )
    submit(source, ManualSubmission(operation_id=uuid4(), document=document), actor)


stage("first")
stage("second")
with database() as cursor:
    cursor.execute("SELECT clock_timestamp() AS cutoff")
    cutoff = cursor.fetchone()["cutoff"]
stage("outside")
window = SyncInput(
    operation_id=uuid4(),
    page_size=1,
    range_start=datetime(2000, 1, 1, tzinfo=UTC),
    range_end=cutoff,
)


def interrupt_after_page(cursor, source, run, size):
    if run["cursor_id"]:
        raise TimeoutError("fixture after a committed page")
    return discover(cursor, source, run, size)


with patch("app.ingestion.discover", side_effect=interrupt_after_page):
    run = sync(source, window, actor)
assert run["status"] == "retrying" and run["retry_at"]
assert run["discovered_count"] == 1 and run["cursor_id"] and run["detail_count"] == 0
try:
    sync(source, SyncInput(operation_id=uuid4()), actor)
except HTTPException as error:
    assert error.status_code == 409
else:
    raise AssertionError("Concurrent run unexpectedly started")
resumed = wait_success(run["id"])
assert resumed["attempt"] == 2 and resumed["range_end"] == cutoff
assert resumed["discovered_count"] == resumed["detail_count"] == 2
assert sync(source, SyncInput(operation_id=window.operation_id), actor)["id"] == run["id"]
try:
    sync(source, window.model_copy(update={"range_end": cutoff + timedelta(days=1)}), actor)
except HTTPException as error:
    assert error.status_code == 409
else:
    raise AssertionError("Replay silently accepted a changed window")
with patch("app.ingestion.discover", side_effect=ValueError("invalid fixture")):
    dead = sync(source, SyncInput(operation_id=uuid4()), actor)
assert dead["status"] == "dead_letter"
assert details(source, UUID(dead["id"]), actor)["failures"][0]["error_class"] == "invalid_data"
redrive(source, UUID(dead["id"]), actor)
assert wait_success(dead["id"])["status"] == "succeeded"
print(
    "PASS checkpointed page recovery, frozen window, changed-window rejection, retry and redrive",
    run["id"],
)
