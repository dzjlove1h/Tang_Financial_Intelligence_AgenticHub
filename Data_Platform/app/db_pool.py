"""Bounded, lazy, role-specific PostgreSQL connections for the API process."""

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from hashlib import sha256
from random import uniform
from threading import BoundedSemaphore, Lock
from time import sleep

import psycopg2
from psycopg2.extensions import TRANSACTION_STATUS_IDLE, connection
from psycopg2.extras import RealDictCursor

log = logging.getLogger("uvicorn.error")
DISCONNECTED = (psycopg2.OperationalError, psycopg2.InterfaceError)


def _configuration(identity: bool) -> bytes:
    # A process can switch service credentials or libpq options between calls.
    # Never hand out a socket opened under another set of privileges.
    keys = (
        "PGHOST",
        "PGHOSTADDR",
        "PGPORT",
        "PGDATABASE",
        "PGUSER",
        "PGSERVICE",
        "PGSERVICEFILE",
        "PGOPTIONS",
        "PGSSLMODE",
        "PGSSLROOTCERT",
        "PGSSLCERT",
        "PGSSLKEY",
        "PGPASSFILE",
        "IDENTITY_DB_PASSWORD" if identity else "PGPASSWORD",
    )
    return sha256(repr(tuple(os.getenv(key) for key in keys)).encode()).digest()


def setting(name: str, default: int, minimum: int, maximum: int) -> int:
    """Return a bounded integer or reject an invalid setting at startup."""
    value = int(os.getenv(name, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def connect(identity: bool, timeout: int, *, pooled: bool = True) -> connection:
    """Open a single service connection. Never log its DSN or server error text."""
    options = {"user": "id_app", "password": os.environ["IDENTITY_DB_PASSWORD"]} if identity else {}
    if pooled:
        options["application_name"] = "dp-api-identity" if identity else "dp-api-data"
    return psycopg2.connect(connect_timeout=timeout, cursor_factory=RealDictCursor, **options)


class ConnectionPool:
    """Each active lease holds a slot, including while establishing a replacement."""

    def __init__(self, identity: bool, size: int):
        self.identity = identity
        self.role = "identity" if identity else "data"
        self.slots = BoundedSemaphore(size)
        self.lock = Lock()
        self.idle: list[tuple[bytes, connection]] = []
        self.closed = False
        self.timeout = setting("DP_DB_CONNECT_TIMEOUT", 2, 2, 30)
        self.attempts = setting("DP_DB_CONNECT_ATTEMPTS", 3, 1, 5)
        self.wait_ms = setting("DP_DB_POOL_WAIT_MS", 2000, 1, 30000)

    def _open(self) -> connection:
        for attempt in range(1, self.attempts + 1):
            try:
                return connect(self.identity, self.timeout)
            except DISCONNECTED as exc:
                log.warning(
                    "db_connect role=%s attempt=%s error=%s", self.role, attempt, type(exc).__name__
                )
                if attempt == self.attempts or (exc.pgcode or "").startswith("28"):
                    raise
                sleep(uniform(0.05, 0.1) * 2 ** (attempt - 1))
        raise AssertionError("empty connection budget")

    def _acquire(self, configuration: bytes) -> connection:
        with self.lock:
            if self.closed:
                raise psycopg2.OperationalError("Database pool is closed")
            previous = self.idle.pop() if self.idle else None
        if previous is not None:
            original, conn = previous
            if original != configuration:
                conn.close()
                return self._open()
            try:
                # A single round trip checks the socket and clears session state
                # (including SET ROLE, temp objects, advisory locks and LISTEN).
                conn.autocommit = True
                with conn.cursor() as cursor:
                    cursor.execute("DISCARD ALL")
                conn.autocommit = False
                return conn
            except psycopg2.Error as exc:
                conn.close()
                log.warning("db_stale role=%s error=%s", self.role, type(exc).__name__)
        return self._open()

    @contextmanager
    def borrow(self) -> Iterator[connection]:
        """Acquire before yielding. Never retry a caller's SQL, rollback or commit."""
        if not self.slots.acquire(timeout=self.wait_ms / 1000):
            log.warning("db_pool_timeout role=%s", self.role)
            raise psycopg2.OperationalError("Database pool is busy")
        try:
            configuration = _configuration(self.identity)
            conn = self._acquire(configuration)
            try:
                yield conn
            except DISCONNECTED:
                conn.close()
                raise
            finally:
                if not conn.closed:
                    with self.lock:
                        if self.closed or conn.get_transaction_status() != TRANSACTION_STATUS_IDLE:
                            conn.close()
                        else:
                            self.idle.append((configuration, conn))
        finally:
            self.slots.release()

    def close(self) -> None:
        """Close idle sockets now and outstanding leases on return."""
        with self.lock:
            self.closed = True
            while self.idle:
                with suppress(psycopg2.Error):
                    self.idle.pop()[1].close()
