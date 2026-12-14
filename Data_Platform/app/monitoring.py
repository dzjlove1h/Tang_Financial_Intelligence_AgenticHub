from fastapi import APIRouter

from .auth import CurrentActor
from .db import database
from .flash.management import monitoring as flash_monitoring

router = APIRouter(prefix="/v1", tags=["monitoring"])
# All aggregates start from the user's visible source IDs, including cost breakdowns.
VISIBLE = """WITH visible AS (
    SELECT id FROM data.sources WHERE org_id=%s AND (scope='organization' OR owner_id=%s)
) """


@router.get("/monitoring")
def overview(actor: CurrentActor) -> dict:
    params = (actor.org_id, actor.user_id)
    with database() as cursor:
        cursor.execute(
            VISIBLE
            + """SELECT a.platform,s.scope,s.business_status,s.access_status,count(*) AS sources
            FROM visible v JOIN data.sources s ON s.id=v.id JOIN data.source_accounts a ON a.id=s.account_id
            GROUP BY a.platform,s.scope,s.business_status,s.access_status ORDER BY a.platform,s.scope""",
            params,
        )
        source_counts = cursor.fetchall()
        cursor.execute(
            VISIBLE
            + """SELECT r.status,count(*) AS runs,sum(r.discovered_count) AS discovered,
            sum(r.detail_count) AS details,max(r.finished_at) FILTER(WHERE r.status='succeeded') AS last_success
            FROM visible v JOIN data.collection_configs c ON c.source_id=v.id
            JOIN data.collection_runs r ON r.config_id=c.id GROUP BY r.status""",
            params,
        )
        runs = cursor.fetchall()
        cursor.execute(
            VISIBLE
            + """SELECT count(*) AS discoveries,
            count(*) FILTER(WHERE d.state='pending') AS pending,
            count(*) FILTER(WHERE d.state='succeeded')::numeric / nullif(count(*),0) AS detail_success_ratio
            FROM visible v JOIN data.collection_configs c ON c.source_id=v.id
            JOIN data.discovered_contents d ON d.config_id=c.id""",
            params,
        )
        quality = cursor.fetchone()
        cursor.execute(
            VISIBLE
            + """SELECT count(*) AS content_count,
            count(*) FILTER(WHERE body_text<>'')::numeric/nullif(count(*),0) AS full_text_ratio,
            max(collected_at) AS freshest_collected_at FROM data.contents c
            WHERE EXISTS(SELECT 1 FROM visible v JOIN data.source_contents l ON l.source_id=v.id
                         WHERE l.content_id=c.id)""",
            params,
        )
        quality.update(cursor.fetchone())
        cursor.execute(
            VISIBLE
            + """SELECT count(*) AS stored_versions FROM data.content_versions cv
            JOIN data.contents c ON c.id=cv.content_id JOIN visible v ON v.id=c.source_id""",
            params,
        )
        versions = cursor.fetchone()["stored_versions"]
        completed = quality["discoveries"] - quality["pending"]
        quality["unchanged_detail_ratio"] = (
            (max(0, completed - versions) / completed) if completed else None
        )
        cursor.execute(
            VISIBLE
            + """SELECT p.platform,u.provider_id,u.endpoint,u.source_ref,u.currency,
            count(*) AS calls,sum(u.total_cost) AS cost,count(*) FILTER(WHERE u.is_billable) AS billable,
            coalesce(sum(u.total_cost) FILTER(WHERE u.is_billable IS NULL),0) AS reserved_cost,
            coalesce(sum(u.total_cost) FILTER(WHERE u.is_billable IS NOT NULL),0) AS confirmed_cost,
            count(*) FILTER(WHERE u.is_billable IS NULL) AS awaiting_settlement,
            sum(u.total_cost)/nullif((SELECT count(*) FROM data.source_contents l
             WHERE l.source_id::text=u.source_ref),0) AS endpoint_cost_per_stored_item
            FROM visible v JOIN data.provider_usage_records u ON u.source_ref=v.id::text
            JOIN data.providers p ON p.id=u.provider_id GROUP BY p.platform,u.provider_id,u.endpoint,u.source_ref,u.currency
            ORDER BY p.platform,u.provider_id,u.source_ref""",
            params,
        )
        costs = cursor.fetchall()
        cursor.execute(
            VISIBLE
            + """SELECT r.id,r.status,r.error_class,r.error_reason,c.source_id
            FROM visible v JOIN data.collection_configs c ON c.source_id=v.id JOIN data.collection_runs r ON r.config_id=c.id
            WHERE r.error_class IS NOT NULL ORDER BY r.started_at DESC LIMIT 30""",
            params,
        )
        issues = cursor.fetchall()
        cursor.execute(
            VISIBLE
            + """SELECT processing_status,count(*) AS jobs FROM (
              SELECT r.processing_status FROM visible v JOIN data.contents c ON c.source_id=v.id
              JOIN data.content_processing_runs r ON r.content_id=c.id
              UNION ALL
              SELECT t.processing_status FROM visible v JOIN data.contents c ON c.source_id=v.id
              JOIN data.content_objects o ON o.content_id=c.id
              JOIN data.content_transcripts t ON t.object_id=o.id
            ) jobs GROUP BY processing_status""",
            params,
        )
        processing = {r["processing_status"]: r["jobs"] for r in cursor.fetchall()}
        flash = flash_monitoring(cursor, actor)
        finished = processing.get("succeeded", 0) + processing.get("failed", 0)
        quality["ai_success_ratio"] = (
            processing.get("succeeded", 0) / finished if finished else None
        )
    return {
        "flash": flash,
        "sources": source_counts,
        "runs": runs,
        "quality": quality,
        "costs": costs,
        "recent_errors": issues,
    }
