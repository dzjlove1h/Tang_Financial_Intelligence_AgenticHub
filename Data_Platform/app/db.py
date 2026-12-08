from contextlib import contextmanager

import psycopg2
from psycopg2.extras import RealDictCursor


@contextmanager
def database():
    """Open one transaction using the current service's libpq environment."""
    connection = psycopg2.connect(connect_timeout=4, cursor_factory=RealDictCursor)
    try:
        with connection, connection.cursor() as cursor:
            yield cursor
    finally:
        connection.close()
