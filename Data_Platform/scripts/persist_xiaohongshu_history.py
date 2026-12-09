"""Ingest a Xiaohongshu HTTP note or saved checkpoint into the data platform."""

import argparse
import json
import os
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg2
from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel

from app import object_store
from app.db import database
from app.ingestion import checksum, save_detail
from app.providers import ManualInput, import_manual
from app.storage import audit
from app.xiaohongshu_archive import archive_asset
from scripts.probe_xiaohongshu_http import AUTHOR, NATIVE_ID, ORIGIN, probe
from scripts.x_public_io import ROOT

DEFAULT_BASIS = "Local archive of a followed Xiaohongshu source at the operator's request"


class Note(BaseModel):
    """The fields the browser and HTTP checkpoints share."""

    source_url: str
    title: str = ""
    body_text: str = ""
    images: list[str] = []
    videos: list[str] = []
    has_video_player: bool = False


def read_notes(report: dict) -> tuple[str, dict[str, Note]]:
    """Check platform, author and stable note IDs or raise ValueError."""
    author = report.get("author_id", "")
    if report.get("platform") != "xiaohongshu" or not re.fullmatch(NATIVE_ID, author):
        raise ValueError("invalid_xiaohongshu_checkpoint")
    notes = {}
    for key, post in report["posts"].items():
        note = Note.model_validate(post["observations"]["xiaohongshu"])
        if (
            not re.fullmatch(NATIVE_ID, key)
            or key != post["post_id"]
            or note.source_url != f"{ORIGIN}/explore/{key}"
        ):
            raise ValueError("invalid_note_identity")
        notes[key] = note
    if not notes:
        raise ValueError("empty_xiaohongshu_checkpoint")
    return author, notes


def source_for(cursor, source_id: UUID, author: str) -> dict:
    """Resolve an active followed source matching this platform author, or raise ValueError."""
    cursor.execute(
        """SELECT s.id,coalesce(s.display_label,a.display_name) AS display_name,a.platform,
                  c.id AS config_id, coalesce(s.owner_id,s.created_by) AS actor_id
             FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
             JOIN data.collection_configs c ON c.source_id=s.id
            WHERE s.id=%s AND a.platform='xiaohongshu' AND s.business_status='active'
              AND (a.external_account_id=%s OR (a.external_account_id IS NULL
                AND (split_part(a.home_url,'?',1) IN (%s,%s) OR (%s AND lower(a.handle)='johndotcom'))))
              AND EXISTS(SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)
            FOR UPDATE OF s""",
        (
            str(source_id),
            author,
            f"{ORIGIN}/user/profile/{author}",
            f"{ORIGIN}/user/profile/{author}/",
            author == AUTHOR,
        ),
    )
    source = cursor.fetchone()
    if not source:
        raise ValueError("active_followed_source_does_not_match")
    return source


def enable_storage(cursor, source: dict, kinds: set[str], basis: str) -> None:
    """Initialize missing policies for this source using its existing member identity."""
    for kind in sorted(kinds):
        cursor.execute(
            """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,export_allowed,basis,changed_by)
               VALUES(%s,%s,true,false,%s,%s) ON CONFLICT DO NOTHING""",
            (source["id"], kind, basis, source["actor_id"]),
        )
        if cursor.rowcount:
            audit(cursor, source["id"], None, source["actor_id"], "policy_" + kind, basis)


def media_ids(urls: list[str]) -> list[str]:
    """Keep stable CDN asset names in gallery order, excluding expiring signatures."""
    return [urlsplit(url).path.rsplit("/", 1)[-1].split("!", 1)[0] for url in urls]


def stage_note(cursor, source: dict, key: str, note: Note, basis: str) -> tuple[dict, str | None]:
    """Save a changed note and return its content version plus any new intake ID."""
    item = ManualInput(
        platform="xiaohongshu",
        source_ref=source["id"],
        external_content_id=key,
        source_url=note.source_url,
        title=note.title,
        body_text=note.body_text,
        retention_basis=basis,
    )
    payload = item.model_dump(mode="json")
    metadata = {
        "xiaohongshu_media": {
            "images": media_ids(note.images),
            "videos": media_ids(note.videos),
            "has_video_player": note.has_video_player,
        }
    }
    identity = f"manual:{source['id']}:external:{key}"
    cursor.execute(
        """SELECT c.id,c.version,c.content_hash,c.status,v.body_erased_at,
                  data.body_visible(c.source_id,c.id,c.version) AS body_visible
           FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
           WHERE c.platform='xiaohongshu' AND c.identity_key=%s FOR UPDATE OF c""",
        (identity,),
    )
    current = cursor.fetchone()
    if current and (
        current["status"] != "active" or current["body_erased_at"] or not current["body_visible"]
    ):
        raise ValueError("withdrawn_note")
    snapshot = {
        k: payload[k]
        for k in ("title", "body_text", "source_url", "published_at", "external_content_id")
    }
    digest = checksum({**snapshot, **metadata})
    input_id = None
    if not current or current["content_hash"] != digest:
        version = current["version"] if current else 0
        attempt = uuid5(NAMESPACE_URL, f"xiaohongshu/{identity}/{version}/{digest}")
        import_manual(cursor, item, attempt)
        input_id = str(attempt)
        save_detail(cursor, {"id": input_id, "payload": payload}, source, metadata=metadata)
        cursor.execute(
            "SELECT id,version FROM data.contents WHERE platform='xiaohongshu' AND identity_key=%s",
            (identity,),
        )
        current = cursor.fetchone()
    return {
        "id": current["id"],
        "version": current["version"],
        "source_id": source["id"],
        "source_url": note.source_url,
        "external_content_id": key,
    }, input_id


