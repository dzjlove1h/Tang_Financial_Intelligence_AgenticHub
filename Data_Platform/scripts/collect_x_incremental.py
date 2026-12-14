"""Import only the latest verified original from the followed account on X itself."""

import argparse
import json
import os
import re
import ssl
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError

from app import object_store
from app.db import database
from app.providers import ProviderUnavailable
from app.x_archive import ARCHIVE_BUCKET
from scripts.archive_x_media import archive_report
from scripts.collector_timing import measure_stage
from scripts.x_direct import PageError, detail, profile
from scripts.x_persistence import SOURCES, needs_intake, normalize, persist, receipts, sync_profile
from scripts.x_public_io import write_json


def _failure(stage, reason, key=None, retryable=False):
    return {
        "errors": [{"stage": stage, "reason": reason, "external_id": key, "retryable": retryable}]
    }


def collect_source(source_id: UUID, output: Path, *, visible_latest: str | None = None) -> dict:
    """Process one X profile through the governed importer. Return safe queue diagnostics."""
    result = {"origin": "x"}
    stage = "discovery"
    key = None
    try:
        with measure_stage(stage):
            with database() as cursor:
                cursor.execute(SOURCES + " AND s.id=%s", (str(source_id),))
                source = cursor.fetchone()
            if not source or not source["handle"]:
                return _failure(stage, "x_source_handle_required")
            account = profile(source["handle"])
            key = account.latest
            if visible_latest is not None:
                if source.get("external_account_id") != account.user_id:
                    return _failure(stage, "x_account_id_changed")
                if not key or key != visible_latest:
                    return _failure(stage, "x_latest_mismatch")
            with database() as cursor:
                sync_profile(cursor, source, account)
                if not key:
                    return {**result, **_failure(stage, account.unavailable)}
                result["external_id"] = key
                if not needs_intake(cursor, source_id, key):
                    return {**result, "inserted": 0, "errors": [], "state": "unchanged"}
        stage = "detail"
        with measure_stage(stage):
            row = detail(account)
            post = normalize(row, [row])
            result.update(published_at=post.published.isoformat(), body_chars=len(post.body))
        entries = {}
        stage = "archive"
        if post.assets:
            with measure_stage(stage):
                with database() as cursor:
                    cursor.execute(
                        """SELECT 1 FROM data.retention_policies
                        WHERE source_id=%s AND kind=ANY(%s) AND NOT storage_allowed LIMIT 1""",
                        (str(source_id), sorted({"body"} | {a["kind"] for a in post.assets})),
                    )
                    if cursor.fetchone():
                        return {**result, **_failure(stage, "x_storage_not_allowed", key)}
                object_store.ensure_bucket()
                objects = archive_report(output, [row])
                if any(item["status"] != "ready" for item in objects):
                    return {**result, **_failure(stage, "x_media_archive_failed", key, True)}
                entries = receipts({"bucket": ARCHIVE_BUCKET, "objects": objects}, post)
        stage = "ingestion"
        result.update(persist(source_id, source["org_id"], post, entries))
        return result
    except PageError as exc:
        return {**result, **_failure(stage, str(exc), key, exc.retryable)}
    except ProviderUnavailable:
        return {**result, **_failure(stage, "x_provider_unavailable", key)}
    except (OSError, BotoCoreError, ClientError):
        return {**result, **_failure(stage, f"x_{stage}_failed", key, True)}
    except ValueError as exc:
        reason = (
            str(exc) if re.fullmatch(r"x_\w{1,60}", str(exc), re.ASCII) else f"x_{stage}_failed"
        )
        return {**result, **_failure(stage, reason, key)}


def main() -> None:
    """Run one collector task with an optional additional local CA. Preserve TLS verification."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_id", type=UUID)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--visible-latest", help="require the public profile to match this visible post ID"
    )
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as folder:
        if extra := os.getenv("DP_X_CA_FILE"):
            pem = Path(extra).read_bytes()
            if b"PRIVATE KEY" in pem or b"BEGIN CERTIFICATE" not in pem:
                raise ValueError("invalid_x_ca")
            trust = Path(folder) / "trust.pem"
            trust.write_bytes(
                Path(ssl.get_default_verify_paths().cafile).read_bytes() + b"\n" + pem
            )
            os.environ["SSL_CERT_FILE"] = str(trust)
        report = collect_source(args.source_id, args.output, visible_latest=args.visible_latest)
    write_json(args.output / "latest.json", report)
    print(json.dumps(report))
    raise SystemExit(int(bool(report["errors"])))


if __name__ == "__main__":
    main()
