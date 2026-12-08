"""Checkpoint public Douyin works for configured, actively followed creators."""

import argparse
import json
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

if __package__:
    from .douyin_public import BASE, PROFILE_ID, profile_pages, read_work, work_url
    from .x_public_io import ROOT, write_json
else:
    from douyin_public import BASE, PROFILE_ID, profile_pages, read_work, work_url
    from x_public_io import ROOT, write_json


def followed_accounts() -> set[str]:
    """Read active subscriptions via the running API container's existing DB connection."""
    query = """
import json
from app.db import database
with database() as cur:
    cur.execute('''SELECT DISTINCT a.display_name FROM data.source_accounts a
        JOIN data.sources s ON s.account_id=a.id
        JOIN data.source_subscriptions sub ON sub.source_id=s.id
        WHERE a.platform='douyin' AND s.business_status='active' AND sub.is_following''')
    print(json.dumps([row['display_name'] for row in cur.fetchall()]))
"""
    output = subprocess.check_output(
        ["docker", "compose", "exec", "-T", "api", "python", "-"],
        input=query.encode(),
        cwd=ROOT,
    )
    return {name.casefold() for name in json.loads(output)}


def collect(page, account: dict, folder: Path, args) -> dict:
    """Persist discoveries and each verified detail; failed reads can be retried."""
    profile = account["公开主页ID"]
    if not PROFILE_ID.fullmatch(profile):
        raise ValueError("invalid_profile_id")
    path = folder / f"{profile}.json"
    state = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {
            "handle": account["博主名称"],
            "profile_id": profile,
            "indexes": {},
            "candidates": {},
            "posts": {},
        }
    )
    if state["profile_id"] != profile:
        raise ValueError("checkpoint_profile_mismatch")
    candidates = state["candidates"]

    def discover(url, source):
        post_id, url = work_url(url)
        row = candidates.setdefault(post_id, {"url": url, "discovered_from": [], "attempts": 0})
        if source not in row["discovered_from"]:
            row["discovered_from"].append(source)

    for post_id in account.get("历史作品样本ID", []):
        discover(f"{BASE}/video/{post_id}", "initial_list")
    for url in args.post_url:
        discover(url, "cli")
    profile_url = f"{BASE}/user/{profile}"
    index = state["indexes"].setdefault("douyin_profile", {})
    index.update(checked_at=datetime.now(UTC).isoformat(), index_url=profile_url)
    try:
        for urls, result in profile_pages(page, profile, args.max_pages):
            for url in urls:
                discover(url, profile_url)
            index["result"] = result
            write_json(path, state)
    except (BrowserError, ValueError) as error:
        index["result"] = str(error) if isinstance(error, ValueError) else type(error).__name__
    write_json(path, state)

    archive_path = folder / f"archive-{profile}.json"
    retries = set()
    if archive_path.exists():
        for record in json.loads(archive_path.read_text(encoding="utf-8")):
            if any(o["status"] == "failed" for o in record["objects"]):
                retries.add(record["post_id"])
    pending = []
    for key, row in candidates.items():
        work = state["posts"].get(key, {}).get("observations", {}).get("douyin", {})
        assets = work.get("assets")
        needs_media = not any(a["role"] in ("image", "video") for a in assets or ())
        if not args.resume or row.get("result") != "verified" or needs_media or key in retries:
            pending.append(key)
    # Unchecked and previously failed works get a turn even on budget-limited runs.
    pending.sort(key=lambda key: (key in state["posts"], candidates[key]["attempts"]))
    for key in pending[: args.max_posts]:
        row = candidates[key]
        row["attempts"] += 1
        row["checked_at"] = datetime.now(UTC).isoformat()
        try:
            work = read_work(page, row["url"], profile)
        except (ValueError, BrowserError) as error:
            row["result"] = str(error) if isinstance(error, ValueError) else type(error).__name__
        else:
            row["result"] = "verified"
            state["posts"][key] = {
                "post_id": key,
                "observations": {"douyin": {**work, "seen_at": row["checked_at"]}},
            }
        write_json(path, state)
    return {
        "handle": state["handle"],
        "profile_id": profile,
        "file": path.name,
        "distinct_post_ids": len(state["posts"]),
        "discovered": len(candidates),
        "pending": sum(not row["attempts"] for row in candidates.values()),
        "failed_last_read": sum(
            row.get("result") not in (None, "verified") for row in candidates.values()
        ),
        "indexes": state["indexes"],
        "full_history_verified": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handle", action="append", help="initial-list display name")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/douyin-history")
    parser.add_argument(
        "--max-pages", type=int, default=5, help="profile scroll batches per creator"
    )
    parser.add_argument("--max-posts", type=int, help="detail attempts per creator")
    parser.add_argument("--post-url", action="append", default=[], help="extra official work URL")
    parser.add_argument("--resume", action="store_true", help="skip previously verified works")
    parser.add_argument(
        "--archive-only",
        action="store_true",
        help="persist existing checkpoints without opening a browser",
    )
    args = parser.parse_args()
    if args.max_pages < 1 or (args.max_posts is not None and args.max_posts < 1):
        parser.error("limits must be positive")
    names = {name.casefold() for name in args.handle or ()}
    if args.post_url and len(names) != 1:
        parser.error("--post-url requires one --handle")
    for url in args.post_url:
        try:
            work_url(url)
        except ValueError:
            parser.error("expected a public www.douyin.com/video/ID or /note/ID URL")
    seed = json.loads((ROOT / "docs/初始关注文档.json").read_text(encoding="utf-8"))
    accounts = seed["平台"]["抖音"]["账号"]
    eligible = {
        a["博主名称"].casefold() for a in accounts if a.get("公开主页ID")
    } & followed_accounts()
    if names - eligible:
        parser.error("creator must be configured and actively followed")
    if args.archive_only and args.post_url:
        parser.error("--post-url requires a browser read")
    args.output.mkdir(parents=True, exist_ok=True)
    # A process crash releases the SQLite lock; overlapping writers cannot lose checkpoints.
    with closing(sqlite3.connect(args.output / ".writer.sqlite", timeout=0)) as guard:
        guard.execute("BEGIN IMMEDIATE")
        summary = []
        if not args.archive_only:
            collect_selected(accounts, names, eligible, args, summary)
            write_json(
                args.output / ("summary-selected.json" if names else "summary.json"), summary
            )
        command = [
            "docker",
            "compose",
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "-v",
            f"{ROOT}:/workspace:ro",
            "-v",
            f"{args.output.resolve()}:/history",
            "-w",
            "/workspace",
            "api",
            "python",
            "-m",
            "scripts.archive_douyin_history",
            "--output",
            "/history",
        ]
        for name in args.handle or []:
            command.extend(["--handle", name])
        raise SystemExit(subprocess.run(command, cwd=ROOT).returncode)


def collect_selected(accounts, names, eligible, args, summary):
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(timezone_id="Asia/Shanghai")
        page.set_default_timeout(20000)
        page.set_default_navigation_timeout(40000)
        for account in accounts:
            name = account["博主名称"].casefold()
            if name in (names or eligible) and name in followed_accounts():
                row = collect(page, account, args.output, args)
                summary.append(row)
                print(f"{account['博主名称']}: {row['distinct_post_ids']} verified", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
