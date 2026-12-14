"""Read authorized local objects and transcribe speech or embedded text subtitles."""

import hashlib
import json
import logging
import os
import subprocess
import time
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException

from . import object_store
from .auth import CurrentActor
from .db import database
from .sources import visible_source
from .video_transcript import (
    NoTranscribableContent,
    Segment,
    VideoTranscript,
    download,
    transcribe_video,
)

router = APIRouter(prefix="/v1/sources", tags=["media-processing"])
PARAFORMER = "paraformer-zh-onnx-v2.0.4-segmented-v1"
VIDEO_VOSK = "vosk-small-cn-0.22-segmented-v1"
MODELS = {
    "video": PARAFORMER if os.getenv("DP_VIDEO_ASR_MODEL") == "paraformer" else VIDEO_VOSK,
    "audio": "vosk-small-cn-0.22",
}
ACCESS = """FROM data.content_objects o JOIN data.contents c ON c.id=o.content_id
            JOIN data.retention_policies p ON c.source_id=p.source_id AND p.kind='transcript'
            JOIN data.retention_policies origin ON origin.source_id=c.source_id AND origin.kind=o.kind
            WHERE o.id=%s AND o.status='ready' AND c.status='active' AND origin.storage_allowed
            AND (o.expires_at IS NULL OR o.expires_at>now()) AND p.storage_allowed
            AND (origin.retention_days IS NULL OR o.created_at+make_interval(days=>origin.retention_days)>now())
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
        if item and item["kind"] == "image":
            raise HTTPException(409, "local_ocr_removed")
        if not item or item["kind"] not in MODELS:
            raise HTTPException(404, "No authorized media object")
        cursor.execute(
            """INSERT INTO data.content_transcripts(object_id,model_name,input_content_version)
                       VALUES (%s,%s,%s) ON CONFLICT(object_id,model_name) DO UPDATE SET
                       processing_status=CASE WHEN data.content_transcripts.processing_status IN ('failed','revoked')
                           THEN 'queued' ELSE data.content_transcripts.processing_status END,
                       attempts=CASE WHEN data.content_transcripts.processing_status IN ('failed','revoked')
                           THEN 0 ELSE data.content_transcripts.attempts END,retry_at=NULL RETURNING id,processing_status""",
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
            "transcript,error_message,processed_at,retry_at FROM data.content_transcripts WHERE object_id=%s "
            "ORDER BY (model_name=%s) DESC,created_at DESC,id LIMIT 1",
            (str(object_id), MODELS["video"]),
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
    if kind not in {"audio", "video"}:
        raise ValueError("Unsupported media kind")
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
    return recognize_pcm(pcm)


def recognize_pcm(pcm: bytes) -> str:
    from vosk import KaldiRecognizer

    if not pcm.strip(b"\x00"):
        return ""
    recognizer = KaldiRecognizer(speech_model(), 16000)
    segments = []
    for start in range(0, len(pcm), 8000):
        if recognizer.AcceptWaveform(pcm[start : start + 8000]):
            segments.append(json.loads(recognizer.Result())["text"])
    segments.append(json.loads(recognizer.FinalResult())["text"])
    return " ".join(x for x in segments if x).strip()


@lru_cache(maxsize=1)
def paraformer_model():
    from funasr_onnx import Paraformer

    return Paraformer(
        "/models/paraformer", batch_size=1, device_id=-1, quantize=True, intra_op_num_threads=4
    )


def recognize_paraformer(pcm: bytes) -> str:
    import numpy as np

    if not pcm.strip(b"\x00"):
        return ""
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    window = 320
    windows = np.pad(samples, (0, -len(samples) % window)).reshape(-1, window)
    energy = np.sqrt(np.mean(windows**2, axis=1))
    voiced = np.flatnonzero(energy >= max(0.002, 0.06 * float(energy.max())))
    if not voiced.size:
        return ""

    # Keep the outer checkpoint and its timestamps, but remove long pauses before offline recognition.
    phrases = np.split(voiced, np.flatnonzero(np.diff(voiced) > 40) + 1)
    recognized = []
    for phrase in phrases:
        begin = max(0, (int(phrase[0]) - 9) * window)
        end = min(len(samples), (int(phrase[-1]) + 10) * window)
        predictions = paraformer_model()(samples[begin:end])
        if predictions:
            text = predictions[0].get("preds", "")
            recognized.append((text[0] if isinstance(text, tuple) else text).strip())
    return " ".join(filter(None, recognized))


def checkpoint_recognition(task: dict, lease: str, segment: Segment, data: bytes) -> str:
    """Use completed segments after either a retry or a worker restart."""
    key = (task["id"], segment.kind, segment.start_ms, segment.end_ms)
    with database() as cursor:
        cursor.execute(
            """UPDATE data.content_transcripts SET lease_until=now()+interval '10 minutes'
               WHERE id=%s AND lease_id=%s RETURNING id""",
            (task["id"], lease),
        )
        if not cursor.fetchone():
            raise RuntimeError("Video lease no longer held")
        cursor.execute(
            "SELECT text FROM data.content_transcript_segments WHERE (transcript_id,kind,start_ms,end_ms)=(%s,%s,%s,%s)",
            key,
        )
        cached = cursor.fetchone()
    if cached:
        return cached["text"]
    recognize = recognize_paraformer if task["model_name"] == PARAFORMER else recognize_pcm
    if segment.kind != "speech":
        raise ValueError("Only speech segments may be transcribed")
    text = recognize(data)
    with database() as cursor:
        cursor.execute("SELECT 1 " + ACCESS + " FOR SHARE OF p,origin,o", (task["object_id"],))
        if not cursor.fetchone():
            raise RuntimeError("Video processing permission withdrawn")
        cursor.execute(
            """INSERT INTO data.content_transcript_segments(transcript_id,kind,start_ms,end_ms,text)
               SELECT %s,%s,%s,%s,%s FROM data.content_transcripts WHERE id=%s AND lease_id=%s
               FOR SHARE ON CONFLICT DO NOTHING""",
            (*key, text, task["id"], lease),
        )
    return text


def process_video(task: dict, obj: dict, lease: str) -> VideoTranscript:
    """Stream the original to a seekable file and retain only authorized transcript checkpoints."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "input"
        with object_store.client().get_object(Bucket=object_store.BUCKET, Key=obj["object_key"])[
            "Body"
        ] as stream:
            download(stream, path, obj["sha256"])
        return transcribe_video(
            path,
            obj["media_type"],
            lambda segment, data: checkpoint_recognition(task, lease, segment, data),
        )


