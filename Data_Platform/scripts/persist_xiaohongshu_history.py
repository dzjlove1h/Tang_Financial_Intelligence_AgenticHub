"""Ingest a followed Xiaohongshu account, note URL or checkpoint into the data platform."""

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg2
from boto3.exceptions import S3UploadFailedError
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import BaseModel, Field

from app import object_store
from app.content_archive import content_asset_id
from app.db import database
from app.ingestion import checksum, save_detail
from app.providers import ManualInput, import_manual
from app.xiaohongshu_archive import archive_asset
from scripts.collector_persistence import enable_storage, record_run
from scripts.collector_timing import measure_stage
from scripts.probe_xiaohongshu_http import (
    AUTHOR,
    NATIVE_ID,
    ORIGIN,
    checked_page,
    checkpoint,
    fetch_note,
    latest_note,
    probe,
    profile_notes,
)
from scripts.x_public_io import ROOT

DEFAULT_BASIS = "Local archive of a followed Xiaohongshu source at the operator's request"
STOP_STATES = {"login_required", "access_denied", "rate_limited", "cross_origin_redirect"}


class Note(BaseModel):
    """The fields the browser and HTTP checkpoints share."""

    source_url: str
    title: str = ""
    body_text: str = ""
    published_at: str | None = None
    images: list[str] = []
    videos: list[str] = []
    video_id: str | None = Field(default=None, pattern=r"^[0-9]{1,30}$")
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


def media_ids(urls: list[str]) -> list[str]:
    """Keep stable CDN asset names in gallery order, excluding expiring signatures."""
    return [urlsplit(url).path.rsplit("/", 1)[-1].split("!", 1)[0] for url in urls]


def note_identity(source_id: UUID | str, note_id: str) -> str:
    """Return the shared manual-ingestion identity for this platform note and source."""
    return f"manual:{source_id}:external:{note_id}"


def stage_note(cursor, source: dict, key: str, note: Note, basis: str) -> tuple[dict, str | None]:
    """Save a changed note and return its content version plus any new intake ID."""
    item = ManualInput(
        platform="xiaohongshu",
        source_ref=source["id"],
        external_content_id=key,
        source_url=note.source_url,
        title=note.title,
        body_text=note.body_text,
        published_at=note.published_at,
        retention_basis=basis,
    )
    payload = item.model_dump(mode="json")
    metadata = {
        "xiaohongshu_media": {
            "images": media_ids(note.images),
            "videos": ["video:" + note.video_id]
            if note.video_id and len(note.videos) == 1
            else media_ids(note.videos),
            "has_video_player": note.has_video_player,
        }
    }
    identity = note_identity(source["id"], key)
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


def persist(report: dict, source_id: UUID, storage_basis: str | None = None) -> dict:
    """Persist verified notes and archive their assets, returning per-object outcomes."""
    author, notes = read_notes(report)
    with measure_stage("ingestion"), database() as cursor:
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

    with measure_stage("archive"):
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
            "image": [
                {"role": "image", "urls": [url], "poster": note.has_video_player and i == 0}
                for i, url in enumerate(note.images)
            ],
            "video": [{"role": "video", "urls": [url]} for url in note.videos],
        }
        for role, assets in groups.items():
            for slot, asset in enumerate(assets):
                try:
                    with measure_stage("archive"):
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


