"""Authenticated access to the DeepSeek text API."""

import json
import os
from http.client import HTTPException as TransportError
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Request as ApiRequest
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .auth import CurrentActor, current_actor
from .contents import VISIBILITY
from .db import database
from .session_store import digest

router = APIRouter(prefix="/v1/deepseek", tags=["deepseek"], dependencies=[Depends(current_actor)])
ORIGIN = "https://api.deepseek.com"
ModelId = Literal["deepseek-flash", "deepseek-v4-pro"]
DEFAULT_MODEL: ModelId = "deepseek-flash"
MODEL_NAMES: dict[ModelId, str] = {
    "deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
}
PROVIDER_ERRORS = {
    400: (400, "DeepSeek rejected the request"),
    401: (503, "DeepSeek credential is invalid"),
    402: (402, "DeepSeek account balance is insufficient"),
    403: (503, "DeepSeek credential has insufficient permission"),
    422: (422, "DeepSeek could not process the request"),
    429: (429, "DeepSeek rate limit reached"),
    503: (503, "DeepSeek is temporarily unavailable"),
}


class ModelOption(BaseModel):
    id: ModelId
    name: str


class ModelList(BaseModel):
    items: list[ModelOption]
    default_model: ModelId | None


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: ModelId = DEFAULT_MODEL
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


def request_deepseek(path: str, payload: dict | None = None) -> dict:
    """Call the official API and translate transport failures into safe HTTP errors."""
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(503, "DeepSeek is not configured")
    request = Request(
        ORIGIN + path,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )
    request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    try:
        with urlopen(request, timeout=120) as response:
            body = json.load(response)
    except HTTPError as error:
        status, detail = PROVIDER_ERRORS.get(error.code, (502, "DeepSeek request failed"))
        retry_after = error.headers.get("Retry-After") if error.headers else None
        headers = (
            {"Retry-After": retry_after}
            if status in (429, 503)
            and retry_after
            and retry_after.isascii()
            and retry_after.isdigit()
            else None
        )
        error.close()
        raise HTTPException(status, detail, headers=headers) from None
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise HTTPException(504, "DeepSeek request timed out") from None
        raise HTTPException(502, "DeepSeek could not be reached") from None
    except TimeoutError:
        raise HTTPException(504, "DeepSeek request timed out") from None
    except (OSError, TransportError):
        raise HTTPException(502, "DeepSeek connection closed unexpectedly") from None
    except ValueError:
        raise HTTPException(502, "DeepSeek returned an invalid response") from None
    if not isinstance(body, dict):
        raise HTTPException(502, "DeepSeek returned an invalid response")
    return body


@router.get("/models")
def list_models() -> ModelList:
    """List the supported models available to the configured DeepSeek account."""
    data = request_deepseek("/models").get("data")
    if not isinstance(data, list):
        raise HTTPException(502, "DeepSeek returned an invalid model list")
    items = [
        ModelOption(id=model, name=name)
        for model, name in MODEL_NAMES.items()
        if any(isinstance(item, dict) and item.get("id") == model for item in data)
    ]
    default_model = DEFAULT_MODEL if any(item.id == DEFAULT_MODEL for item in items) else None
    return ModelList(items=items, default_model=default_model)


def authorize_summary(request: ApiRequest, actor: CurrentActor) -> None:
    """Recheck article, version, cloud policy and member allowance before a browser model call."""
    if getattr(request.state, "actor_kind", None) in ("local", "legacy"):
        return
    try:
        content = str(UUID(request.headers.get("x-article-id", "")))
        version = int(request.headers.get("x-article-version", ""))
        if not 0 < version < 2**31:
            raise ValueError
    except ValueError:
        raise HTTPException(403, "Article context required") from None
    with database() as db:
        db.execute(
            f"""SELECT 1 FROM data.contents c WHERE c.id=%s AND c.status='active' AND {VISIBILITY}
                       AND EXISTS(SELECT FROM data.summary_material(c.id,%s,true) m
                       WHERE EXISTS (SELECT FROM unnest(m.fingerprints) f WHERE f LIKE 'body:%%'))""",
            (content, actor.org_id, actor.user_id, version),
        )
        if not db.fetchone():
            raise HTTPException(403, "Summary material is not authorized")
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


@router.post("/chat/completions", dependencies=[Depends(authorize_summary)])
def chat_completion(request: ChatRequest) -> ChatCompletion:
    """Return one text completion with its token usage."""
    payload = request.model_dump(exclude={"thinking"})
    payload["thinking"] = {"type": "enabled" if request.thinking else "disabled"}
    payload["stream"] = False
    response = request_deepseek("/chat/completions", payload)
    try:
        return ChatCompletion.model_validate(response)
    except ValidationError:
        raise HTTPException(502, "DeepSeek returned an invalid completion") from None
