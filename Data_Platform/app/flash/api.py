"""Read immutable versions and replay the same committed events over JSON or SSE."""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Annotated, Literal
from uuid import UUID

import psycopg2
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from ..auth import CurrentActor, bearer, current_actor
from ..db import database
from .models import FlashPlatform, utc
from .routing import EQN, NativeCategory
from .statistics import statistics
from .wakeup import wakeups

router = APIRouter(prefix="/v1/flash-news", tags=["flash news"])
Cursor = Annotated[int, Field(ge=0, le=9223372036854775807)]
Limit = Annotated[int, Query(ge=1, le=200)]
JOIN = """ FROM data.flash_news n JOIN data.flash_versions v ON n.id=v.news_id """
CURRENT = JOIN + " AND n.version=v.version "
TIMING = """v.dom_seen_at,v.received_at,v.parsed_at,v.validation_ms,v.written_at,v.committed_at,
            v.write_ms,v.first_sent_at,v.compensated,
            extract(epoch FROM v.parsed_at-v.received_at)*1000 AS parse_ms,
            extract(epoch FROM v.committed_at-v.received_at)*1000 AS ingest_ms,
            extract(epoch FROM v.first_sent_at-v.committed_at)*1000 AS push_ms,
            extract(epoch FROM v.received_at-(v.snapshot->>'official_published_at')::timestamptz)*1000 AS source_ms,
            extract(epoch FROM v.committed_at-(v.snapshot->>'official_published_at')::timestamptz)*1000 AS total_ingest_ms,
            extract(epoch FROM v.first_sent_at-(v.snapshot->>'official_published_at')::timestamptz)*1000 AS total_push_ms"""


class News(BaseModel):
    id: UUID
    platform: FlashPlatform
    message_key: str
    external_id: str | None
    key_basis: str
    version: int
    published_at: AwareDatetime
    time_precision: str
    time_inferred: bool
    official_published_at: AwareDatetime | None
    source_updated_at: AwareDatetime | None
    first_received_at: AwareDatetime
    created_at: AwareDatetime
    updated_at: AwareDatetime
    title: str | None
    body: str
    category: str | None
    categories: list[str] = Field(default_factory=list)
    native_categories: list[NativeCategory] = Field(default_factory=list)
    important: bool
    important_hint: bool
    importance_basis: str
    link: str | None
    status: Literal["active", "withdrawn"]
    content_hash: str

    @model_validator(mode="after")
    def legacy_category(self) -> "News":
        """Expose existing single-category snapshots without rewriting prior events."""
        if self.category and not self.categories:
            self.categories = [self.category]
        return self


class Page(BaseModel):
    items: list[News]
    next_cursor: UUID | None
    event_cursor: int


class Revision(BaseModel):
    event_id: int
    event_type: str
    snapshot: News
    dom_seen_at: AwareDatetime | None
    received_at: AwareDatetime
    parsed_at: AwareDatetime
    validation_ms: float
    written_at: AwareDatetime
    committed_at: AwareDatetime | None
    write_ms: float | None
    first_sent_at: AwareDatetime | None
    compensated: bool
    parse_ms: float
    ingest_ms: float | None
    push_ms: float | None
    source_ms: float | None
    total_ingest_ms: float | None
    total_push_ms: float | None


class Versions(BaseModel):
    items: list[Revision]
    next_cursor: int | None


class Change(BaseModel):
    event_id: int
    type: Literal["created", "updated", "withdrawn", "removed"]
    id: UUID
    version: int
    platform: FlashPlatform
    occurred_at: AwareDatetime
    compensated: bool
    item: News | None


class Changes(BaseModel):
    items: list[Change]
    cursor: int
    has_more: bool


class Filters(BaseModel):
    platform: FlashPlatform | None = None
    important_only: bool = False
    keyword: str = Field("", max_length=160)
    category: str | None = Field(None, max_length=100)
    start_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None
    cursor: UUID | None = None
    limit: int = Field(30, ge=1, le=200)

    @model_validator(mode="after")
    def check_times(self) -> "Filters":
        """Require a half-open ordered window."""
        if self.start_time and self.end_time and self.start_time >= self.end_time:
            raise ValueError("start_time must precede end_time")
        return self


def _visible(platform, important=False, category=None):
    dedicated = platform == "eqn"
    if (dedicated and important) or (
        category is not None and dedicated != (category in {v for _, v in EQN.values()})
    ):
        raise HTTPException(422, "Incompatible flash channel or category")
    return [platform] if platform else ["cls", "jin10"]


