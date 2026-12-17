"""Bounded, indexed, organization-scoped queries. Null means not measured."""

from datetime import datetime, timedelta

from fastapi import HTTPException

from ..auth import Actor
from ..db import database
from .management import settings
from .models import PLATFORMS, SHANGHAI, FlashPlatform, utc

SUMMARY = """WITH samples AS (
 SELECT v.version,v.event_type,v.compensated,(v.snapshot->>'important')::boolean important,
    extract(epoch FROM v.committed_at-v.received_at)*1000 ingest,
    extract(epoch FROM v.received_at-v.dom_seen_at)*1000 capture,
    extract(epoch FROM v.committed_at-v.dom_seen_at)*1000 visible_ingest,
    extract(epoch FROM v.first_sent_at-v.dom_seen_at)*1000 visible_delivery,
    extract(epoch FROM v.first_sent_at-v.received_at)*1000 delivery,
    extract(epoch FROM v.committed_at-(v.snapshot->>'official_published_at')::timestamptz)*1000 official
 FROM data.flash_versions v JOIN data.flash_news n ON n.id=v.news_id
 WHERE n.org_id=%s AND n.platform=%s AND v.written_at>=%s AND v.written_at<%s)
 SELECT count(*) FILTER(WHERE version=1) added,
   count(*) FILTER(WHERE version=1 AND important) important,
   count(*) FILTER(WHERE version>1) updates,
   count(*) FILTER(WHERE event_type='withdrawn') withdrawn,
   count(*) FILTER(WHERE version=1 AND compensated) compensated,
   count(ingest) measured,avg(ingest) avg_ms,max(ingest) max_ms,
   percentile_cont(0.50) WITHIN GROUP (ORDER BY ingest) p50_ms,
   percentile_cont(0.95) WITHIN GROUP (ORDER BY ingest) p95_ms,
   percentile_cont(0.99) WITHIN GROUP (ORDER BY ingest) p99_ms,
   percentile_cont(0.95) WITHIN GROUP (ORDER BY capture) p95_capture_ms,
   max(capture) max_capture_ms,
   percentile_cont(0.95) WITHIN GROUP (ORDER BY visible_ingest) p95_dom_ingest_ms,
   max(visible_ingest) max_dom_ingest_ms,
   percentile_cont(0.95) WITHIN GROUP (ORDER BY visible_delivery) p95_dom_delivery_ms,
   max(visible_delivery) max_dom_delivery_ms,
   count(*) FILTER(WHERE visible_ingest>%s) dom_delay_alerts,
   count(*) FILTER(WHERE ingest>%s) delay_alerts,avg(delivery) avg_delivery_ms,
   count(official) FILTER(WHERE version=1 AND NOT compensated) live_official_samples,
   avg(official) FILTER(WHERE version=1 AND NOT compensated) avg_official_ms FROM samples"""


def statistics(
    actor: Actor,
    platform: FlashPlatform | None,
    start_time: datetime | None,
    end_time: datetime | None,
) -> dict:
    """Count by local ingestion time. Reject inverted windows or windows beyond 31 days."""
    now = utc()
    today = now.astimezone(SHANGHAI).replace(hour=0, minute=0, second=0, microsecond=0)
    end = end_time or now
    start = start_time or end.astimezone(SHANGHAI).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if not timedelta(0) < end - start <= timedelta(days=31):
        raise HTTPException(422, "Expected an ordered window up to 31 days")
    result = []
    with database() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        for name in [platform] if platform else PLATFORMS:
            channel = settings(db, actor, name)
            args = (actor.org_id, name, start, end)
            threshold = channel["options"]["delay_alert_ms"]
            db.execute(SUMMARY, (*args, threshold, threshold))
            stats = db.fetchone()
            stats.update(
                platform=name,
                health=channel["health"],
                uptime_seconds=channel["uptime_seconds"],
                delay_alert_ms=threshold,
                important_ratio=stats["important"] / stats["added"] if stats["added"] else None,
            )
            db.execute(
                """SELECT count(*) AS today FROM data.flash_news
                          WHERE org_id=%s AND platform=%s AND created_at>=%s AND created_at<%s""",
                (actor.org_id, name, today, now),
            )
            stats.update(db.fetchone())
            db.execute(
                """SELECT count(*) failures,
                   count(*) FILTER(WHERE f.status IN ('open','retrying')) unresolved,
                   count(*) FILTER(WHERE f.reason IN ('disconnected','worker_exit')) disconnects,
                   count(*) FILTER(WHERE f.next_retry_at IS NOT NULL) retries
                FROM data.flash_failures f JOIN data.flash_runs r ON r.id=f.run_id
                WHERE r.org_id=%s AND r.platform=%s AND f.occurred_at>=%s AND f.occurred_at<%s""",
                args,
            )
            stats.update(db.fetchone())
            db.execute(
                """SELECT coalesce(sum(b.duplicates),0) duplicates,coalesce(sum(b.rejected),0) rejected
                    FROM data.flash_receipts b JOIN data.flash_runs r ON r.id=b.run_id
                    WHERE r.org_id=%s AND r.platform=%s AND b.accepted_at>=%s AND b.accepted_at<%s""",
                args,
            )
            stats.update(db.fetchone())
            db.execute(
                """SELECT date_trunc('minute',created_at) bucket,count(*) added
                  FROM data.flash_news WHERE org_id=%s AND platform=%s AND created_at>=%s AND created_at<%s
                  GROUP BY bucket ORDER BY bucket""",
                args,
            )
            stats["minutes"] = db.fetchall()
            hours = {}
            for row in stats["minutes"]:
                hour = row["bucket"].replace(minute=0)
                hours[hour] = hours.get(hour, 0) + row["added"]
            stats["hours"] = [{"bucket": key, "added": value} for key, value in hours.items()]
            result.append(stats)
    return {
        "start_time": start,
        "end_time": end,
        "total": sum(r["added"] for r in result),
        "platforms": result,
    }
