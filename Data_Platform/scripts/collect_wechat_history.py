"""Collect public WeChat article history for actively followed sources."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from xml.etree.ElementTree import ParseError

from scripts.archive_wechat_media import account_lock, process_media, restore_media
from scripts.persist_wechat_history import enable_storage, persist
from scripts.wechat_articles import archive_page, rss_articles
from scripts.x_public_io import ROOT, PublicIndex, write_json

CLOUD = "https://cloud.feedly.com"
REGISTRY = ROOT / "docs/wechat-feeds.json"
PAGE_SIZE = 20
READ_ERRORS = (OSError, HTTPException, ValueError, ParseError, KeyError, TypeError, OverflowError)


def followed_accounts() -> list[str]:
    """Read the current subscriptions using the same scope as the X collector."""
    import psycopg2

    with psycopg2.connect(connect_timeout=4) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT a.display_name FROM data.source_accounts a
            JOIN data.sources s ON s.account_id=a.id
            JOIN data.source_subscriptions sub ON sub.source_id=s.id
            WHERE a.platform='wechat' AND s.business_status='active' AND sub.is_following
            ORDER BY a.display_name
        """)
        return [row[0] for row in cur]


def discover_feed(name, cloud):
    query = urlencode({"query": name, "count": 20})
    result = json.loads(cloud.fetch(f"{CLOUD}/v3/search/feeds?{query}"))
    matches = set()
    for row in result["results"]:
        if row.get("title", "").removeprefix("微信公众号-").strip() != name:
            continue
        feed = row.get("feedId", "").removeprefix("feed/")
        if feed.startswith(("https://", "http://")) and any(
            word in feed.lower() for word in ("wechat", "weixin", "wewe-rss", "werss")
        ):
            matches.add(feed)
    if len(matches) > 1:
        raise ValueError("ambiguous_feed")
    return next(iter(matches), None)


def merge(state, rows, index, url):
    seen = datetime.now(UTC).isoformat()
    for row in rows:
        if row is not None:
            entry = state["articles"].setdefault(row["article_id"], {"observations": {}})
            entry["observations"][index] = {**row, "index_url": url, "seen_at": seen}


def backfill(state, path, cloud, pages):
    feed = state["feed_url"]
    progress = state["indexes"].setdefault("feedly", {})
    for _ in range(pages):
        params = {"streamId": "feed/" + feed, "ranked": "oldest", "count": PAGE_SIZE}
        cursor = progress.get("cursor", {})
        params.update(cursor)
        url = CLOUD + "/v3/streams/contents?" + urlencode(params)
        rows, times, continuation = archive_page(cloud.fetch(url), state["account"], feed)
        merge(state, rows, "feedly", url)
        progress["checked_at"] = datetime.now(UTC).isoformat()
        if continuation:
            next_cursor = {**cursor, "continuation": continuation}
        elif len(times) >= PAGE_SIZE:
            # Include the boundary millisecond: multi-article pushes share timestamps.
            next_cursor = {"newerThan": max(times) - 1}
        else:
            progress["result"] = "archive_window_read" if times or cursor else "empty_archive"
            # A later refresh starts at the last observed time.
            if times:
                progress["cursor"] = {"newerThan": max(times) - 1}
            break
        if next_cursor == cursor or (
            "newerThan" in next_cursor and next_cursor["newerThan"] < cursor.get("newerThan", 0)
        ):
            progress["result"] = "stalled_cursor"
            break
        progress.update(cursor=next_cursor, result="page_limit")
        write_json(path, state)