def _bounds(db, org, visible, after=None):
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    db.execute(
        """SELECT coalesce(max(event_floor) FILTER(WHERE platform=ANY(%s)),0) AS floor,
                  coalesce(max(event_floor),0) AS watermark FROM data.flash_sources WHERE org_id=%s""",
        (visible, org),
    )
    floor, watermark = db.fetchone().values()
    db.execute(
        """SELECT v.event_id FROM data.flash_versions v JOIN data.flash_news n ON n.id=v.news_id
                  WHERE n.org_id=%s ORDER BY v.event_id DESC LIMIT 1""",
        (org,),
    )
    high = max(watermark, (db.fetchone() or {}).get("event_id", 0))
    if after is not None and after < floor:
        raise HTTPException(410, "Events expired. Reload the latest list")
    if after is not None and after > high:
        raise HTTPException(422, "Unknown event cursor")
    return high


@router.get("", response_model=Page)
def latest(actor: CurrentActor, filters: Annotated[Filters, Query()]) -> dict:
    """Latest active items and replay position from one PostgreSQL snapshot."""
    f = filters
    visible = _visible(f.platform, f.important_only, f.category)
    with database() as db:
        high = _bounds(db, actor.org_id, visible)
        terms = ["n.org_id=%s", "n.status='active'", "n.platform=ANY(%s)"]
        args = [actor.org_id, visible]
        if f.cursor:
            db.execute(
                "SELECT published_at,platform FROM data.flash_news WHERE org_id=%s AND id=%s",
                (actor.org_id, str(f.cursor)),
            )
            anchor = db.fetchone()
            if not anchor or anchor["platform"] not in visible:
                raise HTTPException(422, "Unknown list cursor")
            terms.append("(n.published_at,n.id)<(%s,%s::uuid)")
            args.extend([anchor["published_at"], str(f.cursor)])
        for key, value in (
            ("n.published_at>=%s", f.start_time),
            ("n.published_at<%s", f.end_time),
        ):
            if value is not None:
                terms.append(key)
                args.append(value)
        if f.category is not None:
            terms.append("(n.category=%s OR v.snapshot->'categories' ? %s)")
            args.extend([f.category, f.category])
        if f.important_only:
            terms.append("n.important")
        if f.keyword:
            terms.append(
                "position(lower(%s) in lower(concat_ws(' ',v.snapshot->>'title',v.snapshot->>'body')))>0"
            )
            args.append(f.keyword)
        db.execute(
            "SELECT v.snapshot"
            + CURRENT
            + " WHERE "
            + " AND ".join(terms)
            + " ORDER BY n.published_at DESC,n.id DESC LIMIT %s",
            (*args, f.limit + 1),
        )
        rows = [row["snapshot"] for row in db.fetchall()]
    return {
        "items": rows[: f.limit],
        "next_cursor": rows[f.limit - 1]["id"] if len(rows) > f.limit else None,
        "event_cursor": high,
    }


def _changes(org, platform, important, after, limit, category=None):
    visible = _visible(platform, important, category)
    with database() as db:
        high = _bounds(db, org, visible, after)
        if after is None or high == after:
            return {"items": [], "has_more": False, "cursor": high}
        previous = ""
        predicate = " AND (NOT %s OR v.previous_important OR (v.snapshot->>'important')::boolean)"
        params = [important]
        if category is not None:
            # Test the two versions separately. A former member needs a removal, but
            # a label from one version cannot be combined with the other version's hot flag.
            previous = (
                " LEFT JOIN data.flash_versions p ON p.news_id=v.news_id AND p.version=v.version-1 "
            )
            predicate = """ AND (
              ((v.snapshot->>'category'=%s OR v.snapshot->'categories' ? %s)
                 AND (NOT %s OR (v.snapshot->>'important')::boolean))
              OR ((p.snapshot->>'category'=%s OR p.snapshot->'categories' ? %s)
                 AND (NOT %s OR v.previous_important) AND p.snapshot->>'status'='active'))"""
            params = [category, category, important] * 2
        db.execute(
            """SELECT v.event_id,v.event_type AS type,n.id,v.version,n.platform,
                   v.written_at AS occurred_at,v.compensated,v.snapshot AS item"""
            + JOIN
            + previous
            + " WHERE n.org_id=%s AND v.event_id>%s AND n.platform=ANY(%s)"
            + predicate
            + " ORDER BY v.event_id LIMIT %s",
            (org, after, visible, *params, limit + 1),
        )
        rows = db.fetchall()
    for row in rows:
        item = row["item"]
        if (important and not item["important"]) or (
            category is not None
            and category != item.get("category")
            and category not in item.get("categories", [])
        ):
            if row["type"] != "withdrawn":
                row["type"] = "removed"
            row["item"] = None
    more = len(rows) > limit
    return {
        "items": rows[:limit],
        "has_more": more,
        "cursor": rows[limit - 1]["event_id"] if more else high,
    }


