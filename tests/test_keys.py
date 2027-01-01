"""The key-encryption key: a wrong one takes nothing in, a rotation goes on past what does not open, and a key has a name."""
from __future__ import annotations

import base64
import io
import os

import make
import pytest
from api import Browser, browser, error

from correl8 import accounts, cli, config, crypto, keys, ledger, migrate, store
from correl8.db import all_rows, value
from correl8.errors import Refused


def key(letter: bytes) -> str:
    return base64.b64encode(letter * 32).decode()


@pytest.fixture
def ring(monkeypatch):
    """`ring(KEK=..., KEK_ID=..., KEK_RETIRED=...)` starts this process again with other keys, and the test ends with its own."""
    def change(**names):
        for name, said in names.items():
            monkeypatch.setenv(f"CORREL8_{name}", said)
        config.settings.cache_clear()
    yield change
    monkeypatch.undo()
    config.settings.cache_clear()


def put(conn, words: bytes = b"kept words") -> dict:
    received = store.receive(io.BytesIO(words + os.urandom(8)))
    try:
        return store.put(conn, received, where=store.POSSIBLES, media_type="text/plain", filename=None, created_by=None)
    finally:
        os.unlink(received.path)


def test_a_key_is_known_by_eight_characters_that_are_not_the_key():
    a, b = crypto.check_value(b"k" * 32), crypto.check_value(b"n" * 32)
    assert len(a) == 8 and a != b and a == crypto.check_value(b"k" * 32)
    assert a not in key(b"k") and a not in (b"k" * 32).hex()


def test_a_wrong_key_takes_no_file_in_and_stops_the_start(scratch, connect, ring, monkeypatch):
    app_url, _ = scratch
    with connect(app_url) as conn:
        first = put(conn)
    monkeypatch.setattr("correl8.db.transaction", lambda: connect(app_url))       # serve and worker ask the database they start on
    ring(KEK=key(b"w"))
    with connect(app_url) as conn:
        with pytest.raises(Refused) as refused:
            put(conn)
        assert refused.value.status == 503 and refused.value.code == "wrong_key"
        expected, given = crypto.check_value(b"k" * 32), crypto.check_value(b"w" * 32)
        assert expected in refused.value.message and given in refused.value.message and key(b"w") not in refused.value.message
        assert value(conn, "SELECT count(*) FROM blob") == 1, "nothing was stored under the wrong key"
    with pytest.raises(config.ConfigError, match="not the key this database was made with"):
        keys.at_start()
    ring(KEK=key(b"k"))
    with connect(app_url) as conn:
        assert keys.at_start() == [] and store.matches(store.get(conn, first["id"]))


def test_the_commands_that_write_refuse_a_wrong_key_with_exit_2(ring, tx, capsys):
    with tx() as conn:
        put(conn)
    ring(KEK=key(b"w"))
    for command in ("serve", "worker"):
        assert cli.main([command]) == 2
        said = capsys.readouterr().err
        assert "CORREL8_KEK is not the key this database was made with" in said and "Traceback" not in said


def test_a_database_from_before_the_check_value_proves_the_key_on_what_it_holds(scratch, connect, ring):
    """As after an upgrade from 0.1.0: files and people, and no check value on record."""
    app_url, owner_url = scratch
    with connect(app_url) as conn:
        put(conn)
        accounts.create(conn, ledger.SYSTEM, email="up@example.test", name="Up", role="ADMIN")
    with connect(owner_url) as owner:
        owner.execute("ALTER TABLE key_check DISABLE TRIGGER key_check_permanent")
        owner.execute("DELETE FROM key_check")
        owner.execute("ALTER TABLE key_check ENABLE TRIGGER key_check_permanent")
    ring(KEK=key(b"w"))
    with connect(app_url) as conn:
        assert "does not open what is stored under the name k1" in keys.wrong(conn)
        assert value(conn, "SELECT count(*) FROM key_check") == 0, "a key that opens nothing is not put on record"
    ring(KEK=key(b"k"))
    with connect(app_url) as conn:
        assert keys.wrong(conn) is None
        assert all_rows(conn, "SELECT kek_id, check_value FROM key_check") == [{"kek_id": "k1", "check_value": crypto.check_value(b"k" * 32)}]


def test_the_check_value_on_record_cannot_be_changed_by_the_application(tx):
    with tx() as conn:
        put(conn)
    for statement in ("UPDATE key_check SET check_value = '00000000'", "DELETE FROM key_check"):
        with pytest.raises(Exception, match="permission denied"), tx() as conn:
            conn.execute(statement)


