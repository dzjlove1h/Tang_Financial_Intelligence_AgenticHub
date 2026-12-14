"""Run with unittest. Live checks require a migrated, disposable dp_pool_test on loopback."""

import asyncio
import os
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import psycopg2
from psycopg2.extensions import TRANSACTION_STATUS_IDLE

from app import db
from app.db_pool import ConnectionPool


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(
            patch.dict(os.environ, DP_DB_POOL_WAIT_MS="20", DP_DB_CONNECT_ATTEMPTS="3")
        )
        self.pool = ConnectionPool(False, 1)
        self.addCleanup(self.pool.close)
        self.enterContext(patch.dict(db._pools, {False: self.pool}))
        self.open = self.enterContext(patch("app.db_pool.connect"))
        self.sleep = self.enterContext(patch("app.db_pool.sleep"))
        self.socket = MagicMock(closed=False)
        self.socket.get_transaction_status.return_value = TRANSACTION_STATUS_IDLE
        self.open.return_value = self.socket

    def test_transient_connect_is_retried_before_first_query(self):
        self.open.side_effect = [
            psycopg2.OperationalError(),
            psycopg2.InterfaceError(),
            self.socket,
        ]
        with self.pool.borrow() as conn:
            self.assertIs(conn, self.socket)
        self.assertEqual(self.open.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_timeout_and_release_slot_after_exhaustion(self):
        self.open.side_effect = psycopg2.OperationalError()
        with self.assertRaises(psycopg2.OperationalError), self.pool.borrow():
            self.fail("unreachable")
        self.assertEqual(self.open.call_count, 3)
        self.open.side_effect = None
        with self.pool.borrow():
            with self.assertRaisesRegex(psycopg2.OperationalError, "busy"), self.pool.borrow():
                self.fail("overflow")
        self.assertEqual(self.open.call_count, 4)

    def test_commit_failure_never_replays(self):
        self.socket.__exit__.side_effect = psycopg2.OperationalError("lost response")
        self.socket.close.side_effect = lambda: setattr(self.socket, "closed", True)
        with self.assertRaises(psycopg2.OperationalError), db.database() as cur:
            cur.execute("INSERT INTO fixture VALUES (1)")
        cur.execute.assert_called_once()
        self.open.assert_called_once()
        self.assertEqual(self.pool.idle, [])

    def test_close_while_borrowed(self):
        with self.pool.borrow():
            self.pool.close()
            self.socket.close.assert_not_called()
        self.socket.close.assert_called_once()
        self.assertEqual(self.pool.idle, [])

    def test_reject_invalid_limits(self):
        with patch.dict(os.environ, DP_DB_CONNECT_ATTEMPTS="0"), self.assertRaises(ValueError):
            ConnectionPool(False, 1)

    def test_stream_disconnect_asks_for_resume(self):
        from app.flash import api

        async def receive():
            first = {"items": [], "has_more": False, "cursor": 3}
            request = SimpleNamespace(is_disconnected=not_disconnected)
            with (
                patch.object(api, "_changes", side_effect=[first, psycopg2.OperationalError()]),
                patch("app.flash.wakeup._connect", side_effect=psycopg2.OperationalError()),
            ):
                response = await api.stream(request, SimpleNamespace(org_id="org"), last_event_id=3)
                return [frame async for frame in response.body_iterator]

        async def not_disconnected():
            return False

        frames = asyncio.run(receive())
        self.assertEqual(frames[-1], "retry: 3000\n\n")
        self.assertNotIn("event: reset", "".join(frames))


@unittest.skipUnless(os.getenv("DP_POOL_TEST_DATABASE") == "1", "disposable PostgreSQL only")
class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if (
            os.getenv("PGDATABASE") != "dp_pool_test"
            or os.getenv("PGHOST") != "127.0.0.1"
            or os.getenv("PGPORT") in (None, "5432", "18767")
            or os.getenv("PGUSER") != "postgres"
        ):
            raise RuntimeError("Requires isolated dp_pool_test database on a temporary port")
        self.admin = self.enterContext(closing(psycopg2.connect(connect_timeout=3)))
        self.admin.autocommit = True
        self.enterContext(
            patch.dict(
                os.environ,
                PGUSER="dp_app",
                PGPASSWORD=os.environ["APP_DB_PASSWORD"],
                DP_DB_POOL_SIZE="1",
                DP_IDENTITY_DB_POOL_SIZE="1",
            )
        )
        await self.enterAsyncContext(db.database_lifespan(None))

    async def test_kill_own_idle_backend_and_replace(self):
        with db.database() as c:
            c.execute("SELECT pg_backend_pid() AS pid")
            pid = c.fetchone()["pid"]
        with self.admin.cursor() as admin:
            admin.execute(
                """select pg_terminate_backend(pid, 2000) from pg_stat_activity
                where pid=%s and datname=current_database() and usename='dp_app'
                and application_name='dp-api-data' and state='idle'""",
                (pid,),
            )
            self.assertEqual(admin.fetchone(), (True,))
        with db.database() as c:
            c.execute("SELECT pg_backend_pid() AS pid")
            self.assertNotEqual(c.fetchone()["pid"], pid)

    async def test_role_isolation_discard_and_rollback(self):
        with db.database() as c:
            c.execute("select pg_backend_pid() pid,current_user as role")
            one = c.fetchone()
            c.execute("SET application_name TO 'must_disappear'")
        with db.database(identity=True) as c:
            c.execute("select pg_backend_pid() pid,current_user as role")
            other = c.fetchone()
        self.assertEqual((one["role"], other["role"]), ("dp_app", "id_app"))
        self.assertNotEqual(one["pid"], other["pid"])
        with self.assertRaises(psycopg2.errors.DivisionByZero), db.database() as c:
            c.execute("SELECT 1 / 0")
        with db.database() as c:
            c.execute("select pg_backend_pid() pid,current_setting('application_name') as name")
            row = c.fetchone()
            self.assertEqual((row["pid"], row["name"]), (one["pid"], "dp-api-data"))

    async def test_changing_the_service_role_cannot_reuse_its_previous_socket(self):
        def read_role():
            with db.database() as c:
                c.execute("SELECT current_user AS role")
                return c.fetchone()["role"]

        self.assertEqual(read_role(), "dp_app")
        with patch.dict(os.environ, PGUSER="id_app", PGPASSWORD=os.environ["IDENTITY_DB_PASSWORD"]):
            self.assertEqual(read_role(), "id_app")
        self.assertEqual(read_role(), "dp_app")

    async def test_live_transaction_failure_not_replayed(self):
        with self.admin.cursor() as admin:
            admin.execute("CREATE TABLE public.rollback_test(n integer)")
            admin.execute("GRANT INSERT ON public.rollback_test TO dp_app")
            with self.assertRaises(psycopg2.errors.DivisionByZero), db.database() as c:
                c.execute("INSERT INTO public.rollback_test VALUES(1)")
                c.execute("SELECT 1/0")
            admin.execute("SELECT count(*) FROM public.rollback_test")
            self.assertEqual(admin.fetchone(), (0,))
            admin.execute("DROP TABLE public.rollback_test")
