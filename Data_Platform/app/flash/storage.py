"""Atomic news, revision, replay event, counters and source checkpoint writes."""

from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter
from uuid import uuid4

from psycopg2.extensions import connection
from psycopg2.extras import Json, RealDictCursor

from .adapters import ADAPTERS
from .models import Entry, FlashPlatform, Options, normalize, utc


def record_error(
    db: RealDictCursor,
    run: str,
    stage: str,
    reason: str,
    *,
    key: str | None = None,
    retries: int = 0,
    retryable: bool = False,
    retry_at: datetime | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> None:
    """Record a controlled reason without stack traces, raw page text or credentials."""
    db.execute(
        """INSERT INTO data.flash_failures
        (run_id,message_key,stage,reason,retries,retryable,next_retry_at,range_start,range_end,status)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            run,
            key,
            stage,
            reason,
            retries,
            retryable,
            retry_at,
            start,
            end,
            "retrying" if retry_at else "open",
        ),
    )


def _legacy_key(item):
    # Before 015.11 a Jin10 card without a permalink used the exact timestamp + content.
    if item["key_basis"] == "visible_card":
        stamp = f"{item['published_at']}|{item['base_hash']}"
        return "hash:" + sha256(stamp.encode()).hexdigest()
    return None


def _version(
    db,
    org,
    run,
    item,
    raw,
    observed,
    received,
    parsed,
    validation_ms,
    compensated,
    replay,
    native_only=False,
):
    scope = (org, item["platform"], item["message_key"])
    db.execute(
        """SELECT n.*,v.snapshot->>'source_updated_at' AS source_updated_at,
             coalesce(v.dom_seen_at,v.received_at) AS observed_at,
             v.snapshot->>'base_hash' AS base_hash,v.snapshot->'native_categories' AS native
        FROM data.flash_news n JOIN data.flash_versions v ON (v.news_id,v.version)=(n.id,n.version)
        WHERE n.org_id=%s AND n.platform=%s AND n.message_key IN (%s,%s)
        ORDER BY (n.message_key=%s) DESC LIMIT 1 FOR UPDATE OF n""",
        (*scope, _legacy_key(item), item["message_key"]),
    )
    old = db.fetchone()
    if native_only and (
        not old
        or item["platform"] != "jin10"
        or not item.get("native_categories")
        or not old["external_id"]
        or old["external_id"] != item["external_id"]
        or old["status"] != "active"
        or old["base_hash"] != item.get("base_hash")
    ):
        # A category view must never create news, resurrect it or roll back an edit.
        return None
    if old:
        if old["content_hash"] == item["content_hash"] or observed < old["observed_at"]:
            return None
        if (
            old["native"]
            and not item.get("native_categories")
            and (old["base_hash"] == item.get("base_hash", item["content_hash"]))
        ):
            return None
        if old["source_updated_at"] and (
            not item["source_updated_at"]
            or datetime.fromisoformat(old["source_updated_at"])
            >= datetime.fromisoformat(item["source_updated_at"])
        ):
            return None
        if replay:
            # Historical snapshots must not replace a newer correction with an older version.
            db.execute(
                """SELECT 1 FROM data.flash_versions WHERE news_id=%s
                          AND snapshot->>'content_hash'=%s""",
                (old["id"], item["content_hash"]),
            )
            if db.fetchone():
                return None
        if item["time_inferred"]:
            item["published_at"] = old["published_at"].isoformat()
        if old["message_key"] != item["message_key"]:
            db.execute(
                "UPDATE data.flash_news SET message_key=%s,external_id=%s WHERE id=%s",
                (item["message_key"], item["external_id"], old["id"]),
            )
    version = old["version"] + 1 if old else 1
    db.execute(
        """INSERT INTO data.flash_news
        (org_id,platform,message_key,external_id,published_at,first_received_at,version,content_hash,
         important,status,category)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(org_id,platform,message_key) DO UPDATE SET
         version=excluded.version,content_hash=excluded.content_hash,important=excluded.important,
         published_at=excluded.published_at,status=excluded.status,category=excluded.category,
         updated_at=clock_timestamp() RETURNING id,first_received_at,created_at,updated_at""",
        (
            *scope,
            item["external_id"],
            item["published_at"],
            received,
            version,
            item["content_hash"],
            item["important"],
            item["status"],
            item["category"],
        ),
    )
    saved = db.fetchone()
    item.update(
        id=saved["id"],
        version=version,
        first_received_at=saved["first_received_at"].isoformat(),
        created_at=saved["created_at"].isoformat(),
        updated_at=saved["updated_at"].isoformat(),
    )
    event = "withdrawn" if item["status"] == "withdrawn" else ("updated" if old else "created")
    db.execute(
        """INSERT INTO data.flash_versions
         (news_id,version,run_id,event_type,previous_important,snapshot,raw_entry,dom_seen_at,
          received_at,parsed_at,validation_ms,compensated)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING event_id""",
        (
            saved["id"],
            version,
            run,
            event,
            bool(old and old["important"]),
            Json(item),
            Json(raw) if raw else None,
            None if item["platform"] == "eqn" else observed,
            received,
            parsed,
            validation_ms,
            compensated,
        ),
    )
    return db.fetchone()["event_id"]


def persist(
    conn: connection,
    org: str,
    platform: FlashPlatform,
    run: str,
    batch: dict,
    options: Options,
    *,
    compensated: bool = False,
    window: tuple | None = None,
    advance: bool = True,
) -> dict:
    """Commit one bounded page. A failed transaction leaves the caller's spool intact."""
    received = datetime.fromisoformat(batch["received_at"])
    observed = (
        received if platform == "eqn" else datetime.fromtimestamp(batch["seen_ms"] / 1000, UTC)
    )
    rows, bad, stamps = [], [], []
    offset = batch.get("offset", 0)
    receipt = (batch.get("batch_id") or str(uuid4()), offset)
    native_only = batch.get("native_only", False)
    for index, raw in enumerate(batch["entries"], start=offset):
        start = perf_counter()
        try:
            entry = Entry.model_validate(raw)
            elapsed = (perf_counter() - start) * 1000
            item = normalize(platform, entry, observed)
            stamps.append(datetime.fromisoformat(item["published_at"]))
            if window and not (window[0] <= stamps[-1] < window[1]):
                continue
            rows.append((item, entry.model_dump(mode="json", exclude_unset=True), utc(), elapsed))
        except (ValueError, TypeError):
            key = f"{batch.get('seen_ms', batch['received_at'])}:{index}"
            if isinstance(raw, dict) and isinstance(raw.get("link"), str):
                if len(raw["link"]) <= 300 and ADAPTERS[platform].permalink.fullmatch(raw["link"]):
                    key = "id:" + raw["link"].rstrip("/").split("/")[-1].removesuffix(".html")
            bad.append(key)
    keys = {item["message_key"] for item, *_ in rows}
    keys.update(k for item, *_ in rows if (k := _legacy_key(item)))
    pending = []
    added = changed = duplicates = 0
    start = perf_counter()
    with conn, conn.cursor() as db:
        # Identity sequences are allocated before commit. Both writers take this short lock
        # before allocation, otherwise a fast source could advance readers past its peer.
        db.execute("SELECT pg_advisory_xact_lock(731039)")
        db.execute(
            """SELECT 1 FROM data.flash_receipts WHERE batch_id=%s AND page_offset=%s""", receipt
        )
        if db.fetchone():
            return {
                "inserted": 0,
                "updated": 0,
                "duplicates": 0,
                "rejected": 0,
                "keys": keys,
                "timestamps": stamps,
            }
        for item, raw, parsed, validation_ms in rows:
            event_id = _version(
                db,
                org,
                run,
                item,
                raw if options.raw_days else None,
                observed,
                received,
                parsed,
                validation_ms,
                compensated,
                compensated or batch["baseline"],
                native_only,
            )
            if event_id is None:
                duplicates += 1
            else:
                pending.append(event_id)
                if raw.get("link_issue"):
                    record_error(db, run, "validation", raw["link_issue"], key=item["message_key"])
                if item["version"] == 1:
                    added += 1
                else:
                    changed += 1
        for key in bad:
            record_error(db, run, "validation", "invalid_entry", key=key)
        if pending:
            # PostgreSQL releases NOTIFY only on commit. The durable cursor remains authoritative.
            db.execute("SELECT pg_notify('dp_flash_news','')")
        db.execute(
            """UPDATE data.flash_runs SET inserted=inserted+%s, updated=updated+%s,
            duplicates=duplicates+%s, compensated=compensated+%s, rejected=rejected+%s
            WHERE id=%s AND org_id=%s AND platform=%s""",
            (added, changed, duplicates, added if compensated else 0, len(bad), run, org, platform),
        )
        if not db.rowcount:
            raise ValueError("wrong_run")
        db.execute(
            """INSERT INTO data.flash_receipts(run_id,batch_id,page_offset,duplicates,rejected)
                   VALUES (%s,%s,%s,%s,%s)""",
            (run, *receipt, duplicates, len(bad)),
        )
        if platform == "eqn" and pending:
            db.execute(
                """UPDATE data.flash_sources SET collected_at=clock_timestamp(),
                   received_at=greatest(received_at,%s) WHERE org_id=%s AND platform=%s""",
                (received, org, platform),
            )
        elif platform != "eqn" and advance and rows and not native_only:
            latest = max(
                (item for item, *_ in rows),
                key=lambda r: (datetime.fromisoformat(r["published_at"]), r["message_key"]),
            )
            db.execute(
                """UPDATE data.flash_sources SET collected_at=clock_timestamp(),
                 received_at=greatest(received_at,%s),checkpoint=CASE
                 WHEN checkpoint IS NULL OR (checkpoint->>'published_at')::timestamptz<=%s
                 THEN %s ELSE checkpoint END WHERE org_id=%s AND platform=%s""",
                (
                    received,
                    latest["published_at"],
                    Json({k: latest[k] for k in ("message_key", "published_at")}),
                    org,
                    platform,
                ),
            )
    # T3 is observed *after* commit. A crash before this telemetry write leaves it NULL.
    if pending:
        committed = utc()
        elapsed = (perf_counter() - start) * 1000
        with conn, conn.cursor() as db:
            db.execute(
                """UPDATE data.flash_versions SET committed_at=%s,write_ms=%s
                          WHERE event_id=ANY(%s)""",
                (committed, elapsed, pending),
            )
    return {
        "inserted": added,
        "updated": changed,
        "duplicates": duplicates,
        "rejected": len(bad),
        "keys": keys,
        "timestamps": stamps,
    }


def expire(db: RealDictCursor, org: str, platform: FlashPlatform, options: Options) -> None:
    """Prune one bounded group of stale payloads and advance the replay floor atomically."""
    db.execute(
        """DELETE FROM data.flash_receipts a USING data.flash_runs r
       WHERE a.run_id=r.id AND r.org_id=%s AND r.platform=%s
       AND a.accepted_at<now()-make_interval(days=>%s)""",
        (org, platform, options.retention_days),
    )
    db.execute(
        """UPDATE data.flash_versions SET raw_entry=NULL WHERE event_id IN
        (SELECT v.event_id FROM data.flash_versions v JOIN data.flash_news n ON n.id=v.news_id
         WHERE n.org_id=%s AND n.platform=%s AND v.raw_entry IS NOT NULL
           AND v.written_at<now()-make_interval(days=>%s) LIMIT 1000)""",
        (org, platform, options.raw_days),
    )
    db.execute(
        """SELECT n.id,max(v.event_id) AS last FROM data.flash_news n
         JOIN data.flash_versions v ON n.id=v.news_id
         WHERE n.org_id=%s AND n.platform=%s AND n.updated_at<now()-make_interval(days=>%s)
         GROUP BY n.id LIMIT 500""",
        (org, platform, options.retention_days),
    )
    expired = db.fetchall()
    if expired:
        db.execute(
            """UPDATE data.flash_sources SET event_floor=greatest(event_floor,%s)
                      WHERE org_id=%s AND platform=%s""",
            (max(row["last"] for row in expired), org, platform),
        )
        db.execute(
            "DELETE FROM data.flash_news WHERE id=ANY(%s::uuid[])",
            ([row["id"] for row in expired],),
        )
