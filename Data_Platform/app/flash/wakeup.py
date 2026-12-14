"""One optional notification connection per API process. No payloads or cursors in memory."""

import asyncio
from contextlib import asynccontextmanager, suppress

import psycopg2
from fastapi.concurrency import run_in_threadpool


def _connect():
    connection = psycopg2.connect(connect_timeout=3, application_name="flash-notify")
    try:
        connection.autocommit = True
        with connection.cursor() as db:
            db.execute("LISTEN dp_flash_news")
        return connection
    except Exception:
        connection.close()
        raise


class Wakeups:
    """Share one nonblocking socket across SSE subscribers on the server event loop."""

    def __init__(self) -> None:
        self.events: set[asyncio.Event] = set()
        self.conn = None
        self.fd = None
        self.lock = asyncio.Lock()

    def _close(self):
        if self.fd is not None:
            with suppress(NotImplementedError, OSError):
                asyncio.get_running_loop().remove_reader(self.fd)
            self.fd = None
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def _received(self):
        try:
            self.conn.poll()
            self.conn.notifies.clear()
        except (psycopg2.Error, OSError):
            self._close()
        for event in self.events:
            event.set()

    @asynccontextmanager
    async def subscribe(self):
        """Use a bounded polling fallback if the listener or socket callbacks are unavailable."""
        event = asyncio.Event()
        self.events.add(event)
        try:
            async with self.lock:
                if self.conn is None:
                    try:
                        self.conn = await run_in_threadpool(_connect)
                        self.fd = self.conn.fileno()
                        asyncio.get_running_loop().add_reader(self.fd, self._received)
                    except (psycopg2.Error, OSError, NotImplementedError):
                        self._close()
            # Close the gap between the initial replay query and LISTEN registration.
            event.set()
            yield event
        finally:
            self.events.discard(event)
            if not self.events:
                self._close()


wakeups = Wakeups()
