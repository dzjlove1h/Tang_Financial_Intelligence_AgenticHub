"""Persist followed WeChat articles and link versioned RustFS objects to the content catalog."""

import hashlib
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, time
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import psycopg2
from botocore.exceptions import BotoCoreError, ClientError
from psycopg2.extras import Json

from app import object_store
from app.db import database
from app.ingestion import checksum, save_detail
from app.media_archive import archive_asset, media_key, object_hash
from app.providers import ManualInput, import_manual
from app.reading_images import inspect_image
from app.storage import audit
from scripts.collector_timing import measure_stage
from scripts.wechat_articles import checked_assets
from scripts.wechat_cover import mark_repeated_cover
from scripts.wechat_decoration import MIME as DECORATION_MIME
from scripts.wechat_decoration import archive_decoration, is_tiny_background
from scripts.wechat_identity import resolve
from scripts.wechat_layout import asset_reference, matches_rendered_list
from scripts.wechat_media import downloadable, is_inline_icon
from scripts.wechat_response import RULE_VERSION

BASIS = "Operator-requested local storage of followed WeChat public articles"
OPERATOR = str(uuid5(NAMESPACE_URL, "tang-data-platform/local-wechat-archive"))
SHANGHAI = ZoneInfo("Asia/Shanghai")


class ArticleObject(NamedTuple):
    object_id: str
    key: str
    prefix: str
    asset: dict
    snapshot: bytes | None


def _source(cur, account, source_id=None):
    cur.execute(
        """SELECT s.id,a.display_name,a.platform,cc.id AS config_id FROM data.sources s
           JOIN data.source_accounts a ON a.id=s.account_id
           JOIN data.collection_configs cc ON cc.source_id=s.id
           WHERE a.platform='wechat' AND a.display_name=%s AND s.business_status='active'
             AND (%s::uuid IS NULL OR s.id=%s::uuid)
             AND EXISTS(SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)
           FOR UPDATE OF s""",
        (account, source_id, source_id),
    )
    rows = cur.fetchall()
    if len(rows) != 1:
        raise ValueError("Missing or ambiguous WeChat source: " + account)
    return rows[0]


def enable_storage(account: str) -> None:
    """Initialize missing local policies for one followed source; existing decisions take priority."""
    with database() as cur:
        source = _source(cur, account)
        cur.execute(
            "INSERT INTO identity.users(id,name) VALUES(%s,'Local WeChat archive operator') ON CONFLICT DO NOTHING",
            (OPERATOR,),
        )
        for kind in ("body", "raw", "image", "video"):
            cur.execute(
                """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,export_allowed,basis,changed_by)
                   VALUES(%s,%s,true,false,%s,%s) ON CONFLICT DO NOTHING""",
                (source["id"], kind, BASIS, OPERATOR),
            )
            if cur.rowcount:
                audit(cur, source["id"], None, OPERATOR, "policy_" + kind, BASIS)


def _publication_rank(stamp: str | None, precision: str | None) -> int:
    if not stamp:
        return 0
    if precision in {"day", "minute"}:
        return 1 if precision == "day" else 2
    # Legacy WeChat date-only exports used midnight in China.
    return 1 if datetime.fromisoformat(stamp).astimezone(SHANGHAI).time() == time.min else 2


