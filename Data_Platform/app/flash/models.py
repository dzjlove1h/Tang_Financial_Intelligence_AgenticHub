"""Shared contracts for visible timeline entries and restart-safe worker settings."""

from datetime import UTC, datetime, timedelta, timezone
from hashlib import sha256
from json import dumps
from typing import Literal, get_args
from urllib.parse import urlsplit

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

from .routing import EQN, NativeCategory, route

FlashPlatform = Literal["cls", "jin10", "eqn"]
PLATFORMS = get_args(FlashPlatform)
SHANGHAI = timezone(timedelta(hours=8))


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    collector_enabled: bool = True
    mode: Literal["public_dom", "public_rest"] = "public_dom"
    poll_seconds: int = Field(10, ge=5, le=60)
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
    jin10_categories: StrictBool = True
    category_interval_seconds: int = Field(180, ge=120, le=3600)

    @model_validator(mode="after")
    def bounds(self) -> "Options":
        """Reject incompatible retention and retry bounds."""
        if self.raw_days > self.retention_days or self.retry_seconds > self.max_backoff_seconds:
            raise ValueError("Invalid retention or retry range")
        return self


def options_for(platform: FlashPlatform, values: dict) -> Options:
    """Validate persisted settings against the source. Raise ValueError on mode mismatch."""
    rest = platform == "eqn"
    mode = "public_rest" if rest else "public_dom"
    options = Options.model_validate({"mode": mode, **values})
    incompatible = (
        {"poll_ms", "jin10_categories", "category_interval_seconds", "connect_seconds"}
        if rest
        else {"poll_seconds"}
    )
    if options.mode != mode or incompatible.intersection(values):
        raise ValueError("incompatible_transport")
    return options


class Entry(BaseModel):
    """Whitelisted, rendered fields. Missing time source or identity is never invented."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    clock: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$")
    title: str | None = Field(None, max_length=500)
    body: str = Field(min_length=1, max_length=16000)
    important_hint: StrictBool
    link: str | None = Field(None, max_length=300)
    category: str | None = Field(None, max_length=100)
    native_categories: list[NativeCategory] = Field(default_factory=list, max_length=64)
    card_id: str | None = Field(None, pattern=r"^[0-9]{1,32}$")
    source_no: str | None = Field(None, pattern=r"^[1-9][0-9]{0,31}$")
    channels: list[str] | None = Field(None, min_length=1, max_length=3)
    link_issue: Literal["missing_permalink", "invalid_permalink"] | None = None
    display_day: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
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
    if row.card_id:
        if platform != "jin10" or (external and row.card_id != external):
            raise ValueError("invalid_card_id")
        external = row.card_id
    if platform == "eqn":
        if (
            not row.source_no
            or (external and row.source_no != external)
            or not row.published_at
            or row.important_hint
            or not row.channels
            or not set(row.channels) <= EQN.keys()
            or {EQN[k][0] for k in row.channels} != {t.name for t in row.native_categories}
        ):
            raise ValueError("invalid_eqn_entry")
        external = row.source_no
    elif row.source_no or row.channels or row.link_issue:
        raise ValueError("invalid_rest_fields")
    date = observed.astimezone(SHANGHAI)
    inferred = datetime.fromisoformat(f"{row.display_day or date.date()}T{row.clock}+08:00")
    if not row.display_day and inferred > date + timedelta(hours=6):
        inferred -= timedelta(days=1)
    elif not row.display_day and timedelta(seconds=0) <= (
        inferred + timedelta(days=1) - date
    ) <= timedelta(seconds=2):
        # The first midnight card can render just before local midnight.
        inferred += timedelta(days=1)
    stamp = (row.published_at or inferred).astimezone(UTC)
    fields = row.model_dump(
        mode="json",
        exclude={
            "published_at",
            "clock",
            "display_day",
            "card_id",
            "native_categories",
            "source_no",
            "channels",
            "link_issue",
        },
    )
    digest = sha256(
        dumps(
            [fields, row.clock, row.published_at and stamp.isoformat()],
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()
    key = external or sha256(f"{stamp.isoformat()}|{digest}".encode()).hexdigest()
    native = sorted(set(row.native_categories), key=lambda t: (t.id or "", t.name))
    if native and (not external or any((t.id is not None) != (platform == "cls") for t in native)):
        raise ValueError("invalid_native_category")
    categories = route(platform, native) if native else ([row.category] if row.category else [])
    if native or row.card_id:
        fields["base_hash"] = digest
        fields["native_categories"] = [t.model_dump() for t in native]
        fields["categories"] = categories
        fields["category"] = categories[0] if categories else None
        digest = sha256(
            dumps(
                [digest, external, fields["native_categories"], categories], ensure_ascii=False
            ).encode()
        ).hexdigest()
    return dict(
        platform=platform,
        message_key=("id:" if external else "hash:") + key,
        external_id=external,
        key_basis="source_id"
        if platform == "eqn"
        else "visible_link"
        if row.link
        else "visible_card"
        if external
        else "estimated_time_hash",
        published_at=stamp.isoformat(),
        time_precision="millisecond" if platform == "eqn" else "second",
        time_inferred=row.published_at is None,
        official_published_at=stamp.isoformat() if row.published_at else None,
        content_hash=digest,
        important=row.important_hint,
        importance_basis="not_provided" if platform == "eqn" else "display_hint",
        **fields,
    )
