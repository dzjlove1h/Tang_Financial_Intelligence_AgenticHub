"""Check the public detail page for each selected post and save observed media references."""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.error import HTTPError

from scripts.collect_x_history import ROOT, PublicIndex, write_json
from scripts.x_post_media import BASE, PostMediaPage


def inspect(client, post_id, handle):
    url = BASE + post_id
    try:
        page = PostMediaPage()
        page.feed(client.fetch(url))
        page.close()
        result = page.result(post_id, handle)
    except (OSError, HTTPException, ValueError) as error:
        reason = f"http_{error.code}" if isinstance(error, HTTPError) else str(error)
        result = {"status": "fetch_failed", "reason": reason, "assets": []}
    return {**result, "detail_url": url, "checked_at": datetime.now(UTC).isoformat()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all-posts", action="store_true", help="also inspect posts with text")
    parser.add_argument("--refresh", action="store_true", help="recheck confirmed media")
    args = parser.parse_args()
    folder = ROOT / ".local/x-history"
    watchlist = json.loads((ROOT / "docs/初始关注文档.json").read_text(encoding="utf-8"))
    handles = [account["用户名"] for account in watchlist["平台"]["X"]["账号"]]
    if not any((folder / f"{handle.lower()}.json").is_file() for handle in handles):
        parser.error("Run collect_x_history.py first to create the local post index.")
    client = PublicIndex(BASE)
    report = []
    for handle in handles:
        path = folder / f"{handle.lower()}.json"
        if not path.exists():
            continue
        state = json.loads(path.read_text(encoding="utf-8"))
        media_dir = folder / "media" / handle.lower()
        media_dir.mkdir(parents=True, exist_ok=True)
        for pid, post in state["posts"].items():
            observations = post["observations"].values()
            if not args.all_posts and any(o["public_text"] for o in observations):
                continue
            if not (pid.isascii() and pid.isdecimal() and len(pid) <= 20):
                raise ValueError(f"Unexpected post ID for {handle}: {pid!r}")
            cache = media_dir / f"{pid}.json"
            previous = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
            if args.refresh or previous.get("status") != "media_found":
                current = inspect(client, pid, handle)
                # Preserve earlier evidence if the detail page subsequently becomes unavailable.
                if previous.get("status") == "media_found" and current["status"] != "media_found":
                    previous["last_recheck"] = current
                else:
                    previous = current
                write_json(cache, previous)
            report.append(
                {
                    "handle": handle,
                    "post_id": pid,
                    "post_url": next(iter(observations))["post_url"],
                    **previous,
                }
            )
    filename = "media-all.json" if args.all_posts else "media-no-text.json"
    write_json(folder / filename, report)
    print(f"{len(report)} posts: {dict(Counter(row['status'] for row in report))}", flush=True)


if __name__ == "__main__":
    main()
