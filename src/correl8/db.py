"""The connection pool. A request is one transaction: it commits whole or not at all."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb, set_json_dumps
from psycopg_pool import ConnectionPool

from correl8.config import settings
from correl8.jsonutil import dumps

Conn = psycopg.Connection[dict]
set_json_dumps(dumps)

__all__ = ["Conn", "Jsonb", "all_rows", "one", "pool", "transaction", "value"]


@lru_cache
def pool() -> ConnectionPool:
    return ConnectionPool(
        settings().database_url, min_size=1, max_size=16, timeout=20, open=True,
        kwargs={"row_factory": dict_row, "options": "-c statement_timeout=60000 -c timezone=UTC"})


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
