"""Backup and restore, on a real database and real storage: what comes back, what a thief reads, and every way it can go wrong."""
from __future__ import annotations

import base64
import contextlib
import datetime as dt
import errno
import io
import json
import os
import shutil
import uuid
from pathlib import Path

import make
import psycopg
import pytest
from conftest import APP, BASE, RUN, _admin
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from correl8 import accounts, backup, backup_set, cli, config, db, jobs, ledger, migrate, restore, store
from correl8.db import all_rows, one, value
from correl8.errors import Refused

SAM = ledger.Actor(None, "Sam")
WORDS = b"Invented evidence about shadow__harbour, twice over. " * 40
SECRET_WORDS = ["Wanda Invented", "wanda@example.test", "shadow__harbour", "ledger-of-debts.txt", "Seven invented wallets"]
SOON = dt.datetime.now(dt.UTC).replace(microsecond=123456) + dt.timedelta(days=40)


class Install:
    """A Correl8 of its own: a database, buckets and a pool. `here()` makes it the one the code talks to."""

    def __init__(self, patch, template=f"{RUN}_blank"):
        self.name, self.patch = f"{RUN}_{uuid.uuid4().hex[:8]}", patch
        _admin("CREATE DATABASE {} TEMPLATE {}" if template else "CREATE DATABASE {}", *[n for n in (self.name, template) if n])
        self.app, self.owner = f"{APP}/{self.name}", f"{BASE}/{self.name}"
        self.pool = None

    def here(self):
        self.patch.setattr(store, "bucket", lambda b: f"{self.name.replace('_', '-')}-{b}")
        self.pool = self.pool or ConnectionPool(self.app, min_size=0, max_size=6, open=True, kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"})
        self.patch.setattr(db, "pool", lambda: self.pool)
        self.patch.setenv("CORREL8_DATABASE_URL", self.app)
        self.patch.setenv("CORREL8_OWNER_DATABASE_URL", self.owner)
        config.settings.cache_clear()
        return self

    @contextlib.contextmanager
    def tx(self, owner=False):
        with psycopg.connect(self.owner if owner else self.app, row_factory=dict_row, options="-c timezone=UTC") as conn:
            yield conn

    def lose_database(self):
        """The database is gone, and its storage is not."""
        self.close()
        _admin("DROP DATABASE {} WITH (FORCE)", self.name)
        _admin("CREATE DATABASE {} TEMPLATE {}", self.name, f"{RUN}_blank")
        return self.here()

    def close(self):
        if self.pool:
            self.pool.close()
            self.pool = None


@pytest.fixture
def installs(monkeypatch):
    made = []

    def new(**more):
        made.append(Install(monkeypatch, **more))
        return made[-1].here()
    yield new
    for i in made:
        i.close()
    monkeypatch.undo()
    config.settings.cache_clear()


@pytest.fixture
def folder(tmp_path, monkeypatch):
    path = tmp_path / "backups"
    path.mkdir(mode=0o750)
    (path / backup.MARKER).touch()
    monkeypatch.setenv("CORREL8_BACKUP_DIR", str(path))
    monkeypatch.setenv("CORREL8_BACKUP_EVERY_HOURS", "24")
    config.settings.cache_clear()
    return path


def keep(conn, data: bytes, where=store.POSSIBLES, until=None, name="ledger-of-debts.txt") -> dict:
    got = store.receive(io.BytesIO(data))
    try:
        return store.put(conn, got, where=where, media_type="text/plain", filename=name, created_by=None, locked_until=until)
    finally:
        os.unlink(got.path)


def only_real_files(i: Install):
    """`make.item` records a file that is not in storage beside the one it is given."""
    with i.tx(owner=True) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("DELETE FROM blob WHERE version_id = 'v1'")


def furnish(i: Install) -> dict:
    """An invented case: a sealed exhibit, one that is not, a report, a job in hand, an account and an anchor."""
    store.ensure_buckets()
    with i.tx() as conn:
        uid = accounts.create(conn, SAM, email="wanda@example.test", name="Wanda Invented", role="ADMIN", clearance="RED")["id"]
        u = accounts.User(uid, "Wanda Invented", "wanda@example.test", "ADMIN", "RED", frozenset(accounts.SECTIONS), None, dt.datetime.now(dt.UTC))
        conn.execute("INSERT INTO session (user_id, token_hash, expires_at) VALUES (%s, %s, now() + interval '1 hour')", (uid, os.urandom(32)))
        p = make.profile(conn, u, name="shadow__harbour", summary="Seven invented wallets\tand a \\ \"quoted\" \u202e name\nкириллица")
        plain, sealed = keep(conn, WORDS), keep(conn, WORDS + b"sealed", store.SEALED, SOON)
        report = keep(conn, b"%PDF invented", store.REPORTS, SOON, name="report.pdf")
        item = make.item(conn, p, u, blob_id=plain["id"], text_body=WORDS.decode())
        first = keep(conn, WORDS + b"sealed")
        exhibit = make.item(conn, p, u, blob_id=first["id"])
        conn.execute("""UPDATE item SET state = 'SEALED', sealed_blob_id = %s, sealed_at = now(), sealed_by = %s WHERE id = %s""", (sealed["id"], uid, exhibit["id"]))
        conn.execute("INSERT INTO job (kind, state, attempts, started_at) VALUES ('nothing', 'RUNNING', 1, now())")
        for n in range(3):
            ledger.record(conn, SAM, "TESTED", "item", item["id"], p["id"], number=n, text="кириллица \u202e \"quoted\" \\ \t", ratio=0.10)
    only_real_files(i)
    with i.tx() as conn:
        ledger.anchor(conn)
    with i.tx() as conn:
        ledger.record(conn, SAM, "TESTED")
    return {"user": u, "profile": p, "item": item, "exhibit": exhibit, "plain": plain, "sealed": sealed, "report": report}


def whole(i: Install) -> dict:
    """Every table's rows, for comparing."""
    with psycopg.connect(i.owner, row_factory=dict_row, options=backup_set.SESSION) as conn:
        out = {}
        for table, columns in backup_set.tables(conn).items():
            tally = backup_set.Tally()
            list(backup_set.copied(conn, table, columns, tally))
            out[table] = tally.said()
        return out


def verdict(i: Install) -> ledger.Verdict:
    with i.tx() as conn:
        return ledger.verify(conn)


def blobs(i: Install) -> dict:
    with i.tx() as conn:
        return {r["id"]: r for r in all_rows(conn, "SELECT * FROM blob")}


def actions(i: Install, name: str) -> list[dict]:
    with i.tx() as conn:
        return [r["detail"] for r in all_rows(conn, "SELECT detail FROM ledger WHERE action = %s ORDER BY seq", (name,))]


def back(folder, i: Install, **more) -> dict:
    return restore.restore(folder, owner_url=i.owner, app_url=i.app, say=lambda _: None, **more)


@pytest.fixture
def made(installs, folder):
    """An installation with a case in it, and one backup of it."""
    i = installs()
    i.case = furnish(i)
    i.before = whole(i)
    i.made = backup.run()
    return i


# -- there and back -------------------------------------------------------------------------------------------

def test_everything_comes_back(made, installs, folder):
    checked = backup.verify()
    assert checked.opened and not checked.problems and checked.files == 6           # four stored files, the database, the catalogue
    other = installs(template=None)
    done = back(folder, other)
    assert (done["files"], done["missing"], done["expired"], done["left_behind"], done["strays"]) == (4, [], 0, 0, 0) and done["intact"]

    after = whole(other)
    changed = {t for t in after if after[t] != made.before[t]}
    assert changed == {"ledger", "blob", "session", "job"}, changed                # and each of those only as follows
    old, new = blobs(made), blobs(other)
    for id_, blob in new.items():
        assert {k: v for k, v in blob.items() if k != "version_id"} == {k: v for k, v in old[id_].items() if k != "version_id"}
        assert store.matches(blob)
    with other.tx() as conn:
        assert value(conn, "SELECT count(*) FROM session WHERE revoked_at IS NULL") == 0
        assert one(conn, "SELECT state, attempts FROM job WHERE kind = 'nothing'") == {"state": "QUEUED", "attempts": 0}
        assert one(conn, "SELECT summary FROM profile WHERE display_name = 'shadow__harbour'")["summary"] == made.case["profile"]["summary"]
        assert accounts._open_totp(value(conn, "SELECT totp_secret FROM app_user"))
        # the sequences go on where they were, and the application's role is back with its limits
        assert value(conn, "SELECT rolsuper FROM pg_roles WHERE rolname = current_user") is False
    for which in ("sealed", "report"):
        blob = new[made.case[which]["id"]]
        _, until = store.look(blob["bucket"], blob["object_key"], blob["version_id"])
        assert until >= SOON - backup.SLACK
        with pytest.raises(store.Away):
            with store._asking():
                store.client().remove_object(store.bucket(blob["bucket"]), blob["object_key"], version_id=blob["version_id"])
    v = verdict(other)
    assert v.intact and v.anchors == 1 and len(v.restored) == 1 and f"to row {made.made['row']}" in v.restored[0], v
    assert len(actions(other, "FILE_RESTORED")) == 4
    (row,) = actions(other, "LEDGER_RESTORED")
    assert row["backup"] == made.made["run"] and row["manifest"] == made.made["manifest"] and row["jobs_queued_again"] == 1

    # and it goes on from there, in the same folder
    with other.tx() as conn:
        ledger.anchor(conn)
    assert backup.run()["new_files"] == 0
    assert verdict(other).intact


def test_a_whole_case_comes_back(installs, folder):
    """The demonstration goes through every phase, so nearly every table has rows."""
    from correl8 import demo
    i = installs()
    store.ensure_buckets()
    demo.run(lambda *_: None)
    before, files = whole(i), [b for b in blobs(i).values() if b["removed_at"] is None]
    backup.run()
    other = installs(template=None)
    assert back(folder, other)["files"] == len(files) > 10
    after = whole(other)
    assert sum(1 for t in after.values() if t["rows"]) > 35
    assert {t for t in after if after[t]["rows"] != before[t]["rows"]} == {"ledger"}
    assert {t for t in after if after[t] != before[t]} <= {"ledger", "blob", "session", "job"}
    assert all(store.matches(b) for b in blobs(other).values() if b["removed_at"] is None) and verdict(other).intact


def test_sequences_go_on(installs, folder):
    i = installs()
    furnish(i)
    with i.tx() as conn:
        name = value(conn, "SELECT sequencename::text FROM pg_sequences ORDER BY 1 LIMIT 1")
        for _ in range(5):
            last = value(conn, "SELECT nextval(%s::regclass)", (name,))
    backup.run()
    other = installs(template=None)
    back(folder, other)
    with other.tx() as conn:
        assert value(conn, "SELECT nextval(%s::regclass)", (name,)) == last + 1


def test_a_backup_from_an_older_version_is_brought_up_to_date(installs, folder):
    files = [name for name, _ in migrate.migration_files()]
    old = installs(template=None)
    migrate.migrate(old.owner, old.app, upto=set(files[:-1]))
    store.ensure_buckets()
    with old.tx(owner=True) as conn:
        ledger.record(conn, SAM, "TESTED")
        accounts.create(conn, SAM, email="wanda@example.test", name="Wanda Invented", role="ADMIN")
    backup.run(url=old.owner)
    for template in (None, f"{RUN}_blank"):                       # an empty database, and one this version has set up already
        new = installs(template=template)
        back(folder, new)
        with new.tx() as conn:
            assert [r["name"] for r in all_rows(conn, "SELECT name FROM schema_migration ORDER BY name")] == files
            assert value(conn, "SELECT email FROM app_user") == "wanda@example.test"
        assert verdict(new).intact


def test_a_backup_from_a_newer_version_is_refused(made, installs, folder, monkeypatch):
    real = migrate.migration_files()
    other = installs(template=None)
    monkeypatch.setattr(migrate, "migration_files", lambda: real[:-1])
    with pytest.raises(Refused, match="another version"):
        back(folder, other)


# -- what a thief gets ----------------------------------------------------------------------------------------

def test_nothing_in_the_folder_can_be_read_without_the_key(made, folder):
    lying = b"".join(p.read_bytes() + str(p).encode() for p in folder.rglob("*") if p.is_file())
    for word in SECRET_WORDS:
        assert word.encode() not in lying, word
    for blob in blobs(made).values():
        for secret in (bytes(blob["sha256"]), bytes(blob["blake3"]), bytes(blob["wrapped_key"])):
            assert secret not in lying and secret.hex().encode() not in lying
    kek = config.settings().keks["k1"]
    assert kek not in lying and base64.b64encode(kek) not in lying and kek.hex().encode() not in lying
    assert all(p.stat().st_mode & 0o007 == 0 for p in folder.rglob("*") if p.parent != folder)


def test_without_the_key_a_backup_can_still_be_checked(made, folder, monkeypatch, capsys):
    monkeypatch.delenv("CORREL8_KEK")
    config.settings.cache_clear()
    assert cli.main(["backup", "verify", str(folder)]) == 0
    assert "Without the key" in capsys.readouterr().out
    a_file = next(folder.glob("*/objects/*/*"))
    a_file.write_bytes(a_file.read_bytes()[:-1])
    assert cli.main(["backup", "verify", str(folder)]) == 1
    assert "is not as it was written" in capsys.readouterr().err


@pytest.fixture
def another_key(monkeypatch):
    def use(name="k1"):
        monkeypatch.setenv("CORREL8_KEK", base64.b64encode(b"w" * 32).decode())
        monkeypatch.setenv("CORREL8_KEK_ID", name)
        config.settings.cache_clear()
    yield use


@pytest.mark.parametrize(("name", "says"), [("k1", "is not the key"), ("k2", "called k1, which is not here")])
def test_a_restore_with_the_wrong_key_changes_nothing(made, installs, folder, another_key, name, says):
    other = installs()
    before = whole(other)
    another_key(name)
    with pytest.raises(Refused) as why:
        back(folder, other)
    assert says in " ".join(why.value.reasons)
    assert whole(other) == before and not store.client().bucket_exists(store.bucket(store.SEALED))


def test_no_backup_is_made_under_the_wrong_key(made, folder, another_key):
    """It would be worth nothing, and in the end push out the good ones."""
    another_key()
    with pytest.raises(Refused, match="is not the key"):
        backup.run()
    good, bad = backup_set.runs(next(folder.glob("*/runs")).parent)
    assert [r.name for r in good] == [made.made["run"]] and not bad


def test_after_a_key_rotation_old_and_new_backups_open_with_their_own_key(made, folder, monkeypatch, capsys):
    old, new = base64.b64encode(b"k" * 32).decode(), base64.b64encode(b"n" * 32).decode()
    monkeypatch.setenv("CORREL8_KEK", new)
    monkeypatch.setenv("CORREL8_KEK_ID", "k2")
    monkeypatch.setenv("CORREL8_KEK_RETIRED", f"k1={old}")
    config.settings.cache_clear()
    migrate.rotate_keys(made.owner)
    assert backup.run()["new_files"] == 0                          # the files are the same, only their keys are wrapped anew
    for run in folder.glob("*/runs/*"):
        assert not backup.verify(run.name).problems                # by its name in the list
    monkeypatch.delenv("CORREL8_KEK_RETIRED")
    config.settings.cache_clear()
    assert not backup.verify().problems
    assert "called k1, which is not here" in backup.verify(made.made["run"]).problems[0]
    assert cli.main(["backup", "list"]) == 0
    newer, older = capsys.readouterr().out.splitlines()
    assert "opens with the key k2" in newer and "NEEDS ANOTHER KEY, key k1" in older
    with pytest.raises(Refused, match="no backup"):
        backup.verify("2001-01-01T000000Z")


# -- damage ---------------------------------------------------------------------------------------------------

def flip(path: Path):
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(data)


def reseal_nothing(path: Path):
    """An edit by somebody who recomputes every hash they can, and has no key."""
    said = json.loads(path.read_bytes())
    said["objects"] = said["objects"][1:]
    path.write_text(json.dumps(said))


DAMAGE = {"a stored file": ("*/objects/*/*", flip), "a file gone": ("*/objects/*/*", Path.unlink), "the database": ("*/runs/*/database.c8", flip),
          "the database cut short": ("*/runs/*/database.c8", lambda p: p.write_bytes(p.read_bytes()[:-20])),
          "the catalogue": ("*/runs/*/catalogue.c8", flip), "the manifest edited": ("*/runs/*/manifest.json", reseal_nothing)}


@pytest.mark.parametrize("what", DAMAGE)
def test_a_damaged_backup_is_noticed_and_not_restored(made, installs, folder, what):
    where, harm = DAMAGE[what]
    harm(sorted(folder.glob(where))[0])
    checked = backup.verify()
    assert checked.problems, what
    assert actions(made, "BACKUP_VERIFIED")[-1]["intact"] is False
    with made.tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'BACKUP_DAMAGED'") == 1
        assert not backup.health_check(conn)[0]
    other = installs()
    before = whole(other)
    with pytest.raises(Refused):
        back(folder, other)
    assert whole(other) == before and not store.client().bucket_exists(store.bucket(store.SEALED))


def test_the_database_of_another_run_does_not_pass(made, folder, monkeypatch):
    backup.run()
    first, second = sorted(folder.glob("*/runs/*"))
    for name in (backup_set.DATABASE, backup_set.CATALOGUE, backup_set.MANIFEST):
        shutil.copy(first / name, second / name)
    with pytest.raises(Refused, match="another name than it was made under"):
        backup.verify()
    monkeypatch.setattr(backup_set, "_renamed", lambda name, said: False)           # as for one that does not hold its name
    assert "not the one the ledger recorded" in " ".join(backup.verify().problems)


def test_the_next_backup_mends_what_a_check_found(made, folder):
    """And with it the older runs, which share the file."""
    flip(next(folder.glob("*/objects/*/*")))
    (folder / "x").mkdir()
    assert backup.run()["new_files"] == 0                         # a changed byte is not seen by looking at sizes
    assert backup.verify().problems
    assert backup.run()["new_files"] == 1
    for run in folder.glob("*/runs/*"):
        assert not backup.verify(run).problems


# -- making it again ------------------------------------------------------------------------------------------

def test_a_second_backup_copies_only_what_is_new(made, folder):
    with made.tx() as conn:
        keep(conn, b"one more file")
    assert backup.run()["new_files"] == 1
    assert backup.run()["new_files"] == 0
    assert len(list(folder.glob("*/objects/*/*"))) == 5


def test_old_backups_go_and_what_the_others_need_stays(made, folder, monkeypatch):
    with made.tx() as conn:
        late = keep(conn, b"only in the newer ones")
        conn.execute("UPDATE blob SET deleted_at = now() WHERE id = %s", (made.case["plain"]["id"],))
    jobs.run_all()
    monkeypatch.setenv("CORREL8_BACKUP_KEEP", "2")
    config.settings.cache_clear()
    backup.run()
    gone = next(folder.glob(f"*/objects/*/{made.case['plain']['id']}"))
    assert len(list(folder.glob("*/runs/*"))) == 2 and (gone == next(folder.glob(f"*/objects/*/{made.case['plain']['id']}")))
    second = backup.run()
    assert len(list(folder.glob("*/runs/*"))) == 2 and not gone.exists()
    assert next(folder.glob(f"*/objects/*/{late['id']}"))
    for run in folder.glob("*/runs/*"):
        assert not backup.verify(run).problems
    assert actions(made, "BACKUPS_REMOVED") == [{"runs": [made.made["run"]], "files": 1, "kept": 2}]
    assert second["run"] > made.made["run"]


def test_no_file_goes_while_a_manifest_cannot_be_read(made, folder):
    backup.run()
    place = next(folder.glob("*/runs")).parent
    newest = sorted(place.glob("runs/*"))[-1]
    (newest / backup_set.MANIFEST).write_text("{")
    with made.tx() as conn:
        conn.execute("UPDATE blob SET deleted_at = now(), removed_at = now() WHERE id = %s", (made.case["plain"]["id"],))
    backup.run(keep=1)
    assert next(folder.glob(f"*/objects/*/{made.case['plain']['id']}")) and newest.exists()


def test_a_run_that_was_stopped_leaves_nothing_that_looks_finished(made, folder, monkeypatch):
    real = backup_set.write_manifest
    monkeypatch.setattr(backup_set, "write_manifest", lambda *a: (_ for _ in ()).throw(SystemExit(0)))
    with pytest.raises(SystemExit):
        backup.run()
    place = next(folder.glob("*/runs")).parent
    (place / "runs" / "2000-01-01T000000Z.part").mkdir()          # as a power cut leaves it
    monkeypatch.setattr(backup_set, "write_manifest", real)
    backup.run()
    assert len(list(place.glob("runs/*"))) == 2 and not list(place.glob("runs/*.part"))
    assert not actions(made, "BACKUP_FAILED")


def test_two_installations_can_share_a_folder(made, installs, folder):
    other = installs()
    furnish(other)
    mine = backup.run(keep=1)
    backup.run(keep=1)
    assert len(list(folder.glob("*/runs/*"))) == 2
    assert not backup.verify().problems and mine["files"] == 4
    with pytest.raises(Refused, match="several installations"):
        backup_set.find(folder)


# -- what happens meanwhile -----------------------------------------------------------------------------------

def between(monkeypatch, do):
    """Do something after the database was copied and before the files are."""
    real = backup._Copy.__init__

    def init(self, *a):
        do()
        real(self, *a)
    monkeypatch.setattr(backup._Copy, "__init__", init)


def test_nothing_is_deleted_from_storage_while_a_backup_copies(made, installs, folder, monkeypatch):
    with made.tx() as conn:
        doomed = keep(conn, b"deleted while it was copied")
    done = []

    def delete():
        with made.tx() as conn:
            conn.execute("UPDATE blob SET deleted_at = now() WHERE id = %s", (doomed["id"],))
        done.append(store.remove_deleted())
    between(monkeypatch, delete)
    got = backup.run()
    assert done == [0] and got["missing"] == 0
    with made.tx() as conn:
        assert value(conn, "SELECT count(*) FROM job WHERE kind = 'remove_files' AND state = 'QUEUED'") == 1
    assert store.remove_deleted() == 1
    other = installs()
    assert back(folder, other)["files"] == 5


def test_a_file_taken_in_meanwhile_is_in_the_next_one(made, installs, folder, monkeypatch):
    with made.tx() as conn:
        def take():
            keep(conn, b"taken in while the files were copied")     # in storage already, and not yet on record
            with made.tx() as second:
                keep(second, b"on record, a moment too late")
                ledger.record(second, SAM, "TESTED")
            with made.tx() as third:
                ledger.anchor(third)                                # names a row the copy of the database does not have
        with monkeypatch.context() as patch:
            between(patch, take)
            got = backup.run()
    assert got["files"] == 4
    other = installs()
    assert back(next(folder.glob(f"*/runs/{got['run']}")), other)["files"] == 4 and verdict(other).intact
    made.here()
    assert backup.run()["new_files"] == 2


def test_a_sealed_file_behind_a_delete_marker_is_copied(made, folder):
    with made.tx() as conn:
        hidden = keep(conn, b"somebody tried to remove this", store.SEALED, SOON)
    name = store.bucket(store.SEALED)
    store.client().remove_object(name, hidden["object_key"])
    store.client().put_object(name, hidden["object_key"], io.BytesIO(b"forged"), 6)
    assert hidden["object_key"] not in [o.object_name for o in store.client().list_objects(name, recursive=True) if o.size != 6]
    got = backup.run()
    assert got["new_files"] == 1 and not got["incomplete"] and not backup.verify().problems


def test_a_file_that_is_gone_is_named_marked_and_kept_from_earlier_backups(made, installs, folder):
    with made.tx() as conn:
        lost = keep(conn, b"never in a backup")
        item = make.item(conn, made.case["profile"], made.case["user"], blob_id=lost["id"])
    only_real_files(made)
    for blob in (lost, made.case["plain"]):
        store.client().remove_object(store.bucket("possibles"), blob["object_key"])
    said = []
    got = backup.run(say=said.append)
    assert got["missing"] == 1 and got["incomplete"]
    assert any(str(lost["id"]) in s and "no earlier backup" in s for s in said) and any("still has it" in s for s in said)
    with made.tx() as conn:
        for id_ in (item["id"], made.case["item"]["id"]):
            assert one(conn, "SELECT integrity_failed_at FROM item WHERE id = %s", (id_,))["integrity_failed_at"]
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'BACKUP_INCOMPLETE'") == 1
        assert not backup.health_last(conn)[0]
    got = backup.run()                                            # known by now, and said without an alarm
    assert got["missing"] == 1 and not got["incomplete"]
    with made.tx() as conn:
        ok, words = backup.health_last(conn)
    assert ok and "already marked as damaged: 1." in words
    other = installs()
    done = back(folder, other)
    assert done["missing"] == [str(lost["id"])] and store.matches(blobs(other)[made.case["plain"]["id"]])


def test_a_sealed_file_without_its_lock_is_an_alarm(made, folder):
    with made.tx(owner=True) as conn:
        conn.execute("UPDATE blob SET locked_until = locked_until + interval '90 days' WHERE id = %s", (made.case["sealed"]["id"],))
    said = []
    assert backup.run(say=said.append)["incomplete"] and "not locked in storage as its record says" in said[-1]


# -- the folder -----------------------------------------------------------------------------------------------

def test_an_unprepared_folder_is_not_written_to(made, folder):
    """As when the disk that should be mounted there is not."""
    (folder / backup.MARKER).unlink()
    with pytest.raises(Refused, match="disk is mounted"):
        backup.run()
    assert "disk is mounted" in actions(made, "BACKUP_FAILED")[0]["reason"]
    with made.tx() as conn:
        ok, words = backup.health_last(conn)
        assert not ok and "failed" in words and "The last good one is from" in words
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'BACKUP_FAILED'") == 1


def test_a_full_disk_is_said_before_it_is_full(made, monkeypatch):
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 9, backup.RESERVE + 5))
    with pytest.raises(Refused, match="are always left free"):
        backup.run()


