"""Compatibility routes for existing DeepSeek callers and the pinned version-summary worker."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi import Request as ApiRequest
from pydantic import BaseModel

from .ai_gateway import ChatCompletion, TextRequest, authorize_article, complete
from .ai_providers import (
    DEEPSEEK,
    DEEPSEEK_ROUTES,
    DEFAULT_MODEL,
    MODEL_NAMES,
    ModelId,
    request_json,
)
from .auth import CurrentActor, current_actor

router = APIRouter(prefix="/v1/deepseek", tags=["deepseek"], dependencies=[Depends(current_actor)])


class ModelOption(BaseModel):
    id: ModelId
    name: str


class ModelList(BaseModel):
    items: list[ModelOption]
    default_model: ModelId | None


class ChatRequest(TextRequest):
    model: ModelId = DEFAULT_MODEL


def request_deepseek(path: str, payload: dict | None = None) -> dict:
    """Keep the versioned summary pipeline pinned to the approved DeepSeek endpoint."""
    return request_json(DEEPSEEK, path, payload)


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
    """Keep the legacy access contract for explicitly trusted local and legacy callers."""
    if getattr(request.state, "actor_kind", None) not in ("local", "legacy"):
        authorize_article(
            actor,
            request.headers.get("x-article-id"),
            request.headers.get("x-article-version"),
            deepseek=True,
        )


@router.post("/chat/completions", dependencies=[Depends(authorize_summary)])
def chat_completion(request: ChatRequest) -> ChatCompletion:
    """Preserve DeepSeek request defaults and the original upstream model in legacy responses."""
    return complete(request, DEEPSEEK_ROUTES[request.model])
