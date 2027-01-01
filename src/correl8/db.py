"""The connection pool. A request is one transaction: it commits whole or not at all."""
from __future__ import annotations

import atexit
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, set_json_dumps
from psycopg_pool import ConnectionPool, PoolTimeout

from correl8.config import settings
from correl8.jsonutil import dumps

Conn = psycopg.Connection[dict]
set_json_dumps(dumps)

__all__ = ["Conn", "Jsonb", "all_rows", "one", "pool", "transaction", "value", "why_not"]


@lru_cache
def pool() -> ConnectionPool:
    made = ConnectionPool(
        settings().database_url, min_size=1, max_size=16, timeout=20, open=True,
        kwargs={"row_factory": dict_row, "options": "-c statement_timeout=60000 -c timezone=UTC"})
    atexit.register(made.close)         # its threads end before Python does, which complains on the terminal otherwise
    return made


def why_not(exc: psycopg.OperationalError) -> str:
    """In words, why the database could not be used. A pool only says that it waited, so the connection is tried once more by itself."""
    said = str(exc)
    if isinstance(exc, PoolTimeout):
        try:
            psycopg.connect(settings().database_url, connect_timeout=5).close()
        except psycopg.OperationalError as again:
            said = str(again)
    if "password authentication failed" in said or "no password supplied" in said:
        return ("The database is running, but it refused the password in .env. It was made with another .env: put that file back and start again. "
                "Do not delete the database or its volume. Everything in it would be lost, and a new .env cannot open it.")
    return "The database did not answer. Check that it is running and that .env points at it."


@contextmanager
def transaction() -> Iterator[Conn]:
    with pool().connection() as conn, conn.transaction():
        yield conn


def one(conn: Conn, sql: str, params=()) -> dict | None:
    return conn.execute(sql, params).fetchone()


def all_rows(conn: Conn, sql: str, params=()) -> list[dict]:
    return conn.execute(sql, params).fetchall()


def value(conn: Conn, sql: str, params=()):
    row = conn.execute(sql, params).fetchone()
    return next(iter(row.values())) if row else None
