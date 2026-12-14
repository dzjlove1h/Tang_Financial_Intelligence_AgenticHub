"""One owner thread per Playwright browser, independent of the database writer."""

from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread

from .adapters import Reader, SourceError
from .models import Options, utc


class Capture:
    """Acknowledge only disk-backed batches. The caller retains the PostgreSQL lease."""

    def __init__(
        self,
        reader: Reader,
        spool: Callable[[dict], Path],
        settings: Callable[[], Options],
    ) -> None:
        self.reader = reader
        self.spool = spool
        self.settings = settings
        self.ready: Future = Future()
        self.requests: Queue[Future] = Queue()
        self.inbox: Queue[tuple[dict, Path]] = Queue(maxsize=512)
        self.stop = Event()
        self.wake = Event()
        self.error: Exception | None = None
        self.thread = Thread(target=self._run, name="flash-capture", daemon=True)

    def open(self) -> None:
        """Open a browser in its owning thread and pass through source access errors."""
        self.thread.start()
        self.ready.result()

    def _run(self) -> None:
        current = None
        try:
            self.reader.open()
            self.ready.set_result(None)
            while not self.stop.is_set():
                self.wake.clear()
                batches = self.reader.read()
                received = utc().isoformat()
                for batch in batches:
                    batch["received_at"] = received
                    path = self.spool(batch)
                    self.reader.ack(batch["seq"])
                    try:
                        self.inbox.put_nowait((batch, path))
                    except Full as exc:
                        raise SourceError("queue_overflow") from exc
                try:
                    current = self.requests.get_nowait()
                except Empty:
                    self.wake.wait(self.settings().poll_ms / 1000)
                else:
                    current.set_result(self.reader.read(snapshot=True))
                    current = None
        except Exception as exc:
            self.error = exc
            if not self.ready.done():
                self.ready.set_exception(exc)
            if current is not None and not current.done():
                current.set_exception(exc)
        finally:
            with suppress(Exception):
                self.reader.close()

    def receive(self, seconds: float) -> tuple[dict, Path] | None:
        """Wait briefly for an acknowledged batch or propagate an intake failure."""
        if self.error:
            raise self.error
        try:
            return self.inbox.get(timeout=seconds)
        except Empty:
            return None

    def snapshot(self) -> list[dict]:
        """Request a visible snapshot on the browser thread, bounded by the source timeout."""
        if self.error:
            raise self.error
        response = Future()
        self.requests.put(response)
        self.wake.set()
        return response.result(timeout=self.settings().timeout_seconds)

    def close(self) -> None:
        """Join before releasing the lease so a second browser cannot overlap."""
        self.stop.set()
        self.wake.set()
        self.thread.join()
