"""Persistent leases and attempt history for local platform collectors."""

import argparse
import json
import os
import sys
from typing import Annotated, Literal
from uuid import UUID

from psycopg2.extras import Json, RealDictCursor
from pydantic import BaseModel, Field, StringConstraints

from .db import database

Platform = Literal["x", "wechat", "douyin", "xiaohongshu"]
WechatCollector = Literal["weixinmp_v1", "weixinmp_v2"]
DEFAULT_WECHAT_COLLECTOR: WechatCollector = "weixinmp_v1"
PLATFORMS = ("x", "wechat", "douyin", "xiaohongshu")
JOB_TIMEOUT = 900
ATTEMPT_LIMIT = 3
BATCH_WORKER_ONLINE = "w.seen_at > clock_timestamp() - interval '20 seconds'"
Code = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_]{1,64}$")]
Milliseconds = Annotated[int, Field(ge=0, le=9_223_372_036_854_775_807)]
TimedStage = Literal["discovery", "detail", "ingestion", "archive"]
ELIGIBLE = """p.enabled AND s.business_status='active'
    AND EXISTS (SELECT 1 FROM data.source_subscriptions sub
                WHERE sub.source_id=s.id AND sub.is_following)"""


class Failure(BaseModel):
    stage: Literal["worker", "launch", "discovery", "detail", "ingestion", "archive"]
    reason: Code
    retryable: bool = True
    external_id: Code | None = None


class DesktopObservation(BaseModel):
    samples: int = Field(ge=0)
    foreground_changes: int = Field(ge=0)
    window_changes: int = Field(ge=0)
    pointer_changes: int = Field(ge=0)
    wechat_foreground: bool
    minimized_before: bool
    minimized_after: bool


class ArticleQuality(BaseModel):
    """Limited measurements only. Never persist the article or the worker's raw output here."""

    desktop: DesktopObservation | None = None
    export_body_chars: int | None = Field(default=None, ge=0)
    body_chars: int | None = Field(default=None, ge=0)
    body_available: bool | None = None
    media_status: Code | None = None
    media_references: int | None = Field(default=None, ge=0)
    image_references: int | None = Field(default=None, ge=0)
    images_ready: int | None = Field(default=None, ge=0)
    detail_error: Code | None = None
    external_content_id: str | None = Field(default=None, min_length=1, max_length=500)
    result: Literal["stored", "unchanged"] | None = None


class Completion(BaseModel):
    job_id: UUID
    attempt: int = Field(ge=1)
    errors: list[Failure] = Field(default_factory=list)
    execution_ms: Milliseconds | None = None
    stage_durations_ms: dict[TimedStage, Milliseconds] = Field(default_factory=dict)
    collector_type: WechatCollector | None = None
    quality: ArticleQuality | None = None


