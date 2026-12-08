"""Persist verified checkpoints into PostgreSQL and archive their media in RustFS."""

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from psycopg2.extras import RealDictCursor

from app import object_store
from app.db import database
from app.douyin_archive import archive_asset
from app.ingestion import checksum, get_source, process_run
from app.providers import ManualInput, import_manual
from app.storage import audit
from scripts.x_public_io import ROOT, write_json

BASIS = "Operator-requested local archive of followed public Douyin works"
OPERATOR = str(uuid5(NAMESPACE_URL, "tang-data-platform/local-douyin-archive"))


def source_for(cur: RealDictCursor, name: str) -> dict | None:
    """Find the active followed source, raising ValueError for ambiguous names."""
    cur.execute(
        """SELECT s.id FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
           WHERE a.platform='douyin' AND lower(a.display_name)=lower(%s) AND s.business_status='active'
             AND EXISTS(SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)
           FOR UPDATE OF s""",
        (name,),
    )
    rows = cur.fetchall()
    if len(rows) > 1:
        raise ValueError("ambiguous_followed_source")
    return get_source(cur, str(rows[0]["id"])) if rows else None


def enable_storage(cur: RealDictCursor, source: dict) -> None:
    # Operator action via the migrate container. Preserve existing retention and export decisions.
    cur.execute(
        "INSERT INTO identity.users(id,name) VALUES(%s,'Local Douyin archive operator') ON CONFLICT DO NOTHING",
        (OPERATOR,),
    )
    for kind in ("body", "raw", "image", "video"):
        cur.execute(
            """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,export_allowed,basis,changed_by)
               VALUES(%s,%s,true,false,%s,%s) ON CONFLICT DO NOTHING""",
            (source["id"], kind, BASIS, OPERATOR),
        )
        if cur.rowcount:
            audit(cur, source["id"], None, OPERATOR, "policy_" + kind, BASIS)


def verified_works(account: dict, state: dict) -> Iterator[dict]:
    """Yield works with matching identities or raise ValueError for an invalid checkpoint."""
    profile = account["公开主页ID"]
    if state["profile_id"] != profile:
        raise ValueError("checkpoint_profile_mismatch")
    for key, row in state["posts"].items():
        work = row["observations"]["douyin"]
        if (
            not re.fullmatch(r"[0-9]{15,20}", key)
            or work["post_id"] != key
            or work["author_url"] != f"https://www.douyin.com/user/{profile}"
            or work["post_url"]
            not in {f"https://www.douyin.com/{t}/{key}" for t in ("video", "note")}
        ):
            raise ValueError("invalid_checkpoint_identity")
        yield work


def ingest(name: str, works: list[dict]) -> dict[str, dict]:
    """Return the saved versions by post ID, raising on an incomplete synchronization."""
    with database() as cur:
        source = source_for(cur, name)
        if not source:
            return {}
        ids = []
        for w in works:
            item = ManualInput(
                platform="douyin",
                source_ref=source["id"],
                source_url=w["post_url"],
                external_content_id=w["post_id"],
                title=w["public_text"][:100],
                body_text=w["public_text"],
                published_at=w.get("published_at"),
                retention_basis=BASIS,
            )
            payload = item.model_dump(mode="json")
            attempt = uuid5(NAMESPACE_URL, checksum(payload) + "/" + w["seen_at"])
            # Rechecks of identical canonical fields do not consume a new import reservation.
            cur.execute(
                """SELECT i.id,i.payload,c.version,v.body_erased_at FROM data.contents c
                   JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
                   JOIN data.manual_inputs i ON i.id=v.input_id
                   WHERE c.source_id=%s AND c.external_content_id=%s AND c.platform='douyin'""",
                (source["id"], w["post_id"]),
            )
            prior = cur.fetchone()
            if prior and prior["body_erased_at"]:
                raise ValueError("body_erased")
            if prior and prior["payload"] == payload:
                attempt = prior["id"]
            else:
                if prior:
                    attempt = uuid5(NAMESPACE_URL, f"{attempt}/{prior['version']}")
                import_manual(cur, item, attempt)
            ids.append(str(attempt))
        if not ids:
            return {}
        op = str(uuid5(NAMESPACE_URL, "douyin-sync/" + "/".join(sorted(ids))))
        cur.execute(
            """INSERT INTO data.collection_runs(config_id,operation_id,mode) VALUES(%s,%s,'incremental')
               ON CONFLICT(config_id,operation_id) DO UPDATE SET operation_id=excluded.operation_id RETURNING *""",
            (source["config_id"], op),
        )
        run = cur.fetchone()
    result = process_run(source, run, 100)
    if result["status"] != "succeeded":
        raise ValueError("sync_" + result["status"])
    with database() as cur:
        cur.execute(
            """SELECT c.id,c.source_id,c.external_content_id,v.snapshot->>'source_url' AS source_url,v.version
               FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
               WHERE c.platform='douyin' AND c.source_id=%s AND c.status='active' AND v.input_id=ANY(%s::uuid[])""",
            (source["id"], ids),
        )
        return {r["external_content_id"]: r for r in cur.fetchall()}


