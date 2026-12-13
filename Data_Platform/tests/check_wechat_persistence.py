"""Read-only verification of a WeChat checkpoint against PostgreSQL and RustFS."""

import argparse
import hashlib
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import object_store
from app.db import database
from app.ingestion import checksum
from app.media_archive import object_hash
from scripts.wechat_articles import article_id
from scripts.x_public_io import ROOT


def verify(folder: Path, account: str | None) -> dict:
    """Check the selected checkpoints; raise on missing rows, snapshots or corrupt objects."""
    counts = Counter()
    checks = []
    with database() as cur:
        for path in folder.glob("?" * 24 + ".json"):
            if not re.fullmatch(r"[a-f0-9]{24}", path.stem):
                continue
            state = json.loads(path.read_text("utf-8"))
            if account and state["account"] != account:
                continue
            if not state["articles"]:
                continue
            cur.execute(
                """SELECT c.id,c.external_content_id,c.body_text,c.title,c.raw_object_key,v.snapshot,v.content_hash
                   FROM data.contents c JOIN data.content_versions v ON c.id=v.content_id AND v.version=c.version
                   JOIN data.sources s ON s.id=c.source_id JOIN data.source_accounts a ON a.id=s.account_id
                   WHERE c.platform='wechat' AND a.display_name=%s AND c.external_content_id=ANY(%s)""",
                (state["account"], list(state["articles"])),
            )
            rows = cur.fetchall()
            if len(rows) != len(state["articles"]):
                raise ValueError(f"Missing or duplicate articles for {state['account']}")
            counts["accounts"] += 1
            expected_refs = Counter()
            latest_raw = set()
            for row in rows:
                key = row["external_content_id"]
                observations = state["articles"][key]["observations"]
                best = max(observations.values(), key=lambda o: len(o["public_text"]))
                if (
                    row["body_text"] != best["public_text"].strip()
                    or row["title"] != best["title"].strip()
                    or article_id(row["snapshot"]["source_url"]) != key
                    or checksum(row["snapshot"]) != row["content_hash"]
                ):
                    raise ValueError(f"Content mismatch: {key}")
                expected = {
                    (a["role"], a["url"], a["marker"])
                    for o in observations.values()
                    for a in o.get("assets", [])
                }
                actual = {
                    (a["role"], a["url"], a["marker"]) for a in row["snapshot"]["wechat_media"]
                }
                if expected != actual:
                    raise ValueError(f"Attachment mismatch: {key}")
                for asset in row["snapshot"]["wechat_media"]:
                    kind = "video" if asset["role"] == "live_notice" else asset["kind"]
                    expected_refs[row["id"], kind, asset["url"] or None] += 1
                raw = json.dumps(
                    {"article_id": key, "account": state["account"], "observations": observations},
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
                if not row["raw_object_key"] or not row["raw_object_key"].endswith(
                    hashlib.sha256(raw).hexdigest() + ".json"
                ):
                    raise ValueError(f"Snapshot mismatch: {key}")
                latest_raw.add(row["raw_object_key"])
                counts["articles"] += 1
            cur.execute(
                """SELECT o.content_id,o.source_url,o.kind,o.status,o.object_key,o.sha256 FROM data.content_objects o JOIN data.contents c
                   ON c.id=o.content_id AND c.version=o.version WHERE c.id=ANY(%s::uuid[])""",
                ([r["id"] for r in rows],),
            )
            indexed_refs = Counter()
            for obj in cur.fetchall():
                counts[obj["kind"] + "_" + obj["status"]] += 1
                if obj["kind"] != "raw":
                    indexed_refs[obj["content_id"], obj["kind"], obj["source_url"]] += 1
                elif obj["status"] == "ready":
                    if not obj["object_key"].endswith(obj["sha256"] + ".json"):
                        raise ValueError(f"Snapshot digest mismatch for {obj['content_id']}")
                    latest_raw.discard(obj["object_key"])
                if obj["status"] == "ready":
                    checks.append((obj["object_key"], obj["sha256"]))
            if latest_raw or expected_refs != indexed_refs:
                raise ValueError(f"Object index mismatch for {state['account']}")
    if not counts["articles"]:
        raise ValueError("No matching article checkpoints")

    sizes = {}
    for prefix in {"/".join(key.split("/")[:2]) + "/" for key, _ in checks}:
        for page in (
            object_store.client()
            .get_paginator("list_objects_v2")
            .paginate(Bucket=object_store.BUCKET, Prefix=prefix)
        ):
            sizes.update({item["Key"]: item["Size"] for item in page.get("Contents", [])})

    def check(pair):
        key, digest = pair
        if (
            not sizes.get(key)
            or object_hash(object_store.client(), key, object_store.BUCKET) != digest
        ):
            raise ValueError(f"Stored bytes mismatch: {key}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(check, checks))
    counts["verified_bytes"] = sum(sizes[key] for key, _ in checks)
    return dict(counts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/wechat-history")
    args = parser.parse_args()
    print(json.dumps(verify(args.output, args.account), sort_keys=True))
