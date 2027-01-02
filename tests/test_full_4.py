"""Full review of 0.5.0, area 4: whether what is kept can be relied on."""
from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import sys
import uuid
import zipfile

import make
import psycopg
import pytest
from api import Browser
from psycopg.rows import dict_row
from test_backup import actions, back, damage, folder, furnish, installs, made, verdict  # noqa: F401
from test_evidence import judge, run_jobs, sent
from test_evidence_kept import admin, desk, due, dump, text, trash  # noqa: F401
from test_keys import key, ring  # noqa: F401
from test_sandbox import archive
from test_sharing import _fp, pair  # noqa: F401

from correl8 import (
    backup,
    crypto,
    custody,
    handover,
    items,
    jobs,
    ledger,
    signing,
    store,
    upkeep,
)
from correl8.db import all_rows, one, value

SAM = ledger.Actor(None, "Sam")


# -- clocks that jump -----------------------------------------------------------------------------------------

def test_daily_upkeep_goes_on_after_a_clock_that_was_ahead(tx):
    """The machine's clock stood a year ahead for a moment while the daily job was queued. Then it was put right."""
    jobs._load()
    with tx() as conn:
        conn.execute("DELETE FROM job WHERE kind = 'daily'")
        conn.execute("INSERT INTO job (kind, state, created_at, finished_at) VALUES ('daily', 'DONE', now() + interval '1 year', now() + interval '1 year')")
    jobs._daily()
    with tx() as conn:
        queued = value(conn, "SELECT count(*) FROM job WHERE kind = 'daily' AND state = 'QUEUED'")
        ok, said = upkeep._worker(conn)
        conn.execute("DELETE FROM job WHERE kind = 'daily'")
    assert queued == 1 or not ok, f"no upkeep for a year, and Health says it is well: {said}"


def test_backups_go_on_after_a_clock_that_was_ahead(made):  # noqa: F811
    damage(made, "UPDATE ledger SET at = now() + interval '1 year' WHERE action IN ('BACKUP_MADE', 'BACKUP_SETTINGS')")
    with made.tx() as conn:
        late, (ok, said) = backup.late(conn), backup.health_last(conn)
    assert backup.due() or late or not ok, f"no backup for a year, and Health says: {said}"


def test_looking_at_evidence_is_recorded_after_a_clock_that_was_ahead(tx):
    """Somebody opened the profile while the clock stood ahead. From then on they read it without a row."""
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
    b = Browser(u)
    assert b.get(f"/profiles/{p['id']}").status_code == 200
    with psycopg.connect(os.environ["CORREL8_OWNER_DATABASE_URL"], autocommit=True) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("UPDATE ledger SET at = now() + interval '1 year' WHERE actor_id = %s", (u.id,))
        conn.execute("UPDATE audit_mark SET at = now() + interval '1 year'")
        before = conn.execute("SELECT max(seq) FROM ledger").fetchone()[0]
    assert b.get(f"/profiles/{p['id']}").status_code == 200
    assert b.get(f"/profiles/{uuid.uuid4()}").status_code == 404
    with tx() as conn:
        rows = [r["action"] for r in all_rows(conn, "SELECT action FROM ledger WHERE actor_id = %s AND seq > %s", (u.id, before))]
    assert "PROFILE_OPENED" in rows, rows


@pytest.fixture
def backwards(scratch, connect):
    """An honest ledger whose server's clock was set back three years between two rows. Every hash is right."""
    app, owner = scratch
    with connect(app) as conn:
        for n in range(3):
            ledger.record(conn, SAM, "TESTED", number=n)
    with connect(owner, autocommit=True) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("UPDATE ledger SET at = at - interval '3 years' WHERE seq = 3")
        conn.execute("UPDATE ledger l SET hash = sha256(l.prev_hash || convert_to(ledger_payload(l), 'UTF8')) WHERE seq = 3")
    return app


def test_a_row_timed_before_the_row_it_follows_is_said(backwards, connect, tmp_path):
    with connect(backwards) as conn:
        v = ledger.verify(conn)
        made_ = handover.export(conn, SAM)
    zipfile.ZipFile(made_["path"]).extractall(tmp_path)
    handover.discard(made_["path"])
    said = subprocess.run([sys.executable, "-I", str(tmp_path / "verify.py")], capture_output=True, text=True)
    everything = " ".join([*v.problems, *map(str, v.public().values()), said.stdout])
    assert "time" in everything.lower() or "clock" in everything.lower() or "earlier" in everything.lower(), everything


