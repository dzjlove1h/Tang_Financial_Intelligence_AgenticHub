"""Map verified X posts and local receipts to versioned articles without AI processing."""

import hashlib
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from botocore.exceptions import BotoCoreError, ClientError
from psycopg2.extras import Json

from app import object_store
from app.content_archive import archive_content_asset
from app.db import database
from app.ingestion import checksum, save_detail
from app.media_archive import CHUNK, media_key, media_type
from app.providers import ManualInput, import_manual
from app.reading_images import inspect_image
from app.x_archive import ARCHIVE_BUCKET, valid_url
from scripts.archive_x_media import attachments
from scripts.collect_x_history import POST
from scripts.collector_persistence import enable_storage, record_run
from scripts.collector_timing import measure_stage

BASIS = "Operator-requested local reading of followed public X posts"
VERIFIED = {"media_found", "no_media_exposed"}
SOURCES = """SELECT s.id,s.org_id,coalesce(s.owner_id,s.created_by) AS actor_id,
                    lower(a.handle) AS handle,a.platform,c.id AS config_id,
                    coalesce(s.display_label,a.display_name) AS display_name
             FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
             JOIN data.collection_configs c ON c.source_id=s.id
             WHERE a.platform='x' AND c.provider_id='manual-x' AND s.business_status='active'
               AND EXISTS (SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)"""


@dataclass(frozen=True)
class Post:
    handle: str
    key: str
    body: str
    published: datetime
    time_source: str
    assets: list[dict]


def publication(key: str, observations: list[dict]) -> tuple[datetime, str]:
    """Cross-check a public timestamp against X Snowflake milliseconds or raise ValueError."""
    if not re.fullmatch(r"[1-9]\d{14,18}", key, re.ASCII) or int(key) >= 1 << 63:
        raise ValueError("invalid_x_id")
    timestamp = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
        milliseconds=(int(key) >> 22) + 1288834974657
    )
    if timestamp > datetime.now(UTC) + timedelta(minutes=5):
        raise ValueError("future_x_id")
    original = None
    for observation in observations:
        if raw := observation.get("published_at"):
            stated = datetime.fromisoformat(raw)
            if not stated.tzinfo or abs((stated - timestamp).total_seconds()) >= 1:
                raise ValueError("x_timestamp_mismatch")
            original = stated.astimezone(UTC)
    return (original, "index") if original else (timestamp, "snowflake")


def normalize(row: dict, observations: list[dict]) -> Post:
    """Check author, URL, native ID and media ownership. Reject ambiguous rows."""
    key, handle = row["post_id"], row["handle"].casefold()
    if row["status"] not in VERIFIED or (row.get("page_author") or "").casefold() != handle:
        raise ValueError("x_unverified_author")
    for item in [row, *observations]:
        match = POST.fullmatch(item["post_url"])
        if (
            not match
            or match[1].casefold() != handle
            or match[2] != key
            or item["post_id"] != key
            or item["handle"].casefold() != handle
        ):
            raise ValueError("x_identity_mismatch")
    published, origin = publication(key, observations)
    assets = []
    shared = {
        url: item["attribution"]
        for item in row["assets"]
        if item.get("attribution")
        for url in [item["poster_url"], *item["variants"]]
    }
    for position, (role, kind, url) in enumerate(attachments(row)):
        if not valid_url(url, kind):
            raise ValueError("invalid_x_media")
        obj = media_key(f"{handle}/{key}", role, kind, url)
        asset = dict(role=role, kind=kind, url=url, object_key=obj, position=position)
        if url in shared:
            if not POST.fullmatch(shared[url]):
                raise ValueError("x_media_identity_mismatch")
            asset["attribution"] = shared[url]
        assets.append(asset)
    if bool(assets) != (row["status"] == "media_found") or bool(assets) != bool(row["assets"]):
        raise ValueError("inconsistent_x_media")
    body = (row.get("detail_text") or "").strip()
    if not body and not assets:
        raise ValueError("empty_x_post")
    return Post(handle, key, body, published, origin, assets)


def receipts(report: dict, post: Post) -> dict:
    """Bind each attachment to its own archive record. Fail closed on gaps or ambiguity."""
    if report["bucket"] != ARCHIVE_BUCKET:
        raise ValueError("wrong_x_bucket")
    entries = {}
    for item in report["objects"]:
        key = item.get("object_key")
        if not key or item.get("status") != "ready":
            continue
        if key in entries:
            raise ValueError("duplicate_x_object")
        entries[key] = item
    selected = {}
    for asset in post.assets:
        key = asset["object_key"]
        item = entries.get(key)
        if (
            not item
            or item["handle"].casefold() != post.handle
            or item["post_id"] != post.key
            or any(item[field] != asset[field] for field in ("role", "kind", "url"))
            or item["bytes"] <= 0
            or not re.fullmatch("[0-9a-f]{64}", item["sha256"])
        ):
            raise ValueError("x_archive_mismatch")
        selected[key] = item
    return selected


