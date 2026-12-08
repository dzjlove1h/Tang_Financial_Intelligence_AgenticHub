from uuid import UUID

from fastapi import APIRouter, HTTPException

from .auth import CurrentActor
from .db import database
from .sources import visible_source

router = APIRouter(prefix="/v1/sources", tags=["runs"])


@router.get("/{source_id}/runs")
def history(source_id: UUID, actor: CurrentActor) -> list[dict]:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            """SELECT r.* FROM data.collection_runs r JOIN data.collection_configs c ON c.id=r.config_id
               WHERE c.source_id=%s ORDER BY r.started_at DESC LIMIT 100""",
            (str(source_id),),
        )
        return cursor.fetchall()


@router.get("/{source_id}/runs/{run_id}")
def details(source_id: UUID, run_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            """SELECT r.* FROM data.collection_runs r JOIN data.collection_configs c ON c.id=r.config_id
                       WHERE r.id=%s AND c.source_id=%s""",
            (str(run_id), str(source_id)),
        )
        run = cursor.fetchone()
        if not run:
            raise HTTPException(404, "Run not found")
        cursor.execute(
            "SELECT * FROM data.run_failures WHERE run_id=%s ORDER BY occurred_at", (str(run_id),)
        )
        run["failures"] = cursor.fetchall()
        cursor.execute(
            """SELECT u.attempt_id,u.request_id,u.request_time,u.provider_id,u.endpoint,u.is_billable,
                      u.total_cost,u.currency FROM data.discovered_contents d JOIN data.provider_usage_records u
                      ON u.attempt_id=d.input_id WHERE d.first_run_id=%s ORDER BY u.request_time""",
            (str(run_id),),
        )
        run["requests"] = cursor.fetchall()
    return run


@router.post("/{source_id}/runs/{run_id}/redrive")
def redrive(source_id: UUID, run_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """SELECT r.* FROM data.collection_runs r JOIN data.collection_configs c ON c.id=r.config_id
               WHERE c.source_id=%s AND r.id=%s FOR UPDATE OF r""",
            (str(source_id), str(run_id)),
        )
        run = cursor.fetchone()
        if not run:
            raise HTTPException(404, "Run not found")
        if run["status"] != "dead_letter":
            raise HTTPException(409, "Only dead-letter runs can be redriven")
        cursor.execute(
            "SELECT 1 FROM data.collection_runs WHERE config_id=%s AND status IN ('running','retrying')",
            (run["config_id"],),
        )
        if cursor.fetchone():
            raise HTTPException(409, "Config has an active run")
        cursor.execute(
            """UPDATE data.collection_runs SET status='retrying',retry_at=now(),finished_at=NULL,
                       attempt=0 WHERE id=%s RETURNING id,status""",
            (str(run_id),),
        )
        return dict(cursor.fetchone())
