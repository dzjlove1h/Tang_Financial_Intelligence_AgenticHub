"""One Windows desktop producer and bounded asynchronous first-party WeChat consumers."""

import json
import os
import subprocess
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime
from uuid import UUID

from scripts.collect_weixinmp import _latest
from scripts.wechat_reading_export import reading_export
from scripts.wechat_runtime import ROOT, compose_command, v1_python
from scripts.weixinmp_adapter import can_retain_text

PRINT_LOCK = threading.Lock()
PERMANENT = {
    "active_followed_wechat_source_required",
    "wechat_body_and_raw_storage_policies_required",
    "weixinmp_login_required",
    "weixinmp_version_unsupported",
    "weixinmp_account_ambiguous",
    "weixinmp_account_not_found",
    "weixinmp_no_exact_account",
    "weixinmp_search_limited",
    "weixinmp_link_runtime_unavailable",
    "invalid_account_id",
    "weixinmp_verification_required",
    "verification_required",
    "withdrawn_article",
    "article_identity_mismatch",
    "article_title_mismatch",
    "article_publication_mismatch",
    "ambiguous_article_identity",
    "account_id_mismatch",
    "article_publisher_mismatch",
    "wechat_lease_or_policy_lost",
    "account_mismatch",
    "weixinmp_article_identity_mismatch",
    "weixinmp_latest_unconfirmed",
    "response_too_large",
    "invalid_wechat_data",
}


def _event(event: str, **data) -> None:
    with PRINT_LOCK:
        print(
            json.dumps(
                dict(
                    at=datetime.now().astimezone().isoformat(timespec="milliseconds"),
                    event=event,
                    **data,
                ),
                ensure_ascii=True,
            ),
            flush=True,
        )


def _ms(t: int) -> int:
    return (time.perf_counter_ns() - t) // 1_000_000