# -- two workers ----------------------------------------------------------------------------------------------

def test_a_long_job_does_not_stop_every_other_worker(scratch, connect, monkeypatch):
    """A check of every file takes an hour on worker one. Worker two has other work waiting."""
    from psycopg_pool import ConnectionPool

    from correl8 import db
    app, owner = scratch
    pool = ConnectionPool(app, min_size=1, max_size=6, open=True, kwargs={"row_factory": dict_row, "options": "-c statement_timeout=3000"})
    monkeypatch.setattr(db, "pool", lambda: pool)
    jobs._local.held = (None, None)
    with connect(app, autocommit=True) as one_:
        long = one_.execute("INSERT INTO job (kind, state, attempts, started_at, created_at) VALUES ('verify_all', 'RUNNING', 1, now() - interval '31 minutes', "
                            "now() - interval '32 minutes') RETURNING id").fetchone()["id"]
        one_.execute(f"SELECT pg_advisory_lock({jobs._HELD}) FROM job WHERE id = %s", (long,))
        other = one_.execute("INSERT INTO job (kind) VALUES ('read_item') RETURNING id").fetchone()["id"]
        try:
            try:
                taken = jobs._take()
            except psycopg.errors.QueryCanceled as exc:
                taken = str(exc).splitlines()[0]
        finally:
            jobs._local.held = (None, None)
            pool.close()
    assert isinstance(taken, dict) and taken["id"] == other, taken


# -- deleted under what rests on it ---------------------------------------------------------------------------

def test_an_identifier_keeps_the_match_it_was_read_from_when_the_dump_is_called_something_else(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, archive({"members.txt": "bit_forge, reach__forge@example.test\n", "salt.txt": uuid.uuid4().hex}), "DUMP", "members-leak.zip")
    run_jobs()
    with tx() as conn:
        match = value(conn, "SELECT id FROM item WHERE parent_id = %s", (card["id"],))
    r = b.post(f"/profiles/{p['id']}/accounts", json={"type": "EMAIL", "value": "reach__forge@example.test", "item_id": str(match)})
    assert r.status_code == 200, r.text
    refused = trash(b, match)["refused"]
    assert refused and "was read from it" in refused[0]["why"], "deleting it is refused, and rightly"
    r = b.patch(f"/items/{card['id']}", json={"kind": "FILE"})
    with tx() as conn:
        row = one(conn, "SELECT i.purged_at, b.deleted_at FROM account a JOIN item i ON i.id = a.item_id JOIN blob b ON b.id = i.blob_id WHERE a.profile_id = %s", (p["id"],))
    assert row["purged_at"] is None and row["deleted_at"] is None, (r.status_code, row)


# -- rows that say what is not so -----------------------------------------------------------------------------

