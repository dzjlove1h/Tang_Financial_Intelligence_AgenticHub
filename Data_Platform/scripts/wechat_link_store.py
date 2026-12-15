"""Transactional V1 link handoffs, idempotent stages and a private stdio worker."""

from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from psycopg2.extras import Json

from app.collector_queue import ATTEMPT_LIMIT, ELIGIBLE, Completion, claim, complete
from app.db import database
from scripts.collector_transport import serve
from scripts.persist_wechat_history import (
    ArticleObject,
    archive_objects,
    finish_history,
    missing_objects,
    stage_history,
)
from scripts.persist_weixinmp import describe
from scripts.wechat_article_detail import verified_detail
from scripts.wechat_identity import bind, resolve
from scripts.wechat_reconcile import bind_card, wants_proof
from scripts.weixinmp_adapter import can_retain_text, observation

V1 = "weixinmp_v1"


def _locked(cur, job: dict) -> dict | None:
    cur.execute(
        """SELECT j.id,j.attempt_limit FROM data.collector_jobs j JOIN data.sources s ON s.id=j.source_id
           JOIN data.source_accounts a ON a.id=s.account_id
           WHERE j.id=%s AND j.source_id=%s AND j.attempts=%s AND j.status='running'
           AND j.lease_until>now() AND NOT j.stop_requested AND j.collector_type='weixinmp_v1'
           AND a.platform='wechat' AND s.business_status='active'
           AND EXISTS (SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)
           AND (SELECT count(*) FROM data.retention_policies r WHERE r.source_id=s.id
                AND r.kind IN ('body','raw') AND r.storage_allowed)=2
           FOR UPDATE OF j,s""",
        (job["id"], job["source_id"], job["attempt"]),
    )
    lease = cur.fetchone()
    if not lease:
        raise ValueError("wechat_lease_or_policy_lost")
    cur.execute("SELECT * FROM data.wechat_link_jobs WHERE job_id=%s FOR UPDATE", (job["id"],))
    row = cur.fetchone()
    if row:
        row["last_attempt"] = job["attempt"] >= lease["attempt_limit"]
    return row


def _checkpoint(
    cur,
    job: dict,
    phase: str,
    pending: dict | None = None,
    key: str | None = None,
    stored: bool = False,
) -> None:
    cur.execute(
        """UPDATE data.wechat_link_jobs SET phase=%s,first_attempt=%s,pending=%s,
           result_key=coalesce(%s,result_key),stored=stored OR %s WHERE job_id=%s""",
        (phase, job["attempt"], Json(pending) if pending else None, key, stored, job["id"]),
    )
    if phase != "done":
        cur.execute(
            "UPDATE data.collector_jobs SET attempt_limit=attempts+%s WHERE id=%s",
            (ATTEMPT_LIMIT - 1, job["id"]),
        )


def _quality(cur, job: dict, key: str, stored: bool) -> dict:
    cur.execute(
        """SELECT c.id,length(c.body_text) AS chars,v.snapshot->'wechat_media' AS media,
                  v.snapshot#>>'{reading_layout,coverage}' AS coverage,
                  count(*) FILTER (WHERE o.kind='image' AND o.presentation->>'role'='decoration') AS decorations,
                  count(*) FILTER (WHERE o.kind='image' AND o.presentation->>'role'='image'
                        AND o.status='ready') AS ready
           FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
           LEFT JOIN data.content_objects o ON o.content_id=c.id AND o.version=c.version
           WHERE c.source_id=%s AND c.external_content_id=%s AND c.status='active'
             AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)
           GROUP BY c.id,v.content_id,v.version""",
        (job["source_id"], key),
    )
    row = cur.fetchone()
    if not row:
        raise ValueError("result_content_mismatch")
    cur.execute("SELECT link FROM data.wechat_link_jobs WHERE job_id=%s", (job["id"],))
    link = cur.fetchone()["link"]
    # A successful transfer can still have covered only the publicly visible prefix.
    # Report this on both first ingestion and subsequent duplicate cache hits.
    error = "article_preview_only" if row["coverage"] == "preview" else link.get("detail_error")
    assets = row["media"] or []
    return dict(
        external_content_id=key,
        result="stored" if stored else "unchanged",
        body_chars=row["chars"] or 0,
        body_available=bool(row["chars"]),
        export_body_chars=link.get("export_body_chars", 0),
        media_references=len(assets),
        image_references=max(0, sum(a["role"] == "image" for a in assets) - row["decorations"]),
        images_ready=row["ready"],
        media_status="detail_unavailable" if error else "extracted",
        detail_error=error,
    )


