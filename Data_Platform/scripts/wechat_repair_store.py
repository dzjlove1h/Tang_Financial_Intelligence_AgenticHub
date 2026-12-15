"""Scoped access to existing article versions, raw evidence and recoverable media."""

import hashlib
import json
from contextlib import closing
from datetime import date, datetime, time, timedelta

from botocore.exceptions import ClientError
from psycopg2.extras import Json

from app import object_store
from app.db import database
from scripts.persist_wechat_history import SHANGHAI, ArticleObject, register_objects, stage_history
from scripts.wechat_articles import MEDIA_VERSION, article_id
from scripts.wechat_identity import resolve
from scripts.wechat_layout import asset_reference
from scripts.wechat_response import bound_link, public_link, unpack_response

MAX_RAW = 20_000_000
NEEDS_VERIFICATION = """(coalesce(raw.issue,legacy.issue,'')='verification_required'
    OR (coalesce(raw.phase,'')='verification' AND raw.issue IS NOT NULL))"""
SOURCES = """
    FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
    WHERE a.platform='wechat' AND s.business_status='active'
      AND EXISTS (SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)
      AND (SELECT count(*) FROM data.retention_policies p WHERE p.source_id=s.id
           AND p.kind IN ('body','raw') AND p.storage_allowed)=2
"""


def targets(
    ids: list[str],
    account: str | None,
    start: date | None,
    end: date | None,
    limit: int,
    after: str | None,
    failures: bool,
    verification_only: bool = False,
) -> list[dict]:
    """Return only eligible current versions. Dates are inclusive in Asia/Shanghai."""
    filters, args = [], []
    if ids:
        filters.append("c.id=ANY(%s::uuid[])")
        args.append(ids)
    if account:
        filters.append("src.account=%s")
        args.append(account)
    if start:
        filters.append("c.published_at>=%s")
        args.append(datetime.combine(start, time.min, SHANGHAI))
    if end:
        filters.append("c.published_at<%s")
        args.append(datetime.combine(end + timedelta(days=1), time.min, SHANGHAI))
    if after:
        filters.append("c.id>%s::uuid")
        args.append(after)
    if verification_only:
        filters.append(NEEDS_VERIFICATION)
    if failures:
        filters.append("""(raw.issue IS NOT NULL OR legacy.issue IS NOT NULL OR EXISTS (
            SELECT 1 FROM data.content_objects o WHERE (o.content_id,o.version)=(c.id,c.version)
                AND o.kind IN ('image','video','raw') AND o.object_key IS NOT NULL
                AND (o.status IN ('reference','pending') OR o.presentation ? 'file_missing')
                AND (o.expires_at IS NULL OR o.expires_at>now())))""")
    filters.append("c.status='active' AND c.platform='wechat' AND c.source_url IS NOT NULL")
    args.append(limit)
    with database() as cur:
        cur.execute(
            f"""WITH src AS (SELECT s.id,a.display_name AS account,a.external_account_id {SOURCES})
                SELECT c.id,c.source_id,c.version,c.title,c.source_url,c.external_content_id,
                       src.account,src.external_account_id,c.published_at,c.body_text,
                       v.snapshot->>'published_precision' AS precision,
                       v.snapshot->'wechat_media' AS assets,v.snapshot->'reading_layout' AS layout,
                       ARRAY(SELECT al.article_key FROM data.wechat_article_aliases al
                             WHERE (al.source_id,al.content_id)=(c.source_id,c.id)) AS aliases,
                       raw.id AS raw_id,raw.object_key,raw.sha256,raw.has_html,raw.status AS raw_status,
                       coalesce(raw.issue,legacy.issue) AS issue,raw.repair_run_id,
                       {NEEDS_VERIFICATION} AS verification_pending
                FROM src JOIN data.contents c ON c.source_id=src.id
                JOIN data.content_versions v ON (v.content_id,v.version)=(c.id,c.version)
                LEFT JOIN LATERAL (
                    SELECT o.id,o.object_key,o.sha256,o.status,
                           o.status='ready' AND o.presentation->>'has_html'='true' AS has_html,
                           o.presentation#>>'{{processing,phase}}' AS phase,
                           o.presentation->>'repair_run_id' AS repair_run_id,
                           coalesce(o.presentation#>>'{{processing,error}}',o.presentation->>'detail_error') AS issue
                    FROM data.content_objects o
                    WHERE (o.content_id,o.version)=(c.id,c.version) AND o.kind='raw'
                      AND o.status IN ('ready','pending','reference')
                      AND (o.expires_at IS NULL OR o.expires_at>now())
                      AND (o.object_key=c.raw_object_key OR o.presentation->>'has_html'='true')
                    ORDER BY (o.status='ready' AND o.presentation->>'has_html'='true') DESC NULLS LAST,
                             (o.presentation->>'has_html'='true') DESC NULLS LAST,o.created_at DESC LIMIT 1
                ) raw ON true
                LEFT JOIN LATERAL (
                    SELECT w.link->>'detail_error' AS issue FROM data.collector_jobs j
                    JOIN data.wechat_link_jobs w ON w.job_id=j.id
                    WHERE NOT v.snapshot ? 'reading_layout' AND j.result_content_id=c.id
                      AND j.result_version=v.version AND j.source_id=c.source_id
                      AND w.phase='done' AND w.link ? 'detail_error'
                    ORDER BY w.handed_off_at DESC LIMIT 1
                ) legacy ON true
                WHERE v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)
                  AND {" AND ".join(filters)} ORDER BY c.id LIMIT %s""",
            args,
        )
        return cur.fetchall()


