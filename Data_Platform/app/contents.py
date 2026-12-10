"""Permission-scoped reads of canonical content and immutable versions."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from .auth import CurrentActor
from .db import database

router = APIRouter(prefix="/v1/contents", tags=["contents"])
VISIBILITY = """EXISTS (SELECT 1 FROM data.source_contents l JOIN data.sources s ON s.id=l.source_id
                         WHERE l.content_id=c.id AND s.org_id=%s
                           AND (s.scope='organization' OR s.owner_id=%s))"""


@router.get("")
def search(
    actor: CurrentActor,
    query: str = "",
    platform: str | None = None,
    cursor: UUID | None = None,
    limit: int = Query(default=30, ge=1, le=100),
) -> dict:
    with database() as db:
        db.execute(
            f"""WITH page AS (
                SELECT c.id,c.platform,c.title,c.version,c.source_url,c.author_name,c.published_at,
                       c.collected_at,c.source_id,c.body_text
                FROM data.contents c WHERE {VISIBILITY} AND c.status='active'
                 AND (%s::text IS NULL OR c.platform=%s)
                 AND (%s='' OR position(lower(%s) in lower(c.title))>0 OR (data.body_visible(c.source_id,c.id,c.version) AND (
                       to_tsvector('simple',coalesce(c.title,'') || ' ' || coalesce(c.body_text,''))
                      @@ plainto_tsquery('simple',%s) OR position(lower(%s) in lower(c.body_text))>0)))
                 AND (%s::uuid IS NULL OR (coalesce(c.published_at,c.collected_at),c.id) <
                    (SELECT coalesce(p.published_at,p.collected_at),p.id FROM data.contents p
                     WHERE p.id=%s AND EXISTS(SELECT 1 FROM data.source_contents sc JOIN data.sources s ON s.id=sc.source_id
                          WHERE sc.content_id=p.id AND s.org_id=%s AND (s.scope='organization' OR s.owner_id=%s))))
                ORDER BY coalesce(c.published_at,c.collected_at) DESC,c.id DESC LIMIT %s
            )
            SELECT c.id,c.platform,c.title,c.version,c.source_url,c.author_name,c.published_at,
                   c.collected_at,coalesce(c.published_at,c.collected_at) AS display_time,
                   CASE WHEN v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)
                        THEN left(c.body_text,280) END AS body_preview,
                   coalesce(summary.processing_status,'unprocessed') AS summary_status,
                   CASE WHEN summary.processing_status='succeeded' THEN left(summary.summary,300) END AS summary_preview,
                   ref.source_id AS reference_source_id,
                   (ref.source_id IS NOT NULL) AS can_reference
            FROM page c JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
            LEFT JOIN LATERAL (
                SELECT r.processing_status,cs.summary
                FROM data.content_processing_runs r
                JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='summary' AND p.storage_allowed
                LEFT JOIN data.content_summaries cs ON cs.run_id=r.id
                WHERE r.content_id=c.id AND r.input_content_version=c.version
                  AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)
                  AND (p.retention_days IS NULL OR v.created_at+make_interval(days=>p.retention_days)>now())
                ORDER BY r.created_at DESC,r.id DESC LIMIT 1
            ) summary ON true
            LEFT JOIN LATERAL (
                SELECT s.id AS source_id
                FROM data.source_contents sc JOIN data.sources s ON s.id=sc.source_id
                JOIN data.quote_permissions p ON p.source_id=s.id AND p.allow_article
                WHERE sc.content_id=c.id AND s.org_id=%s AND (s.scope='organization' OR s.owner_id=%s)
                ORDER BY (s.id=c.source_id) DESC,s.id LIMIT 1
            ) ref ON true
            ORDER BY coalesce(c.published_at,c.collected_at) DESC,c.id DESC""",
            (
                actor.org_id,
                actor.user_id,
                platform,
                platform,
                query,
                query,
                query,
                query,
                str(cursor) if cursor else None,
                str(cursor) if cursor else None,
                actor.org_id,
                actor.user_id,
                limit + 1,
                actor.org_id,
                actor.user_id,
            ),
        )
        rows = db.fetchall()
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


@router.get("/{content_id}")
@router.get("/{content_id}/versions/{version}")
def read(content_id: UUID, actor: CurrentActor, version: int | None = None) -> dict:
    with database() as db:
        db.execute(
            f"""SELECT c.id,c.platform,c.author_name,v.version,CASE WHEN data.body_visible(c.source_id,c.id,v.version)
                       THEN v.snapshot ELSE jsonb_set(v.snapshot,'{{body_text}}',to_jsonb(''::text)) END AS snapshot,
                       coalesce((SELECT r.processing_status FROM data.content_processing_runs r
                          JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='summary' AND p.storage_allowed
                          WHERE r.content_id=c.id AND r.input_content_version=v.version
                            AND data.body_visible(c.source_id,c.id,v.version)
                            AND (p.retention_days IS NULL OR v.created_at+make_interval(days=>p.retention_days)>now())
                          ORDER BY r.created_at DESC LIMIT 1),'unprocessed') AS summary_status FROM data.contents c
                JOIN data.content_versions v ON v.content_id=c.id AND v.version=coalesce(%s,c.version)
                WHERE c.id=%s AND c.status='active' AND {VISIBILITY}""",
            (version, str(content_id), actor.org_id, actor.user_id),
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(404, "Content not found")
    doc = row.pop("snapshot")
    paragraphs = [
        {"id": f"p{i}", "text": text}
        for i, text in enumerate(doc["body_text"].splitlines(), 1)
        if text
    ]
    return {**row, **doc, "paragraphs": paragraphs}