class Store:
    """Keep database helpers warm over private stdin/stdout. No API port is published."""

    def __enter__(self):
        self.lock = threading.Lock()
        self.writes = threading.Lock()
        self.seq = 0
        self.responses = {}
        self.process = subprocess.Popen(
            [
                *compose_command(reader=True),
                "api",
                "python",
                "-u",
                "-m",
                "scripts.wechat_link_store",
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.reader = threading.Thread(target=self._listen, daemon=True)
        self.reader.start()
        return self

    def _listen(self) -> None:
        try:
            for line in self.process.stdout:
                seq, result = json.loads(line)
                with self.lock:
                    reply = self.responses.get(seq)
                    if reply:
                        reply.set_result(result)
        finally:
            with self.lock:
                for reply in self.responses.values():
                    if not reply.done():
                        reply.set_exception(RuntimeError("wechat_store_closed"))

    def call(self, op: str, **params) -> dict:
        """Send one private request and await its matching reply or a bounded timeout."""
        with self.lock:
            self.seq += 1
            seq = self.seq
            result = self.responses[seq] = Future()
        try:
            data = json.dumps(dict(op=op, seq=seq, **params), ensure_ascii=False).encode()
            with self.writes:
                self.process.stdin.write(data + b"\n")
                self.process.stdin.flush()
            reply = result.result(timeout=600 if op == "archive" else 90)
            if reply.get("error"):
                raise RuntimeError(reply["error"])
            return reply
        finally:
            with self.lock:
                self.responses.pop(seq, None)

    def __exit__(self, *exc):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(timeout=3)
        self.process.stdout.close()


class Attempt:
    """Track one queue lease from discovery or resume through the idempotent receipt."""

    def __init__(self, store: Store, job: dict, claim_ms: int):
        self.store = store
        self.job = job
        self.labels = dict(job=job["id"], source=job["source_id"], attempt=job["attempt"])
        self.started = time.perf_counter_ns()
        self.metrics = dict(claim_ms=claim_ms)
        self.phase = job["phase"]
        self.stages = {}
        _event("claim", **self.labels, phase=self.phase, claim_ms=claim_ms)

    @contextmanager
    def timed(self, stage: str, metric: str):
        self.phase = stage
        t = time.perf_counter_ns()
        try:
            yield
        finally:
            elapsed = _ms(t)
            self.metrics[metric] = elapsed
            self.stages[stage] = self.stages.get(stage, 0) + elapsed

    def discover(self) -> None:
        """Return only after the canonical link is durable and the desktop is released."""
        with self.timed("discovery", "describe_ms"):
            source = self.store.call("describe", job=self.job)
        with self.timed("discovery", "desktop_ms"):
            legacy = os.environ.get("DP_WECHAT_LINK_ONLY") == "1"
            data = _latest(
                source["account"],
                "",
                no_mouse=True,
                link_only=legacy,
                rendered=not legacy,
                timings=self.metrics,
            )
            link = json.loads(data)
            if not legacy and "rendered" not in link:
                raise RuntimeError("weixinmp_body_not_rendered")
        _event("released", **self.labels, desktop_ms=self.metrics["desktop_ms"])
        with self.timed("discovery", "handoff_ms"):
            self.store.call("handoff", job=self.job, link=link)
        self.phase = "detail"
        _event("handoff", **self.labels, ms=_ms(self.started))

    def _detail(self, state: dict, cache: dict) -> None:
        key = self.job["id"]
        try:
            if key not in cache:
                with self.timed("detail", "fetch_ms"):
                    doc = reading_export(state["link"], classify_verification=True)
                    if doc.get("readingError"):
                        raise RuntimeError(doc["readingError"])
                    cache[key] = doc["readingPage"]
            with self.timed("detail", "parse_ms"):
                self.store.call("detail", job=self.job, page=cache[key])
        except RuntimeError as exc:
            reason = str(exc)
            if can_retain_text(reason, True):
                # An incomplete response is not reusable on the next HTTP attempt.
                cache.pop(key, None)
            if not state.get("has_text") or not can_retain_text(
                reason, state.get("last_attempt", False)
            ):
                raise
            with self.timed("detail", "retain_ms"):
                self.store.call("retain_text", job=self.job, reason=reason)
        cache.pop(key, None)

    def consume(self, cache: dict) -> None:
        """Never call the desktop here, even after a timeout or unresolved article."""
        try:
            with self.timed(self.phase if self.phase != "done" else "ingestion", "check_ms"):
                state = self.store.call("precheck", job=self.job)
            phase = state["phase"]
            if phase == "detail":
                self._detail(state, cache)
                phase = "ingestion"
            if phase == "ingestion":
                with self.timed("ingestion", "ingest_ms"):
                    self.store.call("ingestion", job=self.job)
                phase = "archive"
            if phase == "archive":
                with self.timed("archive", "archive_ms"):
                    state = self.store.call("archive", job=self.job)
                    if state["failures"]:
                        raise RuntimeError("wechat_archive_failed")
            quality = state["quality"]
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError, KeyError) as exc:
            self.finish(error=exc, cache=cache)
        else:
            self.finish(quality=quality, cache=cache)

    def finish(
        self,
        *,
        error: Exception | None = None,
        quality: dict | None = None,
        cache: dict | None = None,
    ) -> None:
        """Record the exact failing step and retry only an unconfirmed receipt."""
        errors = []
        if error:
            reason = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            if not reason.isascii() or not reason.isidentifier() or len(reason) > 64:
                reason = "wechat_worker_error"
            errors.append(dict(stage=self.phase, reason=reason, retryable=reason not in PERMANENT))
        payload = dict(
            job_id=self.job["id"],
            attempt=self.job["attempt"],
            collector_type="weixinmp_v1",
            errors=errors,
            execution_ms=_ms(self.started),
            stage_durations_ms=self.stages,
            quality=quality,
        )
        start = time.perf_counter_ns()
        for n in range(3):
            try:
                receipt = self.store.call("complete", payload=payload)
                break
            except (TimeoutError, RuntimeError, OSError):
                if n == 2:
                    raise
                time.sleep(1 + n)
        if cache is not None and receipt["status"] != "retrying":
            cache.pop(self.job["id"], None)
        _event(
            "complete",
            **self.labels,
            **receipt,
            ms=payload["execution_ms"],
            metrics=self.metrics,
            stages=self.stages,
            ack_ms=_ms(start),
            errors=errors,
            quality={k: v for k, v in (quality or {}).items() if k != "external_content_id"},
        )


def run(ids: list[str] | None, *, once: bool = False) -> None:
    """Run explicit manual jobs or the V1 queue. A scoped run never dispatches schedules."""
    if ids == []:
        raise ValueError("empty_wechat_scope")
    keys = list(dict.fromkeys(str(UUID(k)) for k in ids)) if ids else None
    limit = int(os.environ.get("DP_WECHAT_LINK_WORKERS", "3"))
    if not 1 <= limit <= 6:
        raise ValueError("DP_WECHAT_LINK_WORKERS must be between 1 and 6")
    start = time.perf_counter_ns()
    if not v1_python():
        raise RuntimeError("weixinmp_link_runtime_unavailable")
    cache = {}
    active = set()
    with Store() as store, ThreadPoolExecutor(max_workers=limit) as pool:
        store.call("ready")
        _event("ready", ms=_ms(start))
        while True:
            if len(active) >= limit:
                wait(active, return_when=FIRST_COMPLETED)
            for task in list(active):
                if task.done():
                    active.remove(task)
                    task.result()
            t = time.perf_counter_ns()
            response = store.call("claim", ids=keys)
            job = response.get("job")
            if not job:
                if once or response.get("finished"):
                    break
                delay = max(0.15, min(2.0, float(response.get("wait", 1))))
                if active:
                    wait(active, timeout=delay, return_when=FIRST_COMPLETED)
                else:
                    time.sleep(delay)
                continue
            if job["collector_type"] != "weixinmp_v1" or (keys and job["id"] not in keys):
                raise RuntimeError("invalid_wechat_scope")
            attempt = Attempt(store, job, _ms(t))
            try:
                if job["phase"] == "discovery":
                    attempt.discover()
            except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
                attempt.finish(error=exc)
            else:
                active.add(pool.submit(attempt.consume, cache))
            if once:
                break
        for task in active:
            task.result()
        _event("drained", wall_ms=_ms(start))
