"""Checkpoint public Douyin works for actively followed creators with known profiles."""

import argparse
import json
import os
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

if __package__:
    from .collector_timing import TIMING_ENV, measure_stage
    from .collector_transport import helper_command
    from .douyin_public import latest_page, profile_pages, read_work, work_url
    from .douyin_sources import BASE, FOLLOWED_DOUYIN, PROFILE_ID, DouyinSource, resolve_accounts
    from .platform_session import SessionError, check_page, reader_page
    from .x_public_io import ROOT, write_json
else:
    from collector_timing import TIMING_ENV, measure_stage
    from collector_transport import helper_command
    from douyin_public import latest_page, profile_pages, read_work, work_url
    from douyin_sources import BASE, FOLLOWED_DOUYIN, PROFILE_ID, DouyinSource, resolve_accounts
    from platform_session import SessionError, check_page, reader_page
    from x_public_io import ROOT, write_json


def followed_accounts(member: str | None = None) -> list[DouyinSource]:
    """Read active subscriptions via an isolated database helper."""
    query = f"""
import json
from app.db import database
member = {member!r}
with database() as cur:
    statement = {FOLLOWED_DOUYIN!r}
    if member is not None:
        from app.browser_lookups import session_enabled
        if not session_enabled('douyin', member):
            print('[]')
            raise SystemExit
        cur.execute(statement + ''' AND s.scope='personal'
            AND s.org_id::text||'/'||s.owner_id::text=%s AND a.external_account_id IS NOT NULL
            AND EXISTS(SELECT 1 FROM data.follow_operations op WHERE op.source_id=s.id
                AND op.org_id=s.org_id AND op.user_id=s.owner_id)''', (member,))
    else:
        cur.execute(statement)
    print(json.dumps(cur.fetchall()))
"""
    output = subprocess.check_output(
        [*helper_command(), "collector-store", "python", "-"],
        input=query.encode(),
        cwd=ROOT,
    )
    return resolve_accounts(json.loads(output))


