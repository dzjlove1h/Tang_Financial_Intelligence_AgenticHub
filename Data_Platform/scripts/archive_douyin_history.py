"""Persist verified checkpoints into PostgreSQL and archive their media in RustFS."""

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from psycopg2.extras import RealDictCursor

from app import object_store
from app.db import database
from app.douyin_archive import archive_asset
from app.ingestion import checksum, get_source, process_run
from app.providers import ManualInput, import_manual
from app.storage import audit
from scripts.collector_timing import measure_stage
from scripts.douyin_sources import FOLLOWED_DOUYIN, DouyinSource, resolve_accounts
from scripts.x_public_io import ROOT, write_json

BASIS = "Operator-requested local archive of followed public Douyin works"
OPERATOR = str(uuid5(NAMESPACE_URL, "tang-data-platform/local-douyin-archive"))


def source_for(cur: RealDictCursor, account: DouyinSource) -> dict | None:
    """Lock the selected source and recheck its subscription and author before writing."""
    cur.execute(FOLLOWED_DOUYIN + " AND s.id=%s FOR UPDATE OF s", (account.id,))
    current = resolve_accounts(cur.fetchall())
    if current and current[0].profile_id == account.profile_id:
        return get_source(cur, account.id)
    return None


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


def verified_works(profile: str, state: dict) -> Iterator[dict]:
    """Yield works with matching identities or raise ValueError for an invalid checkpoint."""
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


@measure_stage("ingestion")
def ingest(account: DouyinSource, works: list[dict]) -> dict[str, dict]:
    """Return the saved versions by post ID, raising on an incomplete synchronization."""
    with database() as cur:
        source = source_for(cur, account)
        if not source:
            return {}
        ids = []
        changed = set()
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
                changed.add(w["post_id"])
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
        return {
            r["external_content_id"]: dict(r, changed=r["external_content_id"] in changed)
            for r in cur.fetchall()
        }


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
        "changed": content.get("changed"),
        "content_id": content["id"],
        "source_id": content["source_id"],
        "version": content["version"],
        "media_checked": "assets" in work,
        "objects": receipts,
        "media_missing": not (slots["video"] or slots["image"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/douyin-history")
    parser.add_argument("--handle", action="append")
    parser.add_argument("--source-id", type=UUID)
    parser.add_argument(
        "--enable-storage", action="store_true", help="initialize missing media policies only"
    )
    args = parser.parse_args()
    names = {name.casefold() for name in args.handle or ()}
    with database() as cur:
        cur.execute(FOLLOWED_DOUYIN)
        accounts = [
            a for a in resolve_accounts(cur.fetchall()) if not names or a.name.casefold() in names
        ]
    if args.source_id:
        accounts = [a for a in accounts if a.id == str(args.source_id)]
    if (args.source_id and not accounts) or names - {a.name.casefold() for a in accounts}:
        parser.error("creator needs an active Douyin follow and a known public profile")
    report = {}
    by_profile = {}
    if not args.enable_storage:
        with measure_stage("archive"):
            object_store.ensure_bucket()
    for account in accounts:
        if args.enable_storage:
            with database() as cur:
                source = source_for(cur, account)
                if source:
                    enable_storage(cur, source)
            continue
        profile = account.profile_id
        path = args.output / f"{profile}.json"
        if not path.exists():
            continue
        works = list(verified_works(profile, json.loads(path.read_text(encoding="utf-8"))))
        contents = ingest(account, works)
        if not contents:
            continue
        with measure_stage("archive"), ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(archive_work, w, contents[w["post_id"]]) for w in works]
            receipts = [job.result() for job in jobs]
        report.setdefault(account.name, []).extend(receipts)
        profile_receipts = by_profile.setdefault(profile, [])
        profile_receipts.extend(receipts)
        write_json(args.output / f"archive-{profile}.json", profile_receipts)
        print(f"{account.name}: {len(contents)} PostgreSQL works", flush=True)
    if not args.enable_storage:
        aggregate = args.output / "archive.json"
        if args.handle or args.source_id:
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