@pytest.mark.parametrize(("number", "says"), [(errno.ENOSPC, "is full"), (errno.EROFS, "cannot write"), (errno.EIO, "Check the disk")])
def test_a_disk_that_refuses(made, folder, monkeypatch, number, says):
    with made.tx() as conn:
        keep(conn, b"copied before the disk was full")
    real = backup_set.write_sealed

    def refuse(where, name, *a):
        if name == backup_set.CATALOGUE:
            raise OSError(number, os.strerror(number))
        return real(where, name, *a)
    monkeypatch.setattr(backup_set, "write_sealed", refuse)
    with pytest.raises(Refused, match=says):
        backup.run()
    place = next(folder.glob("*/runs")).parent
    assert len(list(place.glob("runs/*"))) == 1
    assert len(list(place.glob("objects/*/*"))) == (4 if number == errno.ENOSPC else 5)     # a full disk gets its room back
    assert not backup.verify().problems


def test_storage_that_does_not_answer_fails_the_run_and_marks_nothing(made, monkeypatch):
    monkeypatch.setattr(store, "look", lambda *a: (_ for _ in ()).throw(store.Away("The storage server did not answer.")))
    with pytest.raises(Refused, match="did not answer"):
        backup.run()
    with made.tx() as conn:
        assert value(conn, "SELECT count(*) FROM item WHERE integrity_failed_at IS NOT NULL") == 0