def _stage_article(cur, source, key, observations):
    checked, normalized = checked_assets(source["display_name"], key, observations)
    best = max(observations.values(), key=lambda o: len(o["public_text"]))
    publication = max(
        observations.values(),
        key=lambda o: _publication_rank(o["published_at"], o.get("published_precision")),
    )
    precision = publication.get("published_precision")
    payload = dict(
        platform="wechat",
        source_ref=source["id"],
        external_content_id=key,
        title=best["title"],
        source_url=best["article_url"],
        body_text=best["public_text"],
        published_at=publication["published_at"],
        retention_basis=BASIS,
    )
    cur.execute(
        """SELECT c.id,c.version,c.status,v.body_erased_at,i.payload,v.snapshot->'wechat_media' AS media,
                  EXISTS(SELECT 1 FROM data.content_objects o WHERE o.object_key=c.raw_object_key
                      AND o.content_id=c.id AND o.version=c.version AND o.kind='raw'
                      AND o.status='ready' AND (o.expires_at IS NULL OR o.expires_at>now())
                      AND o.presentation->>'has_html'='true') AS has_html,
                  v.snapshot->>'reprint_url' AS reprint_url, v.snapshot->'reading_layout' AS reading_layout,
                  v.snapshot->>'published_precision' AS published_precision
                   FROM data.contents c JOIN data.content_versions v
                   ON c.id=v.content_id AND c.version=v.version JOIN data.manual_inputs i ON i.id=v.input_id WHERE c.platform='wechat'
                   AND c.source_id=%s AND c.external_content_id=%s""",
        (source["id"], key),
    )
    prior = cur.fetchone()
    if prior and (prior["body_erased_at"] or prior["status"] != "active"):
        raise ValueError("withdrawn_article")
    if expected := source.get("expected"):
        if not prior or (str(prior["id"]), prior["version"]) != expected:
            raise ValueError("article_version_changed")
    if prior and not checked:
        normalized = prior["media"] or []
    if prior and "weixinmp" in observations:
        # A later link fetch can add attachments. Keep references from earlier observations.
        assets = {
            (asset["role"], asset["url"], asset["marker"]): asset
            for asset in [*(prior["media"] or []), *normalized]
        }
        previous = prior["payload"]
        incoming = best.get("reading_layout")
        if incoming and incoming.get("coverage") == "preview":
            if (
                prior.get("reading_layout") and prior["reading_layout"].get("coverage") != "preview"
            ) or len(assets) > len(normalized):
                raise ValueError("article_layout_conflict")
            current_text = "".join((previous.get("body_text") or "").split())
            if not "".join(payload["body_text"].split()).startswith(current_text):
                raise ValueError("article_text_conflict")
        # A complete, verified edition owns its exact media set. A partial replay may
        # supplement legacy media but must not append obsolete covers to an ordered edition.
        if not incoming:
            normalized = (
                prior["media"]
                if prior.get("reading_layout")
                else [assets[key] for key in sorted(assets)]
            )
            if prior.get("reading_layout"):
                # A truncated or differently spaced desktop export must not
                # detach an already verified layout from its text.
                payload = previous
        same_text = "".join((previous.get("body_text") or "").split()) == "".join(
            payload["body_text"].split()
        )
        if expected and incoming and not same_text and not prior.get("reading_layout"):
            same_text = matches_rendered_list(
                previous.get("body_text") or "", payload["body_text"], incoming
            )
        if len(previous.get("body_text") or "") >= len(payload["body_text"]) and not (
            incoming and same_text
        ):
            payload = previous
            if incoming and prior.get("reading_layout"):
                normalized = prior["media"]
    metadata = {"wechat_media": normalized}
    if best.get("reading_layout") and best["public_text"] == payload["body_text"]:
        metadata["reading_layout"] = best["reading_layout"]
    elif (
        prior
        and prior.get("reading_layout")
        and prior["payload"].get("body_text") == payload["body_text"]
    ):
        metadata["reading_layout"] = prior["reading_layout"]
    if best.get("text_provenance") == "attributed_reprint":
        metadata.update(text_provenance=best["text_provenance"], reprint_url=best["reprint_url"])
    if (
        prior
        and "weixinmp" in observations
        and payload is prior["payload"]
        and prior.get("reprint_url")
    ):
        metadata.update(text_provenance="attributed_reprint", reprint_url=prior["reprint_url"])
    published_at = publication["published_at"]
    if prior:
        previous_time = prior["payload"].get("published_at")
        previous_precision = prior.get("published_precision")
        if _publication_rank(previous_time, previous_precision) > _publication_rank(
            published_at, precision
        ):
            published_at, precision = previous_time, previous_precision
    payload = {**payload, "published_at": published_at}
    item = ManualInput.model_validate(payload)
    payload = item.model_dump(mode="json")
    if precision in {"day", "minute"}:
        metadata["published_precision"] = precision
    existing = (
        prior is not None
        and prior["payload"] == payload
        and prior["media"] == normalized
        and prior.get("reading_layout") == metadata.get("reading_layout")
        and prior.get("reprint_url") == metadata.get("reprint_url")
        and prior.get("published_precision") == metadata.get("published_precision")
    )
    if not existing:
        attempt = uuid5(
            NAMESPACE_URL, f"wechat/{checksum(payload)}/{prior['version'] if prior else 0}"
        )
        import_manual(cur, item, attempt)
        save_detail(
            cur,
            {"id": str(attempt), "payload": payload},
            source,
            metadata=metadata,
        )
        cur.execute(
            """INSERT INTO data.discovered_contents(config_id,input_id,first_run_id,state)
                       VALUES(%s,%s,%s,'succeeded') ON CONFLICT DO NOTHING""",
            (source["config_id"], str(attempt), source["run_id"]),
        )
    cur.execute(
        """SELECT id,version FROM data.contents WHERE platform='wechat' AND source_id=%s AND external_content_id=%s""",
        (source["id"], key),
    )
    content = cur.fetchone()
    if expected and str(content["id"]) != expected[0]:
        raise ValueError("article_identity_mismatch")
    document = {"article_id": key, "account": source["display_name"], "observations": observations}
    response = best.get("web_response")
    # A raw capture is evidence, never part of the edition fingerprint. Ignore
    # changes to unrelated page scripts and volatile page fields on replay.
    reuse_raw = existing and prior.get("has_html")
    raw = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    raw_hint = {"role": "raw", "has_html": bool(response)}
    if response:
        raw_hint.update(
            rules=(best.get("reading_layout") or {}).get("rules", RULE_VERSION),
            html_sha256=response["sha256"],
            html_bytes=response["size"],
        )
    if best.get("detail_error"):
        raw_hint["detail_error"] = best["detail_error"]
    jobs = register_objects(
        cur,
        source["id"],
        content,
        normalized,
        metadata.get("reading_layout"),
        raw=None if reuse_raw else raw,
        raw_url=best["article_url"],
        raw_hint=raw_hint,
        css_sizes=best.get("css_sizes"),
        image_hints=best.get("image_hints"),
    )
    return jobs, not existing