@router.get("/changes", response_model=Changes)
def changes(
    actor: CurrentActor,
    after: Cursor,
    platform: FlashPlatform | None = None,
    important_only: bool = False,
    limit: Limit = 50,
    category: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
) -> dict:
    """Replay committed snapshots strictly after a cursor, including importance demotions."""
    return _changes(actor.org_id, platform, important_only, after, limit, category)


def _mark_sent(events):
    with database() as db:
        db.execute(
            """UPDATE data.flash_versions v SET first_sent_at=e.sent
            FROM unnest(%s::bigint[],%s::timestamptz[]) e(id,sent)
            WHERE v.event_id=e.id AND (v.first_sent_at IS NULL OR v.first_sent_at>e.sent)""",
            ([row[0] for row in events], [row[1] for row in events]),
        )


@router.get(
    "/stream",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}},
        410: {"description": "Replay expired, reload the list"},
    },
)
async def stream(
    request: Request,
    actor: CurrentActor,
    after: Cursor | None = None,
    platform: FlashPlatform | None = None,
    important_only: bool = False,
    last_event_id: Annotated[
        int | None, Header(alias="Last-Event-ID", ge=0, le=9223372036854775807)
    ] = None,
    category: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
) -> StreamingResponse:
    """Resume by Last-Event-ID, then after. No cursor means tail only."""
    selected = last_event_id if last_event_id is not None else after

    async def read(cursor):
        return await run_in_threadpool(
            _changes, actor.org_id, platform, important_only, cursor, 50, category
        )

    first = await read(selected)

    async def frames() -> AsyncIterator[str]:
        async with wakeups.subscribe() as event:
            try:
                async for frame in deliver(event):
                    yield frame
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                # Headers have already been sent. Reconnect from Last-Event-ID.
                yield "retry: 3000\n\n"

    async def deliver(event: asyncio.Event) -> AsyncIterator[str]:
        page = first
        beat = time.monotonic()
        yield "retry: 3000\n: connected\n\n"
        while True:
            sent = []
            for item in page["items"]:
                if await request.is_disconnected():
                    return
                data = Change.model_validate(item).model_dump_json()
                yield f"id: {item['event_id']}\nevent: {item['type']}\ndata: {data}\n\n"
                sent.append((item["event_id"], utc()))
            if sent:
                await run_in_threadpool(_mark_sent, sent)
            if time.monotonic() - beat >= 10:
                if getattr(request.state, "actor_kind", None) == "legacy":
                    try:
                        owner = await run_in_threadpool(
                            current_actor, await bearer(request), request
                        )
                    except HTTPException:
                        return
                    if owner != actor:
                        return
                yield ": heartbeat\n\n"
                beat = time.monotonic()
            if not page["has_more"]:
                try:
                    await asyncio.wait_for(event.wait(), timeout=0.5)
                except TimeoutError:
                    pass
                event.clear()
            if await request.is_disconnected():
                return
            try:
                page = await read(page["cursor"])
            except HTTPException:
                yield 'event: reset\ndata: {"reason":"reload"}\n\n'
                return

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@router.get("/stats")
def stats(
    actor: CurrentActor,
    platform: FlashPlatform | None = None,
    start_time: AwareDatetime | None = None,
    end_time: AwareDatetime | None = None,
) -> dict:
    """Counts, delay percentiles, errors and time buckets for the current organization."""
    return statistics(actor, platform, start_time, end_time)


@router.get("/{news_id}", response_model=News)
def detail(news_id: UUID, actor: CurrentActor) -> dict:
    """Return the latest snapshot, including an explicit withdrawal if present."""
    with database() as db:
        db.execute(
            "SELECT v.snapshot" + CURRENT + " WHERE n.id=%s AND n.org_id=%s",
            (str(news_id), actor.org_id),
        )
        row = db.fetchone()
    if not row:
        raise HTTPException(404, "Flash news not found")
    return row["snapshot"]


@router.get("/{news_id}/versions", response_model=Versions)
def versions(
    news_id: UUID,
    actor: CurrentActor,
    cursor: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    limit: Limit = 50,
) -> dict:
    """Read immutable versions newest first, with measured timings where available."""
    with database() as db:
        db.execute(
            "SELECT 1 FROM data.flash_news WHERE org_id=%s AND id=%s", (actor.org_id, str(news_id))
        )
        if not db.fetchone():
            raise HTTPException(404, "Flash news not found")
        db.execute(
            "SELECT v.event_id,v.event_type,v.snapshot,"
            + TIMING
            + JOIN
            + """ WHERE n.org_id=%s AND n.id=%s AND (%s::int IS NULL OR v.version<%s)
                   ORDER BY v.version DESC LIMIT %s""",
            (actor.org_id, str(news_id), cursor, cursor, limit + 1),
        )
        rows = db.fetchall()
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["snapshot"]["version"] if len(rows) > limit else None,
    }