def test_one_backup_at_a_time(made, folder):
    with backup._alone(made.app), pytest.raises(Refused, match="already"):
        backup.run()
    assert not actions(made, "BACKUP_FAILED")


# -- where a restore may go -----------------------------------------------------------------------------------

def test_a_restore_only_goes_into_an_empty_installation(made, installs, folder):
    with pytest.raises(Refused, match="already holds data"):
        back(folder, made)
    assert whole(made)["profile"]["rows"] == 1
    other = installs()
    store.ensure_buckets()
    store.client().put_object(store.bucket("possibles"), "2026/01/stray", io.BytesIO(b"x"), 1)
    with pytest.raises(Refused, match="Storage is not empty"):
        back(folder, other)
    assert whole(other)["profile"]["rows"] == 0
    with pytest.raises(Refused, match="no backup"):
        back(folder / "nowhere", other)
    third = installs()
    with third.tx() as conn:
        conn.execute("SELECT 1")
        with pytest.raises(Refused, match="connected to the database"):
            back(folder, third)


@pytest.mark.parametrize("when", ["_files", "_schema"])
def test_what_is_entered_while_the_backup_is_checked_is_not_lost(made, installs, folder, monkeypatch, when):
    """Somebody starts the application on the new machine before the restore is through."""
    other = installs()
    real = getattr(restore, when)

    def busy(*a):
        with other.tx() as conn:
            if not value(conn, "SELECT 1 FROM app_user LIMIT 1"):
                make.user(conn, name="Came First")
        return real(*a)
    monkeypatch.setattr(restore, when, busy)
    if when == "_schema":                                          # a schema newer than the backup's would be made anew
        with other.tx(owner=True) as conn:
            conn.execute("INSERT INTO schema_migration (name, sha256) VALUES ('9999_later.sql', 'x')")
    with pytest.raises(Refused, match="already holds data"):
        back(folder, other)
    with other.tx() as conn:
        assert value(conn, "SELECT name FROM app_user") == "Came First"


