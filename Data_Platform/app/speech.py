"""On-demand local speech processing; the community module owns the player's UI."""

import hashlib
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import object_store
from .auth import CurrentActor
from .contents import VISIBILITY
from .db import database
from .qwen_tts import MODEL
from .qwen_tts import VOICES as QWEN_VOICES
from .storage import audit

router = APIRouter(prefix="/v1/contents", tags=["speech"])
model_router = APIRouter(prefix="/v1/speech/models", tags=["speech"])
TextSource = Literal["article", "summary"]
VOICES = {
    "zh-CN": {"standard": "cmn", "alternate": "cmn+f3"},
    "en-US": {"standard": "en-us", "alternate": "en-us+f3"},
}


class SpeechRequest(BaseModel):
    language: Literal["zh-CN", "en-US"] = "zh-CN"
    voice: Literal["Vivian", "Serena", "Uncle_Fu", "Dylan", "standard", "alternate"] | None = None
    text_source: TextSource = "article"
    regenerate: bool = False


class ModelSwitch(BaseModel):
    enabled: bool


def model_enabled(cursor, org_id: str) -> bool:
    cursor.execute("SELECT enabled FROM data.speech_model_settings WHERE org_id=%s", (org_id,))
    row = cursor.fetchone()
    return row is None or row["enabled"]


@model_router.get("/qwen3-tts")
def model_settings(actor: CurrentActor) -> dict:
    with database() as cursor:
        enabled = model_enabled(cursor, actor.org_id)
    return {
        "id": "qwen3-tts",
        "model": MODEL,
        "enabled": enabled,
        "default_voice": "Serena",
        "voices": [{"id": name, "label": label} for name, label in QWEN_VOICES.items()],
    }


@model_router.put("/qwen3-tts")
def configure_model(settings: ModelSwitch, actor: CurrentActor) -> dict:
    if actor.role != "admin":
        raise HTTPException(403, "Administrator required")
    with database() as cursor:
        cursor.execute(
            """INSERT INTO data.speech_model_settings(org_id,enabled) VALUES (%s,%s)
               ON CONFLICT(org_id) DO UPDATE SET enabled=excluded.enabled""",
            (actor.org_id, settings.enabled),
        )
    return model_settings(actor)


def allowed(cursor, content_id, version, actor, text_source: TextSource = "article") -> dict:
    cursor.execute(
        f"""SELECT c.source_id,p.basis,p.retention_days,data.speech_text(c.id,v.version,%s) AS body
                    FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id
                    JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='audio'
                    WHERE c.id=%s AND v.version=%s AND c.status='active' AND p.storage_allowed
                    AND {VISIBILITY}
                    FOR SHARE OF p,v""",
        (text_source, str(content_id), version, actor.org_id, actor.user_id),
    )
    row = cursor.fetchone()
    if not row:
        raise HTTPException(404, "Content version is unavailable for speech")
    if not row["body"] or not row["body"].strip():
        if text_source == "summary":
            raise HTTPException(409, "No readable successful summary for this version")
        raise HTTPException(404, "Content version is unavailable for speech")
    return row


def playback_url(content_id: str, version: int, asset_id: str) -> str:
    return f"/v1/contents/{content_id}/versions/{version}/speech/{asset_id}"


def enqueue(
    content_id: UUID, version: int, request: SpeechRequest, voice: str, actor: CurrentActor
) -> dict:
    with database() as cursor:
        policy = allowed(cursor, content_id, version, actor, request.text_source)
        digest = hashlib.sha256(policy["body"].encode()).hexdigest()
        key = (str(content_id), version, MODEL, voice, request.language, request.text_source)
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("|".join(map(str, key)),)
        )
        if not request.regenerate:
            cursor.execute(
                """SELECT s.id AS asset_id,s.object_id,s.duration_seconds
                   FROM data.speech_assets s JOIN data.content_objects o ON o.id=s.object_id
                   WHERE (s.content_id,s.version,s.model,s.voice,s.language,s.text_source)=(%s,%s,%s,%s,%s,%s)
                     AND s.input_sha256=%s AND o.status='ready' AND (o.expires_at IS NULL OR o.expires_at>now())""",
                (*key, digest),
            )
            asset = cursor.fetchone()
            if asset:
                return {
                    **asset,
                    "status": "succeeded",
                    "cached": True,
                    "playback_url": playback_url(str(content_id), version, asset["asset_id"]),
                }
        if not model_enabled(cursor, actor.org_id):
            raise HTTPException(409, "Qwen speech model is disabled")
        cursor.execute(
            """INSERT INTO data.speech_jobs(org_id,user_id,content_id,version,model,voice,language,text_source,input_sha256)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (org_id,content_id,version,model,voice,language,text_source,input_sha256)
               WHERE status IN ('queued','running') DO UPDATE SET ready_at=speech_jobs.ready_at
               RETURNING id AS job_id,status""",
            (actor.org_id, actor.user_id, *key, digest),
        )
        return cursor.fetchone()


