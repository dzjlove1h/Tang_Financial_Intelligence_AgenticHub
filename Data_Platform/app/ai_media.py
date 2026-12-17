"""One explicit, version-scoped media request. No jobs, URL fetches or fallback providers."""

import base64
import hashlib
import io
import os
import subprocess
from contextlib import closing
from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from . import object_store
from .ai_gateway import charge_member
from .ai_providers import DEFAULT_MODEL, GLM_ALIAS, Alias, Route, request_json, routes
from .analysis_config import AnalysisSettings
from .analysis_manifest import Manifest
from .auth import Actor, CurrentActor
from .db import database
from .evidence_ocr import MAX_BYTES, MAX_PIXELS
from .evidence_store import load_manifest
from .summary_images import image_format
from .video_probe import archived_video, local_input, probe


def require_member(request: Request, actor: CurrentActor) -> None:
    """Never grant media access to the implicit single-machine development identity."""
    if getattr(request.state, "actor_kind", None) == "local":
        raise HTTPException(403, "member_login_required")


router = APIRouter(prefix="/v1/ai", tags=["ai"], dependencies=[Depends(require_member)])
MAX_CLIP_MS = 18_000
MAX_CLIP_BYTES = 8 * 1024**2


class ImageRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["image"]
    object_id: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class VideoSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["video"]
    object_id: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class VideoRef(VideoSource):
    start_ms: int = Field(ge=0, strict=True)
    end_ms: int = Field(gt=0, strict=True)

    @model_validator(mode="after")
    def check_window(self):
        if not 0 < self.end_ms - self.start_ms <= MAX_CLIP_MS:
            raise ValueError("invalid_clip_window")
        return self


class MediaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content_id: UUID
    version: int = Field(gt=0, lt=2**31, strict=True)
    model: Alias
    input: Annotated[ImageRef | VideoRef, Field(discriminator="type")]
    question: str = Field(min_length=1, max_length=1000)
    confirm_paid: StrictBool
    max_tokens: int = Field(default=1024, ge=1, le=4096, strict=True)


class Usage(BaseModel):
    model_config = ConfigDict(strict=True)
    prompt_tokens: int = Field(ge=0, le=2_000_000)
    completion_tokens: int = Field(ge=0, le=400_000)
    prompt_cache_hit_tokens: int = Field(default=0, ge=0, le=2_000_000)


class Answer(BaseModel):
    model: str
    provider: str
    content: str = Field(min_length=1, max_length=100_000)
    usage: Usage


@dataclass(frozen=True)
class Asset:
    key: str
    sha: str
    mime: str


def resolve(alias: str, kind: str, limit: int) -> Route:
    """Resolve a single explicit model and modality. Unsupported and unavailable fail closed."""
    route = routes().get(alias)
    if not route or kind not in route.modalities or not 0 < limit <= route.spec.max_tokens:
        raise HTTPException(422, "model_input_unsupported")
    if not route.provider.configured:
        raise HTTPException(503, "model_unavailable")
    return route


def require_manual(video: bool = False) -> None:
    """Enforce manual-only cloud use for all media entry points."""
    settings = AnalysisSettings.from_env()
    if (
        settings.mode != "manual_allowlist"
        or os.getenv("DP_MM_ALLOW_PAID") != "true"
        or os.getenv("DP_MM_AUTO_UPGRADE", "false") != "false"
        or (video and not settings.native_video)
    ):
        raise HTTPException(403, "manual_cloud_disabled")


def get_asset(db, manifest: Manifest, ref: ImageRef | VideoSource) -> Asset:
    """Require a ready, eligible occurrence in this exact snapshot, including its hash."""
    eligible = manifest.images if ref.type == "image" else manifest.videos
    if eligible.get(ref.sha256) != str(ref.object_id):
        raise HTTPException(409, "media_changed")
    db.execute(
        """SELECT object_key,sha256,media_type FROM data.content_objects
           WHERE id=%s AND content_id=%s AND version=%s AND kind=%s AND status='ready'
             AND sha256=%s AND object_key IS NOT NULL AND (expires_at IS NULL OR expires_at>now())""",
        (str(ref.object_id), manifest.content_id, manifest.version, ref.type, ref.sha256),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(409, "media_changed")
    return Asset(row["object_key"], row["sha256"], row["media_type"])


def read_image(asset: Asset) -> bytes:
    """Validate an archived static image. Invalid input raises ValueError before external I/O."""
    reply = object_store.client().get_object(Bucket=object_store.BUCKET, Key=asset.key)
    with closing(reply["Body"]) as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != asset.sha:
        raise ValueError("invalid_image_digest")
    if not image_format(raw):
        raise ValueError("unsupported_image")
    with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP", "GIF")) as image:
        if image.width * image.height > MAX_PIXELS or getattr(image, "is_animated", False):
            raise ValueError("unsupported_image")
        image.load()
    return raw


def silent_clip(asset: Asset, ref: VideoRef) -> bytes:
    """Return just the authorized visual window. No microphone, tags or subtitle tracks."""
    return clip_bytes(asset, ref)[1]


def clip_bytes(asset: Asset, ref: VideoRef, *, fit_first: bool = False) -> tuple[VideoRef, bytes]:
    """Cut one verified silent window. Only a first-window sample may shrink to the file length."""
    if asset.sha != ref.sha256:
        raise ValueError("invalid_clip_source")
    with archived_video(asset.key, asset.sha, asset.mime) as path:
        info = probe(path, asset.mime)
        if fit_first and ref.start_ms == 0 and 0 < info["duration_ms"] < ref.end_ms:
            ref = ref.model_copy(update={"end_ms": int(info["duration_ms"])})
        if ref.end_ms > info["duration_ms"]:
            raise ValueError("clip_outside_video")
        target = path.with_name("clip.mp4")
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-ss",
                f"{ref.start_ms / 1000:.3f}",
                *local_input(path, asset.mime),
                "-t",
                f"{(ref.end_ms - ref.start_ms) / 1000:.3f}",
                "-map",
                f"0:{info['video']}",
                "-an",
                "-sn",
                "-dn",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-vf",
                "fps=4,scale=1280:1280:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-crf",
                "23",
                "-preset",
                "veryfast",
                "-fs",
                str(MAX_CLIP_BYTES + 1),
                str(target),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=60,
        )
        out = probe(target, "video/mp4")
        if (
            target.stat().st_size > MAX_CLIP_BYTES
            or out["audio"] is not None
            or out["subtitles"]
            or abs(out["duration_ms"] - (ref.end_ms - ref.start_ms)) > 250
        ):
            raise ValueError("invalid_clip")
        return ref, target.read_bytes()


