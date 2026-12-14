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
    """Find up to two exact contextual hits, measured in Unicode code points."""
    candidates = []
    for paragraph in paragraphs:
        text = paragraph["text"]
        position = text.find(anchor.selected_text)
        while position >= 0:
            end = position + len(anchor.selected_text)
            if text.endswith(anchor.prefix, 0, position) and text.startswith(anchor.suffix, end):
                candidates.append({"paragraph_id": paragraph["id"], "start": position, "end": end})
                if len(candidates) > 1:
                    return candidates
            position = text.find(anchor.selected_text, position + 1)
    return candidates


@router.post("/{content_id}/anchors/resolve")
def resolve(content_id: UUID, anchor: Anchor, actor: CurrentActor) -> dict:
    """Resolve one authorized V1 segment or raise 422 on an invalid original."""
    original = read(content_id, actor, anchor.original_version)
    validate_original(original["paragraphs"], anchor)
    target = read(content_id, actor, anchor.target_version)
    return {
        "content_id": str(content_id),
        "version": target["version"],
        "source_url": target["source_url"],
        **resolve_position(anchor, target["paragraphs"], target["version"]),
    }


def validate_original(paragraphs: list[dict], anchor: Anchor) -> None:
    """Check the saved quote against its original version, raising 422 on mismatch."""
    original_text = next((p["text"] for p in paragraphs if p["id"] == anchor.paragraph_id), None)
    end = anchor.start + len(anchor.selected_text)
    if (
        original_text is None
        or original_text[anchor.start : end] != anchor.selected_text
        or not original_text[: anchor.start].endswith(anchor.prefix)
        or not original_text[end:].startswith(anchor.suffix)
    ):
        raise HTTPException(422, "Selection does not match its original version")


def resolve_position(anchor: Anchor, paragraphs: list[dict], version: int) -> dict:
    """Resolve a validated anchor with the same rules for V1 and private reading."""
    if version == anchor.original_version:
        return {
            "status": "resolved",
            "paragraph_id": anchor.paragraph_id,
            "start": anchor.start,
            "end": anchor.start + len(anchor.selected_text),
        }
    hits = locate(paragraphs, anchor)
    if len(hits) == 1:
        return {"status": "resolved", **hits[0]}
    return {"status": "ambiguous" if hits else "missing"}
