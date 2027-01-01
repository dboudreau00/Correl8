from __future__ import annotations

import make
import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege

from correl8 import migrate


def test_each_file_runs_once(scratch):
    app, owner = scratch
    assert migrate.migrate(owner, app) == []


def test_an_edited_file_is_refused(scratch, monkeypatch):
    app, owner = scratch
    files = migrate.migration_files()
    monkeypatch.setattr(migrate, "migration_files", lambda: [(files[0][0], files[0][1] + "\n-- edited"), *files[1:]])
    with pytest.raises(RuntimeError, match="edited after it ran"):
        migrate.migrate(owner, app)


def test_the_application_cannot_be_the_owner(scratch):
    _, owner = scratch
    with pytest.raises(RuntimeError, match="its own role"):
        migrate.migrate(owner, owner)


REFUSED = ["UPDATE ledger SET action = 'X'", "DELETE FROM ledger", "TRUNCATE ledger",
           "INSERT INTO ledger SELECT * FROM ledger", "ALTER TABLE ledger DISABLE TRIGGER ALL",
           "DELETE FROM item", "DELETE FROM blob", "DELETE FROM claim", "DELETE FROM profile", "DELETE FROM app_user",
           "DELETE FROM report", "CREATE TABLE mine (id int)", "DROP TABLE alert", "DELETE FROM schema_migration",
           *[f"{verb} {t}{rest}" for t in migrate.APPEND_ONLY for verb, rest in (("DELETE FROM", ""),)]]


@pytest.mark.parametrize("statement", REFUSED)
def test_the_application_role_cannot(tx, statement):
    with tx() as conn:
        make.user(conn)
    with pytest.raises(InsufficientPrivilege), tx() as conn:
        conn.execute(statement)


def test_the_application_role_owns_nothing(tx):
    with tx() as conn:
        row = conn.execute("""SELECT rolsuper, rolcreatedb, rolcreaterole, rolbypassrls,
                                     (SELECT count(*) FROM pg_class WHERE relowner = r.oid) AS owned
                                FROM pg_roles r WHERE rolname = current_user""").fetchone()
    assert list(row.values()) == [False, False, False, False, 0]
    with pytest.raises(psycopg.Error), tx() as conn:
        conn.execute("SET ROLE correl8")