def part(raw: bytes, kind: str) -> dict:
    """Build an inline OpenAI-compatible part. No user-provided locations are accepted."""
    mime = image_format(raw) if kind == "image" else "video/mp4"
    if not mime or kind not in ("image", "video") or not raw:
        raise ValueError("invalid_media")
    field = f"{kind}_url"
    return {
        "type": field,
        field: {"url": f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"},
    }


def invoke(
    alias: str,
    kind: str,
    prompt: str,
    limit: int,
    parts: tuple[dict, ...] = (),
    *,
    structured: bool = True,
) -> Answer:
    """Send one bounded operation, require a complete result and usage. No implicit retry."""
    require_manual(kind == "video")
    return _invoke(alias, kind, prompt, limit, parts, structured)


def reader_visual(prompt: str, parts: tuple[dict, ...]) -> Answer:
    """Send one server-verified video after reader confirmation. Never expose general media queries to the reader."""
    if (
        os.getenv("DP_LIVE_SUMMARY") != "manual"
        or os.getenv("DP_LIVE_VIDEO") != "true"
        or len(parts) != 1
        or not parts[0].get("video_url", {}).get("url", "").startswith("data:video/mp4;base64,")
    ):
        raise HTTPException(403, "video_export_denied")
    return _invoke(GLM_ALIAS, "video", prompt, 4096, parts, True)


def _invoke(
    alias: str, kind: str, prompt: str, limit: int, parts: tuple[dict, ...], structured: bool
) -> Answer:
    route = resolve(alias, kind, limit)
    if (kind == "text") != (not parts) or any(p["type"] != f"{kind}_url" for p in parts):
        raise ValueError("unexpected_parts")
    payload = {
        "model": route.spec.model,
        "stream": False,
        "max_tokens": limit,
        "messages": [
            {
                "role": "user",
                "content": [*parts, {"type": "text", "text": prompt}] if parts else prompt,
            }
        ],
    }
    if alias == DEFAULT_MODEL:
        payload["thinking"] = {"type": "disabled"}
        if structured:
            payload["response_format"] = {"type": "json_object"}
    reply = request_json(route.provider, "/chat/completions", payload)
    try:
        choice = reply["choices"][0]
        if choice["finish_reason"] != "stop" or choice["message"]["role"] != "assistant":
            raise ValueError
        return Answer(
            model=alias,
            provider=route.provider.id,
            content=choice["message"]["content"].strip(),
            usage=reply["usage"],
        )
    except (KeyError, ValueError, IndexError, TypeError, AttributeError):
        raise HTTPException(502, "invalid_or_incomplete_completion") from None


def _authorized(body: MediaRequest, actor: Actor) -> tuple[Asset, str, str]:
    video = body.input.type == "video"
    require_manual(video)
    if not body.confirm_paid or os.getenv("DP_MM_MEDIA_API") != "true":
        raise HTTPException(403, "media_query_disabled")
    resolve(body.model, body.input.type, body.max_tokens)
    with database() as db:
        manifest = load_manifest(db, actor, body.content_id, body.version, write=True, video=video)
        db.execute(
            """SELECT kind FROM data.retention_policies WHERE source_id=%s
            AND storage_allowed AND export_allowed""",
            (manifest.source_id,),
        )
        if not {"body", "summary", body.input.type} <= {p["kind"] for p in db.fetchall()}:
            raise HTTPException(403, "media_export_denied")
        return get_asset(db, manifest, body.input), manifest.fingerprint, manifest.policy_revision


@router.post("/media/completions")
def media_completion(body: MediaRequest, actor: CurrentActor) -> Answer:
    """Answer one explicit question under general export rights. Revalidate before send and return."""
    state = _authorized(body, actor)
    charge_member(actor)
    try:
        raw = (
            silent_clip(state[0], body.input)
            if isinstance(body.input, VideoRef)
            else read_image(state[0])
        )
    except Exception:
        raise HTTPException(422, "media_unreadable") from None
    if state != _authorized(body, actor):
        raise HTTPException(409, "media_changed")
    answer = invoke(
        body.model,
        body.input.type,
        body.question,
        body.max_tokens,
        (part(raw, body.input.type),),
        structured=False,
    )
    if state != _authorized(body, actor):
        raise HTTPException(409, "media_changed")
    return answer
