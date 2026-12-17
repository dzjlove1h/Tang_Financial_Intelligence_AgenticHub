"""Staggered REST reads. The worker owns the DB lease and acknowledges each durable page."""

import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from hashlib import sha256

from .eqn import Page, PollError, RequestPage, fetch
from .models import Options, utc
from .routing import EQN

PAGE_BUDGET = 24


def _stamp(row):
    return datetime.fromisoformat(row["published_at"])


def _next(cursor, seen):
    if not cursor:
        return None
    digest = sha256(cursor.encode()).hexdigest()
    if digest in seen:
        raise PollError("eqn_cursor_loop")
    seen.append(digest)
    if len(seen) > PAGE_BUDGET:
        raise PollError("eqn_page_budget")
    return cursor


def _checkpoint_time(value):
    return (datetime.fromisoformat(value) - utc()).total_seconds() if value else 0


class EqnFeed:
    """One HTTP request in flight. No database calls run on the networking thread."""

    def __init__(self, options: Options, checkpoint: dict | None):
        self.options = options
        self.state = checkpoint or {
            "since": (utc() - timedelta(days=1)).isoformat(),
            "channels": {},
        }
        self.since = datetime.fromisoformat(self.state["since"])
        self.channels = self.state["channels"]
        self.tags = {}
        self.first = set(EQN)
        now = time.monotonic()
        self.due = {}
        for idx, key in enumerate(EQN):
            slot = self.channels.setdefault(key, {})
            self.due[key] = now + max(
                idx * options.poll_seconds / len(EQN), _checkpoint_time(slot.get("next_retry_at"))
            )
        self.gate = now + max(0, _checkpoint_time(self.state.get("limited_until")))
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="eqn")
        self.pending = None
        self.job = None
        self.tasks = deque()
        self.seen = {}

    def close(self) -> None:
        """Discard unacknowledged reads. The next lease begins without conditional headers."""
        self.pool.shutdown(wait=False, cancel_futures=True)

    def submit(self, job: dict) -> None:
        """Queue a single management job. Live heads retain scheduling priority."""
        if self.job:
            raise ValueError("eqn_job_active")
        self.job = job
        self.tasks = deque(RequestPage(k, "manual") for k in EQN)
        self.seen = {k: [] for k in EQN}

    def _select(self, now):
        if now < self.gate:
            return None
        key = min(self.due, key=self.due.get)
        if self.due[key] <= now:
            self.due[key] = now + self.options.poll_seconds
            return RequestPage(key, etag=self.tags.get(key))
        for name, slot in self.channels.items():
            if slot.get("pending") and not slot.get("next_retry_at"):
                return RequestPage(name, "recovery", slot["pending"]["before"])
        if self.tasks:
            return self.tasks.popleft()
        return None

    def _failure(self, key, error):
        slot = self.channels[key]
        count = slot.get("failures", 0) + 1
        delay = max(
            error.delay,
            min(
                self.options.max_backoff_seconds,
                self.options.retry_seconds * 2 ** min(16, count - 1),
            ),
        )
        if error.reason in ("eqn_anchor_missing", "eqn_invalid_entry", "eqn_cursor_loop"):
            # A bad historical item must not reduce the cadence of new heads.
            delay = self.options.poll_seconds
        retry = utc() + timedelta(seconds=delay)
        slot.update(failures=count, last_error=error.reason, next_retry_at=retry.isoformat())
        self.due[key] = time.monotonic() + delay
        self.tags.pop(key, None)
        if error.reason == "eqn_http_429":
            self.state["limited_until"] = retry.isoformat()
            self.gate = self.due[key]

    def _combine(self, rows):
        # Some responses may list only the requested channel. Positive sightings of
        # the same number in a sibling head are evidence too, never the ticker or text.
        for row in rows:
            keys = [
                k
                for k in EQN
                if k in row["channels"] or row["source_no"] in self.channels[k].get("recent", ())
            ]
            if keys != row["channels"]:
                row = dict(
                    row, channels=keys, native_categories=[{"name": EQN[k][0]} for k in keys]
                )
            yield row

    def _manual(self, request, page, save):
        start, end = self.job["start_time"], self.job["end_time"]
        rows = [
            r
            for r in page.entries
            if r and ((start <= _stamp(r) < end) if start else _stamp(r) >= self.since)
        ]
        if rows:
            save(page, list(self._combine(rows)), self.job["id"], True)
        if not all(page.entries):
            raise PollError("eqn_invalid_entry")
        if start and not any(_stamp(row) < start for row in page.entries):
            cursor = _next(page.cursor, self.seen[request.channel])
            if cursor:
                self.tasks.append(RequestPage(request.channel, "manual", cursor))
            elif not page.entries or min(_stamp(r) for r in page.entries) > start:
                raise PollError("eqn_coverage_unverified")

    def _apply(self, request, page, save):
        key = request.channel
        slot = self.channels[key]
        if page.status == 304:
            if not request.etag or not slot.get("initialized"):
                raise PollError("eqn_no_baseline")
            return
        rows = [r for r in page.entries if r]
        floor = max(self.since, page.received - timedelta(days=self.options.retention_days))
        selected = [r for r in rows if _stamp(r) >= floor]
        recovering = request.kind == "recovery"
        if selected:
            baseline = recovering or key in self.first or bool(slot.get("failures"))
            if save(page, list(self._combine(selected)), None, baseline):
                slot["last_stored_at"] = utc().isoformat()
        if len(rows) != len(page.entries):
            raise PollError("eqn_invalid_entry")
        pending = slot.get("pending")
        if pending and not recovering:
            # Keep consuming live data while an older gap is being repaired.
            return
        if not pending:
            if not rows and not page.cursor:
                slot["initialized"] = True
                self.tags[key] = page.etag
                self.first.discard(key)
                return
            newest = max(selected, key=_stamp) if selected else None
            pending = {
                "anchor": slot.get("latest_id"),
                "target": slot.get("published_at", floor.isoformat()),
                "head": newest and newest["source_no"],
                "time": newest and newest["published_at"],
                "recent": [r["source_no"] for r in selected],
                "seen": [],
            }
        anchor = pending["anchor"]
        target = max(datetime.fromisoformat(pending["target"]), floor)
        crossed = any(_stamp(r) < target for r in rows)
        found = any(r["source_no"] == anchor for r in rows)
        if not found and not crossed and page.cursor:
            try:
                pending["before"] = _next(page.cursor, pending["seen"])
            except PollError as error:
                if error.reason == "eqn_page_budget":
                    pending.update(before=page.cursor, seen=[])
                    slot["pending"] = pending
                else:
                    slot.pop("pending", None)
                slot["gap"] = {"from": pending["target"], "reason": error.reason}
                raise
            slot["pending"] = pending
            self.tags.pop(key, None)
            return
        if anchor and not found and datetime.fromisoformat(pending["target"]) >= floor:
            slot.pop("pending", None)
            slot["gap"] = {"from": pending["target"], "reason": "eqn_anchor_missing"}
            raise PollError("eqn_anchor_missing")
        if pending["head"] and datetime.fromisoformat(pending["time"]) >= target:
            slot.update(
                latest_id=pending["head"], published_at=pending["time"], recent=pending["recent"]
            )
        slot.pop("pending", None)
        slot.pop("gap", None)
        slot["initialized"] = True
        self.first.discard(key)
        # Only a fully reconciled head may validate a later 304.
        if not recovering:
            self.tags[key] = page.etag

    def receive(self, save) -> tuple[str, dict | None, str | None] | None:
        """Save valid rows before advancing. Propagate disk and DB failures to the lease owner."""
        if not self.pending:
            now = time.monotonic()
            request = self._select(now)
            if not request:
                return None
            self.gate = now + 0.6
            self.state.pop("limited_until", None)
            self.pending = (request, self.pool.submit(fetch, request, self.options.timeout_seconds))
        request, future = self.pending
        if not wait((future,), timeout=0.15).done:
            return None
        self.pending = None
        key = request.channel
        slot = self.channels[key]
        manual = request.kind == "manual"
        reason = None
        try:
            page: Page = future.result()
            if manual:
                self._manual(request, page, save)
            else:
                self._apply(request, page, save)
                slot.update(
                    last_success_at=page.received.isoformat(),
                    failures=0,
                    last_error=None,
                    next_retry_at=None,
                    http_status=page.status,
                )
                counter = "not_modified" if page.status == 304 else "responses"
                slot[counter] = slot.get(counter, 0) + 1
        except PollError as exc:
            reason = exc.reason
            if not manual or reason == "eqn_http_429":
                self._failure(key, exc)
            if manual:
                self.tasks.clear()
        if not manual:
            slot["last_check_at"] = utc().isoformat()
            slot["checks"] = slot.get("checks", 0) + 1
        finished = None
        if manual and not self.tasks:
            finished, self.job = self.job, None
        return key, finished, reason