def archive_work(work: dict, content: dict) -> dict:
    """Record each successful object and report individual transfer failures for retry."""
    slots = Counter()
    receipts = []
    raw = {
        k: work[k]
        for k in (
            "post_id",
            "post_url",
            "author_name",
            "author_url",
            "public_text",
            "published_at",
            "seen_at",
        )
    }
    for asset in [{"role": "raw", "document": raw}, *work.get("assets", [])]:
        role = asset["role"]
        try:
            receipt = archive_asset(content, asset, slots[role])
        except Exception as error:
            # CDN URLs can contain expiring signatures. Keep only a short diagnostic in reports.
            reason = str(error) if isinstance(error, ValueError) else type(error).__name__
            receipt = {"role": role, "status": "failed", "reason": reason}
        receipts.append(receipt)
        slots[role] += 1
    return {
        "post_id": work["post_id"],
        "content_id": content["id"],
        "version": content["version"],
        "media_checked": "assets" in work,
        "objects": receipts,
        "media_missing": not (slots["video"] or slots["image"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/douyin-history")
    parser.add_argument("--handle", action="append")
    parser.add_argument(
        "--enable-storage", action="store_true", help="initialize missing media policies only"
    )
    args = parser.parse_args()
    seed = json.loads((ROOT / "docs/初始关注文档.json").read_text(encoding="utf-8"))
    report = {}
    if not args.enable_storage:
        object_store.ensure_bucket()
    for account in seed["平台"]["抖音"]["账号"]:
        name = account["博主名称"]
        if args.handle and name.casefold() not in {s.casefold() for s in args.handle}:
            continue
        if args.enable_storage:
            with database() as cur:
                source = source_for(cur, name)
                if source:
                    enable_storage(cur, source)
            continue
        path = args.output / (account["公开主页ID"] + ".json")
        if not path.exists():
            continue
        works = list(verified_works(account, json.loads(path.read_text(encoding="utf-8"))))
        contents = ingest(name, works)
        if not contents:
            continue
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(archive_work, w, contents[w["post_id"]]) for w in works]
            report[name] = [job.result() for job in jobs]
        write_json(args.output / f"archive-{account['公开主页ID']}.json", report[name])
        print(f"{name}: {len(contents)} PostgreSQL works", flush=True)
    if not args.enable_storage:
        aggregate = args.output / "archive.json"
        if args.handle:
            write_json(args.output / "archive-selected.json", report)
            if aggregate.exists():
                previous = json.loads(aggregate.read_text(encoding="utf-8"))
                write_json(aggregate, {**previous, **report})
        else:
            write_json(aggregate, report)
    if any(
        r["media_missing"] or any(o["status"] != "ready" for o in r["objects"])
        for rows in report.values()
        for r in rows
    ):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
