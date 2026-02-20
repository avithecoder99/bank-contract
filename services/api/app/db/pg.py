import os
import psycopg2
from psycopg2.pool import SimpleConnectionPool

_pool: SimpleConnectionPool | None = None


def init_pool():
    global _pool
    if _pool is None:
        _pool = SimpleConnectionPool(
            minconn=1,
            maxconn=10,
            host=os.getenv("PGHOST", "127.0.0.1"),
            port=int(os.getenv("PGPORT", "5433")),
            dbname=os.getenv("PGDATABASE", "contracts_db"),
            user=os.getenv("PGUSER", "demo_user"),
            password=os.getenv("PGPASSWORD", "demo_pass"),
        )


def get_conn():
    if _pool is None:
        init_pool()
    assert _pool is not None
    return _pool.getconn()


def put_conn(conn):
    assert _pool is not None
    _pool.putconn(conn)