def test_a_restore_that_was_stopped_can_be_run_again(made, installs, folder, monkeypatch):
    other = installs()
    real = store.write_restore
    monkeypatch.setattr(store, "write_restore", lambda *a: (real(*a), 1 / 0))
    with pytest.raises(ZeroDivisionError):
        back(folder, other)
    assert whole(other)["profile"]["rows"] == 0
    monkeypatch.setattr(store, "write_restore", real)
    assert back(folder, other)["files"] == 4
    sealed = blobs(other)[made.case["sealed"]["id"]]
    assert [v for w, k, v in store.everything() if k == sealed["object_key"]] == [sealed["version_id"]]      # not stored twice
    v = verdict(other)
    assert v.intact and len(v.restored) == 1, v


def test_a_lock_that_has_run_out_is_not_set_again(installs, folder):
    i = installs()
    case = furnish(i)
    with i.tx(owner=True) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("UPDATE blob SET locked_until = now() - interval '1 day' WHERE id = %s", (case["report"]["id"],))
    backup.run()
    place = next(folder.glob("*/runs")).parent
    assert case["report"]["id"]
    other = installs()
    done = back(place, other)
    assert done["expired"] == 0                                    # storage still holds a later date, and that is the one put back
    blob = blobs(other)[case["report"]["id"]]
    assert store.look(blob["bucket"], blob["object_key"], blob["version_id"])[1] >= SOON - dt.timedelta(seconds=1)
    assert restore._lock(blob, None) is None