def collect(name, feed, output, clients, resume, pages, from_start=False):
    filename = hashlib.sha256(name.encode()).hexdigest()[:24] + ".json"
    path = output / filename
    state = (
        json.loads(path.read_text("utf-8"))
        if path.exists()
        else {
            "account": name,
            "indexes": {},
            "articles": {},
        }
    )
    cloud = clients[CLOUD]
    try:
        url = feed or state.get("feed_url") or discover_feed(name, cloud)
        if not url:
            raise ValueError("no_matching_feed")
        if state.get("feed_url") != url:
            state["indexes"] = {}
        elif from_start:
            state["indexes"].pop("feedly", None)
        state.update(feed_url=url, discovery="matched")
    except READ_ERRORS as err:
        state["discovery"] = str(err)
        url = None
    if url:
        # Only curated URLs are accessed directly. Discovery uses the named archive.
        if feed and not (resume and state["indexes"].get("rss", {}).get("result") == "read"):
            try:
                origin = "https://" + urlsplit(feed).netloc
                if origin not in clients:
                    clients[origin] = PublicIndex(origin)
                rows = rss_articles(clients[origin].fetch(feed), name)
                merge(state, rows, "rss", feed)
                state["indexes"]["rss"] = {"result": "read", "matched": sum(bool(r) for r in rows)}
            except READ_ERRORS as err:
                state["indexes"]["rss"] = {"result": str(err)}
            write_json(path, state)
        if not (
            resume and state["indexes"].get("feedly", {}).get("result") == "archive_window_read"
        ):
            try:
                backfill(state, path, cloud, pages)
            except READ_ERRORS as err:
                state["indexes"].setdefault("feedly", {})["result"] = str(err)
    write_json(path, state)
    observations = [a["observations"].values() for a in state["articles"].values()]
    dates = [o["published_at"] for obs in observations for o in obs if o["published_at"]]
    return {
        "account": name,
        "file": filename,
        "distinct_articles": len(observations),
        "with_public_text": sum(any(o["public_text"] for o in obs) for obs in observations),
        "earliest": min(dates, default=None),
        "latest": max(dates, default=None),
        "discovery": state["discovery"],
        "indexes": state["indexes"],
        "full_history_verified": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", action="append", help="exact followed account name")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/wechat-history")
    parser.add_argument(
        "--max-pages", type=int, default=5, help="archive pages per account per run"
    )
    parser.add_argument("--resume", action="store_true", help="skip previously completed windows")
    parser.add_argument("--from-start", action="store_true", help="recheck oldest archived page")
    parser.add_argument(
        "--media-only", action="store_true", help="process previously collected articles"
    )
    parser.add_argument(
        "--references-only", action="store_true", help="record media without downloading"
    )
    parser.add_argument("--article-id", help="limit media archival to one existing article")
    parser.add_argument(
        "--retry-missing",
        action="store_true",
        help="retry transfers without rechecking files already marked ready",
    )
    parser.add_argument(
        "--enable-storage",
        action="store_true",
        help="initialize missing local retention policies for followed sources with checkpoints",
    )
    args = parser.parse_args()
    if args.enable_storage and not args.media_only:
        parser.error("--enable-storage requires --media-only")
    if args.retry_missing and (not args.media_only or args.references_only or args.enable_storage):
        parser.error("--retry-missing requires --media-only and file archival")
    accounts = followed_accounts()
    selected = set(args.account or accounts)
    if selected - set(accounts) or args.max_pages < 1:
        parser.error("select active followed accounts and a positive page limit")
    if args.article_id and not (args.media_only and len(selected) == 1):
        parser.error("--article-id requires --media-only and one account")
    registry = json.loads(REGISTRY.read_text("utf-8"))
    clients = {CLOUD: PublicIndex(CLOUD)}
    args.output.mkdir(parents=True, exist_ok=True)
    summary = []
    for name in accounts:
        if name in selected and name in followed_accounts():
            lock_path = args.output / (hashlib.sha256(name.encode()).hexdigest()[:24] + ".lock")
            with account_lock(lock_path):
                if args.media_only:
                    filename = hashlib.sha256(name.encode()).hexdigest()[:24] + ".json"
                    row = {"account": name, "file": filename}
                    if not (args.output / filename).exists():
                        if args.enable_storage and args.account:
                            enable_storage(name)
                            continue
                        if args.article_id:
                            parser.error("article not previously collected")
                        continue
                else:
                    row = collect(
                        name,
                        registry.get(name),
                        args.output,
                        clients,
                        args.resume,
                        args.max_pages,
                        args.from_start,
                    )
                path = args.output / row["file"]
                state = json.loads(path.read_text("utf-8"))
                if args.article_id and args.article_id not in state["articles"]:
                    parser.error("article not previously collected")
                if state["account"] != name:
                    raise ValueError("checkpoint_account_mismatch")
                if args.enable_storage:
                    enable_storage(name)
                    continue
                row["media_page_errors"] = restore_media(
                    state, path, clients, registry.get(name), args.article_id
                )
                row["media"] = process_media(args.output, state, True, args.article_id)
                row["persistence"] = persist(
                    state, args.references_only, args.article_id, retry_missing=args.retry_missing
                )
                row["media"]["verified_files"] = sum(
                    value for role, value in row["persistence"]["ready"].items() if role != "raw"
                )
                row["media"]["unverified_files"] = sum(
                    f["role"] != "raw" for f in row["persistence"]["failures"]
                )
                if not args.article_id:
                    receipts = args.output / "persistence"
                    receipts.mkdir(exist_ok=True)
                    write_json(receipts / path.name, row["persistence"])
                summary.append(row)
                count = 1 if args.article_id else len(state["articles"])
                print(
                    f"{name}: {count} articles; {row['persistence']['ready']}; {len(row['persistence']['failures'])} failed",
                    flush=True,
                )
    if args.enable_storage:
        return
    report = "media" if args.media_only else "summary"
    if args.article_id:
        report = "media-article-" + hashlib.sha256(args.article_id.encode()).hexdigest()[:24]
    write_json(args.output / (report + ("-selected.json" if args.account else ".json")), summary)
    if any(row["persistence"]["failures"] for row in summary):
        raise SystemExit("Some objects remain unverified; see persistence.failures in the report.")


if __name__ == "__main__":
    main()