def media_target(prefix: str, asset: dict) -> tuple[str, str | None]:
    """Derive the edition's catalog ID and optional storage key from a validated manifest item."""
    role, kind, url = asset["role"], asset["kind"], asset["url"]
    key = None
    if role in {"cover", "image", "poster", "video"} and downloadable(url, kind):
        key = media_key(prefix, role, kind, url)
    identity = key or f"{prefix}/{role}/{url}/{asset['marker']}"
    return str(uuid5(NAMESPACE_URL, identity)), key


def register_objects(
    cur,
    source_id: str,
    content: dict,
    assets: list[dict],
    layout: dict | None,
    *,
    raw: bytes | None = None,
    raw_url: str | None = None,
    raw_hint: dict | None = None,
    css_sizes: dict[str, list[int]] | None = None,
    image_hints: dict[str, dict] | None = None,
) -> list[ArticleObject]:
    """Register deterministic version-scoped intents. Existing and retired rows stay intact."""
    prefix = f"wechat/{source_id}/{content['id']}/v{content['version']}"
    objects = assets
    if raw is not None:
        raw_key = prefix + "/raw-" + hashlib.sha256(raw).hexdigest() + ".json"
        raw_hint = raw_hint or {"role": "raw"}
        objects = [{"role": "raw", "url": raw_url, "kind": "raw"}, *assets]
    jobs = []
    positions = {}
    for index, block in enumerate((layout or {}).get("blocks", [])):
        if block.get("ref"):
            positions.setdefault(block["ref"], index)
    for asset in objects:
        role, url = asset["role"], asset["url"]
        kind = asset["kind"] if role != "live_notice" else "video"
        if role == "raw":
            if raw is None:
                raise ValueError("raw_snapshot_missing")
            # Retrying after a failed PUT can change the capture time. Keep one
            # intent per edition. Only an unfilled reference may change key.
            object_key = raw_key
            identity = (
                prefix + "/verified-response"
                if raw_hint.get("has_html") and not raw_hint.get("recovery")
                else raw_key
            )
            oid = str(uuid5(NAMESPACE_URL, identity))
        else:
            oid, object_key = media_target(prefix, asset)
        display = raw_hint if role == "raw" else media_presentation(asset, positions)
        hints = {}
        if role == "image" and image_hints:
            hints = _image_hints(asset, image_hints.get(display["ref"], {}))
            display.update(hints)
        if (
            role == "image"
            and css_sizes
            and is_tiny_background(asset, css_sizes.get(display["ref"]))
        ):
            display["css_size"] = css_sizes[display["ref"]]
            asset = {**asset, "css_size": display["css_size"]}
        cur.execute(
            """INSERT INTO data.content_objects(id,content_id,version,kind,source_url,object_key,status,expires_at,presentation)
                       SELECT %s,%s,%s,%s,%s,%s,'reference',now()+make_interval(days=>p.retention_days),%s
                       FROM (SELECT 1) one LEFT JOIN data.retention_policies p ON p.source_id=%s AND p.kind=%s
                       ON CONFLICT(id) DO UPDATE SET object_key=excluded.object_key,
                         presentation=coalesce(content_objects.presentation,'{}'::jsonb) || excluded.presentation
                       WHERE content_objects.status='reference' AND excluded.object_key IS NOT NULL
                         AND (content_objects.object_key IS NULL OR (excluded.kind='raw'
                           AND excluded.presentation->>'has_html'='true'
                           AND content_objects.object_key<>excluded.object_key))""",
            (
                oid,
                content["id"],
                content["version"],
                kind,
                url or None,
                object_key,
                Json(display),
                source_id,
                kind,
            ),
        )
        if hints and not cur.rowcount:
            # Re-parsing the identical edition can add display metadata to a
            # retained file. Never replace its bytes, version, ref, or position.
            cur.execute(
                """UPDATE data.content_objects SET presentation=presentation || %s::jsonb
                   WHERE id=%s AND (content_id,version)=(%s,%s) AND kind='image'
                     AND status IN ('reference','pending','ready')
                     AND presentation->>'role'='image' AND presentation->>'ref'=%s
                     AND (expires_at IS NULL OR expires_at>now())
                     AND NOT presentation @> %s::jsonb""",
                (Json(hints), oid, content["id"], content["version"], display["ref"], Json(hints)),
            )
        if object_key:
            jobs.append(
                ArticleObject(oid, object_key, prefix, asset, raw if role == "raw" else None)
            )
    return jobs