# -- the ledger after a restore (finding E6) ------------------------------------------------------------------

@pytest.fixture
def put_back(made, folder):
    """Only the database is lost, after more work and another anchor. Its storage kept running."""
    with made.tx() as conn:
        for _ in range(5):
            ledger.record(conn, SAM, "TESTED")
        made.newer = keep(conn, b"came in after the backup", store.SEALED, SOON)
    with made.tx() as conn:
        made.far = ledger.anchor(conn)
    made.lose_database()
    made.done = back(folder, made, keep_storage=True)
    return made


def damage(i: Install, *statements):
    with i.tx(owner=True) as conn:
        conn.execute("SET session_replication_role = replica")
        for s in statements:
            conn.execute(s)


def test_an_honest_restore_leaves_the_ledger_intact(put_back):
    assert put_back.done["left_behind"] == 1 and put_back.done["strays"] == 1 and put_back.done["files"] == 4
    now = blobs(put_back)
    for which in ("plain", "sealed", "report"):                    # the very copies that were there, not new ones
        assert now[put_back.case[which]["id"]] == put_back.case[which], which
    v = verdict(put_back)
    assert v.intact and "left behind: 1." in v.restored[0], v


def test_the_same_row_numbers_can_be_anchored_again(put_back):
    with put_back.tx() as conn:
        while value(conn, "SELECT max(seq) FROM ledger") < put_back.far:
            ledger.record(conn, SAM, "TESTED")
    with put_back.tx() as conn:
        assert ledger.anchor(conn) == put_back.far
    assert verdict(put_back).intact
    damage(put_back, f"UPDATE ledger SET actor_name = 'Alex' WHERE seq = {put_back.far}",
           f"UPDATE ledger l SET hash = sha256(l.prev_hash || convert_to(ledger_payload(l), 'UTF8')) WHERE seq = {put_back.far}")
    assert verdict(put_back).problems == [f"Row {put_back.far} does not match its locked anchor: the ledger was rebuilt."]


