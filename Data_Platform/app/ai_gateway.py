"""Authenticated, provider-neutral text completions. Does not create or publish article jobs."""

import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .ai_providers import DEEPSEEK, DEFAULT_MODEL, Alias, Route, request_json, routes
from .auth import Actor, CurrentActor, current_actor
from .contents import VISIBILITY
from .db import database
from .session_store import digest

router = APIRouter(prefix="/v1/ai", tags=["ai"], dependencies=[Depends(current_actor)])


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class TextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Alias | None = None
    messages: list[ChatMessage] = Field(min_length=1)
    max_tokens: int = Field(default=1024, ge=1, le=393_216)
    thinking: bool = False


class ReplyMessage(BaseModel):
    role: Literal["assistant"]
    content: str | None


class ChatChoice(BaseModel):
    index: int
    message: ReplyMessage
    finish_reason: str


class TokenUsage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatCompletion(BaseModel):
    id: str
    object: Literal["chat.completion"]
    created: int
    model: str
    choices: list[ChatChoice] = Field(min_length=1)
    usage: TokenUsage | None = None


class ModelInfo(BaseModel):
    id: str
    provider: str
    name: str
    max_tokens: int
    thinking: bool
    input_modalities: tuple[Literal["text", "image", "video"], ...] = ("text",)


class Catalog(BaseModel):
    items: list[ModelInfo]
    default_model: str | None


class Completion(ChatCompletion):
    provider: str


def authorize_article(
    actor: Actor, article_id: str | None, article_version: str | None, *, deepseek: bool
) -> None:
    """Check visibility, export scope and the shared member quota. Reject missing context with 403."""
    try:
        content = str(UUID(article_id or ""))
        version = int(article_version or "")
        if not 0 < version < 2**31:
            raise ValueError
    except ValueError:
        raise HTTPException(403, "Article context required") from None
    with database() as db:
        db.execute(
            f"""SELECT 1 FROM data.contents c WHERE c.id=%s AND c.status='active' AND {VISIBILITY}
                       AND (%s OR 2 = (SELECT count(*) FROM data.retention_policies p
                           WHERE p.source_id=c.source_id AND p.kind IN ('body','summary')
                           AND p.storage_allowed AND p.export_allowed))
                       AND EXISTS(SELECT FROM data.summary_material(c.id,%s,true) m
                       WHERE EXISTS (SELECT FROM unnest(m.fingerprints) f WHERE f LIKE 'body:%%'))""",
            (content, actor.org_id, actor.user_id, deepseek, version),
        )
        if not db.fetchone():
            raise HTTPException(403, "Summary material is not authorized")
    charge_member(actor)


def charge_member(actor: Actor) -> None:
    """Consume the shared manual request allowance. Raise 429 on exhaustion."""
    with database(identity=True) as db:
        db.execute(
            """INSERT INTO identity.auth_limits(bucket,attempts,reset_at)
                    VALUES (%s,1,now()+interval '1 hour') ON CONFLICT (bucket) DO UPDATE SET
                    attempts=CASE WHEN identity.auth_limits.reset_at<=now() THEN 1 ELSE identity.auth_limits.attempts+1 END,
                    reset_at=greatest(identity.auth_limits.reset_at,CASE WHEN identity.auth_limits.reset_at<=now()
                       THEN now()+interval '1 hour' ELSE identity.auth_limits.reset_at END) RETURNING attempts""",
            (digest(f"summary/{actor.org_id}/{actor.user_id}"),),
        )
        if db.fetchone()["attempts"] > int(os.getenv("DP_MEMBER_SUMMARIES_PER_HOUR", "30")):
            raise HTTPException(429, "Summary allowance exhausted")


def default_model() -> str:
    return os.getenv("DP_AI_DEFAULT_MODEL", "").strip() or DEFAULT_MODEL


@router.get("/models")
def list_models() -> Catalog:
    """Return locally configured models without exposing keys or contacting any provider."""
    items = [
        ModelInfo(
            id=alias,
            provider=route.provider.id,
            name=route.spec.name,
            max_tokens=route.spec.max_tokens,
            thinking=route.thinking,
            input_modalities=route.modalities,
        )
        for alias, route in routes().items()
        if route.provider.configured
    ]
    default = default_model()
    return Catalog(
        items=items, default_model=default if any(m.id == default for m in items) else None
    )


def complete(body: TextRequest, route: Route) -> ChatCompletion:
    """Send exactly one validated request. An invalid provider response becomes a safe 502."""
    payload = body.model_dump(exclude={"model", "thinking"})
    payload.update(model=route.spec.model, stream=False)
    if route.thinking:
        payload["thinking"] = {"type": "enabled" if body.thinking else "disabled"}
    response = request_json(route.provider, "/chat/completions", payload)
    try:
        return ChatCompletion.model_validate(response)
    except ValidationError:
        raise HTTPException(502, "Model provider returned an invalid completion") from None


@router.post("/chat/completions")
def chat_completion(
    body: TextRequest,
    actor: CurrentActor,
    article_id: Annotated[str | None, Header(alias="X-Article-ID")] = None,
    article_version: Annotated[str | None, Header(alias="X-Article-Version")] = None,
) -> Completion:
    """Choose an approved alias. Unknown models or unsupported options never trigger fallback."""
    if "model" in body.model_fields_set and body.model is None:
        raise HTTPException(422, "Omit model to use the configured default")
    alias = body.model or default_model()
    route = routes().get(alias)
    if not route:
        if body.model is None:
            raise HTTPException(503, "Default model unavailable")
        raise HTTPException(422, "Model is not enabled")
    if not route.provider.configured:
        raise HTTPException(503, "Model provider is not configured")
    if "max_tokens" not in body.model_fields_set:
        body = body.model_copy(update={"max_tokens": min(body.max_tokens, route.spec.max_tokens)})
    if body.max_tokens > route.spec.max_tokens or (body.thinking and not route.thinking):
        raise HTTPException(422, "Unsupported model options")
    authorize_article(actor, article_id, article_version, deepseek=route.provider == DEEPSEEK)
    response = complete(body, route)
    return Completion(
        **response.model_dump(exclude={"model"}), model=alias, provider=route.provider.id
    )
