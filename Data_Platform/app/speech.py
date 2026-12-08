"""On-demand local speech processing; the community module owns the player's UI."""

import hashlib
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import object_store
from .auth import CurrentActor
from .contents import VISIBILITY
from .db import database
from .storage import audit

router = APIRouter(prefix="/v1/contents", tags=["speech"])
VOICES = {
    "zh-CN": {"standard": "cmn", "alternate": "cmn+f3"},
    "en-US": {"standard": "en-us", "alternate": "en-us+f3"},
}


class SpeechRequest(BaseModel):
    language: Literal["zh-CN", "en-US"] = "zh-CN"
    voice: Literal["standard", "alternate"] = "standard"
    regenerate: bool = False


def allowed(cursor, content_id, version, actor):
    cursor.execute(
        f"""SELECT c.source_id,p.basis,p.retention_days,v.snapshot->>'body_text' AS body
                    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                    JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='audio'
                    WHERE c.id=%s AND v.version=%s AND c.status='active' AND p.storage_allowed
                    AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)
                    AND v.snapshot->>'body_text'<>'' AND {VISIBILITY}
                    FOR SHARE OF p,v""",
        (str(content_id), version, actor.org_id, actor.user_id),
    )
    row = cursor.fetchone()
    if not row:
        raise HTTPException(404, "Content version is unavailable for speech")
    return row


@router.post("/{content_id}/versions/{version}/speech")
def generate(content_id: UUID, version: int, request: SpeechRequest, actor: CurrentActor) -> dict:
    model = "espeak-ng-1.51"
    params = (str(content_id), version, model, request.voice, request.language)
    with database() as cursor:
        policy = allowed(cursor, content_id, version, actor)
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("|".join(map(str, params)),)
        )
        cursor.execute(
            """SELECT s.id,s.object_id,s.duration_seconds,o.status,o.expires_at>now() OR o.expires_at IS NULL AS valid
                       FROM data.speech_assets s JOIN data.content_objects o ON o.id=s.object_id
                       WHERE s.content_id=%s AND s.version=%s AND s.model=%s AND s.voice=%s AND s.language=%s""",
            params,
        )
        old = cursor.fetchone()
        if old and old["status"] == "ready" and old["valid"] and not request.regenerate:
            return {
                "id": old["id"],
                "object_id": old["object_id"],
                "duration_seconds": old["duration_seconds"],
                "cached": True,
            }
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output.wav"
            try:
                subprocess.run(
                    [
                        "espeak-ng",
                        "-v",
                        VOICES[request.language][request.voice],
                        "-w",
                        str(output),
                        "--stdin",
                    ],
                    input=policy["body"].encode(),
                    timeout=180,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(503, "Local speech engine unavailable") from exc
            with wave.open(str(output), "rb") as wav:
                duration = wav.getnframes() / wav.getframerate()
            with output.open("rb") as wav:
                digest = hashlib.file_digest(wav, "sha256").hexdigest()
            oid = str(uuid4())
            key = "media/audio/" + oid
            # Commit the reservation before the upload; GC can recover interrupted writes.
            with database() as reservation:
                reservation.execute(
                    """INSERT INTO data.content_objects(id,content_id,version,kind,object_key,
                                    sha256,media_type,status,expires_at) VALUES (%s,%s,%s,'audio',%s,%s,
                                    'audio/wav','pending',now()+make_interval(days=>%s))""",
                    (oid, str(content_id), version, key, digest, policy["retention_days"]),
                )
            object_store.ensure_bucket()
            object_store.client().upload_file(
                str(output), object_store.BUCKET, key, ExtraArgs={"ContentType": "audio/wav"}
            )
            try:
                cursor.execute(
                    "UPDATE data.content_objects SET status='ready' WHERE id=%s AND status='pending'",
                    (oid,),
                )
                if cursor.rowcount != 1:
                    raise HTTPException(409, "Audio storage permission changed")
                cursor.execute(
                    """INSERT INTO data.speech_assets(content_id,version,model,voice,language,object_id,duration_seconds)
                               VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(content_id,version,model,voice,language)
                               DO UPDATE SET object_id=excluded.object_id,duration_seconds=excluded.duration_seconds,
                               generated_at=now() RETURNING id""",
                    (*params, oid, duration),
                )
                sid = cursor.fetchone()["id"]
                if old:
                    cursor.execute(
                        "UPDATE data.content_objects SET status='deleting' WHERE id=%s",
                        (old["object_id"],),
                    )
                audit(
                    cursor,
                    policy["source_id"],
                    oid,
                    actor.user_id,
                    "speech_generated",
                    policy["basis"],
                )
            except Exception:
                object_store.client().delete_object(Bucket=object_store.BUCKET, Key=key)
                raise
    return {"id": sid, "object_id": oid, "duration_seconds": duration, "cached": False}


@router.get("/{content_id}/versions/{version}/speech/{asset_id}")
def play(content_id: UUID, version: int, asset_id: UUID, actor: CurrentActor) -> StreamingResponse:
    with database() as cursor:
        allowed(cursor, content_id, version, actor)
        cursor.execute(
            """SELECT o.object_key FROM data.speech_assets s JOIN data.content_objects o ON o.id=s.object_id
                       WHERE s.id=%s AND s.content_id=%s AND s.version=%s AND o.status='ready'
                       AND (o.expires_at IS NULL OR o.expires_at>now())""",
            (str(asset_id), str(content_id), version),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(404, "Audio is unavailable")
        stream = object_store.client().get_object(
            Bucket=object_store.BUCKET, Key=row["object_key"]
        )["Body"]

    def chunks():
        try:
            yield from stream.iter_chunks(chunk_size=65536)
        finally:
            stream.close()

    return StreamingResponse(
        chunks(), media_type="audio/wav", headers={"Cache-Control": "private, no-store"}
    )