def _image_hints(asset: dict, hints: dict) -> dict:
    result = {}
    width = hints.get("display_width")
    if type(width) is int and 32 <= width <= 2048:
        result["display_width"] = width
    if is_inline_icon(asset, hints.get("icon_width")):
        result["icon_width"] = hints["icon_width"]
    if hints.get("purpose") == "qr" and not asset.get("purpose"):
        result["purpose"] = "qr"
    spans = hints.get("tile_chars")
    if (
        asset.get("purpose") == "background"
        and isinstance(spans, list)
        and 0 < len(spans) <= 20000
        and all(type(n) is int and 0 <= n <= 2000000 for n in spans)
    ):
        result["tile_chars"] = spans
    if result:
        result["display_rules"] = "wechat-display.1"
    return result


def media_presentation(asset: dict, positions: dict[str, int]) -> dict:
    """Store only non-executable display hints alongside the stable version-bound reference."""
    ref = asset_reference(asset)
    display = {"role": asset["role"], "ref": ref, "position": positions.get(ref)}
    for field in ("cover_source", "purpose", "source_width", "source_ratio", "format_hint"):
        if field in asset:
            display[field] = asset[field]
    if asset.get("poster"):
        display["poster_ref"] = asset_reference(
            {"role": "poster", "url": asset["poster"], "marker": ""}
        )
    return display