def resolve_account(name: str, source_id: UUID | None) -> tuple[UUID, str, str | None]:
    """Find one followed source and its verified profile or raise ValueError."""
    selected_id = str(source_id) if source_id else None
    with database() as cursor:
        cursor.execute(
            """SELECT s.id,a.external_account_id,a.home_url,a.handle
               FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
               WHERE a.platform='xiaohongshu' AND s.business_status='active'
                 AND (%s::uuid IS NULL OR s.id=%s::uuid)
                 AND (s.display_label=%s OR a.display_name=%s OR lower(a.handle)=lower(%s))
                 AND EXISTS(SELECT 1 FROM data.source_subscriptions f
                            WHERE f.source_id=s.id AND f.is_following)
               LIMIT 2""",
            (selected_id, selected_id, name, name, name.removeprefix("@")),
        )
        accounts = cursor.fetchall()
        if len(accounts) != 1:
            raise ValueError("ambiguous_source" if accounts else "account_not_configured")
        account = accounts[0]
        author = account["external_account_id"]
        expected_handle = None
        if author is None:
            match = re.fullmatch(
                rf"{re.escape(ORIGIN)}/user/profile/({NATIVE_ID})/?",
                (account["home_url"] or "").split("?", 1)[0],
            )
            if match:
                author = match[1]
            elif (account["handle"] or "").lower() == "johndotcom":
                author, expected_handle = AUTHOR, "johndotcom"
        if not re.fullmatch(NATIVE_ID, author or ""):
            raise ValueError("author_identity_unverified")
        target = UUID(str(account["id"]))
        source_for(cursor, target, author)
    return target, author, expected_handle


def existing_notes(source_id: UUID, ids: list[str]) -> dict[str, str]:
    """Return completed or withdrawn notes. Missing archive slots remain eligible for retry."""
    if not ids:
        return {}
    with database() as cursor:
        cursor.execute(
            """SELECT c.id,c.external_content_id,c.version,c.status,v.body_erased_at,
                      data.body_visible(c.source_id,c.id,c.version) AS body_visible,
                      v.snapshot->'xiaohongshu_media' AS media,
                      ARRAY(SELECT o.id::text FROM data.content_objects o
                            WHERE o.content_id=c.id AND o.version=c.version
                              AND (o.status IN ('ready','deleting','deleted') OR o.expires_at<=now()))
                        AS finished_objects
               FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
               WHERE c.platform='xiaohongshu' AND c.identity_key=ANY(%s)""",
            ([note_identity(source_id, note_id) for note_id in ids],),
        )
        rows = cursor.fetchall()
    existing = {}
    for row in rows:
        key = row["external_content_id"]
        if row["status"] != "active" or row["body_erased_at"] or not row["body_visible"]:
            existing[key] = "withdrawn"
            continue
        media = row["media"]
        if media is None:
            existing[key] = "stored"
            continue
        counts = {"raw": 1, "image": len(media["images"]), "video": len(media["videos"])}
        expected = {
            content_asset_id("xiaohongshu", row["id"], row["version"], role, slot)
            for role, count in counts.items()
            for slot in range(count)
        }
        if expected.issubset(row["finished_objects"]):
            existing[key] = "stored"
    return existing


