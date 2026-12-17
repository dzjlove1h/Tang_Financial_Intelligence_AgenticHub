"""Run one supervised timeline per platform. No FastAPI lifecycle hooks."""

import argparse
import json
import logging
import os
import signal
import time
from contextlib import closing, suppress
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import psycopg2
from psycopg2.extras import Json, RealDictCursor

from .adapters import Reader, SourceError
from .capture import Capture
from .eqn_feed import EqnFeed
from .models import PLATFORMS, FlashPlatform, Options, options_for, utc
from .storage import expire, persist, record_error

LOG = logging.getLogger("flash")


def classify(error: Exception) -> SourceError:
    """Return only redacted error codes, never the browser or libpq error string."""
    if isinstance(error, SourceError):
        return error
    if isinstance(error, psycopg2.Error):
        return SourceError("database_write", True)
    if isinstance(error, TimeoutError) or type(error).__name__ == "TimeoutError":
        return SourceError("timeout", True)
    if isinstance(error, OSError):
        return SourceError("network_or_io", True)
    return SourceError("disconnected", True)


class Worker:
    """The same PostgreSQL session holds the lease and commits all worker writes."""

    def __init__(self, org: str, platform: FlashPlatform, root: Path, reader_type: type = Reader):
        self.org, self.platform, self.reader_type = str(UUID(org)), platform, reader_type
        self.scope = (self.org, platform)
        self.path = root / self.org / platform
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.stop = Event()
        self.options = Options()
        self.started = utc()
        self.conn = None
        self.run_id = None
        self.reader = None
        self.generation = None
        self.next_cleanup = self.next_beat = 0
        self.checkpoint = None

    def _control(self):
        with self.conn, self.conn.cursor() as db:
            db.execute(
                """SELECT f.*,s.enabled FROM data.flash_sources f JOIN data.collector_platform_settings s
                          USING(org_id,platform) WHERE org_id=%s AND platform=%s""",
                self.scope,
            )
            return db.fetchone()

    def _heartbeat(self, db, state):
        db.execute(
            """UPDATE data.flash_sources SET heartbeat_at=clock_timestamp(),
                   worker_started_at=%s,state=%s WHERE org_id=%s AND platform=%s""",
            (self.started, state, *self.scope),
        )
        self.next_beat = time.monotonic() + self.options.heartbeat_seconds

    def _end(self, status="succeeded"):
        if self.reader:
            if isinstance(self.reader, EqnFeed) and self.reader.job and not self.conn.closed:
                with self.conn, self.conn.cursor() as db:
                    db.execute(
                        "UPDATE data.flash_runs SET status='queued' WHERE id=%s AND status='running'",
                        (self.reader.job["id"],),
                    )
            with suppress(Exception):
                self.reader.close()
            self.reader = None
        if self.run_id:
            with self.conn, self.conn.cursor() as db:
                db.execute(
                    """UPDATE data.flash_runs SET finished_at=clock_timestamp(),status=%s
                         WHERE id=%s AND status='running'""",
                    (status, self.run_id),
                )
            self.run_id = None

    def _recover(self):
        with self.conn, self.conn.cursor() as db:
            db.execute(
                """UPDATE data.flash_runs SET status='failed',finished_at=clock_timestamp()
                WHERE org_id=%s AND platform=%s AND status='running' AND trigger='stream' RETURNING id""",
                self.scope,
            )
            for old in db.fetchall():
                record_error(db, old["id"], "worker", "worker_exit", retryable=True)
            db.execute(
                """UPDATE data.flash_runs SET status='queued'
                WHERE org_id=%s AND platform=%s AND status='running' AND trigger<>'stream'""",
                self.scope,
            )

    def _open(self, row):
        self.checkpoint = row["checkpoint"]
        self.generation = row["generation"]
        with self.conn, self.conn.cursor() as db:
            db.execute(
                """INSERT INTO data.flash_runs(org_id,platform,trigger,status,started_at,attempts)
                         VALUES (%s,%s,'stream','running',clock_timestamp(),%s) RETURNING id""",
                (*self.scope, row["failures"] + 1),
            )
            self.run_id = db.fetchone()["id"]
            self._heartbeat(db, "connecting")
        self._replay()
        self.checkpoint = self._control()["checkpoint"]
        if self.platform == "eqn":
            self.reader = EqnFeed(self.options, self.checkpoint)
        else:
            self.reader = Capture(
                self.reader_type(self.platform, self.options), self._spool, lambda: self.options
            )
            self.reader.open()
        with self.conn, self.conn.cursor() as db:
            db.execute(
                """UPDATE data.flash_sources SET connected_at=clock_timestamp()
                          WHERE org_id=%s AND platform=%s""",
                self.scope,
            )
        LOG.info("platform=%s run=%s connected", self.platform, self.run_id)

    def _spool(self, batch):
        batch["batch_id"] = str(uuid4())
        batch["page_size"] = (
            self.options.page_size if batch["baseline"] else self.options.batch_size
        )
        dest = self.path / f"{time.time_ns()}-{uuid4().hex}.json"
        temp = dest.with_suffix(".tmp")
        with temp.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(batch, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        temp.replace(dest)
        return dest

    def _pages(self, batch, run, compensated, window=None, advance=True):
        keys = set()
        stamps = []
        writes = 0
        size = batch.get(
            "page_size", self.options.page_size if compensated else self.options.batch_size
        )
        for pos in range(0, len(batch["entries"]), size):
            part = dict(batch, offset=pos, entries=batch["entries"][pos : pos + size])
            result = persist(
                self.conn,
                self.org,
                self.platform,
                run,
                part,
                self.options,
                compensated=compensated,
                window=window,
                advance=advance,
            )
            keys.update(result["keys"])
            stamps.extend(result["timestamps"])
            writes += result["inserted"] + result["updated"]
        return keys, stamps, writes

    def _replay(self):
        for path in sorted(self.path.glob("*.json")):
            try:
                batch = json.loads(path.read_text(encoding="utf-8"))
                self._pages(batch, self.run_id, True)
            except (KeyError, ValueError, TypeError):
                with self.conn, self.conn.cursor() as db:
                    record_error(db, self.run_id, "recovery", "spool_invalid", key=path.stem)
                path.rename(path.with_suffix(".quarantine"))
                continue
            path.unlink()

    def _save_eqn(self, page, entries, job, compensated):
        batch = dict(entries=entries, received_at=page.received.isoformat(), baseline=compensated)
        path = self._spool(batch)
        _, _, written = self._pages(batch, job or self.run_id, compensated, advance=False)
        path.unlink()
        return written

    def _drain_eqn(self):
        result = self.reader.receive(self._save_eqn)
        if not result:
            if not self.reader.pending:
                self.stop.wait(0.08)
            return
        key, finished, reason = result
        slot = self.reader.channels[key]
        stage = "eqn_" + key
        with self.conn, self.conn.cursor() as db:
            db.execute(
                """UPDATE data.flash_sources SET checkpoint=%s,failures=0,last_error=NULL,
                   next_retry_at=NULL WHERE org_id=%s AND platform=%s""",
                (Json(self.reader.state), *self.scope),
            )
            if slot.get("failures") and reason:
                db.execute(
                    """UPDATE data.flash_failures f SET reason=%s,retries=%s,next_retry_at=%s
                       FROM data.flash_runs r WHERE f.run_id=r.id AND r.org_id=%s AND r.platform=%s
                       AND f.stage=%s AND f.status='retrying'""",
                    (reason, slot["failures"] - 1, slot["next_retry_at"], *self.scope, stage),
                )
                if not db.rowcount:
                    record_error(
                        db,
                        self.run_id,
                        stage,
                        reason,
                        retryable=True,
                        retry_at=datetime.fromisoformat(slot["next_retry_at"]),
                    )
            elif not slot.get("failures"):
                db.execute(
                    """UPDATE data.flash_failures f SET status='recovered',resolved_at=clock_timestamp(),
                       next_retry_at=NULL FROM data.flash_runs r WHERE f.run_id=r.id AND r.org_id=%s
                       AND r.platform=%s AND f.stage IN (%s,'connection','worker','database')
                       AND f.status IN ('open','retrying')""",
                    (*self.scope, stage),
                )
            self._heartbeat(db, "running")
        if finished:
            self._finish_command(finished, reason)

    def _drain(self):
        if self.platform == "eqn":
            self._drain_eqn()
            return
        categories = self.reader.categories
        if categories and categories.error:
            with self.conn, self.conn.cursor() as db:
                record_error(db, self.run_id, "category", categories.error)
            categories.error = None
        captured = self.reader.receive(0.2)
        if captured:
            batch, path = captured
            queued = (utc().timestamp() * 1000) - batch["seen_ms"]
            recovering = bool(batch["baseline"] and self.checkpoint)
            keys, stamps, _ = self._pages(batch, self.run_id, recovering)
            elapsed = (utc().timestamp() * 1000) - batch["seen_ms"]
            if stamps and not batch["baseline"] and not batch.get("native_only"):
                # An old row can reappear or be edited. The displayed second is not T0.
                gap = batch["seen_ms"] - round(min(stamps).timestamp() * 1000)
                if gap > self.options.delay_alert_ms:
                    LOG.info(
                        "platform=%s stage=page max_display_gap_ms=%d entries=%d",
                        self.platform,
                        gap,
                        len(stamps),
                    )
            if elapsed > self.options.delay_alert_ms:
                LOG.warning(
                    "platform=%s run=%s stage=ingest dom_to_writer_ms=%.1f writer_ms=%.1f",
                    self.platform,
                    self.run_id,
                    queued,
                    elapsed - queued,
                )
            if recovering and self.checkpoint["message_key"] not in keys:
                with self.conn, self.conn.cursor() as db:
                    record_error(
                        db,
                        self.run_id,
                        "recovery",
                        "no_checkpoint_overlap",
                        retryable=True,
                        start=min(
                            datetime.fromisoformat(self.checkpoint["published_at"]),
                            utc() - timedelta(seconds=1),
                        ),
                        end=utc(),
                    )
            path.unlink()
            if keys:
                with self.conn, self.conn.cursor() as db:
                    db.execute(
                        """UPDATE data.flash_sources SET failures=0,last_error=NULL,next_retry_at=NULL
                        WHERE org_id=%s AND platform=%s""",
                        self.scope,
                    )
                    db.execute(
                        """UPDATE data.flash_failures f SET status='recovered',resolved_at=clock_timestamp()
                        FROM data.flash_runs r WHERE r.id=f.run_id AND r.org_id=%s AND r.platform=%s
                        AND f.stage IN ('connection','worker','database') AND f.status IN ('open','retrying')""",
                        self.scope,
                    )
                    self._heartbeat(db, "running")

    def _command(self):
        if self.platform == "eqn" and self.reader.job:
            return
        with self.conn, self.conn.cursor() as db:
            db.execute(
                """UPDATE data.flash_runs SET status='running',started_at=clock_timestamp(),attempts=attempts+1
               WHERE id=(SELECT id FROM data.flash_runs WHERE org_id=%s AND platform=%s
                 AND status IN ('queued','retrying') AND trigger<>'stream' ORDER BY created_at LIMIT 1 FOR UPDATE)
               RETURNING *""",
                self.scope,
            )
            job = db.fetchone()
        if not job:
            return
        if self.platform == "eqn":
            self.reader.submit(job)
            return
        window = None
        if job["trigger"] == "backfill":
            window = (job["start_time"], job["end_time"])
        reason = None
        try:
            batches = self.reader.snapshot()
            for batch in batches:
                batch["received_at"] = utc().isoformat()
                keys, stamps, _ = self._pages(batch, job["id"], bool(window), window, advance=False)
                if window:
                    # Success means the visible list spans both edges, never official coverage.
                    if not stamps or min(stamps) > window[0] or max(stamps) < window[1]:
                        reason = "coverage_unverified" if keys else "range_not_visible"
                elif not keys:
                    reason = "empty_snapshot"
        except Exception as exc:
            reason = classify(exc).reason
            raise
        finally:
            self._finish_command(job, reason)

    def _finish_command(self, job, reason):
        with self.conn, self.conn.cursor() as db:
            if reason:
                record_error(
                    db,
                    job["id"],
                    "recovery",
                    reason,
                    retryable=True,
                    start=job["start_time"],
                    end=job["end_time"],
                    retries=job["attempts"] - 1,
                )
            db.execute(
                """UPDATE data.flash_runs SET status=%s,finished_at=clock_timestamp() WHERE id=%s""",
                ("failed" if reason else "succeeded", job["id"]),
            )
            db.execute(
                """UPDATE data.flash_failures f SET status=%s,resolved_at=clock_timestamp()
                       FROM data.flash_runs r WHERE r.id=f.run_id AND r.org_id=%s AND r.platform=%s
                       AND (f.run_id=%s OR (f.id=%s AND f.reason='no_checkpoint_overlap'))
                       AND f.status='retrying'""",
                (
                    "closed" if reason else "recovered",
                    *self.scope,
                    job["id"],
                    job["operation_id"],
                ),
            )

    def _failed(self, error):
        reason = classify(error)
        LOG.warning("platform=%s run=%s reason=%s", self.platform, self.run_id, reason.reason)
        with self.conn, self.conn.cursor() as db:
            db.execute(
                """SELECT failures FROM data.flash_sources WHERE org_id=%s AND platform=%s FOR UPDATE""",
                self.scope,
            )
            tries = db.fetchone()["failures"]
            retry = None
            if reason.retryable and tries < self.options.max_retries:
                delay = min(self.options.max_backoff_seconds, self.options.retry_seconds * 2**tries)
                retry = utc() + timedelta(seconds=delay)
            record_error(
                db,
                self.run_id,
                "database" if reason.reason == "database_write" else "connection",
                reason.reason,
                retries=tries,
                retryable=reason.retryable,
                retry_at=retry,
            )
            db.execute(
                """UPDATE data.flash_sources SET failures=failures+1,last_error=%s,next_retry_at=%s,
                state=%s WHERE org_id=%s AND platform=%s""",
                (reason.reason, retry, "retrying" if retry else "blocked", *self.scope),
            )
        self._end("failed")

    def _tick(self):
        row = self._control()
        if not row:
            return
        new = options_for(self.platform, row["options"])
        if self.reader and (
            self.generation != row["generation"]
            or new.connect_seconds != self.options.connect_seconds
            or new.timeout_seconds != self.options.timeout_seconds
            or new.poll_seconds != self.options.poll_seconds
            or self.platform == "jin10"
            and (
                new.jin10_categories != self.options.jin10_categories
                or new.category_interval_seconds != self.options.category_interval_seconds
            )
        ):
            self._end()
        self.options = new
        if self.platform == "eqn" and self.reader:
            self.reader.options = new
        desired = row["desired"] if row["enabled"] and new.collector_enabled else "stopped"
        if desired != "running":
            self._end()
        if time.monotonic() >= self.next_cleanup:
            with self.conn, self.conn.cursor() as db:
                expire(db, *self.scope, new)
            self.next_cleanup = time.monotonic() + 3600
        waiting = row["last_error"] and (not row["next_retry_at"] or row["next_retry_at"] > utc())
        if desired == "running" and not waiting:
            if not self.reader:
                self._open(row)
            else:
                self._command()
        if time.monotonic() >= self.next_beat or (desired != "running" and row["state"] != desired):
            state = desired
            if desired == "running":
                state = (
                    ("retrying" if row["next_retry_at"] else "blocked")
                    if waiting
                    else ("running" if self.reader and row["state"] == "running" else "connecting")
                )
            with self.conn, self.conn.cursor() as db:
                self._heartbeat(db, state)

    def serve(self) -> None:
        """Hold a platform lease until signalled. Recover after connection loss or process death."""
        while not self.stop.is_set():
            try:
                with closing(
                    psycopg2.connect(
                        connect_timeout=10,
                        cursor_factory=RealDictCursor,
                        application_name=f"flash-{self.platform}",
                        options="-c statement_timeout=15000",
                    )
                ) as self.conn:
                    with self.conn, self.conn.cursor() as db:
                        db.execute(
                            "SELECT pg_try_advisory_lock(731040,%s) AS acquired",
                            (PLATFORMS.index(self.platform),),
                        )
                        acquired = db.fetchone()["acquired"]
                    if not acquired:
                        self.stop.wait(5)
                        continue
                    self._recover()
                    control = 0
                    try:
                        while not self.stop.is_set():
                            try:
                                if time.monotonic() >= control:
                                    self._tick()
                                    control = time.monotonic() + 1
                                if self.reader:
                                    self._drain()
                            except Exception as error:
                                if not self.run_id or self.conn.closed:
                                    raise
                                self._failed(error)
                            if not self.reader:
                                self.stop.wait(1)
                    finally:
                        if self.conn.closed:
                            self.run_id = None
                        self._end()
                        if not self.conn.closed:
                            with self.conn, self.conn.cursor() as db:
                                self._heartbeat(db, "stopped")
            except (psycopg2.Error, OSError) as exc:
                LOG.error(
                    "platform=%s failure=%s code=%s",
                    self.platform,
                    classify(exc).reason,
                    getattr(exc, "pgcode", None) or type(exc).__name__,
                )
                self.run_id = None
                self.stop.wait(self.options.retry_seconds)


def main() -> None:
    """Start one source selected by CLI. Credentials are inherited from libpq environment."""
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=PLATFORMS)
    args = parser.parse_args()
    logging.basicConfig(level=os.getenv("DP_FLASH_LOG_LEVEL", "INFO"))
    worker = Worker(
        os.environ["DP_FLASH_ORG_ID"],
        args.platform,
        Path(os.getenv("DP_FLASH_SPOOL", ".local/flash-spool")),
    )
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: worker.stop.set())
    worker.serve()


if __name__ == "__main__":
    main()
