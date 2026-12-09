"""Archive known media from saved observations with per-article receipts."""

import hashlib
import os
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from app import object_store
from app.media_archive import archive_asset
from scripts.wechat_articles import checked_assets
from scripts.wechat_media import downloadable
from scripts.x_public_io import write_json

BUCKET = "tang-wechat-media-local"


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def account_lock(path: Path) -> Iterator[None]:
    """Serialize checkpoint updates and media receipts for one account."""
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            from fcntl import LOCK_EX, flock

            flock(stream, LOCK_EX)
        yield


def process_media(
    folder: Path, state: dict, references_only: bool, selected_id: str | None = None
) -> dict:
    """Count references and verify requested files; raise ValueError on mismatched article identity."""
    account = state["account"]
    directory = folder / "media" / digest(account)[:24]
    directory.mkdir(parents=True, exist_ok=True)
    ready = failed = referenced = unknown = 0
    articles_by_role = Counter()
    references_by_role = Counter()
    store_error = None
    if not references_only:
        try:
            object_store.ensure_bucket(BUCKET)
        except (BotoCoreError, ClientError) as exc:
            store_error = str(exc)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key, entry in state["articles"].items():
            if selected_id and key != selected_id:
                continue
            checked, assets = checked_assets(account, key, entry["observations"])
            unknown += not checked
            referenced += len(assets)
            roles = [a["role"] for a in assets]
            articles_by_role.update(set(roles))
            references_by_role.update(roles)
            if references_only or not checked:
                continue
            path = directory / (digest(key) + ".json")
            prefix = directory.name + "/" + digest(key)
            jobs = [a for a in assets if a["downloadable"]]
            futures = [
                (
                    a,
                    pool.submit(
                        archive_asset, folder, a, prefix, BUCKET, downloadable, store_error
                    ),
                )
                for a in jobs
            ]
            records = []
            for asset, future in futures:
                try:
                    result = future.result()
                except (OSError, ValueError, HTTPException, BotoCoreError, ClientError) as exc:
                    result = {"status": "failed", "reason": str(exc)}
                records.append({**asset, **result})
                ready += result["status"] == "ready"
                failed += result["status"] != "ready"
            write_json(
                path,
                {
                    "account": state["account"],
                    "article_id": key,
                    "bucket": BUCKET,
                    "objects": records,
                    "references": [a for a in assets if not a["downloadable"]],
                },
            )
    return {
        "references": referenced,
        "articles_by_role": dict(articles_by_role),
        "references_by_role": dict(references_by_role),
        "uninspected_articles": unknown,
        "verified_files": ready,
        "unverified_files": failed,
    }
