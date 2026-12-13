"""Inspect retained WeChat image headers locally. Dry run unless --apply is explicit."""

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from psycopg2.extras import Json, execute_values

from app import object_store
from app.db import database
from app.reading_images import inspect_image

# Scope both discovery and writes to the organization's current eligible objects.
ELIGIBLE = """
    FROM data.content_objects o
    JOIN data.contents c ON c.id=o.content_id AND c.version=o.version AND c.status='active'
    JOIN data.sources s ON s.id=c.source_id
    JOIN data.retention_policies p ON p.source_id=s.id AND p.kind=o.kind AND p.storage_allowed
    WHERE c.platform='wechat' AND o.kind='image' AND o.object_key IS NOT NULL
      AND o.sha256 IS NOT NULL AND o.status='ready' AND s.org_id=%s
      AND (o.expires_at IS NULL OR o.expires_at>now())
"""
UNMEASURED = "NOT (coalesce(o.presentation,'{}'::jsonb) ? 'width')"


def _geometry(client, key: str) -> dict:
    try:
        response = client.get_object(Bucket=object_store.BUCKET, Key=key, Range="bytes=0-65535")
        with closing(response["Body"]) as stream:
            return inspect_image(stream.read(65536))
    except (BotoCoreError, ClientError, OSError):
        return {}


def backfill(org_id: UUID, limit: int, apply: bool = False) -> dict:
    """Measure archived images without changing article versions. Database errors propagate."""
    org = str(org_id)
    with database() as db:
        db.execute(
            f"""WITH retained AS (
                    SELECT o.id,o.object_key,o.sha256,{UNMEASURED} AS missing,
                           count(*) OVER (PARTITION BY o.sha256) AS uses
                    {ELIGIBLE}
                ) SELECT * FROM retained WHERE missing ORDER BY id LIMIT %s""",
            (org, limit),
        )
        rows = db.fetchall()
    groups = defaultdict(list)
    for row in rows:
        groups[row["sha256"]].append(row)
    counts = Counter(objects=len(rows), files=len(groups), updated=0, unreadable=0)
    if not apply or not rows:
        return dict(counts)
    client = object_store.client()
    batches = list(groups.values())
    with ThreadPoolExecutor(max_workers=6) as pool:
        for start in range(0, len(batches), 128):
            chunk = batches[start : start + 128]
            measurements = pool.map(lambda group: _geometry(client, group[0]["object_key"]), chunk)
            records = []
            for group, meta in zip(chunk, measurements, strict=True):
                if not meta:
                    counts["unreadable"] += len(group)
                    continue
                # Common footers, brand marks and QR images should not become inferred covers.
                if group[0]["uses"] >= 3:
                    meta["candidate"] = False
                records.extend((item["id"], item["sha256"], Json(meta), org) for item in group)
            if records:
                with database() as db:
                    changed = execute_values(
                        db,
                        f"""UPDATE data.content_objects dst
                            SET presentation=coalesce(dst.presentation,'{{}}'::jsonb) || patch.meta::jsonb
                            FROM (VALUES %s) AS patch(id,hash,meta,org)
                            WHERE dst.id=patch.id::uuid AND dst.sha256=patch.hash
                              AND dst.id IN (SELECT o.id {ELIGIBLE.replace("%s", "patch.org::uuid")}
                                             AND o.id=dst.id AND {UNMEASURED})
                            RETURNING dst.id""",
                        records,
                        fetch=True,
                    )
                    counts["updated"] += len(changed)
    return dict(counts)


def main() -> None:
    """Run an organization-scoped batch. Invalid arguments produce a CLI error."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org-id", required=True, type=UUID)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.limit <= 10000:
        parser.error("limit must be between 1 and 10000")
    print(json.dumps(backfill(args.org_id, args.limit, args.apply)))


if __name__ == "__main__":
    main()
