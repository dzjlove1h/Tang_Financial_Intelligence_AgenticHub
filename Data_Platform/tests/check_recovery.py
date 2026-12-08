"""Run with the migration service in an isolated acceptance organization."""

from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app.auth import current_actor
from app.identity import provision
from app.ingestion import SyncInput, sync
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


with patch("app.ingestion.discover", side_effect=TimeoutError("fixture")):
    run = sync(source, SyncInput(operation_id=uuid4()), actor)
assert run["status"] == "retrying" and run["retry_at"]
try:
    sync(source, SyncInput(operation_id=uuid4()), actor)
except HTTPException as error:
    assert error.status_code == 409
else:
    raise AssertionError("Concurrent run unexpectedly started")
assert wait_success(run["id"])["attempt"] == 2
with patch("app.ingestion.discover", side_effect=ValueError("invalid fixture")):
    dead = sync(source, SyncInput(operation_id=uuid4()), actor)
assert dead["status"] == "dead_letter"
assert details(source, UUID(dead["id"]), actor)["failures"][0]["error_class"] == "invalid_data"
redrive(source, UUID(dead["id"]), actor)
assert wait_success(dead["id"])["status"] == "succeeded"
print("PASS transient retry, duplicate run exclusion, dead letter, history and redrive", run["id"])
