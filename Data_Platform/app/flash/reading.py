"""Five business fields shared by readers of the existing flash snapshots."""

from collections.abc import Mapping
from datetime import UTC, datetime

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from .adapters import ADAPTERS
from .models import FlashPlatform


class FlashReading(BaseModel):
    """An active item for display. The caller retains identity and replay metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    published_at: AwareDatetime
    body: str = Field(min_length=1, max_length=16000, pattern=r"\S")
    link: str | None = Field(max_length=300)
    important: StrictBool
    platform: FlashPlatform

    @field_validator("published_at", mode="before")
    @classmethod
    def _utc(cls, value: object) -> datetime:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("expected_timestamp_with_offset")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _check_source(self) -> "FlashReading":
        if "\x00" in self.body:
            raise ValueError("invalid_text")
        if self.link is not None and not ADAPTERS[self.platform].permalink.fullmatch(self.link):
            raise ValueError("invalid_permalink")
        return self

    @classmethod
    def from_news(cls, news: Mapping[str, object]) -> "FlashReading | None":
        """Project a News snapshot, remove withdrawals or raise ValueError for invalid data."""
        if news.get("status") == "withdrawn":
            return None
        if news.get("status") != "active":
            raise ValueError("invalid_news_status")
        return cls.model_validate({key: news[key] for key in cls.model_fields if key in news})