@pytest.mark.parametrize(("harm", "says"), [
    (["DELETE FROM ledger WHERE seq > 5"], "was anchored and is no longer"),
    (["UPDATE ledger SET action = 'OTHER' WHERE seq = 2"], "Row 2 was changed"),
    (["UPDATE ledger SET action = 'OTHER' WHERE action = 'LEDGER_RESTORED'"], "a restore that the ledger does not")])
def test_tampering_is_still_told_apart_from_a_restore(put_back, harm, says):
    damage(put_back, *harm)
    assert says in " ".join(verdict(put_back).problems)


def test_a_forged_record_excuses_nothing(made):
    with made.tx() as conn:
        head = one(conn, "SELECT seq, hash FROM ledger ORDER BY seq DESC LIMIT 1")
        anchored = value(conn, "SELECT max(seq) FROM ledger_anchor")
    said = {"row": head["seq"], "hash": head["hash"].hex(), "at": "2027-01-01T00:00:00+00:00", "backup": "x", "replaces": [],
            "left_behind": [[k, v] for k, v in store.anchor_versions()]}
    key = store.write_restore("20270101T000000-1", json.dumps(said).encode(), SOON)
    assert "a restore that the ledger does not" in " ".join(verdict(made).problems)
    with made.tx() as conn:                                        # even with a row to go with it, no anchor before its own row
        ledger.record(conn, SAM, "LEDGER_RESTORED", marker=key)
    assert verdict(made).intact
    damage(made, f"UPDATE ledger SET hash = '\\x00' WHERE seq = {anchored}")
    assert f"Row {anchored} does not match its locked anchor: the ledger was rebuilt." in verdict(made).problems