def _pack(jobs: list[ArticleObject], run: str | None) -> dict:
    return {
        "run": run,
        "objects": [
            [j.object_id, j.key, j.prefix, j.asset, j.snapshot.decode() if j.snapshot else None]
            for j in jobs
        ],
    }


def _missing_for_existing(cur, source_id: str, target: dict) -> list[ArticleObject] | None:
    cur.execute(
        """SELECT id,object_key,source_url,kind,presentation->>'role' AS role FROM data.content_objects
           WHERE content_id=%s AND version=%s AND object_key IS NOT NULL
           AND status<>'ready' AND (expires_at IS NULL OR expires_at>now())""",
        (target["id"], target["version"]),
    )
    missing = cur.fetchall()
    if any(r["kind"] == "raw" for r in missing):
        return None
    prefix = f"wechat/{source_id}/{target['id']}/v{target['version']}"
    return [
        ArticleObject(
            r["id"],
            r["object_key"],
            prefix,
            {"role": r["role"], "kind": r["kind"], "url": r["source_url"]},
            None,
        )
        for r in missing
    ]


def _desktop_article(link: dict, rendered: dict) -> dict:
    """Accept only the UIA body and minute. Link identity belongs to the selected card."""
    if (
        not isinstance(rendered, dict)
        or set(rendered) != {"text", "publishedAt"}
        or not isinstance(rendered["text"], str)
    ):
        raise ValueError("invalid_wechat_data")
    article = observation({**link, **rendered}, link["account"], link["accountId"])
    published = datetime.fromisoformat(article["published_at"]).astimezone(
        ZoneInfo("Asia/Shanghai")
    )
    if (
        article["published_precision"] != "minute"
        or published.date().isoformat() != link["publishedAt"]
    ):
        raise ValueError("article_publication_mismatch")
    article["detail_source"] = "discovery_export"
    return article


def handoff(job: dict, link: dict) -> dict:
    """Save a validated link before the next desktop lease. Never accept a pre-supplied page."""
    source = describe(job["source_id"])
    article = observation(link, source["account"], source["external_account_id"])
    if not article["collector_account_id"]:
        raise ValueError("invalid_account_id")
    clean = {field: link[field] for field in ("account", "accountId", "title", "publishedAt")}
    clean["url"] = article["article_url"]
    pending = None
    if "rendered" in link:
        pending = _desktop_article(clean, link["rendered"])
        clean["export_body_chars"] = len(pending["public_text"])
    with database() as cur:
        row = _locked(cur, job)
        if row:
            if {k: v for k, v in row["link"].items() if k != "detail_error"} != clean or (
                row["phase"] == "detail" and row["pending"] != pending
            ):
                raise ValueError("handoff_conflict")
            return {"phase": row["phase"], "link": row["link"]}
        cur.execute(
            """INSERT INTO data.wechat_link_jobs(job_id,phase,link,first_attempt)
                       VALUES (%s,'detail',%s,%s)""",
            (job["id"], Json(clean), job["attempt"]),
        )
        _checkpoint(cur, job, "detail", pending)
        return {"phase": "detail", "link": clean}


def precheck(job: dict, card: dict | None = None) -> dict:
    """Prefer a verified full edition. A cache hit does not issue an HTTP request."""
    with database() as cur:
        row = _locked(cur, job)
        if not row:
            raise ValueError("handoff_missing")
        phase = row["phase"]
        needs_card = False
        if phase == "detail":
            link = row["link"]
            article = row["pending"] or observation(link, link["account"], None)
            # A temporarily stale card must not advance the last successful sync.
            cur.execute(
                """SELECT 1 FROM data.contents WHERE source_id=%s AND status='active'
                       AND published_at >= coalesce(
                           date_trunc('minute', %s::timestamptz) + interval '1 minute',
                           (%s::date + 1)::timestamp AT TIME ZONE 'Asia/Shanghai')
                       AND published_at<=now() LIMIT 1""",
                (
                    job["source_id"],
                    article["published_at"] if row["pending"] else None,
                    link["publishedAt"],
                ),
            )
            if cur.fetchone():
                raise ValueError("weixinmp_latest_unconfirmed")
            match = resolve(cur, job["source_id"], article, verified=bool(row["pending"]))
            if not match and wants_proof(cur, job["source_id"], link):
                # Read the native profile outside this transaction and re-lock on return.
                if card is None:
                    needs_card = True
                else:
                    bind_card(cur, job["source_id"], link, card, article)
                    match = resolve(cur, job["source_id"], article, verified=bool(row["pending"]))
            if match and match["layout"]:
                if "".join(match["title"].split()) != "".join(article["title"].split()):
                    raise ValueError("article_title_mismatch")
                jobs = _missing_for_existing(cur, job["source_id"], match)
                if jobs is not None:
                    key = match["external_content_id"]
                    if key != article["article_id"]:
                        bind(cur, job["source_id"], article["article_id"], match["id"])
                    phase = "archive" if jobs else "done"
                    _checkpoint(cur, job, phase, _pack(jobs, None) if jobs else None, key)
                    cur.execute(
                        """UPDATE data.source_sync_states st SET last_checked_at=now(),
                        last_success_at=CASE WHEN %s THEN now() ELSE last_success_at END
                        FROM data.collection_configs cfg WHERE cfg.id=st.config_id AND cfg.source_id=%s""",
                        (not jobs, job["source_id"]),
                    )
                    if not jobs:
                        return dict(phase=phase, quality=_quality(cur, job, key, False))
        if phase == "done":
            return dict(phase=phase, quality=_quality(cur, job, row["result_key"], row["stored"]))
        return dict(
            phase=phase,
            link=row["link"],
            has_text=phase == "detail" and bool((row["pending"] or {}).get("public_text")),
            last_attempt=row["last_attempt"],
            **({"needs_card": True} if needs_card else {}),
        )


