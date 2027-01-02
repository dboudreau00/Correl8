"""What a hostile file, a taken-over reader, a stranger at the door and plain bad luck are kept from doing."""
from __future__ import annotations

import base64
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import threading
import time
import uuid

import make
import psycopg
import pytest
from api import Browser, app, browser, error
from fastapi import APIRouter
from psycopg.errors import InsufficientPrivilege
from test_accounts import code, new, session, sign_in
from test_sandbox import archive, dump, run, stand_in

from correl8 import accounts, cli, config, identifiers, ledger, migrate, outside, sandbox, security, store
from correl8.api import core
from correl8.db import all_rows, one, value
from correl8.errors import Refused
from correl8.sandbox import SandboxError
from correl8.sandbox.common import iso, own_words, parse_time

__all__ = ["stand_in"]
#: No such password exists. It is long enough to be seen anywhere it turns up, and has a part that tells a cut from a whole.
PW = "Zebra9Kettle"


# -- what leaves a dump ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("row", [
    f"17,bit_forge,a@b.test,{PW},salt9,1.2.3.4,2024,ru,0,1", f"INSERT INTO users VALUES (17,'bit_forge','a@b.test','{PW}','salt');",
    f"INSERT INTO `u` (`id`, `n`) VALUES (17,'bit_forge','x''{PW}')", f'"17","bit_forge","{PW}","x"', f"{PW}:bit_forge", f"bit_forge {PW}",
    f"bit_forge : {PW}", f"bit_forge:{PW}:salt", f"https://shop.test:8443/login:bit_forge:a:{PW}", f"shop.test/login:bit_forge:{PW}",
    f"https://bit_forge:{PW}@shop.test/", f"android://{PW}==@com.app/:bit_forge:{PW}", f"https://a.test/r?u=bit_forge&t={PW}",
    f"bit_forge;{PW};1.1.1.1", f"bit_forge\t{PW}\t2020-01-01", f"bit_forge|x|{PW}", f"login: bit_forge password: a,{PW}",
    f'user=bit_forge&password=ab"{PW}', f"user: bit_forge password: ;{PW}", f"Password: a;{PW} Login: bit_forge", f"bit_forge={PW}",
    f'{{"user":"bit_forge","p":"{PW}","n":[["{PW}"]]}}', f'{{"password":"a\\"{PW}","login":"bit_forge"}}', f'{{"password":"a"{PW}","login":"bit_forge"}}',
    f"array('login' => 'bit_forge', 'pass' => '{PW}')", f"user=bit_forge; Cookie: sid={PW}", f"bit_forge:{PW}@mail.test",
    f"bit_forge said to me that the password is {PW} as of today", f"password1{PW}:bit_forge"])
def test_a_secret_is_masked_wherever_it_stands(tmp_path, row):
    (found,) = [x for f in dump(tmp_path, row.encode() + b"\n")["files"].values() for x in f]
    assert "ebra9" not in found["text"] and "9Kettle" not in found["text"] and "bit_forge" in found["text"], found["text"]


@pytest.mark.parametrize("label", ["PASS", "Pwd", "passwd_hash", "Mot de passe", "Contraseña", "Senha", "Kennwort", "Hasło", "Şifre", "Пароль",
                                   "пароль", "密码", "accessKey", "Nobody knows this"])
def test_the_password_line_of_a_record_is_masked_in_any_language(tmp_path, label):
    record = f"URL: https://shop.test/login\nUsername: bit_forge\n{label}: one, two;{PW}\n\nUsername: bystander\n{label}: {PW}\n"
    (found,) = [x for f in dump(tmp_path, record.encode())["files"].values() for x in f]
    assert PW not in found["text"] and "bystander" not in found["text"]
    assert found["text"].startswith("URL: https://shop.test/login\nUsername: bit_forge\n")


def test_what_says_who_it_is_stays(tmp_path):
    def kept(row):
        return next(iter(dump(tmp_path, row.encode())["files"].values()))[0]["text"]
    assert kept("17,bit_forge,a@b.test,Secret1,1.2.3.4,2024-01-02").startswith("17,bit_forge,a@b.test,••••••,1.2.3.4,2024-01-02")
    assert kept("bit_forge sold the access to a bank in March") == "bit_forge sold the access to a bank in March"
    assert kept('{"id":42,"nick":"bit_forge","mail":"a@b.test"}') == '{"id":42,"nick":"bit_forge","mail":"a@b.test"}'