def collect(page, account: DouyinSource, folder: Path, args) -> dict:
    """Persist discoveries and each verified detail; failed reads can be retried."""
    profile = account.profile_id
    if not PROFILE_ID.fullmatch(profile):
        raise ValueError("invalid_profile_id")
    path = folder / f"{profile}.json"
    latest = getattr(args, "latest_one", False)
    specified = getattr(args, "specified", None)
    if (latest or specified) and path.exists():
        raise ValueError("fresh_output_required")
    state = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {
            "handle": account.name,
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

    for post_id in () if latest or specified else account.sample_ids:
        discover(f"{BASE}/video/{post_id}", "initial_list")
    for url in args.post_url:
        discover(url, "cli")
    profile_url = f"{BASE}/user/{profile}"
    index = state["indexes"].setdefault("douyin_profile", {})
    index.update(checked_at=datetime.now(UTC).isoformat(), index_url=profile_url)
    if specified:
        discover(specified, "specified")
        index.update(result="specified", index_url=None)
    try:
        with measure_stage("discovery"):
            pages = (
                ()
                if specified
                else latest_page(page, profile)
                if latest
                else profile_pages(page, profile, args.max_pages)
            )
            for urls, result in pages:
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
            with measure_stage("detail"):
                work = read_work(page, row["url"], profile)
                if (latest or specified) and not work.get("published_at"):
                    raise ValueError("publication_time_missing")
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handle", action="append", help="followed source display name")
    parser.add_argument(
        "--local-session", action="store_true", help="one personal manual read only"
    )
    parser.add_argument(
        "--source-id", type=UUID, help="limit collection and archive to this source"
    )
    parser.add_argument("--output", type=Path, default=ROOT / ".local/douyin-history")
    parser.add_argument(
        "--max-pages", type=int, default=5, help="profile scroll batches per creator"
    )
    parser.add_argument("--max-posts", type=int, help="detail attempts per creator")
    parser.add_argument(
        "--latest-one", action="store_true", help="one confirmed newest work, no historical seeds"
    )
    parser.add_argument("--post-url", action="append", default=[], help="extra official work URL")
    parser.add_argument("--specified", help="one explicit official work, no profile or history")
    parser.add_argument("--resume", action="store_true", help="skip previously verified works")
    parser.add_argument(
        "--archive-only",
        action="store_true",
        help="persist existing checkpoints without opening a browser",
    )
    args = parser.parse_args()
    args.member = None
    if args.local_session:
        args.member = os.getenv("DP_BROWSER_LOOKUP_MEMBER")
        if not args.member or not args.source_id or not (args.specified or args.latest_one):
            parser.error("local session requires one personal source and one explicit read")
    if args.specified:
        if (
            args.latest_one
            or args.resume
            or args.archive_only
            or args.post_url
            or not args.source_id
            or args.handle
        ):
            parser.error("--specified requires only a source ID and a fresh output")
        try:
            args.specified = work_url(args.specified)[1]
        except ValueError:
            parser.error("invalid_work_url")
    if args.latest_one and (
        args.resume or args.archive_only or args.post_url or not args.source_id
    ):
        parser.error("--latest-one requires a single --source-id and a fresh read")
    if args.max_pages < 1 or (args.max_posts is not None and args.max_posts < 1):
        parser.error("limits must be positive")
    names = {name.casefold() for name in args.handle or ()}
    if args.post_url and not args.source_id and len(names) != 1:
        parser.error("--post-url requires one --handle or a --source-id")
    for url in args.post_url:
        try:
            work_url(url)
        except ValueError:
            parser.error("expected a public www.douyin.com/video/ID or /note/ID URL")
    if args.archive_only and args.post_url:
        parser.error("--post-url requires a browser read")
    accounts = [
        a for a in followed_accounts(args.member) if not names or a.name.casefold() in names
    ]
    if args.source_id:
        accounts = [a for a in accounts if a.id == str(args.source_id)]
    if (args.source_id and not accounts) or names - {a.name.casefold() for a in accounts}:
        parser.error("creator needs an active Douyin follow and a known public profile")
    if args.post_url and len({a.profile_id for a in accounts}) != 1:
        parser.error("--post-url requires a single matching public profile")
    args.output.mkdir(parents=True, exist_ok=True)
    # A process crash releases the SQLite lock; overlapping writers cannot lose checkpoints.
    with closing(sqlite3.connect(args.output / ".writer.sqlite", timeout=0)) as guard:
        guard.execute("BEGIN IMMEDIATE")
        summary = []
        if not args.archive_only:
            try:
                collect_selected(accounts, args, summary)
            except SessionError as exc:
                raise SystemExit(f"session_error:{exc}") from None
            write_json(
                args.output
                / ("summary-selected.json" if names or args.source_id else "summary.json"),
                summary,
            )
        command = [
            "docker",
            "compose",
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "-e",
            TIMING_ENV,
            "-v",
            f"{ROOT}:/workspace:ro",
            "-v",
            f"{args.output.resolve()}:/history",
            "-w",
            "/workspace",
            "collector-store",
            "python",
            "-m",
            "scripts.archive_douyin_history",
            "--output",
            "/history",
        ]
        for name in args.handle or []:
            command.extend(["--handle", name])
        if args.source_id:
            command.extend(["--source-id", str(args.source_id)])
        raise SystemExit(subprocess.run(command, cwd=ROOT).returncode)


@contextmanager
def _page(member):
    if member:
        with reader_page("douyin", member) as page:
            yield page
        return
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            yield browser.new_page(timezone_id="Asia/Shanghai")
        finally:
            browser.close()


def collect_selected(accounts: list[DouyinSource], args, summary: list[dict]) -> None:
    """Collect each selected followed source. SessionError stops a signed-in manual request."""
    if not accounts:
        return
    member = getattr(args, "member", None)
    if member and (len(accounts) != 1 or not (args.latest_one or args.specified)):
        raise SessionError("browser_reader_not_configured")
    selected = {(a.id, a.profile_id) for a in accounts}
    with _page(member) as page:
        page.set_default_timeout(20000)
        page.set_default_navigation_timeout(40000)
        for profile in dict.fromkeys(a.profile_id for a in accounts):
            for account in followed_accounts(member):
                if account.profile_id != profile or (account.id, profile) not in selected:
                    continue
                row = collect(page, account, args.output, args)
                if member:
                    check_page("douyin", page)
                summary.append(row)
                print(f"{account.name}: {row['distinct_post_ids']} verified", flush=True)
                break


if __name__ == "__main__":
    main()
