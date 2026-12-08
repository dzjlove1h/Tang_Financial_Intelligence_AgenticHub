"""Read authorized local objects and perform CPU OCR or speech recognition."""

import json
import logging
import subprocess
import time
from functools import lru_cache
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException

from . import object_store
from .auth import CurrentActor
from .db import database
from .sources import visible_source

router = APIRouter(prefix="/v1/sources", tags=["media-processing"])
MODELS = {
    "image": "tesseract-5-chi_sim+eng",
    "video": "vosk-small-cn-0.22",
    "audio": "vosk-small-cn-0.22",
}
ACCESS = """FROM data.content_objects o JOIN data.contents c ON c.id=o.content_id
            JOIN data.retention_policies p ON c.source_id=p.source_id AND p.kind='transcript'
            JOIN data.retention_policies origin ON origin.source_id=c.source_id AND origin.kind=o.kind
            WHERE o.id=%s AND o.status='ready' AND c.status='active' AND origin.storage_allowed
            AND (o.expires_at IS NULL OR o.expires_at>now()) AND p.storage_allowed
            AND (p.retention_days IS NULL OR o.created_at+make_interval(days=>p.retention_days)>now())"""


@router.post("/{source_id}/objects/{object_id}/transcript")
def queue(source_id: UUID, object_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            "SELECT o.kind,o.version " + ACCESS + " AND c.source_id=%s",
            (str(object_id), str(source_id)),
        )
        item = cursor.fetchone()
        if not item or item["kind"] not in MODELS:
            raise HTTPException(404, "No authorized media object")
        cursor.execute(
            """INSERT INTO data.content_transcripts(object_id,model_name,input_content_version)
                       VALUES (%s,%s,%s) ON CONFLICT(object_id,model_name) DO UPDATE SET processing_status=CASE
                       WHEN data.content_transcripts.processing_status IN ('failed','revoked') THEN 'queued'
                       ELSE data.content_transcripts.processing_status END RETURNING id,processing_status""",
            (str(object_id), MODELS[item["kind"]], item["version"]),
        )
        return dict(cursor.fetchone())


@router.get("/{source_id}/objects/{object_id}/transcript")
def get_transcript(source_id: UUID, object_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id)
        cursor.execute(
            "SELECT 1 " + ACCESS + " AND c.source_id=%s", (str(object_id), str(source_id))
        )
        if not cursor.fetchone():
            raise HTTPException(404, "No permitted transcript")
        cursor.execute(
            "SELECT id,model_name,prompt_version,input_content_version,processing_status,"
            "transcript,error_message,processed_at FROM data.content_transcripts WHERE object_id=%s",
            (str(object_id),),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(404, "Processing has not been requested")
        return dict(row)


@lru_cache(maxsize=1)
def speech_model():
    from vosk import Model

    return Model("/models/asr")


def transcribe(kind: str, mime: str, raw: bytes) -> str:
    if kind == "image":
        if not (raw.startswith(b"\x89PNG\r\n\x1a\n") or raw.startswith(b"\xff\xd8\xff")):
            raise ValueError("Use a PNG or JPEG image")
        proc = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng"],
            input=raw,
            capture_output=True,
            check=True,
            timeout=90,
        )
        return proc.stdout.decode().strip()
    from vosk import KaldiRecognizer

    formats = {
        "video/mp4": "mov",
        "video/webm": "matroska",
        "audio/wav": "wav",
        "audio/mpeg": "mp3",
        "audio/ogg": "ogg",
    }
    if mime not in formats:
        raise ValueError("Unsupported media type")
    pcm = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            formats[mime],
            "-i",
            "pipe:0",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-t",
            "601",
            "-f",
            "s16le",
            "pipe:1",
        ],
        input=raw,
        capture_output=True,
        check=True,
        timeout=120,
    ).stdout
    if len(pcm) > 600 * 16000 * 2:
        raise ValueError("Split media longer than ten minutes")
    recognizer = KaldiRecognizer(speech_model(), 16000)
    segments = []
    for start in range(0, len(pcm), 8000):
        if recognizer.AcceptWaveform(pcm[start : start + 8000]):
            segments.append(json.loads(recognizer.Result())["text"])
    segments.append(json.loads(recognizer.FinalResult())["text"])
    return " ".join(x for x in segments if x).strip()


def work() -> bool:
    lease = str(uuid4())
    with database() as cursor:
        cursor.execute("""SELECT id,object_id FROM data.content_transcripts WHERE processing_status='queued'
                       OR (processing_status='running' AND lease_until<now()) ORDER BY created_at
                       LIMIT 1 FOR UPDATE SKIP LOCKED""")
        task = cursor.fetchone()
        if not task:
            return False
        cursor.execute(
            """UPDATE data.content_transcripts SET processing_status='running',lease_id=%s,
                       lease_until=now()+interval '10 minutes',error_message=NULL WHERE id=%s""",
            (lease, task["id"]),
        )
        cursor.execute(
            "SELECT o.object_key,o.kind,o.media_type,o.sha256 " + ACCESS, (task["object_id"],)
        )
        obj = cursor.fetchone()
    text = error = None
    state = "revoked"
    if obj:
        try:
            import hashlib

            with object_store.client().get_object(
                Bucket=object_store.BUCKET, Key=obj["object_key"]
            )["Body"] as stream:
                raw = stream.read()
            if hashlib.sha256(raw).hexdigest() != obj["sha256"]:
                raise ValueError("Checksum mismatch")
            text = transcribe(obj["kind"], obj["media_type"], raw)
            if not text:
                raise ValueError("No text recognized")
            state = "succeeded"
        except Exception as exc:
            state, error = "failed", type(exc).__name__
    with database() as cursor:
        cursor.execute("SELECT 1 " + ACCESS + " FOR SHARE OF p,origin,o", (task["object_id"],))
        if not cursor.fetchone():
            state, text = "revoked", None
        cursor.execute(
            """UPDATE data.content_transcripts SET processing_status=%s,transcript=%s,
                       error_message=%s,processed_at=now(),lease_id=NULL,lease_until=NULL
                       WHERE id=%s AND lease_id=%s""",
            (state, text, error, task["id"], lease),
        )
    return True


def purge_media_text() -> bool:
    with database() as cursor:
        cursor.execute(
            """UPDATE data.content_transcripts t SET transcript=NULL,processing_status='revoked'
                       WHERE t.transcript IS NOT NULL AND NOT EXISTS(SELECT 1 """
            + ACCESS.replace("o.id=%s", "o.id=t.object_id")
            + ")"
        )
        return bool(cursor.rowcount)


if __name__ == "__main__":
    while True:
        try:
            active = work()
        except Exception:
            logging.exception("Media worker failed to claim a job")
            active = False
        if not active:
            time.sleep(2)
