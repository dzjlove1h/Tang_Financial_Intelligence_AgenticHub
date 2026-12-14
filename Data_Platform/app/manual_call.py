"""Ephemeral, metered input to a single provider operation."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .ai_media import Answer, invoke


@dataclass(frozen=True)
class Call:
    purpose: Literal["image", "video", "extract", "summary"]
    model: str
    prompt: str = field(repr=False)
    limit: int
    parts: tuple[dict, ...] = field(default=(), repr=False)

    @property
    def kind(self) -> str:
        return self.purpose if self.purpose in ("image", "video") else "text"


Dispatch = Callable[[Call], Answer]


def send(call: Call) -> Answer:
    """Perform exactly one call after the job has acquired its budget and checked permissions."""
    return invoke(call.model, call.kind, call.prompt, call.limit, call.parts)


class Structured(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    @classmethod
    def parse_answer(cls, answer: Answer):
        """Require a single JSON object. Tolerate one outer code fence, never prose or duplicate keys."""
        text = answer.content.strip()
        if text.startswith(("```json\n", "```\n")) and text.endswith("\n```"):
            text = text.split("\n", 1)[1][:-4]

        def unique_keys(pairs):
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError("duplicate_key")
            return result

        doc = json.loads(text, object_pairs_hook=unique_keys)
        if "\\u0000" in json.dumps(doc, ensure_ascii=False) or not isinstance(doc, dict):
            raise ValueError("invalid_model_text")
        return cls.model_validate(doc)
