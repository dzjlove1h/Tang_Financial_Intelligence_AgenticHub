"""Recover media for existing observations and archive files with per-article receipts."""

import hashlib
import os
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

from botocore.exceptions import BotoCoreError, ClientError

from app import object_store
from app.media_archive import archive_asset
from scripts.wechat_articles import MEDIA_VERSION, archive_page, article_id, rss_articles
from scripts.wechat_media import downloadable
from scripts.x_public_io import PublicIndex, write_json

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


def restore_media(
    state: dict, path: Path, clients: dict, curated_feed: str | None, selected_id: str | None = None
) -> dict[str, str]:
    """Restore attachments by article ID and return per-source failures; disk errors may propagate."""
    pending = {}
    for key, entry in state["articles"].items():
        if selected_id and key != selected_id:
            continue
        for index, obs in entry["observations"].items():
            if obs.get("media_version") != MEDIA_VERSION:
                pending.setdefault((index, obs["index_url"]), set()).add(key)
    errors = {}
    for (index, url), keys in pending.items():
        origin = "https://" + urlsplit(url).netloc
        if not (
            (index == "rss" and url == curated_feed)
            or (
                index == "feedly"
                and url.startswith("https://cloud.feedly.com/v3/streams/contents?")
            )
        ):
            errors[url] = "unverified_index"
            continue
        if origin not in clients:
            clients[origin] = PublicIndex(origin)
        try:
            raw = clients[origin].fetch(url)
            if index == "rss":
                rows = rss_articles(raw, state["account"])
            else:
                rows, _, _ = archive_page(raw, state["account"], state["feed_url"])
            for row in rows:
                if row and row["article_id"] in keys:
                    obs = state["articles"][row["article_id"]]["observations"][index]
                    obs.update(assets=row["assets"], media_version=MEDIA_VERSION)
                    keys.discard(row["article_id"])
            if keys:
                errors[url] = "article_no_longer_in_window"
            write_json(path, state)
        except (OSError, HTTPException, ValueError, ParseError, KeyError) as exc:
            errors[url] = str(exc)
    return errors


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
            assets = {}
            checked = False
            for obs in entry["observations"].values():
                if obs["account"] != state["account"] or article_id(obs["article_url"]) != key:
                    raise ValueError("article_identity_mismatch")
                if obs.get("media_version") != MEDIA_VERSION:
                    continue
                checked = True
                for asset in obs.get("assets", []):
                    assets[(asset["role"], asset["url"], asset["marker"])] = asset
            unknown += not checked
            referenced += len(assets)
            roles = [a["role"] for a in assets.values()]
            articles_by_role.update(set(roles))
            references_by_role.update(roles)
            if references_only or not checked:
                continue
            path = directory / (digest(key) + ".json")
            prefix = directory.name + "/" + digest(key)
            jobs = [a for a in assets.values() if a["downloadable"]]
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
                    "references": [a for a in assets.values() if not a["downloadable"]],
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
