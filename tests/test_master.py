"""The master administrator: a flag that only the command line sets, the one account a second administrator cannot
remove, and the rule that nobody clears themselves."""
from __future__ import annotations

import os
import uuid

import make
import psycopg
import pytest
from api import browser, error
from psycopg.errors import CheckViolation, InsufficientPrivilege
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from test_audit import alerts_for, master, rows_of

from correl8 import accounts, cli, db, ledger, migrate
from correl8.db import all_rows, one, value


@pytest.fixture
def aside(scratch, monkeypatch):
    """A database of its own that the command line talks to, as the owner too."""
    pool = ConnectionPool(scratch[0], min_size=1, max_size=4, open=True, kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"})
    monkeypatch.setattr(db, "pool", lambda: pool)
    monkeypatch.setenv("CORREL8_OWNER_DATABASE_URL", scratch[1])
    yield scratch
    pool.close()


# -- the schema change, on a database that already holds cases --------------------------------------------------

def test_the_migration_applies_to_a_database_with_people_and_cases_in_it(connect, monkeypatch):
    run = os.environ["CORREL8_DATABASE_URL"].rsplit("/", 1)[1]
    name = f"{run}_m{uuid.uuid4().hex[:8]}"
    owner, app = (os.environ[k].rsplit("/", 1)[0] + "/" + name for k in ("CORREL8_OWNER_DATABASE_URL", "CORREL8_DATABASE_URL"))
    with psycopg.connect(os.environ["CORREL8_OWNER_DATABASE_URL"], autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    files = migrate.migration_files()
    monkeypatch.setattr(migrate, "migration_files", lambda: [f for f in files if f[0] != "0023_audit.sql"])
    assert "0023_audit.sql" not in migrate.migrate(owner, app)
    with connect(app) as conn:
        gone = make.user(conn, "ADMIN", name="Left long ago")
        conn.execute("UPDATE app_user SET is_active = false, created_at = now() - interval '3 years' WHERE id = %s", (gone.id,))
        first = make.user(conn, "ADMIN", name="First in")
        conn.execute("UPDATE app_user SET created_at = now() - interval '2 years' WHERE id = %s", (first.id,))
        second, analyst = make.user(conn, "ADMIN", name="Second in"), make.user(conn, name="Analyst")
        p = make.profile(conn, analyst)
        make.item(conn, p, analyst)
        ledger.record(conn, analyst, "PROFILE_CREATED", "profile", p["id"], p["id"])
        ledger.record(conn, first, "ACCOUNT_CHANGED", "user", analyst.id, role="ANALYST", clearance=None, sections=None, is_active=None)
        conn.execute("INSERT INTO sign_in_failure (account, address, failures) VALUES (sha256('x'), '192.0.2.1', 2)")
    monkeypatch.setattr(migrate, "migration_files", lambda: files)
    assert migrate.migrate(owner, app) == ["0023_audit.sql"]
    with connect(app) as conn:
        assert [r["id"] for r in all_rows(conn, "SELECT id FROM app_user WHERE is_master")] == [first.id], "the longest-serving active administrator"
        assert value(conn, "SELECT count(*) FROM profile") == 1 and value(conn, "SELECT count(*) FROM item") == 1
        assert ledger.verify(conn, check_anchors=False).intact, "the rows written before are untouched"
        for table in ("signing_key", "ledger_export", "known_device", "audit_mark", "audit_cursor"):
            assert value(conn, f"SELECT count(*) FROM {table}") == 0
        assert accounts.session_user(conn, "no such token") is None
        listed = {r["id"]: r for r in accounts.listing(conn)}
        assert listed[first.id]["is_master"] and not listed[second.id]["is_master"] and listed[analyst.id]["failed_day"] == 0
    with pytest.raises(InsufficientPrivilege, match="command line"), connect(app) as conn:
        conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (second.id,))
    assert migrate.migrate(owner, app) == []


# -- what the database itself refuses ---------------------------------------------------------------------------

def test_only_the_owner_of_the_tables_changes_the_flag_and_the_last_master_stays(scratch, connect):
    app, owner = scratch
    with connect(app) as conn:
        first = accounts.create(conn, ledger.CLI, email="first@example.test", name="First", role="ADMIN")
        second = accounts.create(conn, ledger.CLI, email="second@example.test", name="Second", role="ADMIN")
        analyst = accounts.create(conn, ledger.CLI, email="third@example.test", name="Third", role="ANALYST")
        flags = {r["email"]: r["is_master"] for r in all_rows(conn, "SELECT email, is_master FROM app_user")}
        assert flags == {"first@example.test": True, "second@example.test": False, "third@example.test": False}, "the first administrator of all"
        (made,) = all_rows(conn, "SELECT detail FROM ledger WHERE action = 'ACCOUNT_CREATED' AND object_id = %s", (first["id"],))
        assert made["detail"]["master"] is True
    for statement, match in (("UPDATE app_user SET is_master = true WHERE id = %s", "command line"),
                             ("INSERT INTO app_user (email, name, password_hash, totp_secret, role, is_master) SELECT 'x' || email, name, 'x', 'x', 'ADMIN', true "
                              "FROM app_user WHERE id = %s", "command line")):
        with pytest.raises(InsufficientPrivilege, match=match), connect(app) as conn:
            conn.execute(statement, (second["id"],))
    with pytest.raises(InsufficientPrivilege, match="command line"), connect(app) as conn:
        conn.execute("UPDATE app_user SET is_master = false WHERE id = %s", (first["id"],))
    for role_url in (app, owner):           # nobody, not even the owner of the tables, is left without a master
        with pytest.raises(InsufficientPrivilege, match="last active master"), connect(role_url) as conn:
            conn.execute("UPDATE app_user SET is_active = false WHERE id = %s", (first["id"],))
    with pytest.raises(InsufficientPrivilege, match="last active master"), connect(owner) as conn:
        conn.execute("UPDATE app_user SET is_master = false WHERE id = %s", (first["id"],))
    with pytest.raises(CheckViolation), connect(owner) as conn:
        conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (analyst["id"],))
    with connect(owner) as conn:
        conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (second["id"],))
        conn.execute("UPDATE app_user SET is_master = false WHERE id = %s", (first["id"],))
    with connect(app) as conn:
        assert [r["email"] for r in all_rows(conn, "SELECT email FROM app_user WHERE is_master")] == ["second@example.test"]


