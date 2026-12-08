"""Replay the durable content event stream for one authorized source."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from .auth import CurrentActor
from .db import database
from .sources import visible_source

router = APIRouter(prefix="/v1/sources", tags=["events"])


@router.get("/{source_id}/events")
def changes(
    source_id: UUID,
    actor: CurrentActor,
    after: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        stamp = None
        if after:
            cursor.execute(
                """SELECT e.created_at FROM data.collection_events e JOIN data.source_contents sc
                           ON sc.content_id=e.content_id WHERE sc.source_id=%s AND e.id=%s""",
                (str(source_id), str(after)),
            )
            item = cursor.fetchone()
            if not item:
                raise HTTPException(422, "Cursor does not belong to this source")
            stamp = item["created_at"]
        cursor.execute(
            """SELECT e.id AS event_id,e.event_type AS type,e.content_id,e.version,e.created_at AS occurred_at
                       FROM data.collection_events e JOIN data.source_contents sc ON sc.content_id=e.content_id
                       WHERE sc.source_id=%s AND (%s::timestamptz IS NULL OR (e.created_at,e.id)>(%s,%s::uuid))
                       ORDER BY e.created_at,e.id LIMIT %s""",
            (str(source_id), stamp, stamp, str(after) if after else None, limit),
        )
        rows = cursor.fetchall()
    return {
        "items": rows,
        "cursor": rows[-1]["event_id"] if rows else (str(after) if after else None),
    }
