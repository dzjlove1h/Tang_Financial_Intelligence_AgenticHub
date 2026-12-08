"""Resolve a private reader's saved selection against permitted content versions."""

from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .auth import CurrentActor
from .contents import read

router = APIRouter(prefix="/v1/contents", tags=["reading"])


class Anchor(BaseModel):
    original_version: int = Field(ge=1)
    paragraph_id: str = Field(pattern=r"^p[1-9][0-9]*$")
    start: int = Field(ge=0)
    selected_text: str = Field(min_length=1, max_length=20000)
    prefix: str = Field(default="", max_length=200)
    suffix: str = Field(default="", max_length=200)
    target_version: int | None = Field(default=None, ge=1)


def locate(paragraphs: list[dict], anchor: Anchor) -> list[dict]:
    candidates = []
    for paragraph in paragraphs:
        text = paragraph["text"]
        position = text.find(anchor.selected_text)
        while position >= 0:
            end = position + len(anchor.selected_text)
            if text[:position].endswith(anchor.prefix) and text[end:].startswith(anchor.suffix):
                candidates.append({"paragraph_id": paragraph["id"], "start": position, "end": end})
                if len(candidates) > 1:
                    return candidates
            position = text.find(anchor.selected_text, position + 1)
    return candidates


@router.post("/{content_id}/anchors/resolve")
def resolve(content_id: UUID, anchor: Anchor, actor: CurrentActor) -> dict:
    original = read(content_id, actor, anchor.original_version)
    original_text = next(
        (p["text"] for p in original["paragraphs"] if p["id"] == anchor.paragraph_id), None
    )
    end = anchor.start + len(anchor.selected_text)
    if (
        original_text is None
        or original_text[anchor.start : end] != anchor.selected_text
        or not original_text[: anchor.start].endswith(anchor.prefix)
        or not original_text[end:].startswith(anchor.suffix)
    ):
        raise HTTPException(422, "Selection does not match its original version")
    target = read(content_id, actor, anchor.target_version)
    result = {
        "content_id": str(content_id),
        "version": target["version"],
        "source_url": target["source_url"],
    }
    if target["version"] == original["version"]:
        return {
            **result,
            "status": "resolved",
            "paragraph_id": anchor.paragraph_id,
            "start": anchor.start,
            "end": end,
        }
    hits = locate(target["paragraphs"], anchor)
    if len(hits) == 1:
        return {**result, "status": "resolved", **hits[0]}
    return {**result, "status": "ambiguous" if hits else "missing"}