# -- what an administrator may do to another --------------------------------------------------------------------

def test_a_second_administrator_cannot_demote_switch_off_or_reset_the_master_or_clear_themselves(tx):
    chief = master(clearance="AMBER")
    second, third = browser("ADMIN", clearance="AMBER", sections=()), browser("ADMIN", clearance="AMBER", sections=())
    assert chief.get("/auth/me").json()["user"]["master"] is True and second.get("/auth/me").json()["user"]["master"] is False
    for target in (chief, third):
        for change in ({"role": "VIEWER"}, {"is_active": False}, {"clearance": "GREEN"}):
            assert "master administrator" in error(second.patch(f"/users/{target.user.id}", json=change), 403)["message"]
        error(second.post(f"/users/{target.user.id}/reset"), 403)
    # Nobody raises their own clearance or sections, the master included.
    for who, change in ((second, {"clearance": "RED"}), (second, {"sections": ["IDENTITY"]}), (chief, {"clearance": "RED"})):
        assert "their own" in error(who.patch(f"/users/{who.user.id}", json=change), 403)["message"]
    error(second.patch(f"/users/{second.user.id}", json={"is_active": False}), 403)       # and stepping down needs the master too
    with tx() as conn:
        rows = {r["id"]: r for r in all_rows(conn, "SELECT id, role, clearance, sections, is_active, is_master FROM app_user WHERE id = ANY(%s)",
                                             ([chief.user.id, second.user.id, third.user.id],))}
    assert rows[chief.user.id]["role"] == "ADMIN" and rows[chief.user.id]["is_active"] and rows[chief.user.id]["is_master"]
    assert rows[second.user.id]["clearance"] == "AMBER" and rows[second.user.id]["sections"] == [] and rows[third.user.id]["is_active"]
    refused = rows_of(tx, second.user, "ACCESS_REFUSED")
    assert {(r["detail"]["route"], r["detail"]["asked_for"]) for r in refused} >= {("/users/{id}", str(chief.user.id)), ("/users/{id}/reset", str(chief.user.id))}, \
        "each try is in the log"

    # Nobody hands out more than they hold, or a second account would get round that. The master can, and everybody hears of it.
    assert "than you hold" in error(second.patch(f"/users/{third.user.id}", json={"clearance": "RED"}), 403)["message"]
    assert chief.patch(f"/users/{third.user.id}", json={"clearance": "RED"}).json()["clearance"] == "RED"
    assert any(third.user.name in m and "clearance TLP:AMBER to TLP:RED" in m for m in alerts_for(tx, second.user, "ADMIN_CHANGED"))
    # The master can do all of it, and cannot stop being an administrator from the portal.
    assert "correl8 master" in error(chief.patch(f"/users/{chief.user.id}", json={"role": "ANALYST"}), 409)["message"]
    assert chief.patch(f"/users/{third.user.id}", json={"role": "ANALYST", "is_active": False}).json()["role"] == "ANALYST"
    assert chief.post(f"/users/{second.user.id}/reset").status_code == 200
    told = alerts_for(tx, chief.user, "ADMIN_CHANGED")
    assert any("role Administrator to Analyst" in m and "account on to off" in m for m in told) and any("reset the sign-in details" in m for m in told)


