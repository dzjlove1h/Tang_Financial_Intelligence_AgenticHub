"""Manual reader only. Stream a version without queueing or publishing an article summary."""

import asyncio
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from decimal import Decimal
from typing import Literal
from uuid import UUID

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import ai_media, live_material, live_stream, live_video, manual_budget
from .ai_gateway import charge_member
from .ai_providers import DEFAULT_MODEL, GLM_ALIAS
from .auth import Actor
from .db import database
from .http_errors import install_error_contract
from .session_store import COOKIE, resolve_session

app = FastAPI(title="Version reader", docs_url=None, redoc_url=None, openapi_url=None)
install_error_contract(app)
HEADERS = {
    "Cache-Control": "private, no-store",
    "X-Accel-Buffering": "no",
    "X-Content-Type-Options": "nosniff",
}
_signing = secrets.token_bytes(32)
_guard = threading.Lock()
_active = set()
_attempts = {}
_offers: dict[UUID, tuple[float, bytes]] = {}
WINDOW = 1800
CONSENT_WINDOW = 300


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["generate", "verify"]
    request_id: UUID | None = None
    receipt: str | None = Field(default=None, pattern=r"^[0-9]{10}\.[a-f0-9]{64}\.[a-f0-9]{64}$")

    @model_validator(mode="after")
    def validate_intent(self):
        if (self.action == "generate") != bool(self.request_id) or (
            self.action == "verify"
        ) != bool(self.receipt):
            raise ValueError("invalid_intent")
        return self


def _identity(request: Request) -> Actor:
    # This isolated service has no feed-key override, local-dev bypass or model proxy.
    expected = os.getenv("DP_LIVE_READER_KEY", "")
    if (
        len(expected) < 48
        or os.getenv("DP_LIVE_SUMMARY") != "manual"
        or not secrets.compare_digest(
            request.headers.get("x-live-key", "").encode(), expected.encode()
        )
    ):
        raise HTTPException(403, "live_disabled")
    if "authorization" in request.headers:
        raise HTTPException(403, "content_unavailable")
    if request.headers.get("x-live-reader") == "member":
        if not request.headers.get("x-session-id") or COOKIE not in request.cookies:
            raise HTTPException(401, "platform_auth_required")
        row = resolve_session(request)
    else:
        if (
            os.getenv("DP_ENV") != "local"
            or request.headers.get("x-live-reader") != "local"
            or "cookie" in request.headers
            or "origin" in request.headers
        ):
            raise HTTPException(401, "platform_auth_required")
        with database() as db:
            db.execute("SET TRANSACTION READ ONLY")
            db.execute(
                """SELECT org_id,user_id,role FROM identity.memberships
                WHERE (org_id::text || '/' || user_id::text)=%s AND status='active'""",
                (os.getenv("DP_LIVE_READER_ACCOUNT", ""),),
            )
            row = db.fetchone()
            if not row:
                raise HTTPException(401, "platform_auth_required")
    return Actor(str(row["org_id"]), str(row["user_id"]), row["role"])


def _proof(actor: Actor, stamp: str, sha: str, timestamp: int, session: str) -> str:
    prefix = f"{timestamp}.{sha}"
    data = json.dumps([actor.org_id, actor.user_id, session, stamp, prefix])
    return prefix + "." + hmac.new(_signing, data.encode(), hashlib.sha256).hexdigest()


def _binding(actor: Actor, article: live_material.Snapshot, session: str) -> bytes:
    """Bind one plan to current rights, evidence, providers and the authenticated reader."""
    data = json.dumps(
        [
            actor.org_id,
            actor.user_id,
            actor.role,
            session,
            article.stamp,
            DEFAULT_MODEL,
            [GLM_ALIAS, live_video.MODE, live_video.MAX_BYTES] if article.video else None,
        ]
    )
    return hashlib.sha256(data.encode()).digest()