def parse_page(job: dict, page: str | dict[str, str]) -> None:
    """Verify the document and stage the governed response. Reject invalid handoff or identity."""
    transport = "http"
    if isinstance(page, dict):
        if set(page) != {"source", "html"} or page["source"] != "browser":
            raise ValueError("article_page_invalid")
        transport, page = "browser", page["html"]
    if not isinstance(page, str):
        raise ValueError("article_page_invalid")
    source = describe(job["source_id"])
    with database() as cur:
        row = _locked(cur, job)
        if not row or row["phase"] != "detail":
            raise ValueError("invalid_handoff_phase")
        article = row["pending"] or observation(
            row["link"], source["account"], source["external_account_id"]
        )
        if (
            source["external_account_id"]
            and article["collector_account_id"] != source["external_account_id"]
        ):
            raise ValueError("account_id_mismatch")
        parsed = verified_detail(article, page, source=transport)
        if (
            datetime.fromisoformat(parsed["published_at"])
            .astimezone(ZoneInfo("Asia/Shanghai"))
            .date()
            .isoformat()
            != row["link"]["publishedAt"]
        ):
            raise ValueError("article_publication_mismatch")
        if article["public_text"] and not parsed["public_text"]:
            raise ValueError("article_body_missing")
        if "detail_error" in row["link"]:
            # A manual retry can enrich a previously text-only archive.
            cur.execute(
                "UPDATE data.wechat_link_jobs SET link=link-'detail_error' WHERE job_id=%s",
                (job["id"],),
            )
        _checkpoint(cur, job, "ingestion", parsed)


def retain_text(job: dict, reason: str) -> None:
    """Keep a verified desktop body on unavailable media. Reject identity and policy errors."""
    with database() as cur:
        row = _locked(cur, job)
        if not row or row["phase"] != "detail" or not can_retain_text(reason, row["last_attempt"]):
            raise ValueError("invalid_handoff_phase")
        article = row["pending"]
        if (
            not article
            or not article["public_text"]
            or article.get("detail_source") != "discovery_export"
        ):
            raise ValueError("article_body_missing")
        article.update(media_status="detail_unavailable", detail_error=reason)
        cur.execute(
            "UPDATE data.wechat_link_jobs SET link=link || %s::jsonb WHERE job_id=%s",
            (Json({"detail_error": reason}), job["id"]),
        )
        _checkpoint(cur, job, "ingestion", article)


def ingest(job: dict) -> None:
    """Commit the version and the pending archive manifest together, under the source lock."""
    with database() as cur:
        row = _locked(cur, job)
        if not row or row["phase"] != "ingestion":
            raise ValueError("invalid_handoff_phase")
        article = row["pending"]
        source_id = job["source_id"]
        match = resolve(cur, source_id, article, verified=True, reject_collision=True)
        if match and match["external_content_id"] != article["article_id"]:
            bind(cur, source_id, article["article_id"], match["id"])
            article = {
                **article,
                "article_url": match["source_url"],
                "article_id": match["external_content_id"],
            }
        key = article["article_id"]
        if match and match["layout"]:
            jobs = _missing_for_existing(cur, source_id, match)
            if jobs is not None:
                _checkpoint(cur, job, "archive", _pack(jobs, None), key)
                return
        source, jobs, changed = stage_history(
            cur,
            article["account"],
            source_id,
            {key: {"weixinmp": article}},
            True,
            defer_success=True,
        )
        _checkpoint(cur, job, "archive", _pack(jobs, source["run_id"]), key, bool(changed))