def test_the_portal_has_no_way_to_grant_the_flag(tx):
    chief, second = master(), browser("ADMIN")
    for body in ({"is_master": True}, {"master": True}):
        error(chief.patch(f"/users/{second.user.id}", json=body), 400, "invalid")
    made = chief.post("/users", json={"name": f"New {uuid.uuid4().hex[:6]}", "email": f"{uuid.uuid4().hex[:10]}@example.test", "role": "ADMIN",
                                      "clearance": "RED", "sections": []}).json()
    with tx() as conn:
        assert value(conn, "SELECT is_master FROM app_user WHERE id = %s", (made["id"],)) is False
        assert value(conn, "SELECT is_master FROM app_user WHERE id = %s", (second.user.id,)) is False


# -- the command line -------------------------------------------------------------------------------------------

def test_the_command_line_makes_grants_and_removes_the_master_and_signs_its_rows(aside, capsys, monkeypatch):
    monkeypatch.setenv("CORREL8_OPERATOR", "Pat at the console")
    new = lambda email, *more: cli.main(["create-user", "--email", email, "--name", email.split("@")[0].title(), "--role", "ADMIN", *more])  # noqa: E731
    assert new("first@example.test") == 0
    assert "This is a master administrator" in capsys.readouterr().out
    assert new("second@example.test") == 0
    assert "master administrator" not in capsys.readouterr().out
    assert new("third@example.test", "--master") == 0
    assert "This is a master administrator" in capsys.readouterr().out
    assert cli.main(["create-user", "--email", "no@example.test", "--name", "No", "--role", "ANALYST", "--master"]) == 1

    assert cli.main(["master", "--email", "second@example.test"]) == 0
    assert cli.main(["master", "--email", "second@example.test"]) == 1, "already one"
    assert cli.main(["master", "--email", "first@example.test", "--remove"]) == 0
    assert cli.main(["master", "--email", "third@example.test", "--remove"]) == 0
    capsys.readouterr()
    assert cli.main(["master", "--email", "second@example.test", "--remove"]) == 1
    assert "only active master administrator" in capsys.readouterr().err
    assert cli.main(["master", "--email", "nobody@example.test"]) == 1
    assert cli.main(["unlock-user", "--email", "first@example.test"]) == 0 and cli.main(["reset-user", "--email", "second@example.test"]) == 0
    assert "Temporary password" in capsys.readouterr().out
    assert cli.main(["ledger", "anchor"]) == 0 and cli.main(["ledger", "verify"]) == 0
    assert "not yet protected" in capsys.readouterr().out, "the row that records the anchoring is newer than the copy"

    with db.transaction() as conn:
        assert [r["email"] for r in all_rows(conn, "SELECT email FROM app_user WHERE is_master")] == ["second@example.test"]
        rows = all_rows(conn, "SELECT actor_name, action, detail FROM ledger WHERE action NOT IN ('POLICY_LOADED', 'SIGNING_KEY_MADE') ORDER BY seq")
        first = one(conn, "SELECT id FROM app_user WHERE email = 'first@example.test'")
        told = [r["message"] for r in all_rows(conn, "SELECT message FROM alert WHERE user_id = %s AND kind = 'ADMIN_CHANGED'", (first["id"],))]
    assert [r["action"] for r in rows] == ["ACCOUNT_CREATED"] * 3 + ["MASTER_GRANTED", "MASTER_REMOVED", "MASTER_REMOVED", "ACCOUNT_UNLOCKED",
                                           "ACCOUNT_RESET", "LEDGER_ANCHORED", "LEDGER_VERIFIED"]
    assert {r["actor_name"] for r in rows} == {"command line"}
    assert all(r["detail"]["via"] == "command line" and r["detail"]["os_user"] and r["detail"]["host"] and r["detail"]["operator"] == "Pat at the console"
               for r in rows), "who was at the keyboard, as far as the machine knows"
    assert any("made an administrator account for Second" in m for m in told) and any("is now a master administrator" in m for m in told)

    monkeypatch.delenv("CORREL8_OWNER_DATABASE_URL")
    monkeypatch.setattr(cli, "load_env_file", lambda *a: None)
    monkeypatch.setattr("correl8.config.load_env_file", lambda *a: None)
    assert cli.main(["master", "--email", "first@example.test"]) == 2
    assert "docker compose run --rm migrate correl8 master --email first@example.test" in capsys.readouterr().err