def record_run(cursor, source: dict, inputs: list[str]) -> str:
    """Record completed note intake and mark it consumed by the shared workflow."""
    operation = str(uuid5(NAMESPACE_URL, "xiaohongshu-sync/" + "/".join(inputs)))
    cursor.execute(
        """INSERT INTO data.collection_runs(config_id,operation_id,mode,status,finished_at,
                                                discovered_count,detail_count,cursor_id)
           VALUES(%s,%s,'incremental','succeeded',clock_timestamp(),%s,%s,%s) RETURNING id""",
        (source["config_id"], operation, len(inputs), len(inputs), inputs[-1]),
    )
    run_id = cursor.fetchone()["id"]
    cursor.executemany(
        """INSERT INTO data.discovered_contents(config_id,input_id,first_run_id,state)
           VALUES(%s,%s,%s,'succeeded')""",
        [(source["config_id"], input_id, run_id) for input_id in inputs],
    )
    cursor.execute(
        """INSERT INTO data.source_sync_states(config_id,last_checked_at,last_success_at,last_new_content_at,last_cursor)
           VALUES(%s,now(),now(),now(),%s)
           ON CONFLICT(config_id) DO UPDATE SET last_checked_at=excluded.last_checked_at,
               last_success_at=excluded.last_success_at,last_new_content_at=excluded.last_new_content_at,
               last_cursor=excluded.last_cursor,consecutive_empty_runs=0
           WHERE source_sync_states.last_success_at IS NULL
              OR source_sync_states.last_success_at<=excluded.last_success_at""",
        (source["config_id"], inputs[-1]),
    )
    return run_id


def persist(report: dict, source_id: UUID, storage_basis: str | None = None) -> dict:
    """Persist verified notes and archive their assets, returning per-object outcomes."""
    author, notes = read_notes(report)
    with database() as cursor:
        source = source_for(cursor, source_id, author)
        if storage_basis:
            kinds = {"body", "raw"}
            if any(note.images for note in notes.values()):
                kinds.add("image")
            if any(note.videos for note in notes.values()):
                kinds.add("video")
            enable_storage(cursor, source, kinds, storage_basis)
        cursor.execute(
            "SELECT basis,storage_allowed FROM data.retention_policies WHERE source_id=%s AND kind='body' FOR SHARE",
            (source["id"],),
        )
        policy = cursor.fetchone()
        if not policy or not policy["storage_allowed"]:
            raise ValueError("body_storage_not_enabled")
        staged = {
            key: stage_note(cursor, source, key, note, policy["basis"])
            for key, note in notes.items()
        }
        inputs = [input_id for _, input_id in staged.values() if input_id]
        run_id = record_run(cursor, source, inputs) if inputs else None

    object_store.ensure_bucket()
    counts = Counter()
    failures = []
    for key, note in notes.items():
        content = staged[key][0]
        raw = {
            "author_id": author,
            "note_id": key,
            **note.model_dump(exclude={"images", "videos"}),
            "image_count": len(note.images),
            "video_url_count": len(note.videos),
        }
        groups = {
            "raw": [{"role": "raw", "document": raw}],
            "image": [{"role": "image", "urls": [url]} for url in note.images],
            "video": [{"role": "video", "urls": [url]} for url in note.videos],
        }
        for role, assets in groups.items():
            for slot, asset in enumerate(assets):
                try:
                    status = archive_asset(content, asset, slot)["status"]
                except (
                    OSError,
                    ValueError,
                    psycopg2.Error,
                    BotoCoreError,
                    ClientError,
                    S3UploadFailedError,
                ) as error:
                    reason = str(error)
                    status = (
                        reason
                        if type(error) is ValueError and reason.isascii() and reason.isidentifier()
                        else type(error).__name__
                    )
                if status == "ready":
                    counts[role] += 1
                else:
                    failures.append({"note_id": key, "role": role, "slot": slot, "status": status})
    return {
        "notes": [
            {"note_id": k, "content_id": c["id"], "version": c["version"]}
            for k, (c, _) in staged.items()
        ],
        "new_versions": len(inputs),
        "run_id": run_id,
        "ready": dict(counts),
        "failures": failures,
    }


def main() -> int:
    """Accept a local checkpoint or fetch one detail URL, then write to PostgreSQL and RustFS."""
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--checkpoint", type=Path)
    source.add_argument("--url")
    parser.add_argument("--source-id", type=UUID, required=True)
    parser.add_argument("--author-id", default=AUTHOR)
    parser.add_argument("--enable-storage", action="store_true")
    parser.add_argument("--basis", default=DEFAULT_BASIS)
    args = parser.parse_args()
    path = args.checkpoint
    try:
        if args.url:
            result = probe(args.url, args.author_id, os.getenv("DP_XHS_COOKIE", ""), save=True)
            if result["state"] != "note_detail":
                print(json.dumps(result))
                return 1
            path = ROOT / result["file"]
        report = json.loads(path.read_text(encoding="utf-8"))
        result = persist(
            report, args.source_id, args.basis.strip() if args.enable_storage else None
        )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        psycopg2.Error,
        BotoCoreError,
        ClientError,
    ) as error:
        reason = (
            str(error)
            if type(error) is ValueError and str(error).isidentifier()
            else type(error).__name__
        )
        print(json.dumps({"status": "failed", "reason": reason}))
        return 1
    print(json.dumps(result, default=str))
    return int(bool(result["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
