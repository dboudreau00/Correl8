"""Vocabulary, alerts, accounts, the ledger, the settings page and the command line."""
from __future__ import annotations

import base64
import stat
import uuid

import make
import pytest
from api import browser, error
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from correl8 import accounts, alerts, claims, cli, db, ledger, policy, sandbox, upkeep
from correl8.config import ConfigError
from correl8.db import value


@pytest.fixture
def aside(scratch, monkeypatch):
    """A database and buckets of its own, for what changes the rules or the records every other test reads."""
    pool = ConnectionPool(scratch[0], min_size=1, max_size=6, open=True,
                          kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"})
    monkeypatch.setattr(db, "pool", lambda: pool)
    yield scratch
    pool.close()


def test_meta_and_people():
    b = browser()
    meta = b.get("/meta").json()
    assert meta["labels"]["status"]["ACTIVE"] == "Active" and meta["labels"]["declaration"]["RESPONSIBLE_PERSON"]
    assert set(meta["identifier_types"][0]) == {"key", "label", "strong"}
    assert set(meta["relationship_types"][0]) == {"key", "label", "inverse", "sign", "from", "to"}
    assert set(meta["policy"]) == {"version", "possible_days", "sealed_days", "report_days", "stale_claim_days", "minimum_words", "sufficient_words"}
    assert meta["source_url"].startswith("https://")
    assert meta["link_capture"] is False and meta["max_upload_bytes"] == 8 * 1024 * 1024
    assert str(b.user.id) in {p["id"] for p in b.get("/people").json()}


def test_alerts_are_your_own_and_never_name_what_you_cannot_open(tx):
    mine, other = browser(clearance="AMBER", sections=()), browser()
    with tx() as conn:
        seen = make.profile(conn, mine.user)
        secret = make.profile(conn, mine.user, classification="RED")
        writer = make.user(conn)
        claim = make.claim(conn, seen, writer, section="IDENTITY", label="Uses a secret surname")
        alerts.tell_owner(conn, seen["id"], "NOTICE", "Something plain happened.")
        alerts.tell_owner(conn, seen["id"], "CLAIM_LOWERED", "“Uses a secret surname” dropped to low.", str(claim["id"]))
        alerts.tell_owner(conn, secret["id"], "NOTICE", f"{secret['display_name']} needs a look.")
    got = mine.get("/alerts").json()
    assert got["total"] == 3
    words = " ".join(r["message"] for r in got["rows"])
    assert "plain happened" in words and "surname" not in words and secret["display_name"] not in words
    assert [r["profile"] for r in got["rows"] if "cannot open. Ask" in r["message"]] == [None]
    assert other.get("/alerts").json() == {"total": 0, "rows": []}
    assert other.post("/alerts/read", json={"all": True}).status_code == 204
    assert not any(r["read"] for r in mine.get("/alerts").json()["rows"])
    first = got["rows"][0]["id"]
    assert mine.post("/alerts/read", json={"ids": [first]}).status_code == 204
    assert [r["id"] for r in mine.get("/alerts").json()["rows"] if r["read"]] == [first]
    error(mine.post("/alerts/read", json={}), 400, "invalid")


def test_accounts_are_for_administrators_with_a_fresh_code():
    admin, analyst = browser("ADMIN"), browser()
    wanted = {"name": "Noor", "email": f"{uuid.uuid4().hex[:8]}@example.test", "role": "ANALYST", "clearance": "AMBER", "sections": []}
    for call in (analyst.get("/users"), analyst.post("/users", json=wanted),
                 analyst.patch(f"/users/{admin.user.id}", json={"is_active": False}), analyst.post(f"/users/{admin.user.id}/reset")):
        error(call, 403, "refused")
    made = admin.post("/users", json=wanted).json()
    assert set(made) == {"id", "password", "otpauth", "qr_svg", "recovery_codes"}
    assert made["qr_svg"].startswith("<svg") and "xmlns" in made["qr_svg"] and made["otpauth"].startswith("otpauth://totp/")
    row = next(r for r in admin.get("/users").json() if r["id"] == made["id"])
    assert set(row) == {"id", "name", "email", "role", "clearance", "sections", "is_active", "last_sign_in", "created_at", "is_master",
                        "last_address", "failed_day", "locked_until"}
    changed = admin.patch(f"/users/{made['id']}", json={"role": "REVIEWER", "sections": ["BEHAVIOUR"]}).json()
    assert changed["role"] == "REVIEWER" and changed["sections"] == ["BEHAVIOUR"] and changed["clearance"] == "AMBER"
    assert admin.post(f"/users/{made['id']}/reset").json()["password"] != made["password"]
    error(admin.stale().post("/users", json=wanted), 403, "confirm")


def test_the_ledger_is_for_auditors_and_keeps_its_words_from_the_uncleared(tx):
    reviewer, analyst = browser("REVIEWER", clearance="AMBER", sections=()), browser()
    error(analyst.get("/ledger"), 403, "refused")
    error(analyst.post("/ledger/verify"), 403, "refused")
    with tx() as conn:
        open_one = make.profile(conn, analyst.user)
        closed = make.profile(conn, analyst.user, classification="RED")
        ledger.record(conn, analyst.user, "TEST_STEP", "profile", open_one["id"], open_one["id"], note="readable words")
        ledger.record(conn, analyst.user, "TEST_STEP", "profile", closed["id"], closed["id"], note="hidden words")
        claim = claims.create(conn, analyst.user, open_one["id"], section="IDENTITY", label="Hidden label", value_="x")
        ledger.record(conn, analyst.user, "TEST_PAIR", "profile", open_one["id"], open_one["id"], other=str(closed["id"]), why="x")
    assert reviewer.get("/ledger", params={"action": "TEST_PAIR"}).json()["rows"][0]["detail"] == {"why": "x"}
    rows = reviewer.get("/ledger", params={"action": "TEST_STEP", "actor": str(analyst.user.id)}).json()["rows"]
    assert {r["detail"].get("note") for r in rows} == {"readable words", None}
    assert [r["profile"] for r in rows if not r["detail"]] == [None]
    added = reviewer.get("/ledger", params={"profile_id": str(open_one["id"]), "action": "CLAIM_ADDED"}).json()["rows"]
    assert added[0]["object_id"] is None and str(claim["id"]) not in str(added) and added[0]["detail"] == {} and added[0]["label"]
    error(reviewer.get("/ledger", params={"profile_id": str(closed["id"])}), 404, "not_found")
    assert reviewer.get("/ledger", params={"to": "2000-01-01"}).json()["total"] == 0
    assert reviewer.get("/ledger", params={"from": "2000-01-01", "actor": analyst.user.name[-6:]}).json()["total"] >= 2
    error(reviewer.get("/ledger", params={"from": "yesterday"}), 400, "invalid")
    verdict = reviewer.post("/ledger/verify").json()
    assert verdict["intact"] and verdict["rows"] > 0
    assert set(verdict) == {"rows", "anchors", "intact", "problems", "checked_at", "unanchored", "unanchored_since", "restored", "clock"}
    assert reviewer.get("/ledger", params={"action": "LEDGER_VERIFIED"}).json()["total"] >= 1


def test_settings(aside):
    admin, analyst = browser("ADMIN"), browser()
    plain = analyst.get("/settings").json()
    assert set(plain) == {"policy", "declarations", "health", "calibrations", "sessions", "signing_keys"}
    assert plain["health"] == [] and [s["current"] for s in plain["sessions"]] == [True]
    assert plain["policy"]["text"] == policy.default_text()
    health = {h["key"]: h for h in admin.get("/settings").json()["health"]}
    assert set(health) == {"database", "storage", "sandbox", "worker", "anchor", "ledger", "backup", "backup_check", "addresses", "signing", "keys", "partners",
                           "https"}
    for key in ("database", "storage", "sandbox", "keys"):
        assert health[key]["ok"], health[key]
    assert not health["worker"]["ok"], "no worker has run in this database yet"
    # The first row that mattered, the rules file being loaded, was copied to locked storage as soon as it was answered.
    assert health["anchor"]["ok"] and "Row 1 was anchored" in health["anchor"]["detail"] and "not yet protected" in health["anchor"]["detail"]
    assert health["signing"]["ok"] and len(admin.get("/settings").json()["signing_keys"][0]["fingerprint"]) == 64

    said = {"key": "RESPONSIBLE_PERSON", "value": "Noor, security officer"}
    error(analyst.post("/settings/declarations", json=said), 403, "refused")
    error(admin.post("/settings/declarations", json={"key": "OTHER", "value": "words"}), 400, "invalid")
    error(admin.post("/settings/declarations", json={**said, "value": " x "}), 400, "invalid")
    assert admin.get("/meta").json()["files_accepted"] is False
    admin.post("/settings/declarations", json=said)
    done = admin.post("/settings/declarations", json={"key": "PROHIBITED_CONTENT_POLICY", "value": "Kept in the handbook."}).json()
    row = next(d for d in done["declarations"] if d["key"] == "RESPONSIBLE_PERSON")
    assert row["value"] == said["value"] and row["by"]["name"] == admin.user.name and row["at"]
    assert admin.get("/meta").json()["files_accepted"] is True

    text = policy.default_text().replace('version = "2027.1"', 'version = "2027.2-test"') + "\n"
    error(analyst.post("/settings/policy", json={"text": text}), 403, "refused")
    assert error(admin.post("/settings/policy", json={"text": 'version = "x"'}), 400, "invalid")["reasons"]
    loaded = admin.post("/settings/policy", json={"text": text}).json()["policy"]
    assert loaded["version"] == "2027.2-test" and loaded["text"] == text
    assert admin.get("/meta").json()["policy"]["version"] == "2027.2-test"
    error(admin.stale().post("/settings/policy", json={"text": text}), 403, "confirm")


def test_setup_writes_new_secrets_once(tmp_path, capsys):
    path = tmp_path / ".env"
    assert cli.main(["setup", "--path", str(path)]) == 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    values = dict(line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#"))
    assert len(base64.b64decode(values["CORREL8_KEK"])) == 32
    assert values["CORREL8_APP_PASSWORD"] in values["CORREL8_DATABASE_URL"] and values["POSTGRES_PASSWORD"] not in values["CORREL8_DATABASE_URL"]
    before = path.read_text()
    assert cli.main(["setup", "--path", str(path)]) == 1 and path.read_text() == before
    assert before != cli.env_file(), "every setup makes its own secrets"
    assert values["CORREL8_KEK"] not in capsys.readouterr().out


def test_commands_and_their_exit_codes(aside, tmp_path, capsys, monkeypatch):
    assert cli.main(["migrate"]) == 0
    assert "already up to date" in capsys.readouterr().out
    account = ["create-user", "--email", "first@example.test", "--name", "First", "--role", "ADMIN", "--clearance", "RED"]
    assert cli.main(account) == 0
    shown = capsys.readouterr().out
    assert "Temporary password" in shown and "otpauth://" in shown and "Recovery codes" in shown
    assert cli.main(account) == 1, "the address is taken"
    with pytest.raises(SystemExit) as stopped:
        cli.main(["create-user", "--email", "x@example.test", "--name", "X", "--role", "ROOT"])
    assert stopped.value.code == 2

    assert cli.main(["ledger", "anchor"]) == 0 and cli.main(["ledger", "verify"]) == 0
    monkeypatch.setattr(ledger, "verify", lambda conn: ledger.Verdict(3, ["Row 2 was changed after it was written."], 1))
    assert cli.main(["ledger", "verify"]) == 1
    assert "Row 2 was changed" in capsys.readouterr().err

    rules = tmp_path / "rules.toml"
    rules.write_text('version = "x"')
    assert cli.main(["policy", "load", str(rules)]) == 1
    assert cli.main(["policy", "load", str(tmp_path / "missing.toml")]) == 1
    rules.write_text(policy.default_text().replace('version = "2027.1"', 'version = "2027.3-test"'))
    assert cli.main(["policy", "load", str(rules)]) == 0
    with db.transaction() as conn:
        assert policy.current(conn)["version"] == "2027.3-test"
        assert value(conn, "SELECT count(*) FROM policy_text") == 1
        assert accounts.listing(conn)[0]["email"] == "first@example.test"

    def unset():
        raise ConfigError("CORREL8_KEK is not set. Run `correl8 setup` to create a .env file")

    monkeypatch.setattr(cli, "settings", unset)
    assert cli.main(["serve"]) == 2


def test_the_parser_needs_no_settings(tmp_path, monkeypatch):
    watched = []
    monkeypatch.setattr(sandbox, "serve", watched.append)
    monkeypatch.setattr(cli.signal, "signal", lambda *a: None)
    monkeypatch.setattr(cli, "load_env_file", lambda *a: pytest.fail("the parser must not read .env"))
    assert cli.main(["parser", "--spool", str(tmp_path)]) == 0 and watched == [tmp_path]


def test_the_demo_goes_through_every_phase_once(aside, capsys):
    assert cli.main(["demo"]) == 0, capsys.readouterr().err
    said = capsys.readouterr().out
    assert "Reports made" in said and "ledger is intact" in said and "demo.analyst@example.test" in said
    with db.transaction() as conn:
        assert value(conn, "SELECT count(*) FROM profile WHERE kind = 'GROUP'") == 2
        assert value(conn, "SELECT count(*) FROM item WHERE kind = 'DUMP_MATCH'") >= 1
        assert value(conn, "SELECT count(*) FROM report") == 5
        assert value(conn, "SELECT count(*) FROM review WHERE kind = 'INDEPENDENT' AND decision = 'APPROVED'") == 1
        assert value(conn, "SELECT count(*) FROM item WHERE processing <> 'DONE'") == 0
    upkeep.daily({})                              # the locked files the demo made all still match, reports included
    with db.transaction() as conn:
        assert value(conn, "SELECT count(*) FROM integrity_check") == 7
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'REPORT_VERIFIED' AND detail->>'matches' = 'true'") == 5
    assert cli.main(["demo"]) == 1
    assert "no profiles" in capsys.readouterr().err