def work(only_id: str | None = None) -> bool:
    lease = str(uuid4())
    with database() as cursor:
        cursor.execute(
            """SELECT id,object_id,model_name,attempts FROM data.content_transcripts WHERE (%s::uuid IS NULL OR id=%s)
               AND (processing_status='queued' OR (processing_status='running' AND lease_until<now())
                    OR (processing_status='failed' AND retry_at<=now()))
               ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED""",
            (only_id, only_id),
        )
        task = cursor.fetchone()
        if not task:
            return False
        cursor.execute(
            """UPDATE data.content_transcripts SET processing_status='running',lease_id=%s,
                       lease_until=now()+interval '10 minutes',error_message=NULL,attempts=attempts+1 WHERE id=%s""",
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
            if obj["kind"] == "image":
                raise NoTranscribableContent("local_ocr_removed")
            if obj["kind"] == "video":
                video = process_video(task, obj, lease)
                text = video.text or None
                state = "succeeded" if video.complete else "failed"
                error = None if video.complete else "PartialOrEmptyVideoTranscript"
            else:
                with object_store.client().get_object(
                    Bucket=object_store.BUCKET, Key=obj["object_key"]
                )["Body"] as stream:
                    raw = stream.read()
                if hashlib.sha256(raw).hexdigest() != obj["sha256"]:
                    raise ValueError("Checksum mismatch")
                text = transcribe(obj["kind"], obj["media_type"], raw)
                state = "succeeded"
            if not text:
                raise ValueError("No text recognized")
        except NoTranscribableContent as exc:
            state, error = "failed", str(exc)
        except Exception as exc:
            state, error = "failed", type(exc).__name__
    with database() as cursor:
        cursor.execute("SELECT 1 " + ACCESS + " FOR SHARE OF p,origin,o", (task["object_id"],))
        if not cursor.fetchone():
            state, text = "revoked", None
        retry_delay = (
            10 * (task["attempts"] + 1)
            if obj
            and obj["kind"] == "video"
            and state == "failed"
            and error != "no_speech_or_subtitles"
            and task["attempts"] < 2
            else None
        )
        cursor.execute(
            """UPDATE data.content_transcripts SET processing_status=%s,transcript=%s,
                       error_message=%s,processed_at=now(),lease_id=NULL,lease_until=NULL,
                       retry_at=now()+make_interval(secs=>%s)
                       WHERE id=%s AND lease_id=%s""",
            (state, text, error, retry_delay, task["id"], lease),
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
        updated = cursor.rowcount
        cursor.execute(
            """DELETE FROM data.content_transcript_segments s USING data.content_transcripts t
               WHERE s.transcript_id=t.id AND NOT EXISTS (SELECT 1 """
            + ACCESS.replace("o.id=%s", "o.id=t.object_id")
            + ")"
        )
        return bool(updated or cursor.rowcount)


if __name__ == "__main__":
    while True:
        try:
            active = work()
        except Exception:
            logging.exception("Media worker failed to claim a job")
            active = False
        if not active:
            time.sleep(2)