def _offer(binding: bytes) -> UUID:
    # Reserve application-specific UUIDv8 for confirmations. An expired or unknown
    # confirmation must never fall through to a normal generation, even after restart.
    raw = bytearray(secrets.token_bytes(16))
    raw[6] = (raw[6] & 0x0F) | 0x80
    raw[8] = (raw[8] & 0x3F) | 0x80
    confirmation = UUID(bytes=bytes(raw))
    now = time.monotonic()
    with _guard:
        for key in [k for k, (t, _) in _offers.items() if now - t >= CONSENT_WINDOW]:
            del _offers[key]
        if len(_offers) >= 4096:
            raise HTTPException(429, "rate_limited")
        _offers[confirmation] = (now, binding)
    return confirmation


def _claim(actor: Actor, operation: UUID, binding: bytes | None = None) -> None:
    key = (actor.org_id, actor.user_id)
    now = time.monotonic()
    with _guard:
        for k in [k for k, t in _attempts.items() if t < now - WINDOW]:
            del _attempts[k]
        if (key, operation) in _attempts:
            raise HTTPException(409, "request_replayed")
        if key in _active or len(_active) >= 2:
            raise HTTPException(429, "live_busy")
        if len(_attempts) >= 4096:
            raise HTTPException(429, "rate_limited")
        if operation.version == 8 or binding is not None:
            pending = _offers.get(operation)
            if (
                not pending
                or not binding
                or now - pending[0] >= CONSENT_WINDOW
                or not hmac.compare_digest(pending[1], binding)
            ):
                raise HTTPException(409, "material_changed")
            del _offers[operation]
        _active.add(key)
        _attempts[key, operation] = now


def _free(actor: Actor) -> None:
    with _guard:
        _active.discard((actor.org_id, actor.user_id))


def _events(request: Request, actor: Actor, article: live_material.Snapshot) -> Iterator[dict]:
    m = article.scope.manifest
    stamp = article.stamp
    session = request.headers.get("x-session-id", "")
    used = []
    started = time.monotonic()

    def check():
        if time.monotonic() - started > 180:
            raise HTTPException(504, "summary_timeout")
        if (
            _identity(request) != actor
            or live_material.snapshot(actor, UUID(m.content_id), m.version).stamp != stamp
        ):
            raise HTTPException(409, "material_changed")

    def visual(call):
        if used or call.model != GLM_ALIAS or call.purpose != "video":
            raise HTTPException(403, "video_export_denied")
        check()
        charge_member(actor)
        reply = ai_media.reader_visual(call.prompt, call.parts)
        used.append((GLM_ALIAS, reply.usage))
        return reply

    yield {"type": "stage", "stage": "collecting"}
    material = article.material
    has_audio = None
    invalid_video_reply = False
    if article.video is not None:
        yield {"type": "stage", "stage": "visual"}
        try:
            material, has_audio = live_material.visual_input(article, visual)
        except HTTPException as exc:
            if exc.status_code in (401, 403, 409, 429):
                raise
        except live_video.InvalidVideoReply:
            invalid_video_reply = True
        except live_material.MEDIA_UNAVAILABLE:
            pass
    content, stats = live_material.prepare(
        article, material, has_audio=has_audio, invalid_video_reply=invalid_video_reply
    )
    stats["visual_model"] = GLM_ALIAS if used else None
    yield stats
    yield {"type": "stage", "stage": "writing"}
    check()
    charge_member(actor)
    sha = hashlib.sha256()
    nonempty = False
    completed = False
    last_checked = time.monotonic()
    with closing(live_stream.complete(content)) as answer:
        for part in answer:
            if time.monotonic() - last_checked >= 8:
                check()
                last_checked = time.monotonic()
            if isinstance(part, str):
                nonempty |= bool(part.strip())
                sha.update(part.encode())
                yield {"type": "delta", "text": part}
            else:
                completed = True
                used.append((DEFAULT_MODEL, part))
    if not nonempty or not completed:
        raise HTTPException(502, "incomplete_summary")
    check()
    cost = sum((manual_budget.price(model, usage) for model, usage in used), Decimal("0"))
    yield {
        "type": "done",
        "origin": "realtime",
        "version": m.version,
        "template": live_stream.TEMPLATE,
        "model": DEFAULT_MODEL,
        "summary_sha256": sha.hexdigest(),
        "receipt": _proof(actor, stamp, sha.hexdigest(), int(time.time()), session),
        "speech": article.speech,
        "usage": [{"model": model, **usage.model_dump()} for model, usage in used],
        "estimated_cny": str(cost),
    }