def test_under_a_wrong_key_sign_in_says_so_to_everybody_and_counts_no_failure(ring, tx):
    with tx() as conn:
        put(conn)
        before = value(conn, "SELECT count(*) FROM ledger WHERE action = 'SIGN_IN_FAILED'")
    ring(KEK=key(b"w"))
    e = error(Browser().post("/auth/sign-in", json={"email": "nobody@example.test", "password": "x", "code": "000000"}), 503, "wrong_key")
    assert "nothing is wrong with your account" in e["message"] and "CORREL8_KEK" in e["message"]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'SIGN_IN_FAILED'") == before


def test_an_upload_under_a_wrong_key_is_refused_and_leaves_no_item(ring, tx):
    b = browser("ADMIN")
    with tx() as conn:
        p = make.profile(conn, b.user)
        put(conn)
    ring(KEK=key(b"w"))
    e = error(b.post(f"/profiles/{p['id']}/items/text", json={"body": "Words that must not be lost under a wrong key."}), 503, "wrong_key")
    assert "Nothing was written" in e["message"]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM item WHERE profile_id = %s", (p["id"],)) == 0


def test_rotation_goes_on_past_a_key_that_does_not_open_and_says_which(scratch, connect, ring, capsys, monkeypatch):
    app_url, owner_url = scratch
    with connect(app_url) as conn:
        good = put(conn)
        made = accounts.create(conn, ledger.SYSTEM, email="r@example.test", name="R", role="ADMIN")
        u = make.user(conn)
        lost = make.item(conn, make.profile(conn, u, name="vex__marrow"), u, title="Taken in under a key nobody has")       # its key is not one
    ring(KEK=key(b"n"), KEK_ID="k2", KEK_RETIRED="k1=" + key(b"k"))
    left = migrate.rotate_keys(owner_url)
    assert left == migrate.rotate_keys(owner_url), "it can be run again and ends the same way"
    assert [(f["title"], f["profile"], f["key"], f["blob"]) for f in left["files"]] == [(lost["title"], "vex__marrow", "k1", lost["blob_id"])]
    assert left["secrets"] == [u.email], "a sign-in secret that does not open is named, and the others are moved"
    with connect(app_url) as conn:
        assert value(conn, "SELECT kek_id FROM blob WHERE id = %s", (good["id"],)) == "k2"
        assert bytes(value(conn, "SELECT totp_secret FROM app_user WHERE id = %s", (made["id"],))).startswith(b"k2\x00")
        told = value(conn, "SELECT detail FROM ledger WHERE action = 'KEYS_ROTATED' ORDER BY seq LIMIT 1")
        assert told == {"to_key": "k2", "files_moved": 1, "files_left": 1, "secrets_left": 1}
        assert value(conn, "SELECT check_value FROM key_check WHERE kek_id = 'k2'") == crypto.check_value(b"n" * 32)
    monkeypatch.setattr(migrate, "owner_database_url", lambda: owner_url)
    assert cli.main(["rotate-keys"]) == 1
    said = capsys.readouterr().out
    assert "Taken in under a key nobody has" in said and "Keep the old key in CORREL8_KEK_RETIRED" in said and "Traceback" not in said
    assert f"the sign-in secret of {u.email}" in said


def test_rotation_says_where_to_run_it_when_it_has_no_owner_address(monkeypatch, capsys):
    monkeypatch.delenv("CORREL8_OWNER_DATABASE_URL")
    monkeypatch.chdir("/")                       # no .env to fill it in again
    assert cli.main(["rotate-keys"]) == 2
    assert "docker compose run --rm migrate correl8 rotate-keys" in capsys.readouterr().err


def test_a_retired_key_that_is_not_given_is_named_and_does_not_stop_the_start(scratch, connect, ring, monkeypatch):
    app_url, owner_url = scratch
    with connect(app_url) as conn:
        put(conn)
    ring(KEK=key(b"n"), KEK_ID="k2", KEK_RETIRED="")
    monkeypatch.setattr("correl8.db.transaction", lambda: connect(app_url))
    lines = keys.at_start()
    assert len(lines) == 1 and "Key k1 is not in CORREL8_KEK_RETIRED: 1 stored files" in lines[0]
    with connect(app_url) as conn:
        assert [(k["id"], k["active"], k["present"], k["files"]) for k in keys.listing(conn)] == [("k2", True, True, 0), ("k1", False, False, 1)]


def test_setup_and_health_name_the_key_by_its_check_value(tmp_path, capsys):
    path = tmp_path / ".env"
    assert cli.main(["setup", "--path", str(path)]) == 0
    written = next(line.split("=", 1)[1] for line in path.read_text().splitlines() if line.startswith("CORREL8_KEK="))
    said = capsys.readouterr().out
    assert crypto.check_value(base64.b64decode(written)) in said and written not in said
    health = {h["key"]: h for h in browser("ADMIN").get("/settings").json()["health"]}
    assert health["keys"]["ok"] and f"check value {crypto.check_value(b'k' * 32)}" in health["keys"]["detail"]
