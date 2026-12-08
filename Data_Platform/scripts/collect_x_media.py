"""Check the public detail page for each selected post and save observed media references."""

import argparse
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.error import HTTPError

if __package__:
    from .x_post_media import BASE, PostMediaPage
    from .x_public_io import ROOT, PublicIndex, write_json
else:
    from x_post_media import BASE, PostMediaPage
    from x_public_io import ROOT, PublicIndex, write_json


def inspect(client, post_id, handle):
    url = BASE + post_id
    for attempt in range(2):
        try:
            page = PostMediaPage()
            html = client.fetch(url)
            for pos in range(0, len(html), 8192):
                page.feed(html[pos : pos + 8192])
                if page.started and not page.depth:
                    break
            page.close()
            result = page.result(post_id, handle)
            break
        except (OSError, HTTPException, ValueError) as error:
            if isinstance(error, HTTPError):
                reason = f"http_{error.code}"
                retry = error.code in (408, 429, 500, 502, 503, 504)
            else:
                reason = str(error)
                retry = isinstance(error, (OSError, HTTPException))
            if attempt or not retry:
                result = {"status": "fetch_failed", "reason": reason, "assets": []}
                break
    return {
        **result,
        "detail_url": url,
        "checked_at": datetime.now(UTC).isoformat(),
        "schema_version": 2,
    }


def check_post(client, media_dir, handle, post, refresh):
    pid = post["post_id"]
    if not re.fullmatch(r"[0-9]{1,20}", pid):
        raise ValueError(f"Unexpected post ID for {handle}: {pid!r}")
    cache = media_dir / f"{pid}.json"
    result = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    verified = {"no_media_exposed", "media_found"}
    if refresh or result.get("schema_version") != 2 or result.get("status") not in verified:
        current = inspect(client, pid, handle)
        if current["status"] not in verified:
            old = result if result.get("status") in verified else result.get("last_verified")
            if old:
                current["last_verified"] = old
        write_json(cache, current)
        result = current
    observations = list(post["observations"].values())
    index_text = max((obs["public_text"].strip() for obs in observations), key=len)
    detail_text = result.get("detail_text", "")
    has_text = any(
        re.sub(r"https?://\S+", "", value).strip() for value in (index_text, detail_text)
    )
    kinds = {asset["kind"] for asset in result["assets"]}
    if result["status"] not in verified:
        kinds.add("media_unknown")
    elif not kinds:
        kinds.add("no_media_exposed")
    if has_text:
        kinds.add("text")
    return {
        "handle": handle,
        "post_id": pid,
        "post_url": observations[0]["post_url"],
        "index_text": index_text,
        "has_text": has_text,
        "content_parts": sorted(kinds),
        **result,
    }


def scan_media(folder, handles, *, no_index_text=False, refresh=False, complete_list=True):
    client = PublicIndex(BASE, min_interval=0.25)
    report = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for handle in handles:
            path = folder / f"{handle.lower()}.json"
            if not path.exists():
                continue
            state = json.loads(path.read_text(encoding="utf-8"))
            media_dir = folder / "media" / handle.lower()
            media_dir.mkdir(parents=True, exist_ok=True)
            pending = [
                pool.submit(check_post, client, media_dir, handle, post, refresh)
                for post in state["posts"].values()
                if not no_index_text
                or not any(o["public_text"] for o in post["observations"].values())
            ]
            rows = [task.result() for task in pending]
            report.extend(rows)
            if not complete_list:
                write_json(media_dir / "report.json", rows)
            print(
                f"{handle}: {len(rows)} checked, {dict(Counter(r['status'] for r in rows))}",
                flush=True,
            )
    if complete_list:
        filename = "media-no-text.json" if no_index_text else "media-all.json"
        write_json(folder / filename, report)
    return report


def archive_results(folder, report, name="archive.json"):
    if not __package__ and str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from scripts.archive_x_media import archive_report

    results = archive_report(folder, report, name)
    if any(r["status"] != "ready" for r in results):
        raise SystemExit(f"Some media files could not be archived. See {folder / name}.")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--all-posts", action="store_true", help="inspect every post (default)")
    scope.add_argument(
        "--no-index-text", action="store_true", help="only inspect posts without index text"
    )
    parser.add_argument("--refresh", action="store_true", help="recheck verified posts")
    parser.add_argument("--references-only", action="store_true", help="skip file downloads")
    args = parser.parse_args()
    folder = ROOT / ".local/x-history"
    watchlist = json.loads((ROOT / "docs/初始关注文档.json").read_text(encoding="utf-8"))
    handles = [account["用户名"] for account in watchlist["平台"]["X"]["账号"]]
    if not any((folder / f"{handle.lower()}.json").is_file() for handle in handles):
        parser.error("Run collect_x_history.py first to create the local post index.")
    report = scan_media(folder, handles, no_index_text=args.no_index_text, refresh=args.refresh)
    if not args.references_only:
        archive_results(
            folder, report, "archive-no-text.json" if args.no_index_text else "archive.json"
        )


if __name__ == "__main__":
    main()