def archive(job: dict) -> dict:
    """Transfer pending objects only, retaining the receipt if a completion is lost."""
    with database() as cur:
        row = _locked(cur, job)
        if not row or row["phase"] != "archive":
            raise ValueError("invalid_handoff_phase")
        pending = row["pending"]
        jobs = [
            ArticleObject(oid, key, prefix, asset, raw.encode() if raw else None)
            for oid, key, prefix, asset, raw in pending["objects"]
        ]
        jobs = missing_objects(cur, jobs, Counter())
    failures = archive_objects(jobs, Counter()) if jobs else []
    with database() as cur:
        row = _locked(cur, job)
        if pending["run"] and failures:
            cur.execute(
                """UPDATE data.collection_runs SET status='failed',finished_at=now(),
                       error_reason='wechat_archive_incomplete' WHERE id=%s""",
                (pending["run"],),
            )
        if failures:
            ids = {e["object_id"] for e in failures}
            pending["objects"] = [o for o in pending["objects"] if o[0] in ids]
            cur.execute(
                "UPDATE data.wechat_link_jobs SET pending=%s WHERE job_id=%s",
                (Json(pending), job["id"]),
            )
        else:
            if pending["run"]:
                finish_history(cur, pending["run"])
            else:
                cur.execute(
                    """UPDATE data.source_sync_states st SET last_checked_at=now(),last_success_at=now()
                       FROM data.collection_configs cfg WHERE cfg.id=st.config_id AND cfg.source_id=%s""",
                    (job["source_id"],),
                )
            _checkpoint(cur, job, "done")
        quality = _quality(cur, job, row["result_key"], row["stored"])
    return dict(quality=quality, failures=len(failures))


def _claim(ids: list[str] | None) -> dict:
    delay = 1.0
    if ids is not None:
        with database() as cur:
            cur.execute(
                f"""SELECT j.status,j.collector_type,j.trigger,
                           ({ELIGIBLE} AND NOT j.stop_requested AND NOT EXISTS(
                               SELECT 1 FROM data.follow_operations f WHERE f.source_id=s.id
                           )) AS eligible,
                           greatest(0,extract(epoch FROM (j.ready_at-now()))) AS wait
                           FROM data.collector_jobs j JOIN data.sources s ON s.id=j.source_id
                           JOIN data.source_accounts a ON a.id=s.account_id
                           LEFT JOIN data.collector_platform_settings p ON p.org_id=s.org_id
                             AND p.platform=a.platform
                           WHERE a.platform='wechat' AND j.id=ANY(%s::uuid[])""",
                (ids,),
            )
            states = cur.fetchall()
        if (
            not ids
            or len(states) != len(ids)
            or any(s["collector_type"] != V1 or s["trigger"] != "manual" for s in states)
        ):
            raise ValueError("invalid_wechat_scope")
        active = [s for s in states if s["status"] not in ("failed", "succeeded")]
        if not active:
            return {"finished": True}
        if not any(s["eligible"] or s["status"] == "running" for s in active):
            raise ValueError("wechat_scope_paused")
        delay = min((float(s["wait"]) for s in active if s["status"] != "running"), default=1)
    job = claim(["wechat"], wechat_links=True, job_ids=ids)
    if not job:
        return {"wait": delay}
    with database() as cur:
        cur.execute("SELECT phase FROM data.wechat_link_jobs WHERE job_id=%s", (job["id"],))
        row = cur.fetchone()
        job["phase"] = row["phase"] if row else "discovery"
    return {"job": job}


def dispatch(req: dict) -> dict:
    """Expose a fixed set of private worker operations over stdio, with code-only errors."""
    command = req["op"]
    job = req.get("job")
    if command == "claim":
        return _claim(req.get("ids"))
    if command == "ready":
        with database() as cur:
            cur.execute("SELECT 1 FROM data.wechat_link_jobs LIMIT 0")
        return {"ready": True}
    if command == "describe":
        with database() as cur:
            if _locked(cur, job):
                raise ValueError("handoff_conflict")
        return describe(job["source_id"])
    if command == "handoff":
        return handoff(job, req["link"])
    if command == "precheck":
        return precheck(job, req.get("card"))
    if command == "complete":
        saved = complete(Completion.model_validate(req["payload"]))
        return {
            "status": saved["status"] if saved else "replaced",
            "content_id": saved.get("result_content_id") if saved else None,
        }
    if command == "detail":
        parse_page(job, req["page"])
        return {}
    if command == "retain_text":
        retain_text(job, req["reason"])
        return {}
    if command == "ingestion":
        ingest(job)
        return {}
    if command == "archive":
        return archive(job)
    raise ValueError("unknown_command")


def main() -> None:
    """Serve the private WeChat handoff protocol on stdio."""
    serve(dispatch, namespace="wechat")


if __name__ == "__main__":
    main()