def _previous_image(cur, store, job, folder):
    """Seed the archive's temporary file cache only for the same article and retained HTML.

    The versions still need independent keys and retention clocks. Never reuse a
    URL across articles, a refresh of different HTML, or a withdrawn object.
    """
    cur.execute(
        """SELECT old.version,old.object_key,old.sha256,c.source_id,c.id
             FROM data.content_objects dst
             JOIN data.contents c ON c.id=dst.content_id AND c.version=dst.version
             JOIN data.content_objects old ON old.content_id=dst.content_id
               AND old.version=dst.version-1 AND old.kind='image' AND old.status='ready'
               AND old.source_url=dst.source_url
               AND old.presentation->>'ref'=dst.presentation->>'ref'
             JOIN data.content_objects a ON (a.content_id,a.version)=(old.content_id,old.version)
             JOIN data.content_objects b ON (b.content_id,b.version)=(dst.content_id,dst.version)
             WHERE dst.id=%s AND dst.kind='image' AND c.platform='wechat'
               AND a.kind='raw' AND b.kind='raw' AND a.status='ready' AND b.status='ready'
               AND b.object_key=c.raw_object_key
               AND a.presentation->>'html_sha256'=b.presentation->>'html_sha256'
               AND (a.expires_at IS NULL OR a.expires_at>now())
               AND (b.expires_at IS NULL OR b.expires_at>now())
               AND (old.expires_at IS NULL OR old.expires_at>now())
               AND NOT old.presentation ? 'file_missing'
               AND data.body_visible(c.source_id,c.id,old.version)
             LIMIT 1 FOR SHARE OF old,a,b""",
        (job.object_id,),
    )
    previous = cur.fetchone()
    if not previous:
        return None
    prefix = f"wechat/{previous['source_id']}/{previous['id']}/v{previous['version']}"
    _, key = media_target(prefix, job.asset)
    if not key or previous["object_key"] != key or not previous["sha256"]:
        return None
    path = folder / "files" / job.key
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("wb") as stream:
            store.download_fileobj(object_store.BUCKET, key, stream)
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        path.unlink(missing_ok=True)
        return None
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != previous["sha256"]:
            raise ValueError("archived_media_digest_changed")
    path.with_suffix(path.suffix + ".sha256").write_text(previous["sha256"], encoding="ascii")
    return previous


