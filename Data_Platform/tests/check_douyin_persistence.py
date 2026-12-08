"""Check that reported Douyin works have database text and nonempty RustFS objects."""

import argparse
import json
from collections import Counter
from pathlib import Path

from app import object_store
from app.db import database


def verify(report: dict) -> dict:
    """Check object references and sizes without downloading the stored files."""
    roles = Counter()
    works = set()
    incomplete = []
    size = 0
    store = object_store.client()
    with database() as cur:
        for name, rows in report.items():
            for row in rows:
                if row["content_id"] in works:
                    raise ValueError(f"Duplicate work: {row['post_id']}")
                ready = {e["role"] for e in row["objects"] if e["status"] == "ready"}
                if (
                    "raw" not in ready
                    or not ready.intersection({"video", "image"})
                    or any(e["status"] != "ready" for e in row["objects"])
                ):
                    incomplete.append(row["post_id"])
                works.add(row["content_id"])
                cur.execute(
                    """SELECT o.id,o.object_key,o.status,v.snapshot->>'body_text' AS body_text
                       FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                       JOIN data.content_objects o ON o.content_id=c.id AND o.version=v.version
                       WHERE c.id=%s AND c.external_content_id=%s AND c.author_name=%s
                         AND c.platform='douyin' AND v.version=%s""",
                    (row["content_id"], row["post_id"], name, row["version"]),
                )
                objects = {o["id"]: o for o in cur.fetchall()}
                if not objects or not all(o["body_text"] for o in objects.values()):
                    raise ValueError(f"Missing work text: {row['post_id']}")
                indexed = {
                    oid
                    for oid, obj in objects.items()
                    if obj["status"] == "ready" and (obj["object_key"] or "").startswith("douyin/")
                }
                recorded = {e["object_id"] for e in row["objects"] if e["status"] == "ready"}
                if indexed != recorded:
                    raise ValueError(f"Object index differs from report: {row['post_id']}")
                for entry in row["objects"]:
                    if entry["status"] != "ready":
                        continue
                    obj = objects[entry["object_id"]]
                    if (obj["status"], entry["status"], obj["object_key"]) != (
                        "ready",
                        "ready",
                        entry["key"],
                    ):
                        raise ValueError(f"Receipt mismatch: {row['post_id']}")
                    head = store.head_object(Bucket=object_store.BUCKET, Key=entry["key"])
                    length = head["ContentLength"]
                    if length <= 0 or length != entry["bytes"]:
                        raise ValueError(f"Empty or incomplete object: {entry['key']}")
                    size += length
                    roles[entry["role"]] += 1
    return {
        "works": len(works),
        "objects": dict(roles),
        "bytes": size,
        "incomplete": incomplete,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    archive = json.loads(parser.parse_args().report.read_text(encoding="utf-8"))
    if not archive:
        raise ValueError("Empty archive report")
    result = verify(archive)
    print(json.dumps(result))
    raise SystemExit(2 if result["incomplete"] else 0)