def _encode(item: dict) -> bytes:
    return (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


async def _stream(request, actor, article):
    events = _events(request, actor, article)
    try:
        while not await request.is_disconnected():
            item = await run_in_threadpool(next, events, None)
            if item is None:
                break
            yield _encode(item)
    except HTTPException as error:
        safe = {
            "material_changed",
            "insufficient_material",
            "rate_limited",
            "insufficient_balance",
            "model_unavailable",
            "model_failed",
            "summary_timeout",
            "incomplete_summary",
        }
        code = (
            error.detail
            if error.detail in safe
            else {
                429: "rate_limited",
                401: "platform_auth_required",
                403: "content_unavailable",
                404: "content_unavailable",
            }.get(error.status_code, "summary_failed")
        )
        yield _encode({"type": "error", "code": code})
    except asyncio.CancelledError:
        raise
    except Exception:
        yield _encode({"type": "error", "code": "summary_failed"})
    finally:
        try:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(events.close)
        finally:
            _free(actor)


@app.get("/health")
def health() -> dict:
    """Return readiness flags only. Never perform discovery or provider inference."""
    ready = (
        os.getenv("DP_LIVE_SUMMARY") == "manual" and len(os.getenv("DP_LIVE_READER_KEY", "")) >= 48
    )
    ai_media.resolve(DEFAULT_MODEL, "image", live_stream.OUTPUT_LIMIT)
    if os.getenv("DP_LIVE_VIDEO") == "true":
        ai_media.resolve(GLM_ALIAS, "video", 4096)
    if not ready:
        raise HTTPException(503, "live_disabled")
    return {"status": "ready", "manual": True, "persistent": False}


@app.post("/v1/contents/{content_id}/versions/{version}/summary/stream")
def live(request: Request, content_id: UUID, version: int, intent: Intent) -> Response:
    """Accept only explicit version requests. Verification never opens a model stream."""
    if not 0 < version < 2**31 or request.url.query:
        raise HTTPException(422, "invalid_version")
    actor = _identity(request)
    article = live_material.snapshot(actor, content_id, version)
    if intent.action == "verify":
        receipt = intent.receipt or ""
        issued, sha, _ = receipt.split(".")
        signature = _proof(
            actor, article.stamp, sha, int(issued), request.headers.get("x-session-id", "")
        )
        if not 0 <= time.time() - int(issued) < WINDOW or not secrets.compare_digest(
            receipt, signature
        ):
            raise HTTPException(409, "material_changed")
        return JSONResponse(
            {
                "version": version,
                "summary_sha256": sha,
                "speech": article.speech,
                "title": (article.material.header.get("title") or "")[:60],
                "author": (article.material.header.get("author") or "")[:80],
            },
            headers=HEADERS,
        )
    ai_media.resolve(DEFAULT_MODEL, "text", live_stream.OUTPUT_LIMIT)
    operation = intent.request_id
    binding = None
    if article.requires_consent:
        binding = _binding(actor, article, request.headers.get("x-session-id", ""))
        if operation.version != 8:
            if not article.pictures and not article.material.units and not article.video:
                raise HTTPException(422, "insufficient_material")
            proposal = {
                "type": "consent",
                "version": version,
                "images": len(article.pictures),
                "reused_videos": len(article.scope.prior),
                # Old clients only recognize visual_ms=0/18000. Reject a silent scope upgrade.
                "visual_ms": None if article.video else 0,
                "video_mode": live_video.MODE if article.video else None,
                "confirm_id": str(_offer(binding)),
            }
            return Response(_encode(proposal), media_type="application/x-ndjson", headers=HEADERS)
    _claim(actor, operation, binding)
    return StreamingResponse(
        _stream(request, actor, article), media_type="application/x-ndjson", headers=HEADERS
    )
