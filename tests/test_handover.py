"""What leaves Correl8 is signed and checks itself without Correl8: the ledger export and the evidence pack. One changed row
or one changed byte fails the check, also when the lists inside were rewritten to match."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import zipfile
from importlib.resources import files

import psycopg
import pytest
from api import Browser, browser, error
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from test_audit import master, rows_of
from test_gates_versions import start, stored, submit
from test_reports_exports import fetch, order

from correl8 import claims, cli, config, db, ledger, signing
from correl8.db import all_rows, one, value


def script():
    """The check that ships in every pack and export, as a module."""
    spec = importlib.util.spec_from_file_location("shipped_verify", str(files("correl8") / "templates" / "verify_pack.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(folder) -> subprocess.CompletedProcess:
    """As a recipient runs it: Python alone, nothing of Correl8 on the path."""
    return subprocess.run([sys.executable, "-I", str(folder / "verify.py")], capture_output=True, text=True, cwd="/")


def resum(folder) -> None:
    """What somebody careful does after changing a file: write SHA256SUMS again so that it agrees."""
    names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    (folder / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((folder / n).read_bytes()).hexdigest()}  {n}\n" for n in names))


# -- the signature check that ships, against the library ----------------------------------------------------------

def test_the_shipped_ed25519_check_agrees_with_the_library():
    v = script()
    # RFC 8032, section 7.1, test 1 and test 2.
    for secret, public, message, signature in (
            ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60", "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
             "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
            ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb", "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
             "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")):
        assert Ed25519PrivateKey.from_private_bytes(bytes.fromhex(secret)).public_key().public_bytes_raw().hex() == public
        assert v.ed25519_verify(bytes.fromhex(public), bytes.fromhex(signature), bytes.fromhex(message))
    for n in range(25):
        key = Ed25519PrivateKey.generate()
        public, message = key.public_key().public_bytes_raw(), os.urandom(n * 11)
        signature = key.sign(message)
        assert v.ed25519_verify(public, signature, message) and signing.verifies(public, signature, message)
        assert not v.ed25519_verify(public, signature, message + b"\x00")
        for blob, at in ((signature, n % 64), (public, n % 32)):
            changed = bytearray(blob)
            changed[at] ^= 1 << (n % 8)
            args = (public, bytes(changed), message) if blob is signature else (bytes(changed), signature, message)
            assert v.ed25519_verify(*args) is signing.verifies(*args) is False
    past = (int.from_bytes(signature[32:], "little") + v.L).to_bytes(32, "little")
    assert not v.ed25519_verify(public, signature[:32] + past, message), "a signature with s past the group order is refused"
    assert not v.ed25519_verify(public[:31], signature, message) and not v.ed25519_verify(public, signature[:63], message)


# -- the signing key ------------------------------------------------------------------------------------------

def test_the_signing_key_is_made_once_sealed_and_recorded(scratch, connect, monkeypatch):
    app, owner = scratch
    with connect(app) as conn:
        key = signing.current(conn)
        assert signing.current(conn).fingerprint == key.fingerprint == hashlib.sha256(key.public).hexdigest()
        row = one(conn, "SELECT * FROM signing_key")
        (made,) = all_rows(conn, "SELECT actor_name, detail FROM ledger WHERE action = 'SIGNING_KEY_MADE'")
        assert made["detail"]["fingerprint"] == key.fingerprint and made["actor_name"] == "system"
        _, signature = signing.sign(conn, b"manifest")
        assert signing.verifies(key.public, signature, b"manifest") and not signing.verifies(key.public, signature, b"manifesto")
        assert len(bytes(row["sealed"])) > 32 and row["kek_id"] == "k1", "the private half is sealed under the key-encryption key"
    for statement in ("DELETE FROM signing_key", "UPDATE signing_key SET public_key = sha256('x')"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connect(app) as conn:
            conn.execute(statement)
    # The key-encryption key it was sealed under is not here: nothing is signed, and only a command makes a new one. The old public half stays.
    before = os.environ["CORREL8_KEK"]
    monkeypatch.setenv("CORREL8_KEK", "bmV3IGtleSBuZXcga2V5IG5ldyBrZXkgbmV3IGtleSE=")
    monkeypatch.setenv("CORREL8_KEK_ID", "k9")
    config.settings.cache_clear()
    try:
        with connect(app) as conn:
            with pytest.raises(signing.Locked, match="sealed under k1"):
                signing.current(conn)
            newer = signing.replace(conn)
            assert newer.fingerprint != key.fingerprint
            assert [k.fingerprint for k in signing.every(conn)] == [newer.fingerprint, key.fingerprint] and signing.every(conn)[1].retired_at
            (said,) = all_rows(conn, "SELECT detail FROM ledger WHERE action = 'SIGNING_KEY_MADE' ORDER BY seq DESC LIMIT 1")
            assert said["detail"]["replaces"] == key.fingerprint
            assert signing.verifies(key.public, signature, b"manifest"), "what the old key signed still verifies"
    finally:
        monkeypatch.setenv("CORREL8_KEK", before)
        monkeypatch.delenv("CORREL8_KEK_ID")
        config.settings.cache_clear()


# -- the ledger export ----------------------------------------------------------------------------------------

def export(who: Browser, folder, **params) -> dict:
    got = who.get("/ledger/export", params=params)
    assert got.status_code == 200 and got.headers["content-type"] == "application/zip", got.text
    assert got.headers["x-correl8-sha256"] == hashlib.sha256(got.content).hexdigest()
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(got.content)) as z:
        names = z.namelist()
        z.extractall(folder)
    assert set(names) == {"ledger.jsonl", "ledger.csv", "anchors.json", "manifest.json", "manifest.sig", "signing-key.pub", "SHA256SUMS",
                          "README.txt", "verify.py"}
    return {"sha256": got.headers["x-correl8-sha256"], "manifest": json.loads((folder / "manifest.json").read_text()),
            "lines": (folder / "ledger.jsonl").read_text().splitlines()}


def test_only_the_master_exports_the_log_with_a_fresh_code_and_it_is_recorded(tx, tmp_path):
    chief, admin, reviewer = master(), browser("ADMIN"), browser("REVIEWER")
    for other in (admin, reviewer, browser()):
        error(other.get("/ledger/export"), 403)
        error(other.get("/ledger/exports"), 403)
    assert error(chief.stale().get("/ledger/export"), 403, "confirm")
    chief = master()
    with tx() as conn:
        for n in range(3):
            ledger.record(conn, chief.user, "NOTE_ADDED", n=n, text="кириллица \u202e \"quoted\" =cmd")
            ledger.record(conn, admin.user, "NOTE_ADDED", n=n)         # somebody else's rows in between: the master's own are a part
    made = export(chief, tmp_path / "a", actor=str(chief.user.id), action="NOTE_ADDED")
    assert made["manifest"]["rows"] == 3 and made["manifest"]["complete"] is False and made["manifest"]["filters"] == {
        "actor": str(chief.user.id), "action": ["NOTE_ADDED"]}
    assert made["manifest"]["exported_by"] == {"id": str(chief.user.id), "name": chief.user.name, "email": chief.user.email}
    (row,) = rows_of(tx, chief.user, "LEDGER_EXPORTED")
    assert row["detail"]["sha256"] == made["sha256"] and row["detail"]["rows"] == 3 and row["detail"]["signed_by"] == made["manifest"]["signed_by"]
    listed = chief.get("/ledger/exports").json()["rows"][0]
    assert listed["sha256"] == made["sha256"] and listed["rows"] == 3 and listed["complete"] is False and listed["by"]["name"] == chief.user.name
    sheet = (tmp_path / "a" / "ledger.csv").read_text("utf-8-sig")
    assert chief.user.email in sheet and "кириллица" in sheet and "Note added" in sheet, "names beside the ids, for people"
    good = check(tmp_path / "a")
    assert good.returncode == 0 and made["manifest"]["signed_by"] in good.stdout and "chosen part" in good.stdout, good.stdout + good.stderr
    with tx() as conn:
        assert value(conn, "SELECT 1 FROM exported_file WHERE sha256 = %s", (bytes.fromhex(made["sha256"]),)), "it is known for ours if it comes back"


def test_an_exported_log_verifies_offline_and_fails_when_one_row_or_one_byte_is_changed(scratch, tmp_path, monkeypatch, capsys):
    """An unbroken run from the command line, in a ledger of its own with anchors."""
    app, owner = scratch
    pool = ConnectionPool(app, min_size=1, max_size=4, open=True, kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"})
    monkeypatch.setattr(db, "pool", lambda: pool)
    try:
        with db.transaction() as conn:
            for n in range(40):
                ledger.record(conn, ledger.Actor(None, "Sam"), "ITEM_DOWNLOADED" if n % 2 else "NOTE_ADDED", n=n, words="plain words")
        with db.transaction() as conn:
            assert ledger.anchor(conn) == 40
        with db.transaction() as conn:
            ledger.record(conn, ledger.Actor(None, "Sam"), "NOTE_ADDED", n=41)
        assert cli.main(["ledger", "export", "--out", str(tmp_path)]) == 0
        said = capsys.readouterr().out
        (zipped,) = tmp_path.glob("correl8-ledger-*.zip")
        assert hashlib.sha256(zipped.read_bytes()).hexdigest() in said and "Signing key" in said
        assert cli.main(["ledger", "export", "--out", str(zipped)]) == 1, "an existing file is not written over"
        assert cli.main(["ledger", "export", "--first", "10", "--last", "19", "--out", str(tmp_path / "part.zip")]) == 0
        with db.transaction() as conn:
            exported = all_rows(conn, "SELECT actor_name, detail FROM ledger WHERE action = 'LEDGER_EXPORTED' ORDER BY seq")
            assert [r["detail"]["rows"] for r in exported] == [42, 10] and exported[0]["actor_name"] == "command line" and exported[0]["detail"]["os_user"]
    finally:
        pool.close()

    def unpack(source, name):
        with zipfile.ZipFile(source) as z:
            z.extractall(tmp_path / name)
        return tmp_path / name

    whole = unpack(zipped, "whole")
    good = check(whole)
    assert good.returncode == 0 and "Verified." in good.stdout and "An unbroken run" in good.stdout and "1 match a locked anchor" in good.stdout, good.stdout
    assert "rows 1 to 42, 42 in all" in good.stdout
    part = check(unpack(tmp_path / "part.zip", "part"))
    assert part.returncode == 0 and "rows 10 to 19, 10 in all" in part.stdout and "An unbroken run" in part.stdout

    lines = (whole / "ledger.jsonl").read_text().splitlines()

    def tampered(name, change, *, careful=True):
        folder = unpack(zipped, name)
        change(folder)
        if careful:
            resum(folder)
        return check(folder)

    def reword(folder):          # one row says something else
        row = json.loads(lines[20])
        row["payload"] = row["payload"].replace("plain words", "other words")
        (folder / "ledger.jsonl").write_text("\n".join([*lines[:20], json.dumps(row), *lines[21:]]) + "\n")

    def reword_and_rehash(folder):   # and the hashes from there on are made to fit again, with the manifest
        previous, out = None, []
        for n, line in enumerate(lines):
            row = json.loads(line)
            if n == 20:
                row["payload"] = row["payload"].replace("plain words", "other words")
            if n >= 20:
                row["prev_hash"] = previous or row["prev_hash"]
                row["hash"] = hashlib.sha256(bytes.fromhex(row["prev_hash"]) + row["payload"].encode()).hexdigest()
                previous = row["hash"]
            out.append(json.dumps(row))
        (folder / "ledger.jsonl").write_text("\n".join(out) + "\n")
        manifest = json.loads((folder / "manifest.json").read_text())
        manifest["last_hash"] = previous
        manifest["files"]["ledger.jsonl"] = hashlib.sha256((folder / "ledger.jsonl").read_bytes()).hexdigest()
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2))

    def cut(folder):             # a row is taken out of the middle
        (folder / "ledger.jsonl").write_text("\n".join(lines[:15] + lines[16:]) + "\n")

    def one_byte(folder):        # one byte of the sheet for people
        data = bytearray((folder / "ledger.csv").read_bytes())
        data[len(data) // 2] ^= 1
        (folder / "ledger.csv").write_bytes(bytes(data))

    def own_key(folder):         # everything signed again with somebody else's key
        key = Ed25519PrivateKey.generate()
        (folder / "manifest.sig").write_text(key.sign((folder / "manifest.json").read_bytes()).hex() + "\n")
        public = key.public_key().public_bytes_raw()
        (folder / "signing-key.pub").write_text(f"ed25519 {public.hex()}\nfingerprint {hashlib.sha256(public).hexdigest()}\n")

    for name, change, expected in (("reword", reword, "row 21 was changed"), ("rehash", reword_and_rehash, "signature"), ("cut", cut, "changed: ledger.jsonl"),
                                   ("byte", one_byte, "changed: ledger.csv"), ("extra", lambda f: (f / "note.txt").write_text("x"), "not in the signed manifest")):
        bad = tampered(name, change)
        assert bad.returncode == 1 and "NOT VERIFIED" in bad.stdout and expected in bad.stdout, (name, bad.stdout)
    assert "row 17 does not follow row 15" not in tampered("cut2", cut).stdout and "rows are missing" in tampered("cut3", cut).stdout
    assert tampered("careless", one_byte, careful=False).returncode == 1
    # Signed again by another key, the files agree among themselves. Only the fingerprint, known from elsewhere, tells.
    forged = tampered("forged", lambda f: (reword_and_rehash(f), own_key(f)))
    fingerprint = json.loads((whole / "manifest.json").read_text())["signed_by"]
    assert fingerprint in good.stdout and fingerprint not in forged.stdout.split("\n")[0]


# -- the evidence pack ----------------------------------------------------------------------------------------

def test_a_changed_exhibit_no_longer_passes_when_the_sums_are_rewritten(tx, tmp_path):
    u, p, c = start(tx)
    with tx() as conn:
        claims.attach(conn, u, c["id"], stored(conn, p, u, b"what was seen", title="A second post")["id"], "SUPPORTS")
    v = submit(u, p)
    report = order(u, v, "EVIDENCE_PACK")
    with zipfile.ZipFile(io.BytesIO(fetch(u, report))) as z:
        z.extractall(tmp_path / "good")
        z.extractall(tmp_path / "bad")
    manifest = json.loads((tmp_path / "good" / "manifest.json").read_text())
    with tx() as conn:
        key = signing.current(conn)
        head = one(conn, "SELECT seq FROM ledger WHERE seq = %s", (manifest["ledger_head"]["seq"],))
    assert manifest["signed_by"] == key.fingerprint and head and len(manifest["ledger_head"]["hash"]) == 64
    assert set(manifest["files"]) >= {"register.csv", "custody.csv", "README.txt", "verify.py"} | {e["file"] for e in manifest["exhibits"] if e["file"]}
    assert key.fingerprint in (tmp_path / "good" / "README.txt").read_text()
    good = check(tmp_path / "good")
    assert good.returncode == 0 and key.fingerprint in good.stdout, good.stdout + good.stderr

    exhibit = next(e["file"] for e in manifest["exhibits"] if e["file"])
    with open(tmp_path / "bad" / exhibit, "ab") as f:
        f.write(b" and something added afterwards")
    resum(tmp_path / "bad")
    bad = check(tmp_path / "bad")
    assert bad.returncode == 1 and f"changed: {exhibit} (does not match the signed manifest)" in bad.stdout and "does not match the hash in its entry" in bad.stdout


def test_a_report_carries_the_key_and_the_head_of_the_ledger_on_its_cover(tx):
    import pypdf
    u, p, _ = start(tx)
    v = submit(u, p)
    cover = pypdf.PdfReader(io.BytesIO(fetch(u, order(u, v, "ACTOR")))).pages[0].extract_text().replace("\n", "")
    with tx() as conn:
        assert signing.current(conn).fingerprint in cover and "Ledger head" in cover and "Signing key" in cover
