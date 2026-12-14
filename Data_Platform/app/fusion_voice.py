"""Revision-bound local Qwen preview. No official jobs, asset writes or generic AI routing."""

import hashlib
import os
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from fastapi import Path as Param
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import fusion_jobs, fusion_store, manual_evidence, manual_jobs, qwen_tts
from .auth import Actor, CurrentActor
from .db import database
from .fusion_inputs import material

router = APIRouter(
    prefix="/v2/contents/{content_id}/versions/{version}/analysis/revisions/{revision_id}/speech",
    tags=["local speech preview"],
)
Version = Annotated[int, Param(ge=1, le=2147483647)]
PRIVATE = {"Cache-Control": "private, no-store"}
TTL = 300
MAX_BYTES = 12 * 1024 * 1024
_lock = threading.Lock()


class PreviewSpeech(BaseModel):
    model_config = ConfigDict(extra="forbid")
    voice: Literal["Serena", "Vivian", "Dylan", "Uncle_Fu"]
    expected_revision_id: UUID
    expected_summary_sha256: str = Field(pattern="^[a-f0-9]{64}$")


@dataclass(frozen=True)
class Scope:
    actor: Actor
    content: UUID
    version: int
    revision: UUID
    voice: str
    origin: str = "simulation"


@dataclass
class Clip:
    scope: Scope
    key: str
    created: float
    audio: bytes | None = None
    failed: bool = False


_cache: dict[UUID, Clip] = {}


def available(*, manual: bool = False) -> bool:
    """Return true only for a separately enabled local Qwen provider."""
    if (not manual and not fusion_jobs.enabled()) or os.getenv("DP_MM_PREVIEW_TTS") != "local_qwen":
        return False
    try:
        url = urlsplit(qwen_tts.provider_base())
        return (
            url.scheme == "http"
            and url.hostname in ("127.0.0.1", "localhost", "host.docker.internal", "::1")
            and bool(url.port)
            and not url.path
        )
    except ValueError:
        return False


def narration(rev: dict) -> str:
    """Speak coverage limitations before the revision's plain text, without UI or citation IDs."""
    c = rev["coverage_detail"]
    manual = rev.get("origin") == "manual"
    lead = "以下为手动分析预览。" if manual else "以下为模拟摘要。"
    if c["state"] != "complete":
        lead += "仅部分覆盖，存在未读取或待核实的内容。"
    elif not manual and (c.get("images") or c.get("videos")):
        lead += "仅依据可用的文字证据，未解读图表语义。"
    return lead + rev["summary"]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _resolve(scope: Scope, expected: str | None = None) -> tuple[str, str]:
    manual = scope.origin == "manual"
    if not available(manual=manual):
        raise HTTPException(503, "preview_voice_unavailable")
    with database() as db:
        actor = scope.actor
        db.execute(
            """SELECT 1 FROM identity.memberships WHERE org_id=%s AND user_id=%s
          AND (status='active' OR (status='legacy' AND legacy_until>now()))""",
            (actor.org_id, actor.user_id),
        )
        if not db.fetchone():
            raise HTTPException(403, "membership_changed")
        source = (
            manual_evidence.capture(db, actor, scope.content, scope.version)
            if manual
            else material(db, actor, scope.content, scope.version)
        )
        db.execute(
            """SELECT p.changed_at FROM data.retention_policies p
          LEFT JOIN data.speech_model_settings s ON s.org_id=%s
          WHERE p.source_id=%s AND p.kind='audio' AND p.storage_allowed AND coalesce(s.enabled,true)""",
            (actor.org_id, source.manifest.source_id),
        )
        policy = db.fetchone()
        if not policy:
            raise HTTPException(403, "audio_not_allowed")
        rev = manual_jobs.revision(db, source) if manual else fusion_store.revision(db, source)
        if (
            not rev
            or rev["revision_id"] != str(scope.revision)
            or expected
            and _sha(rev["summary"]) != expected
        ):
            raise HTTPException(409, "revision_changed")
        text = narration(rev)
        key = _sha(
            "|".join(
                [
                    str(policy["changed_at"]),
                    qwen_tts.MODEL,
                    qwen_tts.provider_base(),
                    "zh-CN",
                    "preview-v1",
                    scope.voice,
                    text,
                ]
            )
        )
        return key, text


