"""Create a resumable local file and RustFS archive of identified X media."""

import argparse
import fcntl
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from urllib.error import HTTPError

from botocore.exceptions import BotoCoreError, ClientError

from app import object_store
from app.x_archive import ARCHIVE_BUCKET, archive_file, valid_url
from scripts.x_public_io import ROOT, followed_x_handles, write_json


def attachments(row):
    handle, pid = row["handle"], row["post_id"]
    if not (
        row["status"] == "media_found"
        and re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle)
        and re.fullmatch(r"[0-9]{1,20}", pid)
        and row.get("page_author", "").casefold() == handle.casefold()
        and row["post_url"].lower().rstrip("/")
        in {f"https://{host}/{handle.lower()}/status/{pid}" for host in ("x.com", "twitter.com")}
    ):
        return []
    result = []
    for asset in row["assets"]:
        if asset["kind"] == "image":
            result.append(
                ("cover" if asset.get("role") == "cover" else "image", "image", asset["url"])
            )
        elif asset["kind"] == "video":
            videos = [url for url in asset["variants"] if valid_url(url, "video")]
            # The indexed player lists variants of the same video.
            role = "player" if asset.get("reference_only") else "video"
            result.append((role, "video", videos[0] if videos else ""))
            if asset.get("poster_url"):
                result.append(("poster", "image", asset["poster_url"]))
    return list(dict.fromkeys(result))


def download(folder, job, store_error=None):
    for attempt in range(3):
        try:
            return {**job, **archive_file(folder, job, store_error)}
        except (OSError, HTTPException) as error:
            if isinstance(error, HTTPError) and error.code not in (408, 429, 500, 502, 503, 504):
                break_reason = str(error)
                break
            break_reason = str(error)
            if attempt < 2:
                time.sleep(2**attempt)
        except Exception as error:
            break_reason = str(error)
            break
    return {**job, "status": "failed", "reason": break_reason}


def archive_report(folder, rows, name="archive.json"):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".archive.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        store_error = None
        try:
            object_store.ensure_bucket(ARCHIVE_BUCKET)
        except (BotoCoreError, ClientError) as error:
            store_error = str(error)
        jobs = [
            {
                "handle": r["handle"],
                "post_id": r["post_id"],
                "post_url": r["post_url"],
                "role": role,
                "kind": kind,
                "url": url,
            }
            for r in rows
            for role, kind, url in attachments(r)
            if role != "player"
        ]
        records = []
        progress = folder / name.replace(".json", "-progress.json")
        write_json(progress, {"state": "running", "total": len(jobs), "completed": 0})
        with ThreadPoolExecutor(max_workers=6) as pool:
            for record in pool.map(lambda job: download(folder, job, store_error), jobs):
                records.append(record)
                if len(records) % 100 == 0:
                    counts = Counter(r["status"] for r in records)
                    write_json(
                        progress,
                        {
                            "state": "running",
                            "total": len(jobs),
                            "completed": len(records),
                            "counts": dict(counts),
                        },
                    )
                    print(
                        f"{len(records)}/{len(jobs)}: {dict(counts)}",
                        flush=True,
                    )
        counts = Counter(r["status"] for r in records)
        verified = [r for r in records if r["status"] == "ready"]
        write_json(
            folder / name,
            {
                "bucket": ARCHIVE_BUCKET,
                "posts_with_downloads": len({r["post_id"] for r in verified}),
                "verified_by_role": dict(Counter(r["role"] for r in verified)),
                "verified_bytes": sum(r["bytes"] for r in verified),
                "counts": dict(counts),
                "objects": records,
            },
        )
        write_json(
            progress,
            {
                "state": "complete" if counts["ready"] == len(jobs) else "partial",
                "total": len(jobs),
                "completed": len(records),
                "counts": dict(counts),
            },
        )
    print(f"{name}: {dict(counts)}", flush=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    folder = ROOT / ".local/x-history"
    rows = json.loads((folder / "media-all.json").read_text(encoding="utf-8"))
    followed = set(followed_x_handles())
    records = archive_report(folder, [row for row in rows if row["handle"].lower() in followed])
    if any(r["status"] != "ready" for r in records):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