def collect_account(
    name: str,
    source_id: UUID | None,
    cookie: str,
    limit: int,
    storage_basis: str | None = None,
    *,
    latest_one: bool = False,
) -> dict:
    """Ingest eligible notes from the verified profile's first page and report partial failures."""
    with measure_stage("discovery"):
        target, author, handle = resolve_account(name, source_id)
        profile_url = f"{ORIGIN}/user/profile/{author}"
        page, status = checked_page(profile_url, cookie)
        user = page.get("user") or {}
        basic = (user.get("userPageData") or {}).get("basicInfo") or {}
        if not page or not basic or not isinstance(user.get("notes"), list):
            return {"account": name, "failures": [status]}
        if (basic.get("userId") or author) != author or (
            handle and str(basic.get("redId", "")).casefold() != handle
        ):
            raise ValueError("author_mismatch")
        candidates = profile_notes(page)
        if latest_one:
            if basic.get("userId") != author:
                raise ValueError("author_identity_unverified")
            newest = latest_note(page, author)
            candidates = {newest: candidates[newest]}
        known = existing_notes(target, list(candidates))
        if latest_one and newest in known:
            if known[newest] != "stored":
                raise ValueError("withdrawn_note")
            return {"latest_note_id": newest, "new_versions": 0, "attempted": 0, "failures": []}
    observations = {}
    articles = []
    failures = []
    attempted = 0
    for key, token in candidates.items():
        if key in known:
            continue
        if attempted == limit:
            break
        if not token:
            failures.append({"note_id": key, "state": "missing_profile_note_link"})
            continue
        query = urlencode({"xsec_token": token, "xsec_source": "pc_user"})
        attempted += 1
        with measure_stage("detail"):
            status, observation = fetch_note(f"{profile_url}/{key}?{query}", author, cookie)
        if observation is None:
            failures.append({**status, "note_id": key})
            if status["state"] in STOP_STATES:
                break
            continue
        if latest_one and not observation.get("published_at"):
            failures.append({"note_id": key, "state": "publication_time_missing"})
            continue
        observations[key] = observation
        articles.append({**status, "source_url": observation["source_url"]})
    saved = (
        persist(checkpoint(author, observations), target, storage_basis)
        if observations
        else {"notes": [], "new_versions": 0, "run_id": None, "ready": {}, "failures": []}
    )
    return {
        **saved,
        "account": name,
        "source_id": target,
        "scope": "profile_first_page",
        "latest_note_id": newest if latest_one else None,
        "discovered": len(candidates),
        "already_stored": sum(state == "stored" for state in known.values()),
        "withdrawn": sum(state == "withdrawn" for state in known.values()),
        "attempted": attempted,
        "articles": articles,
        "failures": failures + saved["failures"],
    }


def main() -> int:
    """Write an account's new notes, one note URL or a local checkpoint to shared storage."""
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--checkpoint", type=Path)
    source.add_argument(
        "--browser-note", action="store_true", help="Read one verified local note on stdin"
    )
    source.add_argument("--url")
    source.add_argument("--account", help="exact name or handle of a followed Xiaohongshu account")
    parser.add_argument("--source-id", type=UUID, help="required outside account mode")
    parser.add_argument("--author-id", help="verified author ID for --url")
    parser.add_argument(
        "--limit", type=int, help="detail requests in account mode (default 5, 1–20)"
    )
    parser.add_argument(
        "--latest-one", action="store_true", help="require a single newest dated profile note"
    )
    parser.add_argument("--enable-storage", action="store_true")
    parser.add_argument("--basis", default=DEFAULT_BASIS)
    args = parser.parse_args()
    if args.account is None and args.source_id is None:
        parser.error("--source-id is required with --url or --checkpoint")
    if args.account is not None and (not args.account.strip() or args.author_id is not None):
        parser.error("--account requires a name and resolves the author from the followed source")
    if args.limit is not None and (args.account is None or not 1 <= args.limit <= 20):
        parser.error("--limit requires --account and must be between 1 and 20")
    cookie = os.getenv("DP_XHS_COOKIE", "").strip()
    basis = args.basis.strip() if args.enable_storage else None
    try:
        if args.browser_note:
            report = json.loads(sys.stdin.buffer.read(8_000_001))
            author, notes = read_notes(report)
            if len(notes) != 1 or args.enable_storage:
                raise ValueError("one_note_required")
            key = next(iter(notes))
            with database() as cursor:
                source_for(cursor, args.source_id, author)
            known = existing_notes(args.source_id, [key])
            if key in known and known[key] != "stored":
                raise ValueError("withdrawn_note")
            result = (
                {"new_versions": 0, "failures": []}
                if key in known
                else persist(report, args.source_id)
            )
            result["latest_note_id"] = key
        elif args.account is not None:
            result = collect_account(
                args.account.strip(),
                args.source_id,
                cookie,
                args.limit or 5,
                basis,
                latest_one=args.latest_one,
            )
        else:
            path = args.checkpoint
            if args.url:
                result = probe(args.url, args.author_id or AUTHOR, cookie, save=True)
                if result["state"] != "note_detail":
                    print(json.dumps(result))
                    return 1
                path = ROOT / result["file"]
            report = json.loads(path.read_text(encoding="utf-8"))
            result = persist(report, args.source_id, basis)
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
