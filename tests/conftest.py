"""Tests run against a real Postgres and a real MinIO (`dev/compose.yml`). Each pytest process makes its own
database, application role and buckets, so several can run at once."""
from __future__ import annotations

import base64
import os
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

OWNER = os.environ.get("CORREL8_TEST_OWNER_URL", "postgresql://correl8:dev-only-owner@127.0.0.1:55432/correl8")
RUN = f"c8t{os.getpid()}x{uuid.uuid4().hex[:6]}"
BASE, HOST = OWNER.rsplit("/", 1)[0], OWNER.rsplit("@", 1)[1].rsplit("/", 1)[0]
APP = f"postgresql://{RUN}:app-test-password@{HOST}"

os.environ.update({
    "CORREL8_OWNER_DATABASE_URL": f"{BASE}/{RUN}",
    "CORREL8_DATABASE_URL": f"{APP}/{RUN}",
    "CORREL8_S3_ENDPOINT": os.environ.get("CORREL8_TEST_S3_ENDPOINT", "127.0.0.1:59000"),
    "CORREL8_S3_ACCESS_KEY": os.environ.get("CORREL8_TEST_S3_ACCESS_KEY", "correl8dev"),
    "CORREL8_S3_SECRET_KEY": os.environ.get("CORREL8_TEST_S3_SECRET_KEY", "dev-only-storage"),
    "CORREL8_BUCKET_PREFIX": RUN,
    "CORREL8_KEK": base64.b64encode(b"k" * 32).decode(),
    "CORREL8_BASE_URL": "http://localhost:8080",
    "CORREL8_MAX_UPLOAD_MB": "8",
    "CORREL8_INLINE_WORKER": "0",
    "CORREL8_SANDBOX": "process",
})


def _admin(statement: str, *names: str) -> None:
    with psycopg.connect(OWNER, autocommit=True) as c:
        c.execute(sql.SQL(statement).format(*map(sql.Identifier, names)))


@pytest.fixture(scope="session", autouse=True)
def _database():
    from correl8 import store
    from correl8.db import pool
    from correl8.migrate import migrate
    _admin("CREATE DATABASE {}", RUN)
    migrate()
    from correl8 import keys
    # As the first start of a new install does: the key is put on record while nothing is stored. On a connection of its own,
    # closed again, so that the copy made next finds nobody in this database.
    with psycopg.connect(os.environ["CORREL8_DATABASE_URL"], row_factory=dict_row) as conn:
        keys.check(conn)
    _admin("CREATE DATABASE {} TEMPLATE {}", f"{RUN}_blank", RUN)
    store.ensure_buckets()
    yield
    pool().close()
    with psycopg.connect(OWNER, autocommit=True) as c:
        for (name,) in c.execute("SELECT datname FROM pg_database WHERE datname LIKE %s", (RUN + "%",)).fetchall():
            c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        c.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(RUN)))


@pytest.fixture
def tx():
    """`with tx() as conn:` is one committed transaction as the application's own role."""
    from correl8.db import transaction
    return transaction


@pytest.fixture
def scratch(monkeypatch):
    """A migrated, empty database with its own buckets, for tests that damage things. Gives (app url, owner url)."""
    from correl8 import store
    name = f"{RUN}_{uuid.uuid4().hex[:8]}"
    _admin("CREATE DATABASE {} TEMPLATE {}", name, f"{RUN}_blank")
    monkeypatch.setattr(store, "bucket", lambda b: f"{name.replace('_', '-')}-{b}")
    store.ensure_buckets()
    yield f"{APP}/{name}", f"{BASE}/{name}"


@pytest.fixture
def connect():
    def go(url: str, **more):
        return psycopg.connect(url, row_factory=dict_row, **more)
    return go