def finish_attempt(cursor: RealDictCursor, job: dict, item: Completion) -> dict:
    """Finish a locked attempt and schedule its next retry in the same transaction."""
    if job.get("stop_requested"):
        item.errors = [Failure(stage="worker", reason="subscription_cancelled", retryable=False)]
    outcome = None
    content = {}
    if (
        not item.errors
        and item.quality
        and item.quality.external_content_id
        and item.quality.result
    ):
        cursor.execute(
            """SELECT c.id,c.version FROM data.contents c
               JOIN data.source_contents sc ON sc.content_id=c.id
               WHERE sc.source_id=%s AND c.external_content_id=%s AND c.status='active' LIMIT 2""",
            (job["source_id"], item.quality.external_content_id),
        )
        rows = cursor.fetchall()
        if len(rows) != 1:
            item.errors = [
                Failure(stage="ingestion", reason="result_content_mismatch", retryable=False)
            ]
        else:
            content = rows[0]
            outcome = item.quality.result
    retry = any(error.retryable for error in item.errors) and job["attempts"] < job["attempt_limit"]
    status = "retrying" if retry else "failed" if item.errors else "succeeded"
    attempt = job["attempts"]
    if job.get("collector_type") == "weixinmp_v1":
        cursor.execute(
            "SELECT first_attempt FROM data.wechat_link_jobs WHERE job_id=%s", (job["id"],)
        )
        handoff = cursor.fetchone()
        # A manual retry also renews the discovery budget, before a handoff exists.
        first = max(1, job["attempt_limit"] - ATTEMPT_LIMIT + 1)
        if handoff:
            first = max(handoff["first_attempt"], first)
        attempt = max(1, attempt - first + 1)
        if handoff and status == "failed":
            # No orphaned body or raw snapshot after a terminal error. A manual retry
            # rechecks the link and skips objects that have already been archived.
            cursor.execute(
                """UPDATE data.collection_runs r SET status='failed',finished_at=now(),
                       error_reason='wechat_archive_incomplete'
                   FROM data.wechat_link_jobs w WHERE w.job_id=%s AND w.phase='archive'
                   AND r.id=(w.pending->>'run')::uuid AND r.status='running'""",
                (job["id"],),
            )
            cursor.execute(
                """UPDATE data.wechat_link_jobs SET phase='detail',pending=NULL
                   WHERE job_id=%s AND pending IS NOT NULL""",
                (job["id"],),
            )
    seconds = min(300, 5 * 2 ** min(6, attempt - 1))
    cursor.execute(
        """UPDATE data.collector_attempts SET status=%s,finished_at=now(),errors=%s,
              execution_ms=%s,stage_durations_ms=%s,quality=%s,
              retry_at=CASE WHEN %s THEN now()+make_interval(secs=>%s) END
           WHERE job_id=%s AND attempt=%s""",
        (
            "failed" if item.errors else "succeeded",
            Json([e.model_dump() for e in item.errors]),
            item.execution_ms,
            Json(item.stage_durations_ms),
            Json(item.quality.model_dump()) if item.quality else None,
            retry,
            seconds,
            job["id"],
            job["attempts"],
        ),
    )
    cursor.execute(
        """UPDATE data.collector_jobs SET status=%s,lease_until=NULL,
           result_state=%s,result_content_id=%s,result_version=%s,
           ready_at=CASE WHEN %s THEN now()+make_interval(secs=>%s) ELSE ready_at END,
           finished_at=CASE WHEN %s THEN NULL ELSE now() END WHERE id=%s RETURNING *""",
        (
            status,
            outcome,
            content.get("id"),
            content.get("version"),
            retry,
            seconds,
            retry,
            job["id"],
        ),
    )
    saved = cursor.fetchone()
    if (
        job.get("collector_type") == "weixinmp_v2"
        and status == "failed"
        and len(item.errors) == 1
        and item.errors[0].reason == "weixinmp_profile_cache_stale"
    ):
        from .wechat_lookups import park_stale_job

        return park_stale_job(cursor, saved)
    return saved


def complete(item: Completion) -> dict | None:
    """Accept a result only for the current lease. A duplicate result returns the saved state."""
    with database() as cursor:
        cursor.execute(
            "SELECT * FROM data.collector_jobs WHERE id=%s FOR UPDATE", (str(item.job_id),)
        )
        job = cursor.fetchone()
        if not job or job["attempts"] != item.attempt:
            return None
        if job["status"] != "running":
            return job
        # An older host worker only knows v1. Do not attribute its output to v2.
        if item.collector_type != job["collector_type"] and not (
            item.collector_type is None and job["collector_type"] == DEFAULT_WECHAT_COLLECTOR
        ):
            item.errors = [
                Failure(stage="worker", reason="collector_type_mismatch", retryable=False)
            ]
            item.quality = None
        return finish_attempt(cursor, job, item)


