import os
from contextlib import contextmanager

import psycopg2
from psycopg2.extras import RealDictCursor


@contextmanager
def database(*, identity: bool = False):
    """Open one transaction using the current service's libpq environment."""
    options = {"user": "id_app", "password": os.environ["IDENTITY_DB_PASSWORD"]} if identity else {}
    connection = psycopg2.connect(connect_timeout=4, cursor_factory=RealDictCursor, **options)
    try:
        with connection, connection.cursor() as cursor:
            yield cursor
    finally:
        connection.close()
