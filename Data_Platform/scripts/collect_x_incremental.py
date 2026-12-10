"""Read the latest public X candidates and import verified details for one local source."""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from fastapi import HTTPException

from app.auth import Actor
from app.db import database
from app.import_adapters import NormalizedExport
from app.ingestion import SyncInput, checksum, sync
from app.offline_imports import import_page
from scripts.archive_x_media import archive_report
from scripts.collect_x_history import INDEXES, collect
from scripts.collect_x_media import inspect
from scripts.collector_timing import measure_stage
from scripts.x_post_media import BASE
from scripts.x_public_io import PublicIndex

BASIS = "Operator-requested local collection of followed public X posts"


def collect_source(source_id: UUID, output: Path) -> dict:
    """Write verified public details to the shared content pipeline and report partial failures."""
    with database() as cursor:
        cursor.execute(
            """SELECT a.handle,s.org_id,s.created_by,m.role FROM data.sources s
               JOIN data.source_accounts a ON a.id=s.account_id
               JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=s.created_by
               WHERE s.id=%s AND a.platform='x' AND s.business_status='active'
                 AND EXISTS(SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)""",
            (str(source_id),),
        )
        source = cursor.fetchone()
    if not source or not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", source["handle"] or ""):
        return {
            "errors": [
                {"stage": "discovery", "reason": "x_source_handle_required", "retryable": False}
            ]
        }
    handle = source["handle"]
    actor = Actor(source["org_id"], source["created_by"], source["role"])
    state = {"indexes": {}, "posts": {}}
    with measure_stage("discovery"), TemporaryDirectory() as checkpoint:
        for index, base in INDEXES.items():
            collect(handle, index, PublicIndex(base), Path(checkpoint) / "index.json", state, 1)
    healthy = {"no_next_link", "no_matching_post_cards", "page_limit"}
    if not any(index.get("result") in healthy for index in state["indexes"].values()):
        return {"errors": [{"stage": "discovery", "reason": "x_public_indexes_unavailable"}]}

    documents, media, errors = [], [], []
    client = PublicIndex(BASE, min_interval=0.25)
    for native_id in sorted(state["posts"], key=int, reverse=True)[:5]:
        observations = state["posts"][native_id]["observations"]
        public = next(iter(observations.values()))
        with measure_stage("detail"):
            detail = inspect(client, native_id, handle)
        if detail["status"] not in ("no_media_exposed", "media_found"):
            errors.append(
                {
                    "stage": "detail",
                    "reason": detail.get("reason") or detail["status"],
                    "external_id": native_id,
                }
            )
            continue
        text = detail["detail_text"] or public["public_text"]
        try:
            published = datetime.fromisoformat(public["published_at"] or "")
        except ValueError:
            published = None
        documents.append(
            {
                "platform": "x",
                "source_ref": str(source_id),
                "source_url": public["post_url"],
                "external_content_id": native_id,
                "title": text[:100],
                "body_text": text,
                "published_at": published.isoformat() if published and published.tzinfo else None,
                "retention_basis": BASIS,
            }
        )
        media.append({**public, **detail})
    if documents:
        key = uuid5(source_id, checksum(documents))
        try:
            with measure_stage("ingestion"):
                import_page(
                    source_id, NormalizedExport(operation_id=key, documents=documents), actor
                )
                result = sync(source_id, SyncInput(operation_id=key), actor)
            if result["status"] != "succeeded":
                errors.append({"stage": "ingestion", "reason": "x_content_sync_failed"})
        except HTTPException as error:
            errors.append(
                {
                    "stage": "ingestion",
                    "reason": f"http_{error.status_code}",
                    "retryable": error.status_code in (409, 429) or error.status_code >= 500,
                }
            )
        with measure_stage("archive"):
            archived = archive_report(output, media)
        for item in archived:
            if item["status"] != "ready":
                errors.append(
                    {
                        "stage": "archive",
                        "reason": "x_media_archive_failed",
                        "external_id": item["post_id"],
                    }
                )
    return {"errors": errors}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_id", type=UUID)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = collect_source(args.source_id, args.output)
    print(json.dumps(report))
    raise SystemExit(int(bool(report["errors"])))


if __name__ == "__main__":
    main()
