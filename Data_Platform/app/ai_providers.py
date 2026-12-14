"""Server-owned model routing and the shared JSON transport. No provider discovery on read."""

import json
import os
from dataclasses import dataclass
from http.client import HTTPException as TransportError
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, field_validator

from .analysis_config import AnalysisSettings

ModelId = Literal["deepseek-flash", "deepseek-v4-pro"]
DEFAULT_MODEL: ModelId = "deepseek-flash"
MODEL_NAMES: dict[ModelId, str] = {
    "deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
}
PROVIDER_ERRORS = {
    400: (400, "rejected the request"),
    401: (503, "credential is invalid"),
    402: (402, "account balance is insufficient"),
    403: (503, "credential has insufficient permission"),
    422: (422, "could not process the request"),
    429: (429, "rate limit reached"),
    503: (503, "is temporarily unavailable"),
}


@dataclass(frozen=True)
class Provider:
    id: str
    base_url: str
    key_env: str

    @property
    def configured(self) -> bool:
        return bool(os.getenv(self.key_env, "").strip())


DEEPSEEK = Provider("deepseek", "https://api.deepseek.com", "DEEPSEEK_API_KEY")
GLM_ALIAS = "glm-5.3-flash"
Alias = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,95}$")]


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    id: Alias
    name: str = Field(min_length=1, max_length=96)
    model: str = Field(min_length=1, max_length=160)
    max_tokens: int = Field(default=4096, ge=1, le=393216, strict=True)


class ProviderSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    enabled: bool = Field(default=False, strict=True)
    base_url: HttpUrl
    models: list[ModelSpec] = Field(min_length=1)

    @field_validator("base_url")
    @classmethod
    def https_root(cls, url: HttpUrl) -> HttpUrl:
        if url.scheme != "https" or any(
            part is not None for part in (url.username, url.password, url.query, url.fragment)
        ):
            raise ValueError("Expected an HTTPS API base without credentials or query")
        return url


@dataclass(frozen=True)
class Route:
    provider: Provider
    spec: ModelSpec

    @property
    def modalities(self) -> tuple[str, ...]:
        """Only validated wire formats are advertised, never inferred from provider names."""
        if self.spec.id == DEFAULT_MODEL and self.provider == DEEPSEEK:
            return ("text", "image")
        if self.spec.id == self.spec.model == GLM_ALIAS and self.provider.id == "glm":
            return ("text", "video")
        return ("text",)

    @property
    def thinking(self) -> bool:
        return self.provider == DEEPSEEK


DEEPSEEK_ROUTES = {
    key: Route(DEEPSEEK, ModelSpec(id=key, name=name, model=key, max_tokens=393216))
    for key, name in MODEL_NAMES.items()
}
_PROVIDERS = TypeAdapter(list[ProviderSpec])


def routes() -> dict[str, Route]:
    """Build the local allowlist. Reject ambiguous or invalid configuration with a safe 503."""
    registered = DEEPSEEK_ROUTES.copy()
    try:
        extra = _PROVIDERS.validate_json(os.getenv("DP_AI_PROVIDERS_JSON", "").strip() or "[]")
        settings = AnalysisSettings.from_env()
        glm = None
        if settings.glm_enabled and settings.glm_base_url.strip() and settings.glm_api_key.strip():
            spec = ModelSpec(id=GLM_ALIAS, name="GLM-5.3-Flash", model=settings.glm_model)
            root = ProviderSpec(id="glm", base_url=settings.glm_base_url, models=[spec])
            glm = Provider("glm", str(root.base_url).rstrip("/"), "GLM_API_KEY")
            registered[GLM_ALIAS] = Route(glm, spec)
        ids = set()
        aliases = {*registered, GLM_ALIAS}
        for entry in extra:
            if entry.id in ids:
                raise ValueError("Reserved or duplicate provider")
            ids.add(entry.id)
            base = str(entry.base_url).rstrip("/")
            if entry.id == "glm":
                if glm is not None and base != glm.base_url:
                    raise ValueError("Cannot redirect the GLM credential")
                provider = glm
            elif entry.id == DEEPSEEK.id:
                if base != DEEPSEEK.base_url:
                    raise ValueError("Cannot redirect the DeepSeek credential or grant")
                provider = DEEPSEEK
            else:
                provider = Provider(entry.id, base, f"DP_AI_{entry.id.upper()}_API_KEY")
            for spec in entry.models:
                if spec.id in aliases:
                    raise ValueError("Reserved or duplicate alias")
                aliases.add(spec.id)
                if entry.enabled and provider is not None:
                    registered[spec.id] = Route(provider, spec)
    except ValueError:
        raise HTTPException(503, "Invalid AI model configuration") from None
    return registered


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_client = build_opener(_NoRedirect())


def request_json(provider: Provider, path: str, payload: dict | None = None) -> dict:
    """Call one configured endpoint. Translate transport failures without returning upstream bodies."""
    name = "DeepSeek" if provider.id == "deepseek" else "Model provider"
    api_key = os.getenv(provider.key_env, "").strip()
    if not api_key:
        raise HTTPException(503, f"{name} is not configured")
    request = Request(
        provider.base_url + path,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )
    request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    try:
        with _client.open(request, timeout=120) as response:
            body = json.load(response)
    except HTTPError as error:
        status, detail = PROVIDER_ERRORS.get(error.code, (502, "request failed"))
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
        raise HTTPException(status, f"{name} {detail}", headers=headers) from None
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise HTTPException(504, f"{name} request timed out") from None
        raise HTTPException(502, f"{name} could not be reached") from None
    except TimeoutError:
        raise HTTPException(504, f"{name} request timed out") from None
    except (OSError, TransportError):
        raise HTTPException(502, f"{name} connection closed unexpectedly") from None
    except ValueError:
        raise HTTPException(502, f"{name} returned an invalid response") from None
    if not isinstance(body, dict):
        raise HTTPException(502, f"{name} returned an invalid response")
    return body