def url_target(source_id: str, link: str) -> dict:
    """Accept a known public URL under an existing source. Never alter subscriptions."""
    url = public_link(link)
    key = article_id(url)
    with database() as cur:
        cur.execute(
            f"SELECT s.id AS source_id,a.display_name AS account,a.external_account_id {SOURCES} AND s.id=%s",
            (source_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("source_or_policy_missing")
        cur.execute(
            """SELECT c.id,c.external_content_id FROM data.contents c WHERE c.source_id=%s
               AND (c.external_content_id=%s OR EXISTS (
                    SELECT 1 FROM data.wechat_article_aliases al WHERE al.source_id=c.source_id
                        AND al.content_id=c.id AND al.article_key=%s))""",
            (source_id, key, key),
        )
        existing = cur.fetchall()
    if existing:
        if len(existing) != 1:
            raise ValueError("use_canonical_content_id")
        rows = targets([str(existing[0]["id"])], None, None, None, 1, None, False)
        if not rows:
            raise ValueError("withdrawn_article")
        row = rows[0]
        row["request_url"] = bound_link(url, row["source_url"], row["aliases"])
        return row
    return dict(
        row,
        id=None,
        version=0,
        title="",
        source_url=url,
        external_content_id=key,
        published_at=None,
        body_text="",
        assets=[],
        layout=None,
        has_html=False,
    )


def article_input(row: dict) -> dict:
    """Build the same observation as the existing link path without any client state."""
    url = public_link(row["source_url"])
    if article_id(url) != row["external_content_id"]:
        raise ValueError("article_identity_mismatch")
    stamp = row["published_at"]
    precision = row.get("precision")
    if stamp and not precision:
        precision = "day" if stamp.astimezone(SHANGHAI).time() == time.min else "minute"
    return dict(
        account=row["account"],
        collector_account_id=row["external_account_id"],
        article_id=row["external_content_id"],
        article_url=url,
        title=row["title"],
        published_at=stamp.isoformat() if stamp else None,
        published_precision=precision,
        media_version=MEDIA_VERSION,
        public_text="",
        assets=[],
    )


def saved_response(row: dict, url: str) -> tuple[str, dict]:
    """Load governed HTML for precisely this version. Missing or corrupt data fails closed."""
    if not row["has_html"]:
        raise ValueError("no_saved_html")
    reply = object_store.client().get_object(Bucket=object_store.BUCKET, Key=row["object_key"])
    with closing(reply["Body"]) as body:
        raw = body.read(MAX_RAW + 1)
    if len(raw) > MAX_RAW or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ValueError("snapshot_checksum_mismatch")
    try:
        doc = json.loads(raw)
        if doc["article_id"] != row["external_content_id"] or doc["account"] != row["account"]:
            raise ValueError("article_identity_mismatch")
        response = doc["observations"]["weixinmp"]["web_response"]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError("article_response_corrupt") from error
    return unpack_response(response, url, aliases=row.get("aliases", ())), response


def interrupted_snapshot(row: dict) -> ArticleObject | None:
    """Recover a PUT that lost its acknowledgement, or release an empty intent after a confirmed 404."""
    with database() as cur:
        cur.execute("SELECT pg_advisory_xact_lock_shared(731019)")
        _lock(cur, row)
        cur.execute(
            """SELECT id,object_key FROM data.content_objects
               WHERE (content_id,version,id)=(%s,%s,%s) AND kind='raw' AND status='pending'
                 AND presentation->>'has_html'='true' AND (expires_at IS NULL OR expires_at>now())
               FOR UPDATE""",
            (row["id"], row["version"], row["raw_id"]),
        )
        intent = cur.fetchone()
        if not intent or intent["object_key"] != row["object_key"]:
            raise ValueError("article_version_changed")
        key = intent["object_key"]
        try:
            result = object_store.client().get_object(Bucket=object_store.BUCKET, Key=key)
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            cur.execute(
                "UPDATE data.content_objects SET status='reference' WHERE id=%s", (intent["id"],)
            )
            return None
        with closing(result["Body"]) as body:
            raw = body.read(MAX_RAW + 1)
        digest = hashlib.sha256(raw).hexdigest()
        prefix = f"wechat/{row['source_id']}/{row['id']}/v{row['version']}"
        if (
            len(raw) > MAX_RAW
            or key != f"{prefix}/raw-{digest}.json"
            or result["Metadata"].get("sha256") != digest
        ):
            raise ValueError("snapshot_checksum_mismatch")
        return ArticleObject(
            str(intent["id"]), key, prefix, {"role": "raw", "resume_upload": True}, raw
        )


def recovery_job(row: dict, article: dict, response: dict) -> ArticleObject:
    """Keep an identified page recoverable after a failed parse, without changing the current edition."""
    doc = {
        "article_id": article["article_id"],
        "account": row["account"],
        "observations": {"weixinmp": {**article, "web_response": response}},
    }
    snapshot = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    with database() as cur:
        _lock(cur, row, response)
        return register_objects(
            cur,
            row["source_id"],
            row,
            [],
            None,
            raw=snapshot,
            raw_url=article["article_url"],
            raw_hint=dict(
                role="raw",
                has_html=True,
                recovery=True,
                html_bytes=response["size"],
                html_sha256=response["sha256"],
            ),
        )[0]


def _lock(cur, row: dict, response: dict | None = None) -> None:
    cur.execute(
        f"SELECT s.id {SOURCES} AND s.id=%s AND a.display_name=%s FOR UPDATE OF s",
        (row["source_id"], row["account"]),
    )
    if not cur.fetchone():
        raise ValueError("source_or_policy_missing")
    cur.execute(
        """SELECT kind FROM data.retention_policies WHERE source_id=%s AND storage_allowed
                   AND kind IN ('body','raw') FOR SHARE""",
        (row["source_id"],),
    )
    if len(cur.fetchall()) != 2:
        raise ValueError("source_or_policy_missing")
    if row["id"]:
        cur.execute(
            """SELECT 1 FROM data.contents c JOIN data.content_versions v
                       ON (v.content_id,v.version)=(c.id,c.version)
                       WHERE c.id=%s AND c.version=%s AND c.source_id=%s AND c.status='active'
                         AND c.external_content_id=%s AND c.platform='wechat'
                         AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)
                       FOR UPDATE OF c FOR SHARE OF v""",
            (row["id"], row["version"], row["source_id"], row["external_content_id"]),
        )
        if not cur.fetchone():
            raise ValueError("article_version_changed")
        if response and (key := article_id(response["url"])) != row["external_content_id"]:
            cur.execute(
                """SELECT 1 FROM data.wechat_article_aliases WHERE source_id=%s AND content_id=%s
                       AND article_key=%s FOR SHARE""",
                (row["source_id"], row["id"], key),
            )
            if not cur.fetchone():
                raise ValueError("article_identity_mismatch")


def guard_edition(row: dict, article: dict) -> None:
    """Reject a destructive downgrade. Only whitespace changes or a verified extension may replace text."""
    prior_layout = row.get("layout")
    if (
        prior_layout
        and prior_layout.get("coverage") != "preview"
        and article["reading_layout"].get("coverage") == "preview"
    ):
        raise ValueError("article_layout_conflict")
    old = "".join((row["body_text"] or "").split())
    new = "".join(article["public_text"].split())
    if (
        old
        and old != new
        and (not new.startswith(old) or len(article["public_text"]) <= len(row["body_text"]))
    ):
        raise ValueError("article_text_conflict")
    old_refs = {
        asset_reference(a)
        for a in row.get("assets") or []
        if a["role"] in {"image", "cover", "poster", "video", "player"}
    }
    if not old_refs.issubset({asset_reference(a) for a in article["assets"]}):
        raise ValueError("article_media_conflict")
    previous = [b["ref"] for b in (row.get("layout") or {}).get("blocks", []) if b.get("ref")]
    current = iter(b["ref"] for b in article["reading_layout"]["blocks"] if b.get("ref"))
    if any(ref not in current for ref in previous):
        raise ValueError("article_layout_conflict")


def stage(row: dict, article: dict) -> tuple[dict, list[ArticleObject], int]:
    """Commit one edition plus object intents, with optimistic version and source checks."""
    guard_edition(row, article)
    with database() as cur:
        _lock(cur, row, article.get("web_response"))
        if not row["id"] and resolve(
            cur, row["source_id"], article, verified=True, reject_collision=True
        ):
            raise ValueError("use_canonical_content_id")
        expected = (str(row["id"]), row["version"]) if row["id"] else None
        source, jobs, added = stage_history(
            cur,
            row["account"],
            row["source_id"],
            {article["article_id"]: {"weixinmp": article}},
            True,
            defer_success=True,
            expected=expected,
        )
        cur.execute(
            """SELECT c.id,c.version,v.reading_repair,v.snapshot->'reading_layout' AS layout
                       FROM data.contents c JOIN data.content_versions v
                       ON (v.content_id,v.version)=(c.id,c.version)
                       WHERE c.source_id=%s AND c.external_content_id=%s AND c.platform='wechat'""",
            (row["source_id"], article["article_id"]),
        )
        edition = cur.fetchone()
        if (
            not edition
            or edition["version"] != row["version"] + added
            or (added and not edition["reading_repair"])
            or edition["layout"] != article["reading_layout"]
        ):
            raise ValueError("edition_integrity_failed")
        if added and row.get("id"):
            # A recovery snapshot can be a second raw object. Finish the
            # checkpoint on the original intent only after committing its successor.
            cur.execute(
                """UPDATE data.content_objects SET presentation=jsonb_set(
                       presentation,'{processing,verification}','"superseded"'::jsonb)
                   WHERE (content_id,version)=(%s,%s) AND kind='raw'
                       AND presentation#>>'{processing,verification}' IN ('opening','waiting')""",
                (row["id"], row["version"]),
            )
        return {**row, **edition, "run_id": source["run_id"]}, jobs, added


def media_jobs(row: dict) -> list[ArticleObject]:
    """Rebuild missing catalog intents from this edition only. Never create a new version."""
    if not row["assets"]:
        raise ValueError("no_media_manifest")
    with database() as cur:
        _lock(cur, row)
        return register_objects(cur, row["source_id"], row, row["assets"], row["layout"])


def pending_jobs(jobs: list[ArticleObject], verify_files: bool) -> tuple[list[ArticleObject], int]:
    """Retry incomplete intents. Optionally check physical objects against the catalog."""
    with database() as cur:
        cur.execute(
            """SELECT id,status,sha256,object_key,presentation ? 'file_missing' AS file_missing FROM data.content_objects
                       WHERE id=ANY(%s::uuid[]) AND status IN ('reference','pending','ready')
                         AND (expires_at IS NULL OR expires_at>now())""",
            ([j.object_id for j in jobs],),
        )
        objects = {str(o["id"]): o for o in cur.fetchall()}
    pending = []
    missing = 0
    for job in jobs:
        item = objects.get(job.object_id)
        if not item or item["object_key"] != job.key:
            raise ValueError("object_unavailable")
        if item["status"] != "ready" or item["file_missing"]:
            pending.append(job)
        elif verify_files:
            try:
                head = object_store.client().head_object(Bucket=object_store.BUCKET, Key=job.key)
                if not head["ContentLength"] or head["Metadata"].get("sha256") != item["sha256"]:
                    raise ValueError("archived_media_digest_changed")
            except ClientError as error:
                if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                    raise
                pending.append(job)
                missing += 1
    return pending, missing


def record(row: dict, report: dict) -> None:
    """Record a bounded diagnostic on the raw intent and finish this repair, never a sync cursor."""
    if not row.get("id"):
        return
    with database() as cur:
        _lock(cur, row)
        run_id = row.get("run_id") or (
            row.get("repair_run_id")
            if report.get("source") == "manifest" and row.get("has_html")
            else None
        )
        if run_id:
            cur.execute(
                """UPDATE data.collection_runs r SET status=%s,finished_at=clock_timestamp(),
                           error_reason=%s FROM data.collection_configs cfg
                           WHERE r.id=%s AND r.config_id=cfg.id AND cfg.source_id=%s""",
                (
                    "failed" if report.get("error") else "succeeded",
                    report.get("error"),
                    run_id,
                    row["source_id"],
                ),
            )
        extra = {}
        if run_id:
            extra["repair_run_id"] = str(run_id)
        if report.get("error"):
            extra["last_failure"] = {
                k: report[k] for k in ("phase", "error", "failed", "http_status") if k in report
            }
        if report["transfers"] or report["new_versions"]:
            extra["last_transfer"] = report
        # A media-only or offline replay is independent from a pending page
        # refresh. Retain the latter's checkpoint, including concurrent waits.
        local_replay = report.get("source") in {"manifest", "saved"}
        cur.execute(
            """UPDATE data.content_objects o SET presentation=coalesce(o.presentation,'{}'::jsonb)
                        || %s::jsonb
                        || jsonb_build_object(
                            CASE WHEN %s AND (
                              o.presentation#>>'{processing,error}'='verification_required' OR
                              (o.presentation#>>'{processing,phase}'='verification'
                               AND o.presentation#>>'{processing,error}' IS NOT NULL))
                            THEN 'last_local_processing' ELSE 'processing' END,
                            %s::jsonb || jsonb_build_object('at',clock_timestamp()))
                       WHERE o.id=(SELECT r.id FROM data.content_objects r JOIN data.contents c ON c.id=r.content_id
                        WHERE (r.content_id,r.version)=(%s,%s) AND r.kind='raw'
                          AND r.status IN ('reference','pending','ready') AND (r.expires_at IS NULL OR r.expires_at>now())
                        ORDER BY (r.presentation->>'has_html'='true') DESC NULLS LAST,
                                 (r.object_key=c.raw_object_key) DESC NULLS LAST,r.created_at DESC LIMIT 1)""",
            (Json(extra), local_replay, Json(report), row["id"], row["version"]),
        )