def _stage(cursor, source, post):
    url = f"https://x.com/{post.handle}/status/{post.key}"
    item = ManualInput(
        platform="x",
        source_ref=source["id"],
        source_url=url,
        external_content_id=post.key,
        body_text=post.body,
        title=post.body[:100],
        published_at=post.published,
        retention_basis=BASIS,
    )
    payload = item.model_dump(mode="json")
    metadata = {"published_precision": "minute", "x_time_source": post.time_source}
    if post.assets:
        # X galleries follow the text. Posters belong to the player, not the body.
        blocks = [{"line": n + 1} for n in range(len(post.body.split("\n")))] if post.body else []
        metadata["x_media"] = []
        for asset in post.assets:
            ref = checksum(asset["object_key"])
            entry = {"role": asset["role"], "ref": ref}
            slot = {"ref": ref}
            if attribution := asset.get("attribution"):
                entry["attribution"] = attribution
                slot["alt"] = f"引用视频 · {attribution}"
            metadata["x_media"].append(entry)
            if asset["role"] != "poster":
                blocks.append(slot)
        metadata["reading_layout"] = {"schema": 1, "blocks": blocks}
    identity = f"manual:{source['id']}:external:{post.key}"
    cursor.execute(
        """SELECT c.id,c.version,c.status,v.body_erased_at,v.snapshot,
                             data.body_visible(c.source_id,c.id,c.version) AS visible
                      FROM data.contents c JOIN data.content_versions v
                        ON v.content_id=c.id AND v.version=c.version
                      WHERE c.platform='x' AND c.identity_key=%s FOR UPDATE OF c""",
        (identity,),
    )
    prior = cursor.fetchone()
    if prior and (prior["status"] != "active" or prior["body_erased_at"] or not prior["visible"]):
        raise ValueError("withdrawn_x_post")
    inserted = None
    if prior:
        snapshot = prior["snapshot"]
        # Same immutable ID must never be replaced with an older or partial observation.
        if snapshot.get("body_text") != post.body or snapshot.get("x_media") != metadata.get(
            "x_media"
        ):
            raise ValueError("x_snapshot_conflict")
        current = prior
    else:
        attempt = uuid5(NAMESPACE_URL, identity + "/" + checksum({**payload, **metadata}))
        import_manual(cursor, item, attempt)
        inserted = str(attempt)
        save_detail(cursor, {"id": inserted, "payload": payload}, source, metadata=metadata)
        cursor.execute(
            """SELECT c.id,c.version FROM data.contents c JOIN data.content_versions v
                            ON v.content_id=c.id AND v.version=c.version
                         WHERE c.platform='x' AND c.identity_key=%s AND v.reading_repair
                           AND NOT EXISTS (SELECT 1 FROM data.content_processing_runs r
                               WHERE r.content_id=c.id AND r.input_content_version=c.version)""",
            (identity,),
        )
        current = cursor.fetchone()
        if not current:
            raise ValueError("x_reading_guard_required")
    return dict(
        id=current["id"],
        version=current["version"],
        source_id=source["id"],
        external_content_id=post.key,
        source_url=url,
    ), inserted


def _copy(entry, kind, target):
    s3 = object_store.client()
    obj = s3.get_object(Bucket=ARCHIVE_BUCKET, Key=entry["object_key"])
    digest = hashlib.sha256()
    with closing(obj["Body"]) as stream:
        for part in stream.iter_chunks(chunk_size=CHUNK):
            target.write(part)
            digest.update(part)
    if target.tell() != entry["bytes"] or digest.hexdigest() != entry["sha256"]:
        raise ValueError("x_archive_corrupt")
    target.seek(0)
    mime = media_type(target.read(16), kind)
    target.seek(0)
    return entry["bytes"], mime, digest.hexdigest()