def test_the_neighbours_in_a_list_stay_out(tmp_path):
    r = dump(tmp_path, b"alice:pw1\nbit_forge:pw2\ncarol:pw3\n")
    assert [x["text"] for x in r["files"]["d.zip"]] == ["bit_forge:••••••"]


@pytest.mark.parametrize("encode", ["utf-8", "utf-16"])
def test_a_line_is_searched_to_its_end(tmp_path, encode):
    rows = ",".join(f"({i},'neighbour{i}','u{i}@x.test','h{i}')" for i in range(400))
    sql = f"INSERT INTO users VALUES {rows},(999,'bit_forge','z@x.test','{PW}'),(1000,'other','o@x.test','h');\nlast bit_forge\n"
    r = dump(tmp_path, sql.encode(encode))
    assert r["matched"] == 2 and r["lines"] == 2
    first, second = r["files"]["d.zip"]
    assert first["text"] == "(999,'bit_forge','z@x.test','••••••')" and first["shared"] and not second["shared"] and (first["line"], second["line"]) == (1, 2)
    people = json.dumps([{"nick": f"neighbour{i}", "m": "x" * 20} for i in range(300)] + [{"nick": "bit_forge", "pw": PW}])
    assert dump(tmp_path, people.encode(encode))["files"]["d.zip"][0]["text"] == '{"nick": "bit_forge", "pw": "••••••"}]'


