from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing, contextmanager

from psycopg2.extras import RealDictCursor

from .db_pool import ConnectionPool, connect, setting

_pools: dict[bool, ConnectionPool] = {}


@asynccontextmanager
async def database_lifespan(app: object) -> AsyncIterator[None]:
    """Own the API pools for this server process. Workers and migrations stay unpooled."""
    sizes = {
        False: setting("DP_DB_POOL_SIZE", 8, 0, 64),
        True: setting("DP_IDENTITY_DB_POOL_SIZE", 2, 0, 32),
    }
    pools = {role: ConnectionPool(role, size) for role, size in sizes.items() if size}
    if _pools:
        raise RuntimeError("Database pools already started")
    _pools.update(pools)
    try:
        yield
    finally:
        _pools.clear()
        for pool in pools.values():
            pool.close()


@contextmanager
def database(*, identity: bool = False) -> Iterator[RealDictCursor]:
    """Run exactly one transaction. Propagate SQL and commit failures without replay."""
    pool = _pools.get(identity)
    with pool.borrow() if pool else closing(connect(identity, 4, pooled=False)) as connection:
        with connection, connection.cursor() as cursor:
            yield cursor
