"""0025 on a database that already holds a case, as an installed copy does."""
from __future__ import annotations

import make
import psycopg
import pytest

from correl8 import migrate, policy
from correl8.db import Jsonb, all_rows, one, value


def test_a_case_from_before_is_carried_over(scratch, connect, monkeypatch):
    app, owner = scratch
    files = migrate.migration_files()
    with connect(owner, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    monkeypatch.setattr(migrate, "migration_files", lambda: [f for f in files if f[0] < "0025"])
    migrate.migrate(owner, app)
    with connect(app) as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        i = make.item(conn, p, u)
        for type_, norm in (("HASH_SHA256", "ab" * 32), ("JABBER", "some__body@jabber.example.test")):
            conn.execute("INSERT INTO account (profile_id, type, value, norm, strong, created_by) VALUES (%s, %s, %s, %s, true, %s)", (p["id"], type_, norm, norm, u.id))
            conn.execute("INSERT INTO item_identifier VALUES (%s, %s, %s, %s, true)", (i["id"], type_, norm, norm))
        c = one(conn, "INSERT INTO claim (profile_id, section, label, value, created_by) VALUES (%s, 'CAPABILITY', 'Tools', 'Sells a loader', %s) RETURNING id", (p["id"], u.id))
        account = value(conn, "SELECT id FROM account WHERE type = 'JABBER'")
        v = conn.execute("""INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id, names_person, author_id, needs_review)
                            VALUES (%s, 1, 'ACTOR', %s, 'x', %s, false, %s, false) RETURNING id""",
                         (p["id"], Jsonb({"accounts": [{"id": str(account)}], "claims": []}), policy.current(conn)["id"], u.id)).fetchone()
    monkeypatch.setattr(migrate, "migration_files", lambda: files)
    assert migrate.migrate(owner, app) == [f[0] for f in files if f[0] >= "0025"]
    with connect(app) as conn:
        now = {r["type"]: r for r in all_rows(conn, "SELECT * FROM account")}
        assert {t: (r["strong"], r["held_by"], r["holder"], r["cluster"]) for t, r in now.items()} == {
            "HASH_SHA256": (False, "ACTOR", "", ""), "JABBER": (True, "ACTOR", "", "")}
        assert not value(conn, "SELECT strong FROM item_identifier WHERE type = 'HASH_SHA256'") and value(conn, "SELECT strong FROM item_identifier WHERE type = 'JABBER'")
        assert value(conn, "SELECT techniques FROM claim WHERE id = %s", (c["id"],)) == []
        # A version from before is found by an identifier in it, so that saying whose that is reaches its reports.
        assert value(conn, "SELECT id FROM profile_version WHERE version_ids(content) && %s::text[]", ([str(account)],)) == v["id"]
    with pytest.raises(psycopg.errors.InsufficientPrivilege), connect(app) as conn:
        conn.execute("DROP TABLE payment")