def test_no_match_is_lost_or_doubled_where_a_long_line_is_cut(tmp_path):
    from correl8.sandbox.dump import PIECE, SEAM
    size = 3 * PIECE
    for filler in ("x ", "ж "):
        line = list(filler * (size // 2))
        places = sorted({at + d for at in (PIECE // len(filler.encode()) * 2, PIECE - SEAM, PIECE, 2 * PIECE - 3 * SEAM, 2 * PIECE) for d in (-9, -4, 0, 5000)}
                        | {0, size - 10})
        places = [p for i, p in enumerate(places) if p >= 0 and (i == 0 or p - places[i - 1] > 3200)]
        for p in places:
            line[p:p + 11] = " bit_forge "
        r = dump(tmp_path, "".join(line).encode())
        assert r["matched"] == len(places) and r["lines"] == 1, (filler, r["matched"], len(places))


# -- files made to stop the reading ---------------------------------------------------------------------------

def test_one_planted_file_does_not_hide_the_others(tmp_path):
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as t:
        info = tarfile.TarInfo("a")
        info.size = 5000
        t.addfile(info, io.BytesIO(b"x" * 5000))
    r = dump(tmp_path, archive({"a.tar": tar.getvalue()[:2000], "b.txt": b"A" * 257 + b"ustar bit_forge" + b"B" * 250,
                                "c": b"\0" * 160_000_000, "good.txt": "bit_forge\n"}))
    notes = {e["path"].split("/")[-1]: e["note"] for e in r["listing"]}
    assert r["matched"] == 1 and "d.zip/good.txt" in r["files"]
    assert any("damage" in n for n in notes.values()) and "archive bomb" in notes["c"]
    assert dump(tmp_path, b"A" * 257 + b"ustar bit_forge\n" + b"B" * 250)["matched"] == 1, "five letters do not make an archive"


def test_nothing_slow_is_hidden_in_a_line(tmp_path, monkeypatch):
    monkeypatch.setitem(sandbox.TASKS, "dump", 15)
    lines = ["pw-" * 1300, "a:" * 1900, '"a":' * 900, "&a=" * 1300, "a@" * 1900, '"' + "\\" * 3900, "http://a@" * 400, "password=" * 400]
    assert dump(tmp_path, "\n".join(f"bit_forge {x}" for x in lines * 10).encode())["matched"] == 80
    monkeypatch.setitem(sandbox.TASKS, "chat", 15)
    data = json.dumps([{"nick": "a", "message": "[quote]" * 7100}] * 60)
    assert len(run(tmp_path, "chat", data)["messages"]) == 60


def test_text_is_read_in_one_pass():
    start = time.perf_counter()
    for text in ("tox" + " " * 400_000 + "x", "tox " * 100_000, "jabber: " + "a" * 400_000, "http://" + "a." * 200_000):
        identifiers.extract(text)
    for text in ("[quote]" * 60_000, "[quote" * 60_000, "-----BEGIN PGP" * 30_000, "[code][/quote]" * 30_000):
        own_words(text)
    assert time.perf_counter() - start < 5
    assert own_words("a [quote=x]b[/QUOTE] c ```d``` e") == "a   c   e"


def test_a_date_outside_the_calendar_is_no_date(tmp_path):
    assert parse_time("0001-01-01T00:00:00+14:00") is None and parse_time("9999-12-31T23:59:00-05:00") is None and iso(None) is None
    r = run(tmp_path, "chat", "nick,message,date\nbit_forge,hello,2026-01-01 10:00\nx,y,0001-01-01T00:00:00+14:00\n")
    assert [bool(m["at"]) for m in r["messages"]] == [True, False]


def test_a_nul_does_not_reach_the_database(tmp_path):
    bundle = {"type": "bundle", "objects": [{"type": "threat-actor", "id": "threat-actor--a\x00b", "name": "x\x00y", "aliases": ["q\x00"]}]}
    assert "\x00" not in str(run(tmp_path, "roster", json.dumps(bundle), source="STIX")["parties"])


# -- a reader that was taken over -----------------------------------------------------------------------------

@pytest.fixture
def evil(tmp_path, stand_in):
    """The real reader, confined as always, with this code in place of the part that opens the file."""
    def use(body):
        (tmp_path / "evil.py").write_text(
            "import os, sys, json, subprocess, time, signal\nfrom correl8.sandbox import child\nsys.argv = sys.argv[3:]\n"
            "def read(task, params):\n    out = {}\n" + "".join(f"    {line}\n" for line in body.splitlines()) +
            "    return {'kind': 'text', 'text': json.dumps(out)}\nchild.read = read\nsys.exit(child.main())\n")
        stand_in(f'exec {sys.executable} -I {tmp_path}/evil.py "$@"')
        return lambda: json.loads(run(tmp_path, "text", "x")["text"])
    return use


def test_it_cannot_see_this_computer(tmp_path, evil, monkeypatch):
    monkeypatch.setenv("CORREL8_KEK", "FAKE-KEK-VALUE")
    (tmp_path / ".env").write_text("CORREL8_KEK=FAKE-IN-FILE\n")
    out = evil(f"""
def attempt(name, what):
    try: out[name] = str(what())
    except Exception as e: out[name] = type(e).__name__
attempt('env file', lambda: open({str(tmp_path / '.env')!r}).read())
attempt('environment', lambda: open('/proc/{os.getpid()}/environ').read())
attempt('home', lambda: os.listdir(os.path.expanduser('~root')))
attempt('outside', lambda: open({str(tmp_path / 'planted')!r}, 'w'))
attempt('program', lambda: open(child.__file__, 'a'))
attempt('kill', lambda: os.kill({os.getpid()}, 0))
attempt('remount', lambda: __import__('ctypes').CDLL(None).mount(None, b'/usr', None, 0x1020, None))
attempt('sockets', lambda: [p for p in ('/run', '/var/run', '/tmp/.X11-unix', '/var/run/docker.sock') if os.path.exists(p)])
attempt('own folder', lambda: open('made', 'w').write('fine'))
out['root'] = sorted(os.listdir('/'))""")()
    assert out["own folder"] == "4" and out["sockets"] == "[]" and out["remount"] == "-1"
    assert {out[k] for k in ("env file", "environment", "home", "outside", "program", "kill")} <= {
        "FileNotFoundError", "PermissionError", "OSError", "ProcessLookupError"}, out
    assert not {"home", "root", "mnt", "proc", "etc/passwd"} & set(out["root"]) - {p.split("/")[1] for p in (sys.prefix, sandbox.__file__, str(tmp_path))}


@pytest.mark.parametrize("ends", ["pass", "time.sleep(60)"])
def test_nothing_it_started_lives_on(tmp_path, evil, monkeypatch, ends):
    monkeypatch.setitem(sandbox.TASKS, "text", 2)
    mark = f"c8{uuid.uuid4().hex}"
    go = evil(f"""
if os.fork() == 0:
    os.setsid()
    if os.fork() == 0:
        os.execve('/bin/sh', ['sh', '-c', 'while :; do sleep 0.1; done', {mark!r}], {{}})
    os._exit(0)
time.sleep(0.3)
{ends}""")
    if ends == "pass":
        go()
    else:
        with pytest.raises(SandboxError, match="longer than"):
            go()
    assert subprocess.run(["pgrep", "-f", mark], capture_output=True).stdout == b""


def test_what_leaves_its_group_is_found_without_a_namespace_too(tmp_path, stand_in):
    mark = f"c8{uuid.uuid4().hex}"
    stand_in(f"(setsid sh -c 'while :; do sleep 0.1; done' {mark} >/dev/null 2>&1 &); sleep 0.3; echo '{{\"kind\": \"text\", \"text\": \"\"}}' > result.json")
    run(tmp_path, "text", "x")
    assert subprocess.run(["pgrep", "-f", mark], capture_output=True).stdout == b""


@pytest.mark.parametrize("how, accepted, opened", [("alone", None, True), ("exposed", None, False), ("container", None, False),
                                                   ("container", "container", True), ("exposed", "weak", True), ("", "weak", False)])
def test_a_reader_that_is_not_confined_opens_nothing(tmp_path, monkeypatch, how, accepted, opened):
    from correl8.sandbox import child, confine
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(confine, "leave", lambda seconds: how)
    monkeypatch.setattr(confine, "landlock", lambda job: True)
    monkeypatch.setattr(child.sys, "argv", ["child", "text", "5", *([accepted] if accepted else [])])
    (tmp_path / "params.json").write_text("{}")
    (tmp_path / "input").write_text("secret words")
    child.main()
    result = json.loads((tmp_path / "result.json").read_text())
    assert ("text" in result) is opened and ("error" in result) is not opened
    healthy, words = sandbox.protection(result)
    assert healthy is (opened and accepted != "weak") and words.endswith(".")
    if not opened:
        assert "not opened" in result["error"]


@pytest.fixture
def spool(tmp_path, monkeypatch):
    folder = tmp_path / "spool"
    folder.mkdir()
    monkeypatch.setenv("CORREL8_SANDBOX", "spool")
    monkeypatch.setenv("CORREL8_SPOOL_DIR", str(folder))
    config.settings.cache_clear()
    yield folder
    monkeypatch.undo()
    config.settings.cache_clear()


@pytest.mark.parametrize("name", ["input", "params.json", "task"])
def test_a_planted_link_does_not_send_evidence_elsewhere(tmp_path, spool, monkeypatch, name):
    (tmp_path / "evidence").write_text("words")
    real = os.fchmod
    monkeypatch.setattr(sandbox.os, "fchmod", lambda fd, mode: (real(fd, mode), os.symlink(tmp_path / "elsewhere", name, dir_fd=fd)))
    with pytest.raises(SandboxError, match="parser container"), sandbox.run("text", str(tmp_path / "evidence"), {"password": "x"}):
        pass
    assert not (tmp_path / "elsewhere").exists() and not list(spool.iterdir())


@pytest.mark.parametrize("answer", ["[]", "null", '{"text": 5, "kind": "text"}', '{"kind": "text"}', "[" * 100_000, '{"error": ["x"]}', "5"])
def test_a_forged_answer_is_refused_in_words(tmp_path, spool, monkeypatch, answer):
    (tmp_path / "evidence").write_text("words")
    monkeypatch.setattr(sandbox, "_wait", lambda folder, seconds: (folder / "result.json").write_text(answer))
    with pytest.raises(SandboxError), sandbox.run("text", str(tmp_path / "evidence")):
        pass


def test_the_parser_service_reads_and_forgets_old_jobs(tmp_path, spool):
    left = spool / "c8-job-old"
    left.mkdir()
    (left / "params.json").write_text('{"password": "x"}')
    os.utime(left, (1, 1))
    service = subprocess.Popen([sys.executable, "-m", "correl8.cli", "parser", "--spool", str(spool)], stdout=subprocess.DEVNULL,
                               env={"PATH": os.environ["PATH"]})
    try:
        (tmp_path / "evidence").write_text("words")
        for _ in range(2):
            with sandbox.run("text", str(tmp_path / "evidence")) as (result, _):
                assert result["text"] == "words" and sandbox.protection(result)[0]
        assert not list(spool.iterdir())
    finally:
        service.send_signal(signal.SIGTERM)
        service.wait(10)


# -- settings and keys ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("wrong", ["Spool", "spol", "", "process "])
def test_a_misspelt_sandbox_is_refused(monkeypatch, wrong):
    monkeypatch.setenv("CORREL8_SANDBOX", wrong)
    with pytest.raises(config.ConfigError, match="CORREL8_SANDBOX"):
        config._sandbox()


def key(letter: bytes) -> str:
    return base64.b64encode(letter * 32).decode()


@pytest.mark.parametrize("retired", ["k1=", "k0={old},k0="])
def test_two_keys_under_one_name_are_refused(monkeypatch, retired):
    monkeypatch.setenv("CORREL8_KEK", key(b"n"))
    monkeypatch.setenv("CORREL8_KEK_RETIRED", retired.format(old=key(b"p")) + key(b"o"))
    with pytest.raises(config.ConfigError, match="CORREL8_KEK_ID"):
        config._key_ring()


CHANGES = ["wrapped_key = 'gone'", "kek_id = 'k9'", "media_type = 'x/y'", "filename = 'other'", "created_by = NULL", "sha256 = blake3"]


@pytest.mark.parametrize("change", CHANGES)
def test_the_key_and_the_name_of_a_stored_file_hold(tx, connect, change):
    with tx() as conn:
        u = make.user(conn)
        b = make.blob(conn, "sealed")
        conn.execute("UPDATE blob SET locked_until = locked_until + interval '1 day' WHERE id = %s", (b["id"],))
    with pytest.raises(InsufficientPrivilege), tx() as conn:
        conn.execute(f"UPDATE blob SET {change} WHERE id = %s", (b["id"],))
    with connect(config.owner_database_url()) as owner:
        if "created_by" in change:
            change = f"created_by = '{u.id}'"
        with pytest.raises(InsufficientPrivilege, match="cannot change|key rotation"):
            owner.execute(f"UPDATE blob SET {change} WHERE id = %s", (b["id"],))
    with pytest.raises(InsufficientPrivilege), tx() as conn:
        conn.execute("SELECT set_config('correl8.rotating', %s, true), rotate_blob_key(%s, 'x', 'k9')", (str(b["id"]), b["id"]))


def test_a_deletion_on_record_stays(tx):
    with tx() as conn:
        b = make.blob(conn)
        conn.execute("UPDATE blob SET deleted_at = now(), removed_at = now() WHERE id = %s", (b["id"],))
    with pytest.raises(InsufficientPrivilege, match="stays"), tx() as conn:
        conn.execute("UPDATE blob SET deleted_at = NULL WHERE id = %s", (b["id"],))


def test_rotating_the_key_is_recorded_and_opens_everything(scratch, connect, monkeypatch):
    app_url, owner_url = scratch
    received = store.receive(io.BytesIO(b"kept words"))
    with connect(app_url) as conn:
        blob = store.put(conn, received, where=store.POSSIBLES, media_type="text/plain", filename=None, created_by=None)
        made = accounts.create(conn, ledger.SYSTEM, email="d@example.test", name="D", role="ADMIN")
    os.unlink(received.path)
    monkeypatch.setenv("CORREL8_KEK_RETIRED", "k1=" + os.environ["CORREL8_KEK"])
    monkeypatch.setenv("CORREL8_KEK", key(b"n"))
    monkeypatch.setenv("CORREL8_KEK_ID", "k2")
    config.settings.cache_clear()
    try:
        assert migrate.rotate_keys(owner_url) == {} == migrate.rotate_keys(owner_url)
        monkeypatch.setenv("CORREL8_KEK_RETIRED", "")
        config.settings.cache_clear()
        with connect(app_url) as conn:
            assert store.matches(store.get(conn, blob["id"]))
            assert accounts._open_totp(value(conn, "SELECT totp_secret FROM app_user WHERE id = %s", (made["id"],)))
            rows = all_rows(conn, "SELECT object_id, detail FROM ledger WHERE action = 'FILE_KEY_ROTATED'")
            assert [(r["object_id"], r["detail"]) for r in rows] == [(blob["id"], {"from_key": "k1", "to_key": "k2"})]
            assert ledger.verify(conn, check_anchors=False).intact
    finally:
        monkeypatch.undo()
        config.settings.cache_clear()


# -- at the door ----------------------------------------------------------------------------------------------

def form(who, password=None, code_=None):
    return {"email": who["email"], "password": password or who["password"], "code": code_ or code(who)}


@pytest.mark.parametrize("odd", ["١٢٣٤٥٦", "12345²", "12 34 5x", "------", "xxxxx-xxxxx-xxxxx"])
def test_an_odd_code_answers_the_same_whatever_the_password(tx, odd):
    who, b, answers = new(tx), Browser(), []
    for password in ("wrong password", None):
        answers.append(error(b.post("/auth/sign-in", json=form(who, password, odd)), 401, "unauthenticated"))
    assert answers[0] == answers[1]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action = 'SIGN_IN_FAILED'", (who["id"],)) == 2
        assert value(conn, "SELECT max(failures) FROM sign_in_failure WHERE account = %s", (accounts._whose(who["email"]),)) == 2
    half = b.post("/auth/sign-in", content=json.dumps(form(who, code_="\ud800" + "00000")).encode(), headers={"content-type": "application/json"})
    error(half, 400, "invalid")


def test_a_broken_authenticator_secret_is_a_wrong_code(tx):
    who = new(tx)
    with tx() as conn:
        conn.execute("UPDATE app_user SET totp_secret = 'x' WHERE id = %s", (who["id"],))
    error(Browser().post("/auth/sign-in", json=form(who)), 401, "unauthenticated")


def from_(tx, who, address, password=None, code_=None):
    with tx() as conn:
        return accounts.sign_in(conn, who["email"], password or who["password"], code_ or code(who), address)


def test_a_stranger_cannot_lock_somebody_out(tx):
    who = new(tx)
    user = session(tx, sign_in(tx, who, code_=who["recovery_codes"][0])[0])
    for _ in range(7):
        assert from_(tx, who, "192.0.2.1", "wrong password") is None
    assert from_(tx, who, "192.0.2.1") is None, "the place the wrong tries came from is locked, for the right ones too"
    with tx() as conn:
        rows = all_rows(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'SIGN_IN_FAILED' ORDER BY seq", (who["id"],))
        accounts.confirm_again(conn, user, code(who))
    assert [r["detail"]["reason"] for r in rows] == ["wrong password"] * 5 + ["locked after repeated failures"], "the ledger does not grow with the flood"
    assert {r["detail"]["address"] for r in rows} == {"192.0.2.1"}
    assert from_(tx, who, "198.51.100.7", code_=who["recovery_codes"][1])


def test_an_address_of_ipv6_counts_with_its_network():
    assert accounts._network("2001:db8:1:2::3") == accounts._network("2001:db8:1:2:ffff::9") != accounts._network("2001:db8:1:3::3")
    assert accounts._network("::ffff:192.0.2.1") == "192.0.2.1"


def test_guessing_from_everywhere_ends_too_and_the_command_line_opens_the_account(tx, capsys):
    who = new(tx)
    for n in range(accounts.MAX_FAILURES_ANYWHERE - 1):
        with tx() as conn:
            accounts._count_failure(conn, accounts._whose(who["email"]), f"198.51.100.{n}")
    assert from_(tx, who, "192.0.2.9", "wrong password") is None
    assert from_(tx, who, "192.0.2.10") is None
    assert cli.main(["unlock-user", "--email", who["email"].upper()]) == 0 and "can sign in again" in capsys.readouterr().out
    assert from_(tx, who, "192.0.2.10")
    assert cli.main(["unlock-user", "--email", "nobody@example.test"]) == 1
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action = 'ACCOUNT_UNLOCKED'", (who["id"],)) == 1


def test_a_flood_of_sign_ins_is_turned_away_and_others_are_served(tx, monkeypatch):
    who, other, answers, gate = new(tx), browser(), [], threading.Event()

    class Slow:
        def verify(self, *_):
            gate.wait(20)
            return False
    monkeypatch.setattr(security, "_hasher", Slow())
    flood = [threading.Thread(target=lambda: answers.append(Browser().post("/auth/sign-in", json=form(who, "wrong")).status_code)) for _ in range(20)]
    for t in flood:
        t.start()
    for _ in range(200):
        if len(answers) >= 20 - (security.AT_ONCE + security.WAITING) // 2:
            break
        time.sleep(0.05)
    assert answers == [429] * (20 - (security.AT_ONCE + security.WAITING) // 2), "one address holds half of the places at most"
    assert other.get("/auth/me").status_code == 200, "no connection or lock is held while a password is hashed"
    gate.set()
    for t in flood:
        t.join()
    assert sorted(set(answers)) == [401, 429]


@pytest.mark.parametrize("who", ["stranger", "no csrf"])
def test_an_upload_is_not_read_before_it_is_known_who_sends_it(who):
    b, read = browser() if who == "no csrf" else Browser(), []

    def body():
        for _ in range(4):
            read.append(1)
            yield b"A" * 1000
    r = b.post(f"/profiles/{uuid.uuid4()}/items/upload", content=body(), headers={
        "content-type": "multipart/form-data; boundary=b", "X-CSRF-Token": "wrong"})
    error(r, 401 if who == "stranger" else 403)
    assert not read


def test_the_body_of_a_sign_in_is_small():
    error(Browser().post("/auth/sign-in", content=b"x" * 100_000), 413)


def test_nothing_people_search_for_is_logged(monkeypatch):
    import uvicorn
    said = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: said.update(k))
    assert cli.main(["serve"]) == 0
    assert said["access_log"] is False and said["ws"] == "none"


# -- bad luck -------------------------------------------------------------------------------------------------

LUCK: dict = {}


class Words(core.Body):
    words: str


@pytest.fixture(scope="module", autouse=True)
def _unlucky_routes():
    r = APIRouter(prefix="/api/v1/luck")

    @r.post("/crossed")
    def crossed(ctx: core.Signed, body: Words):
        LUCK["runs"] = LUCK.get("runs", 0) + 1
        ledger.record(ctx.conn, ctx.user, "LUCK", words=body.words)
        if LUCK.get("outside"):
            outside.changed("storage")
        if LUCK["runs"] <= LUCK["bad"]:
            raise psycopg.errors.DeadlockDetected("deadlock detected")
        return core.ok({"words": body.words})

    @r.get("/away")
    def away(ctx: core.Signed):
        raise store.Away("The storage server did not answer. Try again in a few minutes.")

    app().include_router(r)
    app().router.routes.insert(0, app().router.routes.pop())


@pytest.mark.parametrize("bad, touched, runs, status", [(1, False, 2, 200), (2, False, 2, 409), (1, True, 1, 409)])
def test_requests_that_cross_are_run_once_more(tx, bad, touched, runs, status):
    LUCK.clear()
    LUCK.update(bad=bad, outside=touched)
    words = uuid.uuid4().hex
    r = browser().post("/luck/crossed", json={"words": words})
    assert LUCK["runs"] == runs
    if status == 200:
        assert r.status_code == 200 and r.json() == {"words": words}
    else:
        assert "Try again" in error(r, 409, "conflict")["message"]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE detail->>'words' = %s", (words,)) == (status == 200)


def test_storage_that_is_away_is_said_so():
    assert "storage server" in error(browser().get("/luck/away"), 503, "server")["message"]


def test_two_administrators_cannot_remove_each_other(scratch, connect):
    app_url, _ = scratch
    with connect(app_url) as conn:
        ids = [accounts.create(conn, ledger.SYSTEM, email=f"{n}@example.test", name=n, role="ADMIN")["id"] for n in "ab"]
    ready, results = threading.Barrier(2), []

    def demote(me, other):
        try:
            with connect(app_url) as conn:
                conn.execute("SELECT 1")
                ready.wait()
                accounts.update(conn, ledger.Actor(me, "x"), other, role="ANALYST")
                time.sleep(0.3)
            results.append("done")
        except Refused:
            results.append("refused")
    threads = [threading.Thread(target=demote, args=pair) for pair in (ids, ids[::-1])]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["done", "refused"]
    with connect(app_url) as conn:
        assert one(conn, "SELECT count(*) AS n FROM app_user WHERE role = 'ADMIN' AND is_active")["n"] == 1


@pytest.mark.parametrize("path", ["/profiles?q=%00", "/events?q=a%00", "/items?q=%00", "/reports?q=%00", "/search?q=%00", "/ledger?action=%00",
                                  "/profiles?role=%00", "/profiles/similar?name=%00", "/x%00y"])
def test_a_nul_in_the_address_is_refused_in_words(path):
    assert "NUL" in error(browser("ADMIN").get(path), 400, "invalid")["message"]


def test_a_time_outside_the_calendar_is_refused_in_words(tx):
    b = browser()
    with tx() as conn:
        p = make.profile(conn, b.user)
    body = {"title": "t", "body": "words", "occurred_at": "0001-01-01T00:00:00+14:00"}
    error(b.post(f"/profiles/{p['id']}/items/text", json=body), 400, "invalid")
    half = json.dumps(body | {"occurred_at": None, "body": "half \ud800 pair"}).encode()
    error(b.post(f"/profiles/{p['id']}/items/text", content=half, headers={"content-type": "application/json"}), 400, "invalid")