def claim(
    platforms: list[str],
    *,
    supports_weixinmp_v2: bool = False,
    wechat_links: bool = False,
    job_ids: list[str] | None = None,
) -> dict | None:
    """Expire abandoned leases, enqueue the next due source and lease one eligible job."""
    if wechat_links and platforms != ["wechat"]:
        raise ValueError("invalid_wechat_scope")
    if job_ids is not None and (not job_ids or len(platforms) != 1):
        raise ValueError("invalid_job_scope")
    if job_ids is not None:
        job_ids = [str(UUID(key)) for key in job_ids]
    with database() as cursor:
        # Serialize selection across hosts. A durable handoff no longer owns the desktop.
        cursor.execute("SELECT pg_advisory_xact_lock(731020)")
        if "wechat" in platforms and not wechat_links:
            cursor.execute(
                """UPDATE data.collector_jobs j SET status='failed',finished_at=now()
                WHERE j.status='queued' AND j.collector_type='weixinmp_v2'
                  AND ((%s::uuid[] IS NULL AND NOT EXISTS (
                    SELECT 1 FROM data.collector_batch_items i WHERE i.job_id=j.id))
                    OR j.id=ANY(%s::uuid[]))
                  AND j.created_at<=now()-interval '24 hours' AND (EXISTS(
                    SELECT 1 FROM data.follow_operations f WHERE f.source_id=j.source_id
                    AND f.response->>'initial_job_id'=j.id::text
                    AND f.response->>'result'='waiting_for_refresh') OR EXISTS(
                    SELECT 1 FROM data.collector_attempts t WHERE t.job_id=j.id AND t.attempt=j.attempts
                    AND t.errors->0->>'reason'='weixinmp_profile_cache_stale'))""",
                (job_ids, job_ids),
            )
        cursor.execute(
            """SELECT j.* FROM data.collector_jobs j WHERE j.status='running' AND j.lease_until<=now()
               AND (NOT %s OR collector_type='weixinmp_v1')
               AND ((%s::uuid[] IS NULL AND NOT EXISTS (
                   SELECT 1 FROM data.collector_batch_items i WHERE i.job_id=j.id))
                   OR j.id=ANY(%s::uuid[])) FOR UPDATE OF j""",
            (wechat_links, job_ids, job_ids),
        )
        for job in cursor.fetchall():
            finish_attempt(
                cursor,
                job,
                Completion(
                    job_id=job["id"],
                    attempt=job["attempts"],
                    errors=[Failure(stage="worker", reason="worker_lease_expired")],
                ),
            )
        cursor.execute(
            f"""WITH due AS (
                   SELECT q.source_id,p.collector_type FROM data.collector_schedules q
                   JOIN data.sources s ON s.id=q.source_id JOIN data.source_accounts a ON a.id=s.account_id
                   JOIN data.collector_platform_settings p ON p.org_id=s.org_id AND p.platform=a.platform
                   WHERE q.enabled AND q.next_run_at<=now() AND a.platform=ANY(%s) AND {ELIGIBLE}
                     AND (NOT %s OR p.collector_type='weixinmp_v1')
                     AND a.platform<>'douyin'
                     AND (a.platform<>'wechat' OR p.collector_type='weixinmp_v2'
                       OR NOT EXISTS (SELECT 1 FROM data.follow_operations f WHERE f.source_id=s.id))
                     AND NOT EXISTS(SELECT 1 FROM data.collector_jobs j WHERE j.source_id=s.id
                                    AND j.status IN ('queued','running','retrying'))
                   ORDER BY q.next_run_at,q.source_id LIMIT 1 FOR UPDATE OF q SKIP LOCKED
               ), enqueued AS (
                   INSERT INTO data.collector_jobs(source_id,operation_id,trigger,collector_type)
                   SELECT source_id,gen_random_uuid(),'scheduled',collector_type FROM due
                   ON CONFLICT DO NOTHING RETURNING source_id
               ) UPDATE data.collector_schedules q SET next_run_at=now()+make_interval(secs=>interval_seconds)
                 FROM enqueued e WHERE e.source_id=q.source_id""",
            (platforms if job_ids is None else [], wechat_links),
        )
        cursor.execute(
            f"""SELECT j.id,j.source_id,j.collector_type,a.platform,a.handle,
                       i.batch_id,
                       CASE WHEN a.platform IN ('x','douyin') AND s.scope='personal'
                         AND a.external_account_id IS NOT NULL
                         THEN s.org_id::text||'/'||s.owner_id::text
                         WHEN a.platform='xiaohongshu' AND EXISTS(
                         SELECT 1 FROM data.follow_operations f WHERE f.source_id=j.source_id
                         AND f.response->>'reader'='local_browser')
                         THEN s.org_id::text||'/'||s.owner_id::text END AS browser_member,
                       a.external_account_id,
                       (SELECT f.response->>'requested_work' FROM data.follow_operations f
                         WHERE f.source_id=j.source_id AND f.response->>'initial_job_id'=j.id::text
                         AND f.response ? 'requested_work' LIMIT 1) AS requested_work,
                       CASE WHEN a.platform='wechat' AND (EXISTS(
                            SELECT 1 FROM data.follow_operations f WHERE f.source_id=j.source_id
                            AND f.response->>'initial_job_id'=j.id::text
                            AND f.response->>'result'='waiting_for_refresh') OR EXISTS(
                            SELECT 1 FROM data.collector_attempts t WHERE t.job_id=j.id
                            AND t.attempt=j.attempts AND t.errors->0->>'reason'='weixinmp_profile_cache_stale'))
                            THEN floor(extract(epoch from j.created_at)*1000)::bigint END AS refresh_after_ms,
                       EXISTS(SELECT 1 FROM data.follow_operations f WHERE f.source_id=s.id) AS follow_flow,
                       coalesce(s.display_label,a.display_name) AS name
                FROM data.collector_jobs j JOIN data.sources s ON s.id=j.source_id
                LEFT JOIN data.collector_batch_items i ON i.job_id=j.id
                JOIN data.source_accounts a ON a.id=s.account_id
                JOIN data.collector_platform_settings p ON p.org_id=s.org_id AND p.platform=a.platform
                WHERE j.status IN ('queued','retrying') AND j.ready_at<=now() AND a.platform=ANY(%s)
                  AND ((%s::uuid[] IS NULL AND i.batch_id IS NULL)
                    OR (j.id=ANY(%s::uuid[]) AND j.trigger='manual'))
                  AND (i.batch_id IS NULL OR EXISTS (
                      SELECT 1 FROM data.collector_batches b
                      JOIN data.source_subscriptions sub ON sub.org_id=b.org_id AND sub.user_id=b.user_id
                      WHERE b.id=i.batch_id AND sub.source_id=s.id AND sub.is_following))
                  AND (%s OR j.collector_type IS DISTINCT FROM 'weixinmp_v1' OR i.batch_id IS NULL)
                  AND (NOT %s OR j.collector_type='weixinmp_v1')
                  AND (%s OR NOT EXISTS (SELECT 1 FROM data.wechat_link_jobs w WHERE w.job_id=j.id))
                  AND NOT j.stop_requested AND (a.platform<>'douyin' OR j.trigger='manual')
                  AND (a.platform<>'wechat' OR j.collector_type='weixinmp_v2'
                       OR NOT EXISTS (SELECT 1 FROM data.follow_operations f WHERE f.source_id=s.id))
                  AND (%s OR j.collector_type IS DISTINCT FROM 'weixinmp_v2')
                  AND {ELIGIBLE}
                  AND NOT EXISTS(SELECT 1 FROM data.collector_jobs r JOIN data.sources rs ON rs.id=r.source_id
                                 JOIN data.source_accounts ra ON ra.id=rs.account_id
                                 WHERE r.status='running' AND ra.platform=a.platform
                                 AND (r.lease_until IS NULL OR r.lease_until>now())
                                 AND NOT (%s AND EXISTS (
                                     SELECT 1 FROM data.wechat_link_jobs w WHERE w.job_id=r.id)))
                ORDER BY j.ready_at,j.created_at,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED""",
            (
                platforms,
                job_ids,
                job_ids,
                wechat_links,
                wechat_links,
                wechat_links,
                supports_weixinmp_v2,
                wechat_links,
            ),
        )
        job = cursor.fetchone()
        if job is None:
            return None
        if job["platform"] in ("x", "douyin"):
            from .browser_lookups import session_enabled

            if not job["follow_flow"] or not session_enabled(
                job["platform"], job["browser_member"]
            ):
                job["browser_member"] = None
        elif job["browser_member"] and job["browser_member"] != os.getenv(
            "DP_BROWSER_LOOKUP_MEMBER"
        ):
            job["browser_member"] = "disabled"
        cursor.execute(
            """UPDATE data.collector_jobs SET status='running',attempts=attempts+1,
                   lease_until=now()+make_interval(secs=>%s) WHERE id=%s RETURNING attempts""",
            (JOB_TIMEOUT + 60, job["id"]),
        )
        job["attempt"] = cursor.fetchone()["attempts"]
        job["timeout_seconds"] = JOB_TIMEOUT
        cursor.execute(
            "INSERT INTO data.collector_attempts(job_id,attempt,status) VALUES (%s,%s,'running')",
            (job["id"], job["attempt"]),
        )
        return job


def main() -> None:
    """Read a job or write its result from the trusted Compose worker."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("claim", "complete"))
    parser.add_argument("--platform", action="append", choices=PLATFORMS)
    parser.add_argument("--supports-weixinmp-v2", action="store_true")
    args = parser.parse_args()
    result = (
        claim(args.platform or list(PLATFORMS), supports_weixinmp_v2=args.supports_weixinmp_v2)
        if args.command == "claim"
        else complete(Completion.model_validate_json(sys.stdin.buffer.read()))
    )
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