@pytest.mark.parametrize("body", [b"junk", b"[]", b'{"row": "x"}', b'{"row": 1, "hash": "00", "at": "", "backup": "", "replaces": [], "left_behind": [1]}'])
def test_a_record_nobody_can_read_is_a_problem_and_not_a_crash(made, body):
    store.write_restore("20270101T000000-1", body, SOON)
    assert "cannot be read" in " ".join(verdict(made).problems)


def test_a_restored_installation_can_be_restored_again(put_back, installs, folder):
    backup.run()
    other = installs()
    back(folder, other)
    v = verdict(other)
    assert v.intact and len(v.restored) == 2, v


# -- the schedule and Health ----------------------------------------------------------------------------------

def ago(i: Install, action: str, hours: float):
    damage(i, f"UPDATE ledger SET at = now() - interval '{hours} hours' WHERE action = '{action}'")


def test_when_a_backup_is_due(made, folder):
    assert not backup.due()
    ago(made, "BACKUP_MADE", 23)
    assert not backup.due()
    ago(made, "BACKUP_MADE", 25)
    assert backup.due()
    (folder / backup.MARKER).unlink()
    with pytest.raises(Refused):
        backup.run()
    assert not backup.due()                                        # not every half minute
    ago(made, "BACKUP_FAILED", 1.1)
    assert backup.due()


