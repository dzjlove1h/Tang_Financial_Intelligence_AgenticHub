"""Shared contracts for visible timeline entries and restart-safe worker settings."""

from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from json import dumps
from typing import Literal, get_args
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

FlashPlatform = Literal["cls", "jin10"]
PLATFORMS = get_args(FlashPlatform)
SHANGHAI = timezone(timedelta(hours=8))


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    collector_enabled: bool = True
    mode: Literal["public_dom"] = "public_dom"
    poll_ms: int = Field(100, ge=50, le=2000)
    connect_seconds: int = Field(10, ge=3, le=60)
    timeout_seconds: int = Field(25, ge=5, le=120)
    heartbeat_seconds: int = Field(5, ge=2, le=60)
    max_retries: int = Field(5, ge=0, le=20)
    retry_seconds: int = Field(30, ge=10, le=3600)
    max_backoff_seconds: int = Field(900, ge=10, le=86400)
    recovery_seconds: int = Field(3600, ge=60, le=86400)
    batch_size: int = Field(100, ge=1, le=500)
    page_size: int = Field(50, ge=1, le=200)
    raw_days: int = Field(7, ge=0, le=3650)
    retention_days: int = Field(365, ge=1, le=3650)
    delay_alert_ms: int = Field(5000, ge=100, le=3600000)

    @model_validator(mode="after")
    def bounds(self) -> "Options":
        """Reject incompatible retention and retry bounds."""
        if self.raw_days > self.retention_days or self.retry_seconds > self.max_backoff_seconds:
            raise ValueError("Invalid retention or retry range")
        return self


class Entry(BaseModel):
    """Whitelisted, rendered fields. Missing time source or identity is never invented."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    clock: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$")
    title: str | None = Field(None, max_length=500)
    body: str = Field(min_length=1, max_length=16000)
    important_hint: StrictBool
    link: str | None = Field(None, max_length=300)
    category: str | None = Field(None, max_length=100)
    status: Literal["active", "withdrawn"] = "active"
    published_at: AwareDatetime | None = None
    source_updated_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_text(self) -> "Entry":
        """Reject NUL, invalid time/link and ambiguous withdrawals."""
        if any("\x00" in s for s in (self.body, self.title or "", self.category or "")):
            raise ValueError("invalid_text")
        if self.status == "withdrawn" and not self.link:
            raise ValueError("ambiguous_withdrawal")
        return self


def utc() -> datetime:
    """Return the wall clock in UTC."""
    return datetime.now(UTC)


def normalize(platform: FlashPlatform, row: Entry, observed: datetime) -> dict:
    """Build a stable, source-scoped record or raise ValueError for an untrusted URL."""
    from .adapters import ADAPTERS

    external = None
    if row.link:
        if not ADAPTERS[platform].permalink.fullmatch(row.link):
            raise ValueError("invalid_permalink")
        external = urlsplit(row.link).path.rstrip("/").split("/")[-1].removesuffix(".html")
    date = observed.astimezone(SHANGHAI)
    inferred = datetime.fromisoformat(f"{date.date()}T{row.clock}+08:00")
    if inferred > date + timedelta(hours=6):
        inferred -= timedelta(days=1)
    stamp = (row.published_at or inferred).astimezone(UTC)
    fields = row.model_dump(mode="json", exclude={"published_at", "clock"})
    digest = sha256(
        dumps(
            [fields, row.clock, row.published_at and stamp.isoformat()],
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()
    key = external or sha256(f"{stamp.isoformat()}|{digest}".encode()).hexdigest()
    return dict(
        platform=platform,
        message_key=("id:" if external else "hash:") + key,
        external_id=external,
        key_basis="visible_link" if external else "estimated_time_hash",
        published_at=stamp.isoformat(),
        time_precision="second",
        time_inferred=row.published_at is None,
        official_published_at=stamp.isoformat() if row.published_at else None,
        content_hash=digest,
        important=row.important_hint,
        importance_basis="display_hint",
        **fields,
    )