def _expire(jid: UUID) -> None:
    with _lock:
        _cache.pop(jid, None)


def _render(jid: UUID, clip: Clip) -> None:
    tasks = []

    def check():
        key, text = _resolve(clip.scope)
        if key != clip.key or time.monotonic() - clip.created >= TTL:
            raise RuntimeError("stale")
        return text

    try:
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "voice.flac"
            qwen_tts.render(
                check(),
                "zh-CN",
                clip.scope.voice,
                out,
                check,
                lambda base, tid: tasks.append((base, tid)),
            )
            wav = Path(directory) / "joined.wav"
            if not 44 < wav.stat().st_size <= MAX_BYTES:
                raise ValueError("audio_size")
            check()
            with _lock:
                if _cache.get(jid) is clip:
                    clip.audio = wav.read_bytes()
    except Exception:
        # Never persist provider messages, article text, or a partial WAV on failure.
        with _lock:
            clip.failed = True
    finally:
        for base, tid in tasks:
            try:
                qwen_tts.delete_task(base, tid)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass


@router.post("", responses={202: {"description": "Local speech pending"}})
def submit(
    content_id: UUID,
    version: Version,
    revision_id: UUID,
    request: PreviewSpeech,
    actor: CurrentActor,
    background: BackgroundTasks,
    response: Response,
) -> dict:
    """Authorize one current revision or return 409. No legacy speech fallback."""
    return submit_scoped(
        Scope(actor, content_id, version, revision_id, request.voice), request, background, response
    )


def submit_scoped(
    scope: Scope, request: PreviewSpeech, background: BackgroundTasks, response: Response
) -> dict:
    """Resolve the route-selected preview origin. The caller cannot supply text or choose another origin."""
    revision_id = scope.revision
    response.headers.update(PRIVATE)
    if request.expected_revision_id != revision_id:
        raise HTTPException(409, "revision_changed")
    key, _ = _resolve(scope, request.expected_summary_sha256)
    now = time.monotonic()
    with _lock:
        for jid, old in list(_cache.items()):
            if now - old.created >= TTL or old.failed:
                _cache.pop(jid)
            elif old.scope == scope and old.key == key:
                response.status_code = 200 if old.audio else 202
                return {
                    "job_id": jid,
                    "cached": bool(old.audio),
                    "revision_id": revision_id,
                    "origin": scope.origin,
                }
        if len(_cache) >= 8 or any(not c.audio for c in _cache.values()):
            raise HTTPException(429, "preview_voice_busy")
        jid = uuid4()
        clip = Clip(scope, key, now)
        _cache[jid] = clip
    expiry = threading.Timer(TTL, _expire, args=(jid,))
    expiry.daemon = True
    expiry.start()
    background.add_task(_render, jid, clip)
    response.status_code = 202
    return {"job_id": jid, "cached": False, "revision_id": revision_id, "origin": scope.origin}


@router.get("/{job_id}", response_class=Response)
def play(
    content_id: UUID, version: Version, revision_id: UUID, job_id: UUID, actor: CurrentActor
) -> Response:
    """Reauthorize on every poll and playback. Unauthorized or expired handles are unusable."""
    return play_scoped(content_id, version, revision_id, job_id, actor, "simulation")


def play_scoped(
    content_id: UUID, version: int, revision_id: UUID, job_id: UUID, actor: Actor, origin: str
) -> Response:
    """Require the exact actor, version, revision, voice and server-defined origin."""
    with _lock:
        clip = _cache.get(job_id)
    if not clip or clip.scope != Scope(
        actor, content_id, version, revision_id, clip.scope.voice, origin
    ):
        raise HTTPException(404, "preview_voice_missing")
    try:
        key, _ = _resolve(clip.scope)
        if key != clip.key or time.monotonic() - clip.created >= TTL:
            raise HTTPException(409, "revision_changed")
        if clip.failed:
            raise HTTPException(503, "preview_voice_failed")
    except HTTPException:
        _expire(job_id)
        raise
    if clip.audio:
        return Response(clip.audio, media_type="audio/wav", headers=PRIVATE)
    return JSONResponse(
        {"state": "running"}, status_code=202, headers={**PRIVATE, "Retry-After": "2"}
    )
