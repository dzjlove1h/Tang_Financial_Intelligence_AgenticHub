"""Local-source discovery and detail ingestion, each page in a durable transaction."""
import hashlib
import json
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException
from psycopg2.extras import Json
from pydantic import BaseModel, Field, model_validator

from .auth import CurrentActor
from .db import database
from .providers import ManualInput, import_manual
from .sources import visible_source

router = APIRouter(prefix="/v1", tags=["ingestion"])


class ManualSubmission(BaseModel):
    operation_id: UUID
    document: ManualInput


class SyncInput(BaseModel):
    operation_id: UUID
    page_size: int = Field(default=50, ge=1, le=200)
    range_start: datetime | None = None
    range_end: datetime | None = None

    @model_validator(mode="after")
    def check_window(self):
        if self.range_start is None and self.range_end is None:
            return self
        if (not self.range_start or not self.range_end or not self.range_start.tzinfo
                or not self.range_end.tzinfo or self.range_start >= self.range_end):
            raise ValueError("Supply two ordered timezone-aware dates")
        return self


def checksum(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def save_detail(cursor, item: dict, source: dict) -> None:
    doc = item["payload"]
    snapshot = {key: doc.get(key) for key in ("title","body_text","source_url","published_at","external_content_id")}
    digest = checksum(snapshot)
    # Operator assertions are local to a source until the platform verifies its content identity.
    if doc.get("external_content_id"):
        key = "external:" + doc["external_content_id"]
    elif doc.get("source_url"):
        key = "url:" + doc["source_url"].split("#", 1)[0]
    else:
        key = "input:" + item["id"]
    key = f"manual:{source['id']}:{key}"
    cursor.execute("SELECT id,version,content_hash FROM data.contents WHERE platform=%s AND identity_key=%s FOR UPDATE",
                   (source["platform"],key))
    previous = cursor.fetchone()
    if previous and previous["content_hash"] == digest:
        return
    version = previous["version"] + 1 if previous else 1
    cursor.execute(
        """INSERT INTO data.contents(platform,source_id,identity_key,external_content_id,title,
           body_text,source_url,author_name,published_at,version,content_hash)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT(platform,identity_key) DO UPDATE SET title=excluded.title,
           body_text=excluded.body_text,source_url=excluded.source_url,published_at=excluded.published_at,
           content_hash=excluded.content_hash,version=excluded.version,updated_at=now() RETURNING id""",
        (source["platform"],source["id"],key,doc.get("external_content_id"),doc["title"],doc["body_text"],
         doc.get("source_url"),source["display_name"],doc.get("published_at"),version,digest))
    content = cursor.fetchone()["id"]
    cursor.execute("INSERT INTO data.content_versions(content_id,version,input_id,snapshot,content_hash) "
                   "VALUES (%s,%s,%s,%s,%s)", (content,version,item["id"],Json(snapshot),digest))
    cursor.execute("INSERT INTO data.source_contents VALUES (%s,%s) ON CONFLICT DO NOTHING",(source["id"],content))
    cursor.execute("INSERT INTO data.collection_events(content_id,version,event_type) VALUES (%s,%s,%s)",
                   (content,version,"content.created.v1" if version == 1 else "content.updated.v1"))


@router.post("/sources/{source_id}/inputs")
def submit(source_id: UUID, submission: ManualSubmission, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor,actor,source_id,write=True)
        source = get_source(cursor,str(source_id))
        item = submission.document
        if str(source_id) != item.source_ref or source["platform"] != item.platform:
            raise HTTPException(422,"Input source or platform does not match")
        try:
            return {"status":import_manual(cursor,item,submission.operation_id)}
        except ValueError as error:
            raise HTTPException(409,str(error)) from error


def get_source(cursor, source_id: str) -> dict:
    cursor.execute(
        """SELECT s.id,s.business_status,coalesce(s.display_label,a.display_name) AS display_name,
                  a.platform,c.id AS config_id FROM data.sources s
           JOIN data.source_accounts a ON a.id=s.account_id JOIN data.collection_configs c ON c.source_id=s.id
           WHERE s.id=%s""", (source_id,))
    return cursor.fetchone()


def discover(cursor, source: dict, run: dict, size: int) -> int:
    cursor.execute(
        """SELECT i.id FROM data.manual_inputs i
            WHERE i.payload->>'source_ref'=%s AND i.payload->>'platform'=%s AND i.imported_at<=%s
              AND i.imported_at>=coalesce(%s,'-infinity'::timestamptz)
              AND i.imported_at<coalesce(%s,'infinity'::timestamptz)
              AND NOT EXISTS(SELECT 1 FROM data.discovered_contents d
                             WHERE d.config_id=%s AND d.input_id=i.id)
            ORDER BY i.imported_at,i.id LIMIT %s""",
        (source["id"],source["platform"],run["started_at"],run["range_start"],run["range_end"],source["config_id"],size))
    ids = [row["id"] for row in cursor.fetchall()]
    for key in ids:
        cursor.execute("INSERT INTO data.discovered_contents(config_id,input_id,first_run_id) VALUES (%s,%s,%s)",
                       (source["config_id"],key,run["id"]))
    if ids:
        cursor.execute("UPDATE data.collection_runs SET cursor_id=%s,discovered_count=discovered_count+%s "
                       "WHERE id=%s", (ids[-1],len(ids),run["id"]))
    return len(ids)


def fetch_details(cursor, source: dict, run: dict, size: int) -> int:
    cursor.execute(
        """SELECT i.id,i.payload FROM data.discovered_contents d JOIN data.manual_inputs i ON i.id=d.input_id
            WHERE d.config_id=%s AND d.state='pending' AND i.imported_at>=coalesce(%s,'-infinity'::timestamptz)
              AND i.imported_at<coalesce(%s,'infinity'::timestamptz) ORDER BY i.imported_at,i.id LIMIT %s""",
        (source["config_id"],run["range_start"],run["range_end"],size))
    items = cursor.fetchall()
    for item in items:
        save_detail(cursor,item,source)
        cursor.execute("UPDATE data.discovered_contents SET state='succeeded' WHERE config_id=%s AND input_id=%s",
                       (source["config_id"],item["id"]))
    cursor.execute("UPDATE data.collection_runs SET detail_count=detail_count+%s WHERE id=%s",
                   (len(items),run["id"]))
    return len(items)


@router.post("/sources/{source_id}/sync")
def sync(source_id: UUID, request: SyncInput, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor,actor,source_id,write=True)
        source = get_source(cursor,str(source_id))
        if source["business_status"] != "active":
            raise HTTPException(409,"Source is paused or archived")
        config = source["config_id"]
        cursor.execute("SELECT * FROM data.collection_runs WHERE config_id=%s AND operation_id=%s",
                       (config,str(request.operation_id)))
        run = cursor.fetchone()
        if not run:
            cursor.execute("SELECT id FROM data.collection_runs WHERE config_id=%s AND status IN ('running','retrying')",
                           (config,))
            if cursor.fetchone():
                raise HTTPException(409,"Another run is active; resume it using its operation_id")
            cursor.execute(
                """INSERT INTO data.collection_runs(config_id,operation_id,range_start,range_end,mode)
                   VALUES (%s,%s,%s,%s,CASE WHEN %s::timestamptz IS NOT NULL THEN 'reconcile'
                   WHEN EXISTS(SELECT 1 FROM data.source_sync_states WHERE config_id=%s)
                   THEN 'incremental' ELSE 'initial' END) RETURNING *""",
                (config,str(request.operation_id),request.range_start,request.range_end,request.range_start,config))
            run = cursor.fetchone()
    while True:
        with database() as cursor:
            cursor.execute("SELECT * FROM data.collection_runs WHERE id=%s FOR UPDATE", (run["id"],))
            run = cursor.fetchone()
            if run["status"] != "running":
                return dict(run)
            if discover(cursor,source,run,request.page_size):
                continue
            if fetch_details(cursor,source,run,request.page_size):
                continue
            cursor.execute(
                """INSERT INTO data.source_sync_states(config_id,last_checked_at,last_success_at,
                   last_new_content_at,last_cursor,consecutive_empty_runs)
                   VALUES (%s,now(),now(),CASE WHEN %s>0 THEN now() END,%s,CASE WHEN %s=0 THEN 1 ELSE 0 END)
                   ON CONFLICT(config_id) DO UPDATE SET last_checked_at=now(),last_success_at=now(),
                   last_new_content_at=coalesce(excluded.last_new_content_at,data.source_sync_states.last_new_content_at),
                   last_cursor=coalesce(excluded.last_cursor,data.source_sync_states.last_cursor),
                   consecutive_empty_runs=CASE WHEN excluded.consecutive_empty_runs=0 THEN 0
                     ELSE data.source_sync_states.consecutive_empty_runs+1 END""",
                (config,run["discovered_count"],run["cursor_id"],run["discovered_count"]))
            cursor.execute("UPDATE data.collection_runs SET status='succeeded',finished_at=now() WHERE id=%s RETURNING *",
                           (run["id"],))
            return dict(cursor.fetchone())