def _attach(job):
    content, asset, entry = job

    def fetch(urls, kind, source_url, target):
        return _copy(entry, kind, target)

    result = archive_content_asset(
        {**content, "source_url": asset.get("attribution", content["source_url"])},
        {"role": asset["role"], "urls": [asset["url"]]},
        asset["position"],
        platform="x",
        fetch_media=fetch,
    )
    if (
        result["status"] != "ready"
        or result["sha256"] != entry["sha256"]
        or result["bytes"] != entry["bytes"]
    ):
        raise ValueError("x_object_not_ready")
    meta = {
        "role": asset["role"],
        "position": asset["position"],
        "ref": checksum(asset["object_key"]),
    }
    if asset["kind"] == "image":
        obj = object_store.client().get_object(
            Bucket=object_store.BUCKET, Key=result["key"], Range="bytes=0-65535"
        )
        with closing(obj["Body"]) as stream:
            meta.update(inspect_image(stream.read(65536)))
        if "width" not in meta:
            raise ValueError("x_unreadable_image")
        # An explicit X gallery image can be a portrait. A video poster takes precedence.
        meta["candidate"] = asset["role"] == "image"
    with database() as cursor:
        cursor.execute(
            """UPDATE data.content_objects SET presentation=%s WHERE id=%s
                          AND status='ready' AND sha256=%s AND presentation IS DISTINCT FROM %s""",
            (Json(meta), result["object_id"], entry["sha256"], Json(meta)),
        )
    return asset["role"]


def _attach_checked(job):
    try:
        return _attach(job), None
    except (BotoCoreError, ClientError, OSError, ValueError) as exc:
        reason = (
            str(exc)
            if isinstance(exc, ValueError) and str(exc).startswith("x_")
            else "x_media_archive_failed"
        )
        return None, {
            "stage": "archive",
            "reason": reason,
            "external_id": job[0]["external_content_id"],
        }


def needs_intake(cursor, source_id: UUID, key: str) -> bool:
    """Refuse older, withdrawn or finished IDs. Retry only incomplete media of the newest ID."""
    cursor.execute(
        """SELECT c.external_content_id,c.status,v.body_erased_at,
                      data.body_visible(c.source_id,c.id,c.version) AS visible,
                      EXISTS (SELECT 1 FROM jsonb_array_elements(v.snapshot->'x_media') asset
                        WHERE NOT EXISTS (SELECT 1 FROM data.content_objects o
                          WHERE o.content_id=c.id AND o.version=c.version
                            AND o.presentation->>'ref'=asset->>'ref'
                            AND o.status='ready' AND o.sha256 IS NOT NULL)) AS incomplete
                   FROM data.contents c JOIN data.content_versions v
                     ON v.content_id=c.id AND v.version=c.version
                   WHERE c.platform='x' AND c.source_id=%s AND c.external_content_id ~ '^[0-9]{1,20}$'
                   ORDER BY c.external_content_id::numeric DESC LIMIT 1""",
        (str(source_id),),
    )
    existing = cursor.fetchone()
    if not existing or int(existing["external_content_id"]) < int(key):
        return True
    return (
        existing["external_content_id"] == key
        and existing["incomplete"]
        and existing["status"] == "active"
        and not existing["body_erased_at"]
        and existing["visible"]
    )


def persist(source_id: UUID, org_id: UUID, post: Post, entries: dict) -> dict:
    """Commit one authorized X intake, then bind media. Invalid input rolls back intake."""
    with measure_stage("ingestion"), database() as cursor:
        cursor.execute("SET LOCAL dp.reading_repair='on'")
        cursor.execute(
            SOURCES + " AND s.org_id=%s AND s.id=%s FOR UPDATE OF s", (str(org_id), str(source_id))
        )
        source = cursor.fetchone()
        if not source or post.handle != source["handle"]:
            raise ValueError("active_followed_source_does_not_match")
        if not needs_intake(cursor, source_id, post.key):
            return {"inserted": 0, "errors": []}
        kinds = {"body"} | {a["kind"] for a in post.assets}
        enable_storage(cursor, source, kinds, BASIS)
        cursor.execute(
            """SELECT kind FROM data.retention_policies WHERE source_id=%s
                          AND storage_allowed FOR SHARE""",
            (source["id"],),
        )
        if not kinds.issubset({r["kind"] for r in cursor.fetchall()}):
            raise ValueError("x_storage_not_allowed")
        content, staged = _stage(cursor, source, post)
        jobs = [(content, a, entries[a["object_key"]]) for a in post.assets]
        if staged:
            record_run(cursor, source, [staged])
    counts = Counter()
    errors = []
    if jobs:
        with measure_stage("archive"), ThreadPoolExecutor(max_workers=4) as pool:
            for role, error in pool.map(_attach_checked, jobs):
                if error:
                    errors.append(error)
                else:
                    counts[role] += 1
    return dict(inserted=int(bool(staged)), media=dict(counts), errors=errors)
