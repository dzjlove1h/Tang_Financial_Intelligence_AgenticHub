"""Verify subscription state and X selection against PostgreSQL in a rollback."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

import psycopg2
from psycopg2.extras import RealDictCursor

from app.auth import Actor
from app.sources import SourceInput, act, add_source, list_sources
from scripts.x_public_io import followed_x_handles


class FollowingTests(unittest.TestCase):
    def test_unfollow_refollow_and_collection_selection(self):
        connection = psycopg2.connect(connect_timeout=4)
        try:
            with connection.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("SELECT org_id,user_id,role FROM identity.memberships LIMIT 1")
                member = cursor.fetchone()
                self.assertIsNotNone(member)
                actor = Actor(**member)
                handle = "z" + uuid4().hex[:14]

                @contextmanager
                def transaction():
                    yield cursor

                class ReadConnection:
                    def __enter__(self):
                        return connection

                    def __exit__(self, *args):
                        return False

                with (
                    patch("app.sources.database", transaction),
                    patch("psycopg2.connect", return_value=ReadConnection()),
                ):
                    sid = add_source(
                        cursor,
                        actor,
                        SourceInput(
                            platform="x", display_name=handle, handle=handle, scope="personal"
                        ),
                    )
                    self.assertIn(handle, followed_x_handles())
                    act(sid, "unsubscribe", actor)
                    self.assertNotIn(handle, followed_x_handles())
                    self.assertFalse(
                        next(row for row in list_sources(actor) if row["id"] == sid)["subscribed"]
                    )
                    act(sid, "subscribe", actor)
                    self.assertIn(handle, followed_x_handles())
                    cursor.execute(
                        "SELECT is_following FROM data.source_subscriptions WHERE source_id=%s AND user_id=%s",
                        (sid, actor.user_id),
                    )
                    self.assertTrue(cursor.fetchone()["is_following"])
        finally:
            connection.rollback()
            connection.close()


if __name__ == "__main__":
    unittest.main()