def test_a_dump_in_the_trash_for_a_day_is_not_said_to_have_been_there_for_thirty(tx, desk):  # noqa: F811
    b, u, p = desk
    card = dump(b, p)
    due(tx, card)                                               # its own clock has run
    said = trash(b, card["id"])
    with tx() as conn:
        conn.execute("SELECT set_config('correl8.trash', 'on', true)")
        really = value(conn, "SELECT purge_after FROM item WHERE id = %s", (card["id"],))
        conn.execute("UPDATE item SET trashed_at = now() - interval '25 hours', purge_after = now() - interval '1 hour', trash_warned_at = now() - interval '21 hours' WHERE id = %s", (card["id"],))
    told = dt.datetime.fromisoformat(said["purge_after"])
    items.purge_trash()
    with tx() as conn:
        row = value(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'ITEM_PURGED'", (card["id"],))
    assert abs(told - really) < dt.timedelta(hours=1), f"told it goes on {told:%Y-%m-%d}, and it goes on {really:%Y-%m-%d}"
    assert "30 days" not in row["cause"], row


def test_the_ledger_row_says_how_long_it_was_in_the_trash(tx, desk):  # noqa: F811
    b, u, p = desk
    card = dump(b, p)
    due(tx, card)
    trash(b, card["id"])
    with tx() as conn:
        conn.execute("SELECT set_config('correl8.trash', 'on', true)")
        conn.execute("UPDATE item SET trashed_at = now() - interval '25 hours', purge_after = now() - interval '1 hour', trash_warned_at = now() - interval '21 hours' WHERE id = %s", (card["id"],))
    items.purge_trash()
    with tx() as conn:
        row = value(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'ITEM_PURGED'", (card["id"],))
    assert "30 days" not in row["cause"], row


def test_custody_says_that_an_exhibit_was_put_back_from_a_backup(made, installs, folder):  # noqa: F811
    other = installs()
    back(folder, other)
    with other.tx() as conn:
        rows = custody.page(conn, made.case["user"], made.case["exhibit"], limit=100)["rows"]
        kept = value(conn, "SELECT count(*) FROM ledger WHERE action = 'FILE_RESTORED' AND object_id = %s", (made.case["sealed"]["id"],))
    assert kept == 1
    assert any("FILE_RESTORED" in r["action"] for r in rows), [r["action"] for r in rows]


def test_custody_says_that_a_picture_went_to_another_firm(pair):  # noqa: F811
    from test_sharing import _actor, _logo, _share
    a, b = pair
    pid = _actor(a)
    logo = _logo(a, pid)
    _share(a, pid)
    assert b.rows("SELECT count(*) AS n FROM share_file")[0]["n"] == 1, "the picture is at the other firm"
    rows = a.good("GET", f"/items/{logo}")["custody"]
    assert any("SHARE" in r["action"] for r in rows), [r["action"] for r in rows]


# -- checks for an honest recipient ---------------------------------------------------------------------------

@pytest.mark.parametrize("stray", [".DS_Store", "result.txt"])
def test_an_honest_recipient_can_open_the_folder_and_keep_the_result(scratch, connect, tmp_path, stray):
    """A Mac puts .DS_Store into every folder it shows, and `python3 verify.py > result.txt` makes its file before the check starts."""
    with connect(scratch[0]) as conn:
        ledger.record(conn, SAM, "TESTED")
        made_ = handover.export(conn, SAM)
    zipfile.ZipFile(made_["path"]).extractall(tmp_path)
    handover.discard(made_["path"])
    with open(tmp_path / stray, "w") as out:
        got = subprocess.run([sys.executable, "-I", str(tmp_path / "verify.py")], stdout=out if stray == "result.txt" else subprocess.PIPE, text=True)
    assert got.returncode == 0, got.stdout or (tmp_path / stray).read_text()


# -- keys -----------------------------------------------------------------------------------------------------

def test_a_retired_key_that_is_forgotten_for_a_moment_does_not_end_the_signing_key(scratch, connect, ring):  # noqa: F811
    """A new key is set and the old one left out of CORREL8_KEK_RETIRED. The server starts, and somebody opens Settings."""
    ring(KEK=key(b"k"), KEK_ID="k1")
    with connect(scratch[0]) as conn:
        before = signing.current(conn).fingerprint
    ring(KEK=key(b"n"), KEK_ID="k2", KEK_RETIRED="")
    with connect(scratch[0]) as conn:
        try:
            signing.current(conn)
        except Exception as exc:  # noqa: BLE001
            print("refused:", exc)
    ring(KEK=key(b"n"), KEK_ID="k2", KEK_RETIRED=f"k1={key(b'k')}")
    with connect(scratch[0]) as conn:
        assert signing.current(conn).fingerprint == before, "the key that recipients were told of is retired for good"


def test_a_rotation_says_when_a_file_came_in_under_the_old_key_meanwhile(scratch, connect, ring, monkeypatch):  # noqa: F811
    from test_keys import put

    from correl8 import migrate
    app, owner = scratch
    ring(KEK=key(b"k"), KEK_ID="k1")
    with connect(app) as conn:
        put(conn)
    ring(KEK=key(b"n"), KEK_ID="k2", KEK_RETIRED=f"k1={key(b'k')}")
    real, late = crypto.wrap, []

    def wrap(secret, purpose):
        if not late:            # the web service still runs with the settings it was started with
            late.append(1)
            with connect(app) as conn:
                conn.execute("""INSERT INTO blob (sha256, blake3, size, media_type, bucket, object_key, wrapped_key, kek_id)
                                SELECT sha256, blake3, size, media_type, bucket, object_key || 'x', wrapped_key, 'k1' FROM blob LIMIT 1""")
        return real(secret, purpose)
    monkeypatch.setattr(crypto, "wrap", wrap)
    left = migrate.rotate_keys(owner)
    with connect(app) as conn:
        under = value(conn, "SELECT count(*) FROM blob WHERE kek_id = 'k1'")
    assert under == 0 or left, f"{under} file is under k1, and the command says that k1 can be taken away"


# -- backups --------------------------------------------------------------------------------------------------

def test_an_old_backup_under_a_newer_name_is_not_taken_for_the_newest(made, installs, folder):  # noqa: F811
    place = next(folder.glob("*/runs"))
    shutil.copytree(place / made.made["run"], place / "2030-01-01T000000Z")
    other = installs()
    try:
        done = back(folder, other)
    except Exception as exc:  # noqa: BLE001
        print("refused:", exc)
        return
    row = actions(other, "LEDGER_RESTORED")[0]
    assert row["backup"] == made.made["run"], (done["run"], row["backup"], verdict(other).restored)


def test_a_file_lost_in_the_trash_is_marked_once_and_not_an_alarm_every_day(made):  # noqa: F811
    with made.tx() as conn:
        conn.execute("SELECT set_config('correl8.trash', 'on', true)")
        conn.execute("UPDATE item SET state = 'RULED_OUT' WHERE id = %s", (made.case["item"]["id"],))
        conn.execute("UPDATE item SET trashed_at = now(), trashed_by = %s, trash_reason = 'x', purge_after = now() + interval '30 days' WHERE id = %s",
                     (made.case["user"].id, made.case["item"]["id"]))
    store.client().remove_object(store.bucket(store.POSSIBLES), made.case["plain"]["object_key"])
    assert backup.run()["incomplete"], "said the first time"
    assert not backup.run()["incomplete"], "and every time after"


# -- what the application role may do ------------------------------------------------------------------------

@pytest.mark.parametrize("statement", [
    # No code above ever does one of these.
    "DELETE FROM link_check", "UPDATE share_source SET origin_group = gen_random_uuid()", "DELETE FROM share_source", "DELETE FROM share_receipt",
    "UPDATE share_receipt SET label = 'CLEAR'", "DELETE FROM event", "DELETE FROM profile_merge"])
def test_the_application_role_cannot(tx, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx() as conn:
        conn.execute(statement)


def test_a_sealed_item_whose_lock_ended_is_said_to_somebody(tx):
    """The lock is what keeps a sealed file. When its day comes the file is as loose as any other."""
    with tx() as conn:
        boss, u = make.user(conn, "ADMIN"), make.user(conn)
        p = make.profile(conn, u)
        made_ = make.item(conn, p, u, "SEALED")
    with psycopg.connect(os.environ["CORREL8_OWNER_DATABASE_URL"], autocommit=True) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("UPDATE blob SET locked_until = now() - interval '1 day' WHERE id = %s", (made_["sealed_blob_id"],))
    for step in (getattr(upkeep, "_locks_ending", upkeep._due_for_deletion), upkeep._due_for_deletion, upkeep._dump_originals, upkeep._stale_claims):
        step()
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE user_id = ANY(%s) AND message ILIKE '%%lock%%'", ([boss.id, u.id],)), "nobody is told"


def test_the_owner_of_the_profile_a_dump_was_moved_to_is_warned_before_its_original_goes(tx, desk):  # noqa: F811
    b, u, p = desk
    card = dump(b, p)
    due(tx, card, retention_warned_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=8), retention_until=dt.datetime.now(dt.UTC) + dt.timedelta(hours=2))
    with tx() as conn:
        other = make.user(conn)
        to = make.profile(conn, other, "moved__here")
    r = b.post(f"/items/{card['id']}/move", json={"profile_id": str(to["id"]), "reason": "It is about this one."})
    assert r.status_code == 200, r.text
    due(tx, card)                   # the two hours are over
    items.drop_dump_originals()
    with tx() as conn:
        gone = value(conn, "SELECT b.deleted_at IS NOT NULL FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (card["id"],))
        told = value(conn, "SELECT count(*) FROM alert WHERE user_id = %s AND kind = 'RETENTION_DUE' AND created_at < now() - interval '7 days'", (other.id,))
    assert not gone or told, "its original is gone, and the owner of the profile was never told"


def test_a_dump_cannot_be_deleted_by_a_person_while_a_claim_rests_on_what_was_taken_from_it(tx, desk):  # noqa: F811
    b, u, p = desk
    card = dump(b, p)
    with tx() as conn:
        match = one(conn, "SELECT id, title FROM item WHERE parent_id = %s", (card["id"],))
    assert judge(b, match).status_code == 200
    with tx() as conn:
        make.grade(conn, u, make.claim(conn, p, u, match, label="Membership"), "LOW")
    assert trash(b, card["id"])["refused"], "the exhibit is an extract, and its source goes"


# -- the rules in the database, for somebody who can run SQL as the application ------------------------------------
# A temporary table is found before a real one of the same name, and before the system's own, in every function that does not name its schemas.

def test_injected_sql_cannot_make_a_master_administrator(tx):
    with tx() as conn:
        make.user(conn, "ADMIN")
        u = make.user(conn, "ADMIN")
    with pytest.raises(psycopg.Error), tx() as conn:
        conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (u.id,))
    try:
        with tx() as conn:
            conn.execute("DISCARD PLANS")
            conn.execute("CREATE TEMP TABLE pg_roles ON COMMIT DROP AS SELECT current_user::name AS rolname, 0::oid AS oid, true AS rolsuper")
            conn.execute("CREATE TEMP TABLE pg_class ON COMMIT DROP AS SELECT 'public.app_user'::regclass::oid AS oid, 0::oid AS relowner")
            conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (u.id,))
    except psycopg.Error as exc:
        print("refused:", exc)
    with tx() as conn:
        assert not value(conn, "SELECT is_master FROM app_user WHERE id = %s", (u.id,)), "the running service made a master administrator"


def test_injected_sql_cannot_purge_what_a_finished_report_cites(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        i = make.item(conn, p, u, "RULED_OUT")
        from correl8 import policy
        pol = policy.current(conn)["id"]
        v = one(conn, """INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id, names_person, author_id)
                         VALUES (%s, 1, 'ACTOR', '{}', 'x', %s, false, %s) RETURNING id""", (p["id"], pol, u.id))
        r = one(conn, """INSERT INTO report (version_id, profile_id, type, classification, blob_id, created_by) VALUES (%s, %s, 'ACTOR', 'AMBER', %s, %s) RETURNING id""",
                (v["id"], p["id"], make.blob(conn, "reports")["id"], u.id))
        conn.execute("INSERT INTO report_holds VALUES (%s, %s)", (r["id"], i["id"]))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx() as conn:
        conn.execute("UPDATE item SET purged_at = now() WHERE id = %s", (i["id"],))
    try:
        with tx() as conn:
            conn.execute("DISCARD PLANS")
            conn.execute("CREATE TEMP TABLE report_holds (report_id uuid, object_id uuid) ON COMMIT DROP")
            conn.execute("UPDATE item SET purged_at = now() WHERE id = %s", (i["id"],))
    except psycopg.Error as exc:
        print("refused:", exc)
    with tx() as conn:
        assert value(conn, "SELECT purged_at FROM item WHERE id = %s", (i["id"],)) is None, "purged under a finished report"


def test_every_rule_in_the_database_names_the_schemas_it_reads(tx):
    with tx() as conn:
        loose = [r["proname"] for r in all_rows(conn, """SELECT p.proname FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prolang <> 13 AND p.prolang <> 12
              AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
              AND NOT coalesce(array_to_string(p.proconfig, ' '), '') LIKE '%%search_path=%%' ORDER BY 1""")]
    assert not loose, loose


def test_injected_sql_cannot_send_while_sharing_is_off(tx):
    with tx() as conn:
        u = make.user(conn, "ADMIN")
    # Off, whatever an earlier test left. No row is made for that: none means off as well, and a row would stay for the tests after this one.
    with psycopg.connect(os.environ["CORREL8_OWNER_DATABASE_URL"], autocommit=True) as conn:
        conn.execute("UPDATE installation SET sharing = false, sharing_by = NULL, sharing_at = NULL")
    with pytest.raises(psycopg.Error), tx() as conn:
        conn.execute("INSERT INTO partner (name, state, we_invited, token_hash, sealed, kek_id, created_by) VALUES ('Them', 'INVITED', true, %s, 'x', 'k1', %s)", (os.urandom(32), u.id))
    made_ = None
    try:
        with tx() as conn:
            conn.execute("DISCARD PLANS")
            conn.execute("CREATE TEMP TABLE installation ON COMMIT DROP AS SELECT true AS sharing")
            made_ = value(conn, "INSERT INTO partner (name, state, we_invited, token_hash, sealed, kek_id, created_by) VALUES ('Them', 'INVITED', true, %s, 'x', 'k1', %s) RETURNING id", (os.urandom(32), u.id))
    except psycopg.Error as exc:
        print("refused:", exc)
    assert made_ is None, "a connection to another firm was made while sharing is off"