@router.post("/{content_id}/versions/{version}/speech", responses={202: {"description": "Queued"}})
def request_speech(
    content_id: UUID, version: int, request: SpeechRequest, actor: CurrentActor, response: Response
) -> dict:
    voice = request.voice or ("Serena" if "text_source" in request.model_fields_set else "standard")
    if voice in QWEN_VOICES:
        result = enqueue(content_id, version, request, voice, actor)
        if "job_id" in result:
            response.status_code = 202
        return result
    if request.text_source == "summary":
        raise HTTPException(422, "Select a Qwen voice for summary speech")
    return generate(content_id, version, request, actor)


def generate(content_id: UUID, version: int, request: SpeechRequest, actor: CurrentActor) -> dict:
    model = "espeak-ng-1.51"
    voice = request.voice or "standard"
    params = (str(content_id), version, model, voice, request.language)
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
                        VOICES[request.language][voice],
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
                               VALUES (%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT(content_id,version,model,voice,language,text_source)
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


@router.get("/{content_id}/versions/{version}/speech/jobs/{job_id}")
def job_status(content_id: UUID, version: int, job_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        cursor.execute(
            f"""SELECT j.id AS job_id,j.status,j.model,j.voice,j.language,j.text_source,j.attempts,
                       j.error_code,j.created_at,j.finished_at,j.ready_at,
                       CASE WHEN o.status='ready' AND (o.expires_at IS NULL OR o.expires_at>now())
                                  AND p.storage_allowed AND s.input_sha256=j.input_sha256
                                  AND data.speech_asset_valid(s.id)
                            THEN s.id END AS asset_id,
                       s.duration_seconds
                FROM data.speech_jobs j JOIN data.contents c ON c.id=j.content_id
                LEFT JOIN data.speech_assets s ON s.id=j.asset_id
                LEFT JOIN data.content_objects o ON o.id=s.object_id
                LEFT JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='audio'
                WHERE j.id=%s AND c.id=%s AND j.version=%s AND j.org_id=%s
                  AND c.status='active' AND {VISIBILITY}""",
            (str(job_id), str(content_id), version, actor.org_id, actor.org_id, actor.user_id),
        )
        row = cursor.fetchone()
    if not row:
        raise HTTPException(404, "Speech job not found")
    if row["status"] == "succeeded" and not row["asset_id"]:
        row["status"] = "revoked"
    if row["asset_id"]:
        row["playback_url"] = playback_url(str(content_id), version, row["asset_id"])
    else:
        row["duration_seconds"] = None
    return row


@router.get("/{content_id}/versions/{version}/speech/{asset_id}")
def play(content_id: UUID, version: int, asset_id: UUID, actor: CurrentActor) -> StreamingResponse:
    with database() as cursor:
        cursor.execute(
            f"""SELECT o.object_key,o.media_type FROM data.speech_assets s JOIN data.content_objects o ON o.id=s.object_id
                       JOIN data.contents c ON c.id=s.content_id
                       JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind='audio'
                       WHERE s.id=%s AND s.content_id=%s AND s.version=%s AND o.status='ready'
                       AND p.storage_allowed AND (o.expires_at IS NULL OR o.expires_at>now())
                       AND data.speech_asset_valid(s.id) AND {VISIBILITY}""",
            (str(asset_id), str(content_id), version, actor.org_id, actor.user_id),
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
        chunks(), media_type=row["media_type"], headers={"Cache-Control": "private, no-store"}
    )
