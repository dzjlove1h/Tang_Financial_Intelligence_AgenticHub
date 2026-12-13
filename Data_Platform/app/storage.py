import base64
import hashlib
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, HttpUrl

from . import object_store
from .auth import CurrentActor
from .db import database
from .sources import visible_source

router = APIRouter(prefix="/v1/sources", tags=["storage"])
Kind = Literal["raw", "image", "video", "audio", "body", "summary", "transcript"]


class Retention(BaseModel):
    storage_allowed: bool
    export_allowed: bool = False
    deepseek_summary_allowed: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=36500)
    basis: str = Field(min_length=1, max_length=500)


@router.put("/{source_id}/retention/{kind}")
def set_policy(source_id: UUID, kind: Kind, policy: Retention, actor: CurrentActor) -> dict:
    if kind != "summary" and policy.deepseek_summary_allowed is not None:
        raise HTTPException(422, "DeepSeek processing has to be configured on the summary policy")
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,export_allowed,retention_days,basis,
                   changed_by,deepseek_summary_allowed)
               VALUES (%s,%s,%s,%s,%s,%s,%s,coalesce(%s,false)) ON CONFLICT(source_id,kind) DO UPDATE SET
               storage_allowed=excluded.storage_allowed,export_allowed=excluded.export_allowed,
               retention_days=excluded.retention_days,basis=excluded.basis,changed_by=excluded.changed_by,changed_at=now(),
               deepseek_summary_allowed=excluded.storage_allowed AND
                   coalesce(%s,data.retention_policies.deepseek_summary_allowed)""",
            (
                str(source_id),
                kind,
                policy.storage_allowed,
                policy.export_allowed,
                policy.retention_days,
                policy.basis,
                actor.user_id,
                policy.storage_allowed and policy.deepseek_summary_allowed,
                policy.deepseek_summary_allowed,
            ),
        )
        cursor.execute(
            """UPDATE data.content_objects o SET expires_at=CASE WHEN %s::int IS NULL THEN o.expires_at
                 ELSE least(o.expires_at,o.created_at+make_interval(days=>%s)) END,
                 status=CASE WHEN %s THEN o.status ELSE 'deleting' END
               FROM data.contents c WHERE o.content_id=c.id AND c.source_id=%s AND o.kind=%s
                 AND o.status IN ('ready','pending')""",
            (
                policy.retention_days,
                policy.retention_days,
                policy.storage_allowed,
                str(source_id),
                kind,
            ),
        )
        audit(cursor, str(source_id), None, actor.user_id, "policy_" + kind, policy.basis)
    return {"status": "saved"}


def audit(cursor, source_id, object_id, actor_id, action, basis):
    cursor.execute(
        """INSERT INTO data.governance_events(source_id,object_id,actor_id,action,basis)
                   VALUES (%s,%s,%s,%s,%s)""",
        (source_id, object_id, actor_id, action, basis),
    )


class Asset(BaseModel):
    content_id: UUID
    version: int = Field(ge=1)
    kind: Literal["raw", "image", "video", "audio"]
    source_url: HttpUrl | None = None
    data: str | None = Field(default=None, max_length=4_000_000)
    media_type: str = Field(
        default="application/octet-stream", pattern=r"^[a-zA-Z0-9.+-]+/[a-zA-Z0-9.+-]+$"
    )


@router.post("/{source_id}/objects")
def put_object(source_id: UUID, asset: Asset, actor: CurrentActor) -> dict:
    sid = str(source_id)
    oid = str(uuid4())
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """SELECT c.platform FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                       WHERE c.source_id=%s AND c.id=%s AND v.version=%s AND c.status='active'""",
            (sid, str(asset.content_id), asset.version),
        )
        content = cursor.fetchone()
        if not content:
            raise HTTPException(404, "Content version not found")
        cursor.execute(
            "SELECT * FROM data.retention_policies WHERE source_id=%s AND kind=%s",
            (sid, asset.kind),
        )
        policy = cursor.fetchone()
        allowed = bool(policy and policy["storage_allowed"])
        url = str(asset.source_url) if asset.source_url else None
        if not url and (not allowed or not asset.data):
            raise HTTPException(422, "A permitted source link or authorized object is required")
        key = digest = None
        data = None
        if asset.data and allowed:
            try:
                data = base64.b64decode(asset.data, validate=True)
            except ValueError as exc:
                raise HTTPException(422, "Invalid base64") from exc
            digest = hashlib.sha256(data).hexdigest()
            prefix = "raw/" + content["platform"] if asset.kind == "raw" else "media/" + asset.kind
            key = prefix + "/" + oid
        cursor.execute(
            """INSERT INTO data.content_objects(id,content_id,version,kind,source_url,object_key,sha256,
               media_type,status,expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,
               now()+make_interval(days=>%s))""",
            (
                oid,
                str(asset.content_id),
                asset.version,
                asset.kind,
                url,
                key,
                digest,
                asset.media_type,
                "pending" if key else "reference",
                policy["retention_days"] if policy else None,
            ),
        )
        if not key:
            return {"id": oid, "status": "reference", "source_url": url}
    # The durable pending record makes interrupted uploads discoverable to the cleanup job.
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute("SELECT status FROM data.content_objects WHERE id=%s FOR UPDATE", (oid,))
        if cursor.fetchone()["status"] != "pending":
            raise HTTPException(409, "Storage permission changed")
        object_store.ensure_bucket()
        object_store.client().put_object(
            Bucket=object_store.BUCKET, Key=key, Body=data, ContentType=asset.media_type
        )
        cursor.execute("UPDATE data.content_objects SET status='ready' WHERE id=%s", (oid,))
        audit(cursor, sid, oid, actor.user_id, "stored", policy["basis"])
    return {"id": oid, "status": "ready", "sha256": digest}


@router.get("/{source_id}/objects/{object_id}")
def export_object(source_id: UUID, object_id: UUID, actor: CurrentActor) -> Response:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            """SELECT o.*,p.basis FROM data.content_objects o JOIN data.contents c ON c.id=o.content_id
               JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind
               WHERE o.id=%s AND c.source_id=%s AND c.status='active' AND o.status='ready'
               AND p.storage_allowed AND p.export_allowed AND (o.expires_at IS NULL OR o.expires_at>now())
               AND (o.kind<>'raw' OR split_part(o.object_key,'/',1)<>c.platform OR EXISTS (
                   SELECT 1 FROM data.content_versions v JOIN data.retention_policies bp
                      ON bp.source_id=c.source_id AND bp.kind='body' AND bp.export_allowed AND bp.storage_allowed
                   WHERE v.content_id=c.id AND v.version=o.version AND v.body_erased_at IS NULL
                      AND data.body_visible(c.source_id,c.id,o.version)))
               AND NOT EXISTS (SELECT 1 FROM data.speech_assets s WHERE s.object_id=o.id AND
                   (NOT data.speech_asset_valid(s.id) OR (s.text_source='summary' AND NOT EXISTS (
                      SELECT 1 FROM data.retention_policies sp WHERE sp.source_id=c.source_id
                         AND sp.kind='summary' AND sp.export_allowed))))""",
            (str(object_id), str(source_id)),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(404, "No exportable object")
        with object_store.client().get_object(Bucket=object_store.BUCKET, Key=row["object_key"])[
            "Body"
        ] as body:
            data = body.read()
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise HTTPException(503, "Object integrity check failed")
        audit(cursor, str(source_id), str(object_id), actor.user_id, "exported", row["basis"])
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{object_id}"'},
    )


@router.get("/{source_id}/contents/{content_id}/objects")
def list_objects(source_id: UUID, content_id: UUID, actor: CurrentActor) -> list[dict]:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            """SELECT o.id,o.version,o.kind,o.source_url,o.status,o.sha256,o.expires_at
                 FROM data.content_objects o JOIN data.contents c ON c.id=o.content_id
                WHERE c.source_id=%s AND c.id=%s AND c.status='active' AND o.status IN ('reference','ready')
                  AND (o.expires_at IS NULL OR o.expires_at>now()) ORDER BY o.version,o.created_at""",
            (str(source_id), str(content_id)),
        )
        return cursor.fetchall()


@router.get("/{source_id}/contents/{content_id}/export")
def export_content(source_id: UUID, content_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            """SELECT c.id,c.platform,c.version,c.title,c.body_text,c.source_url,p.basis
                 FROM data.contents c JOIN data.retention_policies p ON p.source_id=c.source_id
                WHERE c.id=%s AND c.source_id=%s AND c.status='active' AND p.kind='body'
                  AND p.storage_allowed AND p.export_allowed AND data.body_visible(c.source_id,c.id,c.version)""",
            (str(content_id), str(source_id)),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(404, "No exportable content")
        audit(cursor, str(source_id), None, actor.user_id, "content_exported", row.pop("basis"))
        return dict(row)


@router.delete("/{source_id}/objects/{object_id}")
def withdraw(source_id: UUID, object_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """UPDATE data.content_objects o SET status='deleting' FROM data.contents c
                       WHERE o.content_id=c.id AND c.source_id=%s AND o.id=%s AND o.status<>'deleted'
                       RETURNING o.id""",
            (str(source_id), str(object_id)),
        )
        if not cursor.fetchone():
            raise HTTPException(404, "Object not found")
        audit(
            cursor,
            str(source_id),
            str(object_id),
            actor.user_id,
            "deletion_requested",
            "Owner request",
        )
    return {"status": "deleting"}


def collect_one() -> bool:
    with database() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock_shared(731019)")
        cursor.execute(
            """SELECT o.*,c.source_id FROM data.content_objects o JOIN data.contents c ON c.id=o.content_id
               WHERE o.status='deleting' OR (o.status IN ('ready','reference') AND o.expires_at<=now())
               OR (o.status='ready' AND o.kind='raw' AND split_part(o.object_key,'/',1)=c.platform
                   AND EXISTS (SELECT 1 FROM data.content_versions v WHERE v.content_id=c.id AND v.version=o.version
                     AND (v.body_erased_at IS NOT NULL OR NOT data.body_visible(c.source_id,c.id,o.version))))
               OR (o.status='ready' AND EXISTS (SELECT 1 FROM data.speech_assets s
                   WHERE s.object_id=o.id AND NOT data.speech_asset_valid(s.id)))
               OR (o.status='pending' AND o.created_at<now()-interval '1 hour')
               ORDER BY o.created_at LIMIT 1 FOR UPDATE OF o SKIP LOCKED"""
        )
        row = cursor.fetchone()
        if not row:
            return False
        if row["object_key"]:
            object_store.client().delete_object(Bucket=object_store.BUCKET, Key=row["object_key"])
        cursor.execute(
            "UPDATE data.content_objects SET status='deleted',source_url=NULL,object_key=NULL WHERE id=%s",
            (row["id"],),
        )
        audit(
            cursor, row["source_id"], row["id"], None, "deleted", "Retention or requested removal"
        )
    return True
