"""Local-only preview of the listening and summary endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Query, Response

from . import contents, enrichment, mobile_feed, speech
from .auth import CurrentActor, current_actor
from .db import database
from .http_errors import install_error_contract
from .qwen_tts import MODEL, VOICES

LISTEN_STATUS = """
    SELECT v.content_id AS id,
           data.listen_status(v.content_id,v.version,%s,%s) AS listen
    FROM unnest(%s::uuid[],%s::int[]) selected(id,version)
    JOIN data.content_versions v ON (v.content_id,v.version)=(selected.id,selected.version)
"""


def preview_status(rows: list[dict]) -> dict:
    """Read current listening permissions without creating policies."""
    if not rows:
        return {}
    with database() as cursor:
        cursor.execute(
            LISTEN_STATUS,
            (
                MODEL,
                list(VOICES),
                [str(row["id"]) for row in rows],
                [row["version"] for row in rows],
            ),
        )
        results = cursor.fetchall()
    return {str(row["id"]): row["listen"] for row in results}


app = FastAPI(
    title="Local mobile listening preview",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    dependencies=[Depends(mobile_feed.require_development_key)],
)
install_error_contract(app)
app.dependency_overrides[current_actor] = mobile_feed.preview_actor


@app.get("/v1/contents")
def preview_list(
    platform: str | None = None,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    page = mobile_feed.list_contents(platform, cursor, limit)
    statuses = preview_status(page["items"])
    for item in page["items"]:
        item["listen"] = statuses.get(str(item["id"]))
    return page


@app.get("/v1/speech/models/qwen3-tts")
def voice_catalog() -> dict:
    return {
        "id": "qwen3-tts",
        "model": MODEL,
        "enabled": True,
        "default_voice": "Serena",
        "voices": [{"id": voice, "label": label} for voice, label in VOICES.items()],
    }


@app.get("/v1/contents/{content_id}/versions/{version}")
def preview_version(content_id: UUID, version: int, actor: CurrentActor) -> dict:
    record = contents.read(content_id, actor, version)
    record["listen"] = preview_status([{"id": str(content_id), "version": version}]).get(
        str(content_id)
    )
    return record


@app.post("/v1/contents/{content_id}/versions/{version}/listen/prepare")
def prepare_media(content_id: UUID, version: int, actor: CurrentActor) -> dict:
    return preview_version(content_id, version, actor)


@app.post("/v1/contents/{content_id}/versions/{version}/speech")
def preview_speech(
    content_id: UUID,
    version: int,
    request: speech.SpeechRequest,
    actor: CurrentActor,
    response: Response,
) -> dict:
    return speech.request_speech(content_id, version, request, actor, response)


@app.get("/v1/speech/prompts/media-summary/{voice}", response_class=speech.FileResponse)
def preview_prompt(voice: str, encoding: speech.AudioEncoding = "native") -> Response:
    return speech.prompt_file(voice, encoding)


PREFIX = "/v1/contents/{content_id}/versions/{version}"
app.add_api_route(f"{PREFIX}/processing", enrichment.result, methods=["GET"])
app.add_api_route(f"{PREFIX}/speech/jobs/{{job_id}}", speech.job_status, methods=["GET"])
app.add_api_route(f"{PREFIX}/speech/jobs/{{job_id}}/stream", speech.stream_job, methods=["GET"])
app.add_api_route(f"{PREFIX}/speech/{{asset_id}}", speech.play, methods=["GET"])