def _transfer(job, folder, reuse_previous=False):
    oid, key, prefix, asset, raw = job
    store = object_store.client()
    # Commit the intent before putting any bytes so retention cleanup can find an interrupted upload.
    with database() as cur:
        cur.execute(
            """UPDATE data.content_objects o SET status='pending',object_key=%s,created_at=clock_timestamp()
               FROM data.contents c JOIN data.retention_policies p ON p.source_id=c.source_id
               WHERE o.id=%s AND o.object_key=%s AND o.content_id=c.id AND p.kind=o.kind AND p.storage_allowed
               AND c.status='active' AND o.status='reference' AND (o.expires_at IS NULL OR o.expires_at>now())""",
            (key, oid, key),
        )
    with database() as cur:
        cur.execute("SELECT pg_advisory_xact_lock_shared(731019)")
        cur.execute(
            """SELECT o.status,o.sha256,c.source_id,p.basis,o.presentation->'css_size' AS css_size,
                      o.presentation->'icon_width' AS icon_width FROM data.content_objects o
                       JOIN data.contents c ON c.id=o.content_id JOIN data.content_versions v ON v.content_id=c.id AND v.version=o.version
                       JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind
                       WHERE o.id=%s AND o.object_key=%s AND c.status='active' AND p.storage_allowed AND o.status IN ('reference','pending','ready')
                       AND (o.expires_at IS NULL OR o.expires_at>now()) AND
                       (o.kind<>'raw' OR (v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,o.version)))
                       FOR UPDATE OF o FOR SHARE OF p,v""",
            (oid, key),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("storage_not_enabled_or_withdrawn")
        if row["status"] == "ready":
            try:
                head = store.head_object(Bucket=object_store.BUCKET, Key=key)
                if head["ContentLength"] and head["Metadata"].get("sha256") == row["sha256"]:
                    cur.execute(
                        """UPDATE data.content_objects SET presentation=presentation-'file_missing'-'archive_error'
                                   WHERE id=%s AND presentation ? 'file_missing'""",
                        (oid,),
                    )
                    return
                raise ValueError("archived_media_digest_changed")
            except ClientError as exc:
                if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                    raise
        geometry = {}
        previous = None
        size = asset.get("css_size") or row.get("css_size")
        if raw is not None:
            digest = hashlib.sha256(raw).hexdigest()
            mime = "application/json"
            if not key.endswith(f"/raw-{digest}.json") or (
                row["status"] == "ready" and row["sha256"] != digest
            ):
                raise ValueError("snapshot_checksum_mismatch")
            if not asset.get("resume_upload"):
                store.put_object(
                    Bucket=object_store.BUCKET,
                    Key=key,
                    Body=raw,
                    ContentType=mime,
                    Metadata={"sha256": digest},
                )
            if object_hash(store, key, object_store.BUCKET) != digest:
                raise ValueError("snapshot_checksum_mismatch")
        elif is_tiny_background(asset, size) or is_inline_icon(asset, row.get("icon_width")):
            icon = row.get("icon_width")
            digest = archive_decoration(
                store, object_store.BUCKET, key, asset, size, row["sha256"], icon_width=icon
            )
            mime = DECORATION_MIME
            geometry = {
                "role": "decoration",
                "purpose": "decoration",
                **({"icon_width": icon} if icon else {"css_size": size}),
                "source_mime": "image/svg+xml",
                "classification": "wechat-inline-vector.1" if icon else "wechat-css-vector.1",
            }
        else:
            if reuse_previous and asset["kind"] == "image" and row["status"] != "ready":
                previous = _previous_image(cur, store, job, folder)
            result = archive_asset(
                folder,
                asset,
                prefix,
                object_store.BUCKET,
                downloadable,
                expected_sha256=(
                    previous["sha256"]
                    if previous
                    else row["sha256"]
                    if row["status"] == "ready"
                    else None
                ),
            )
            if result["status"] != "ready":
                raise ValueError(result.get("reason", result["status"]))
            digest = result["sha256"]
            mime = store.head_object(Bucket=object_store.BUCKET, Key=key)["ContentType"]
        if mime.startswith("image/"):
            with closing(
                store.get_object(Bucket=object_store.BUCKET, Key=key, Range="bytes=0-65535")["Body"]
            ) as content:
                geometry = inspect_image(content.read())
            if previous:
                geometry["reused_from_version"] = previous["version"]
        cur.execute(
            """UPDATE data.content_objects SET object_key=%s,status='ready',sha256=%s,media_type=%s,
                   presentation=(coalesce(presentation,'{}'::jsonb) - 'archive_error' - 'file_missing') || %s::jsonb WHERE id=%s""",
            (key, digest, mime, Json(geometry), oid),
        )
        if raw is not None:
            cur.execute(
                """UPDATE data.contents c SET raw_object_key=%s FROM data.content_objects o
                           WHERE o.id=%s AND c.id=o.content_id AND c.version=o.version
                             AND NOT coalesce(o.presentation ? 'recovery',false)""",
                (key, oid),
            )
        audit(cur, row["source_id"], oid, None, "stored", row["basis"])
        return geometry.get("role", asset["role"])


def _retain_failed_reference(oid, key, code):
    # Keep a pending object recoverable once bytes exist, and a failed CDN link retryable otherwise.
    with database() as cur:
        cur.execute(
            """UPDATE data.content_objects SET presentation=coalesce(presentation,'{}'::jsonb)
                   || jsonb_build_object('archive_error',%s::text)
               WHERE id=%s AND object_key=%s AND status IN ('reference','pending')""",
            (code, oid, key),
        )
    try:
        object_store.client().head_object(Bucket=object_store.BUCKET, Key=key)
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            with database() as cur:
                cur.execute(
                    """UPDATE data.content_objects SET presentation=coalesce(presentation,'{}'::jsonb)
                                || jsonb_build_object('file_missing',true,'archive_error',%s::text)
                               WHERE id=%s AND status='ready' AND object_key=%s""",
                    (code, oid, key),
                )
                cur.execute(
                    "UPDATE data.content_objects SET status='reference' WHERE id=%s AND object_key=%s AND status='pending'",
                    (oid, key),
                )


def persist(
    state: dict,
    references_only: bool,
    selected_id: str | None = None,
    *,
    retry_missing: bool = False,
    source_id: str | None = None,
    reading_repair: bool = False,
) -> dict:
    """Save one account's article versions and return object-level failures for incremental retry."""
    entries = {
        k: v["observations"]
        for k, v in state["articles"].items()
        if not selected_id or selected_id == k
    }
    if not entries:
        return {"articles": 0, "ready": {}, "failures": []}
    ready = Counter()
    with measure_stage("ingestion"), database() as cur:
        source, jobs, added = stage_history(
            cur, state["account"], source_id, entries, reading_repair
        )
        if retry_missing:
            jobs = missing_objects(cur, jobs, ready)
    failures = archive_objects(jobs, ready, references_only)
    if source_id is not None:
        if failures:
            with database() as cur:
                cur.execute(
                    "UPDATE data.collection_runs SET status='failed',error_reason='wechat_archive_incomplete' WHERE id=%s",
                    (source["run_id"],),
                )
        return {
            **source.get("canonical", {}),
            "articles": len(entries),
            "new_versions": added,
            "run_id": str(source["run_id"]),
            "ready": dict(ready),
            "failures": failures,
        }
    return {"articles": len(entries), "ready": dict(ready), "failures": failures}


def stage_history(
    cur,
    account: str,
    source_id: str | None,
    entries: dict,
    reading_repair: bool,
    *,
    defer_success: bool = False,
    expected: tuple[str, int] | None = None,
) -> tuple[dict, list[ArticleObject], int]:
    """Write the observations in the caller's transaction. Leave object transfer to the caller."""
    source = _source(cur, account, source_id)
    if expected:
        source["expected"] = expected
    if reading_repair:
        cur.execute("SET LOCAL dp.reading_repair='on'")
    cur.execute(
        "SELECT storage_allowed FROM data.retention_policies WHERE source_id=%s AND kind='body' FOR SHARE",
        (source["id"],),
    )
    policy = cur.fetchone()
    if not policy or not policy["storage_allowed"]:
        raise ValueError("WeChat body storage needs an enabled source policy")
    normalized = {
        k: {
            name: {field: value for field, value in obs.items() if field != "web_response"}
            for name, obs in observations.items()
        }
        for k, observations in entries.items()
    }
    operation = str(
        uuid5(NAMESPACE_URL, "wechat-sync/" + str(source["id"]) + "/" + checksum(normalized))
    )
    cur.execute(
        """INSERT INTO data.collection_runs(config_id,operation_id,mode) VALUES(%s,%s,'incremental')
                   ON CONFLICT(config_id,operation_id) DO UPDATE SET operation_id=excluded.operation_id RETURNING id""",
        (source["config_id"], operation),
    )
    source["run_id"] = cur.fetchone()["id"]
    jobs = []
    added = 0
    for key, observations in entries.items():
        # The single-export and queue paths share the same source lock. A known
        # alias must also return the stored key in the legacy collector receipt.
        if not defer_success and len(entries) == 1 and set(observations) == {"weixinmp"}:
            checked_assets(account, key, observations)
            article = observations["weixinmp"]
            match = resolve(cur, source["id"], article)
            if match and match["mapped"] and key != match["external_content_id"]:
                key = match["external_content_id"]
                source["canonical"] = dict(article_id=key, article_url=match["source_url"])
                if match["layout"] and not reading_repair:
                    continue
                observations = {"weixinmp": {**article, **source["canonical"]}}
        new_jobs, changed = _stage_article(cur, source, key, observations)
        jobs.extend(new_jobs)
        added += changed
    cur.execute(
        """UPDATE data.collection_runs SET detail_count=greatest(detail_count,%s),
                   discovered_count=greatest(discovered_count,%s) WHERE id=%s""",
        (added, added, source["run_id"]),
    )
    if not defer_success:
        finish_history(cur, source["run_id"])
    return source, jobs, added


def finish_history(cur, run_id: str) -> None:
    """Record a successful sync in the transaction confirming the last required stage."""
    cur.execute(
        """UPDATE data.collection_runs SET status='succeeded',error_reason=NULL,
             finished_at=CASE WHEN status='succeeded' THEN coalesce(finished_at,now()) ELSE now() END
             WHERE id=%s""",
        (run_id,),
    )
    cur.execute(
        """INSERT INTO data.source_sync_states(config_id,last_checked_at,last_success_at,last_new_content_at)
           SELECT config_id,finished_at,finished_at,CASE WHEN detail_count>0 THEN finished_at END
           FROM data.collection_runs WHERE id=%s ON CONFLICT(config_id) DO UPDATE SET
           last_checked_at=excluded.last_checked_at,last_success_at=excluded.last_success_at,
           last_new_content_at=coalesce(excluded.last_new_content_at,source_sync_states.last_new_content_at)
           WHERE source_sync_states.last_success_at IS NULL OR source_sync_states.last_success_at<excluded.last_success_at""",
        (run_id,),
    )


def missing_objects(cur, jobs: list[ArticleObject], ready: Counter) -> list[ArticleObject]:
    """Exclude objects already committed by a previous transfer."""
    cur.execute(
        """SELECT id FROM data.content_objects WHERE id=ANY(%s::uuid[]) AND status='ready'""",
        ([job.object_id for job in jobs],),
    )
    complete = {str(row["id"]) for row in cur.fetchall()}
    ready.update(job.asset["role"] for job in jobs if job.object_id in complete)
    jobs = [job for job in jobs if job.object_id not in complete]
    return jobs


def archive_objects(
    jobs: list[ArticleObject],
    ready: Counter,
    references_only: bool = False,
    *,
    workers: int = 12,
    compare_cover: bool = True,
    reuse_previous: bool = False,
) -> list[dict]:
    """Transfer only the supplied objects and report individual failures."""
    with measure_stage("archive"):
        object_store.ensure_bucket()
    failures = []
    with (
        measure_stage("archive"),
        TemporaryDirectory() as tmp,
        ThreadPoolExecutor(max_workers=workers) as pool,
    ):
        tasks = [
            (job, pool.submit(_transfer, job, Path(tmp), reuse_previous))
            for job in jobs
            if job.snapshot is not None or not references_only
        ]
        for job, future in tasks:
            try:
                ready[future.result() or job.asset["role"]] += 1
            except (
                OSError,
                HTTPException,
                ValueError,
                psycopg2.Error,
                ClientError,
                BotoCoreError,
            ) as exc:
                code = type(exc).__name__
                if isinstance(getattr(exc, "code", None), int):
                    code = f"http_{exc.code}"
                elif isinstance(exc, ValueError) and str(exc) in {
                    "storage_not_enabled_or_withdrawn",
                    "snapshot_checksum_mismatch",
                    "invalid_wechat_decoration",
                    "incomplete_decoration",
                    "archived_media_digest_changed",
                    "Unsupported media signature",
                    "Incomplete media body",
                    "Incomplete media response",
                    "Media kind mismatch",
                    "Unexpected media redirect",
                }:
                    code = str(exc).replace(" ", "_").lower()
                try:
                    _retain_failed_reference(job.object_id, job.key, code)
                except (OSError, BotoCoreError, ClientError, psycopg2.Error):
                    pass  # Preserve the original transfer error; a committed pending row remains discoverable.
                failures.append(
                    {
                        "object_id": job.object_id,
                        "key": job.key,
                        "role": job.asset["role"],
                        "error": code,
                    }
                )
    if (
        compare_cover
        and not failures
        and not references_only
        and any(job.asset["role"] in {"cover", "image"} for job in jobs)
    ):
        with database() as cur:
            cur.execute(
                """SELECT DISTINCT content_id,version FROM data.content_objects
                           WHERE id=ANY(%s::uuid[]) AND kind='image' AND status='ready'""",
                ([job.object_id for job in jobs],),
            )
            editions = cur.fetchall()
        for edition in editions:
            mark_repeated_cover(edition["content_id"], edition["version"])
    return failures