def test_a_new_folder_gets_its_first_backup_at_once(made, tmp_path, monkeypatch):
    other = tmp_path / "another"
    other.mkdir()
    (other / backup.MARKER).touch()
    monkeypatch.setenv("CORREL8_BACKUP_DIR", str(other))
    config.settings.cache_clear()
    assert backup.due()
    backup.run()
    assert not backup.due()


def test_a_turn_makes_one_and_checks_it(installs, folder, capsys):
    i = installs()
    furnish(i)
    assert backup.due()
    with i.tx() as conn:
        assert "No backup has been made yet" in backup.health_last(conn)[1]
    backup.turn()
    assert "The full check passed." in capsys.readouterr().out and not backup.due()
    with i.tx() as conn:
        for check in (backup.health_last, backup.health_check):
            assert check(conn)[0], check(conn)
    backup.turn()
    assert len(actions(i, "BACKUP_VERIFIED")) == 1                 # once a week is enough


def test_an_empty_installation_waits_without_a_word(installs, folder):
    i = installs()
    store.ensure_buckets()
    with pytest.raises(Refused, match="nothing to back up yet"):
        backup.run()
    assert not actions(i, "BACKUP_FAILED")


def test_a_backup_that_is_late_reaches_the_administrators(made):
    def told():
        with made.tx() as conn:
            return value(conn, "SELECT count(*) FROM alert WHERE kind = 'BACKUP_LATE'")
    backup.watch(7200)
    assert told() == 0
    ago(made, "BACKUP_MADE", 49)
    with made.tx() as conn:
        ok, words = backup.health_last(conn)
    assert not ok and "more than two intervals" in words
    backup.watch(60)                                               # the machine has only just been started
    assert told() == 0
    backup.watch(7200)
    backup.watch(7200)
    assert told() == 1


def test_with_backups_off_nothing_is_late_and_health_says_so(made, monkeypatch):
    monkeypatch.setenv("CORREL8_BACKUP_EVERY_HOURS", "0")
    config.settings.cache_clear()
    ago(made, "BACKUP_MADE", 500)
    backup.watch(7200)
    with made.tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'BACKUP_LATE'") == 0
        ok, words = backup.health_last(conn)
    assert not ok and "are off" in words


def test_a_change_of_the_schedule_is_on_record(made, monkeypatch):
    backup._note_settings()
    backup._note_settings()
    monkeypatch.setenv("CORREL8_BACKUP_EVERY_HOURS", "0")
    config.settings.cache_clear()
    backup._note_settings()
    assert [d["every_hours"] for d in actions(made, "BACKUP_SETTINGS")] == [24, 0]


@pytest.mark.parametrize(("name", "said"), [("CORREL8_BACKUP_EVERY_HOURS", "daily"), ("CORREL8_BACKUP_KEEP", "0"), ("CORREL8_BACKUP_KEEP", "-3")])
def test_a_setting_that_makes_no_sense_is_refused(monkeypatch, name, said):
    monkeypatch.setenv(name, said)
    config.settings.cache_clear()
    with pytest.raises(config.ConfigError, match=name):
        config.settings()
    monkeypatch.undo()
    config.settings.cache_clear()


# -- the command line -----------------------------------------------------------------------------------------

def test_the_commands(made, installs, folder, capsys):
    assert cli.main(["backup", "run"]) == 0 and "is made and checked" in capsys.readouterr().out
    assert cli.main(["backup", "list"]) == 0 and capsys.readouterr().out.count("ledger row") == 2
    assert cli.main(["backup", "verify"]) == 0 and "opened with the key" in capsys.readouterr().out
    assert cli.main(["backup", "status"]) == 0 and "Last check" in capsys.readouterr().out
    assert cli.main(["restore", str(folder)]) == 1 and "already holds data" in capsys.readouterr().err
    installs()
    assert cli.main(["restore", str(folder)]) == 0
    assert "Ledger: intact" in capsys.readouterr().out
    assert cli.main(["ledger", "verify"]) == 0 and "Restored on" in capsys.readouterr().out


def test_a_refused_password_is_told_from_no_answer(monkeypatch, capsys):
    from correl8.config import settings
    good = settings().database_url
    for url, says in ((good.replace("app-test-password", "another"), "refused the password"),
                      (good.replace(":55432", ":1"), "did not answer")):
        monkeypatch.setattr(db, "pool", lambda u=url: ConnectionPool(u, min_size=0, max_size=1, timeout=0.2, open=True))
        monkeypatch.setenv("CORREL8_DATABASE_URL", url)
        config.settings.cache_clear()
        assert cli.main(["unlock-user", "--email", "nobody@example.test"]) == 1
        said = capsys.readouterr().err
        assert says in said and ("Do not delete" in said) == ("password" in says)
        monkeypatch.setenv("CORREL8_OWNER_DATABASE_URL", url)
        assert cli.main(["migrate"]) == 1 and says in capsys.readouterr().err
    monkeypatch.undo()
    config.settings.cache_clear()
