"""Archive a verified Douyin attachment under its governed content version."""

import hashlib
import json
from http.client import HTTPException
from tempfile import TemporaryFile
from typing import BinaryIO
from urllib.parse import urlsplit
from urllib.request import Request, build_opener
from uuid import NAMESPACE_URL, uuid5

from botocore.exceptions import ClientError

from . import object_store
from .db import database
from .media_archive import CDNRedirect, read_media
from .storage import audit


def is_media_url(url: str, kind: str) -> bool:
    """Recognize public CDN hosts for a video or image."""
    parts = urlsplit(url)
    domains = (
        ("douyinvod.com", "zjcdn.com", "bytecdn.cn")
        if kind == "video"
        else (
            "douyinpic.com",
            "byteimg.com",
            "zjcdn.com",
        )
    )
    return (
        parts.scheme == "https"
        and parts.netloc == parts.hostname
        and any(parts.netloc.endswith("." + d) for d in domains)
    )


def download(urls: list[str], kind: str, post_url: str, target: BinaryIO) -> tuple[int, str, str]:
    """Spool a complete public media file or raise ValueError after all mirrors fail."""
    opener = build_opener(CDNRedirect(kind, is_media_url))
    failure = "no_public_media_url"
    for url in dict.fromkeys(urls):
        if not is_media_url(url, kind):
            continue
        if kind == "video" and any(
            s in urlsplit(url).path for s in ("/media-video-", "/media-audio-")
        ):
            continue
        try:
            target.seek(0)
            target.truncate()
            with opener.open(Request(url, headers={"Referer": post_url}), timeout=35) as response:
                return read_media(response, target, kind)
        except (OSError, HTTPException, ValueError) as error:
            failure = f"http_{error.code}" if hasattr(error, "code") else type(error).__name__
    raise ValueError(failure)


def _ready_receipt(store, base: dict, row: dict | None) -> dict | None:
    if not row or row["status"] != "ready":
        return None
    try:
        head = store.head_object(Bucket=object_store.BUCKET, Key=base["key"])
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return None
        raise
    if head["Metadata"].get("sha256") == row["sha256"]:
        return {**base, "status": "ready", "sha256": row["sha256"], "bytes": head["ContentLength"]}
    return None


def archive_asset(content: dict, asset: dict, slot: int) -> dict:
    """Return an object receipt after policy checks and RustFS size verification."""
    role = asset["role"]
    kind = {"video": "video", "poster": "image", "image": "image", "raw": "raw"}[role]
    oid = str(uuid5(NAMESPACE_URL, f"douyin/{content['id']}/{content['version']}/{role}/{slot}"))
    key = f"douyin/{content['source_id']}/{content['external_content_id']}/v{content['version']}/{role}-{slot}"
    base = {"role": role, "object_id": oid, "key": key}
    store = object_store.client()
    with database() as cur:
        cur.execute(
            "SELECT status,sha256,(expires_at<=now()) AS expired FROM data.content_objects WHERE id=%s",
            (oid,),
        )
        prior = cur.fetchone()
        cur.execute(
            """SELECT storage_allowed,retention_days FROM data.retention_policies
               WHERE source_id=%s AND kind=%s""",
            (content["source_id"], kind),
        )
        policy = cur.fetchone()
        if not policy or not policy["storage_allowed"]:
            return {**base, "status": "storage_not_enabled"}
        if kind == "raw":
            cur.execute(
                """SELECT data.body_visible(%s,content_id,version) AND body_erased_at IS NULL AS visible
                   FROM data.content_versions WHERE content_id=%s AND version=%s""",
                (content["source_id"], content["id"], content["version"]),
            )
            version = cur.fetchone()
            if not version or not version["visible"]:
                return {**base, "status": "withdrawn"}
        if prior and (prior["status"] in ("deleted", "deleting") or prior["expired"]):
            return {**base, "status": "withdrawn"}
        if receipt := _ready_receipt(store, base, prior):
            return receipt
    with TemporaryFile() as payload:
        if kind == "raw":
            data = json.dumps(asset["document"], ensure_ascii=False, sort_keys=True).encode()
            payload.write(data)
            payload.seek(0)
            size, mime, digest = len(data), "application/json", hashlib.sha256(data).hexdigest()
        else:
            size, mime, digest = download(asset["urls"], kind, content["source_url"], payload)
        with database() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (oid,))
            cur.execute(
                """INSERT INTO data.content_objects(id,content_id,version,kind,source_url,object_key,
                        status,expires_at) SELECT %s,%s,%s,%s,%s,%s,'pending',
                        now()+make_interval(days=>p.retention_days)
                   FROM data.retention_policies p WHERE p.source_id=%s AND p.kind=%s
                     AND p.storage_allowed ON CONFLICT(id) DO NOTHING""",
                (
                    oid,
                    content["id"],
                    content["version"],
                    kind,
                    content["source_url"],
                    key,
                    content["source_id"],
                    kind,
                ),
            )
        with database() as cur:
            cur.execute("SELECT pg_advisory_xact_lock_shared(731019)")
            cur.execute(
                """SELECT p.basis,o.status,o.sha256 FROM data.content_objects o JOIN data.retention_policies p
                     ON p.source_id=%s AND p.kind=o.kind
                   WHERE o.id=%s AND o.status IN ('pending','ready') AND p.storage_allowed
                     AND (o.kind<>'raw' OR EXISTS (SELECT 1 FROM data.content_versions v
                          WHERE v.content_id=o.content_id AND v.version=o.version AND v.body_erased_at IS NULL
                          AND data.body_visible(p.source_id,o.content_id,o.version)))
                     AND (o.expires_at IS NULL OR o.expires_at>now()) FOR UPDATE OF o FOR SHARE OF p""",
                (content["source_id"], oid),
            )
            policy = cur.fetchone()
            if not policy:
                return {**base, "status": "withdrawn"}
            if receipt := _ready_receipt(store, base, policy):
                return receipt
            if policy["sha256"] and digest != policy["sha256"]:
                raise ValueError("source_bytes_changed")
            store.upload_fileobj(
                payload,
                object_store.BUCKET,
                key,
                ExtraArgs={"ContentType": mime, "Metadata": {"sha256": digest}},
            )
            head = store.head_object(Bucket=object_store.BUCKET, Key=key)
            if size <= 0 or head["ContentLength"] != size:
                raise ValueError("rustfs_size_mismatch")
            cur.execute(
                "UPDATE data.content_objects SET status='ready',sha256=%s,media_type=%s WHERE id=%s",
                (digest, mime, oid),
            )
            audit(cur, content["source_id"], oid, None, "stored", policy["basis"])
    return {**base, "status": "ready", "sha256": digest, "bytes": size}
