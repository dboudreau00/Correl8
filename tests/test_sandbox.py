"""The confined reader: what it is denied, and what each task makes of ordinary and hostile files."""
from __future__ import annotations

import datetime as dt
import gzip
import io
import json
import os
import struct
import tarfile
import zipfile
import zlib

import pytest

from correl8 import sandbox
from correl8.sandbox import SandboxError

TEXT_KEY = "AB" * 32


def run(tmp_path, task, data, **params):
    path = tmp_path / "in"
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    with sandbox.run(task, str(path), params) as (result, folder):
        files = {f.name: f.read_bytes() for f in folder.iterdir() if f.name not in ("input", "params.json", "result.json")}
    assert not folder.exists()
    return result | {"_files": files}


# -- confinement ----------------------------------------------------------------------------------------------

@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """Put a shell script where the reader would run."""
    def use(script):
        path = tmp_path / "reader.sh"
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
        monkeypatch.setattr(sandbox.sys, "executable", str(path))
    return use


def test_the_reader_is_offline_and_gets_no_secrets(tmp_path, stand_in):
    assert run(tmp_path, "text", "hello")["offline"] is True
    stand_in("""env > env.txt; echo '{"kind": "text", "text": ""}' > result.json""")
    names = {line.split("=")[0] for line in run(tmp_path, "text", "x")["_files"]["env.txt"].decode().splitlines()}
    assert names <= {"PATH", "LANG", "HOME", "TMPDIR", "PWD", "SHLVL", "_", "OLDPWD"}


def test_a_reader_that_cannot_leave_the_network_opens_nothing(tmp_path, monkeypatch):
    from correl8.sandbox import child
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(child, "confine", lambda: False)
    monkeypatch.setattr(child.sys, "argv", ["child", "text"])
    (tmp_path / "params.json").write_text("{}")
    (tmp_path / "input").write_text("secret words")
    child.main()
    result = json.loads((tmp_path / "result.json").read_text())
    assert "not opened" in result["error"] and "text" not in result


@pytest.mark.parametrize("script, why", [
    ("sleep 30", "longer than 1 seconds"), ("exit 3", "made its reader stop"), ("echo junk > result.json", "no result"),
    ("ln -s /etc/passwd result.json", "no result"), ("mkfifo result.json", "unexpected result")])
def test_a_reader_that_misbehaves(tmp_path, stand_in, monkeypatch, script, why):
    monkeypatch.setitem(sandbox.TASKS, "text", 1)
    stand_in(script)
    with pytest.raises(SandboxError, match=why):
        run(tmp_path, "text", "x")


def test_an_unknown_task_is_refused(tmp_path):
    with pytest.raises(ValueError):
        run(tmp_path, "shell", "x")


# -- documents ------------------------------------------------------------------------------------------------

def docx(paragraphs):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", "<w:document>" + "".join(
            f"<w:p><w:r><w:t>{p[:3]}</w:t></w:r><w:r><w:t>{p[3:]}</w:t></w:r></w:p>" for p in paragraphs) + "</w:document>")
    return out.getvalue()


@pytest.mark.parametrize("data, kind, expected", [
    ("plain words", "text", "plain words"),
    ("привет, это лог".encode("cp1251"), "text", "привет, это лог"),
    ("caf\u00e9".encode("utf-16"), "text", "caf\u00e9"),
    (b"caf\xe9 cr\xe8me", "text", "caf\u00e9 cr\u00e8me"),
    ("<html><script>alert(1)</script><style>p{}</style><p>Hello <b>you</b></p></html>", "html", "Hello\nyou"),
    (docx(["First line", "Second"]), "docx", "First line\nSecond"),
    (b"\x7fELF\x00\x00\x00\x01binary", "binary", "")])
def test_text_from_documents(tmp_path, data, kind, expected):
    r = run(tmp_path, "text", data)
    assert (r["kind"], r["text"]) == (kind, expected)


def test_text_from_a_pdf(tmp_path):
    from weasyprint import HTML
    r = run(tmp_path, "text", HTML(string="<p>Invoice for bit_forge</p>").write_pdf())
    assert r["kind"] == "pdf" and "bit_forge" in r["text"]
    with pytest.raises(SandboxError):
        run(tmp_path, "text", b"%PDF-1.7\nnot really")


# -- pictures -------------------------------------------------------------------------------------------------

def picture(fmt="JPEG", size=(640, 480), gps=True):
    from PIL import Image
    im, out, exif = Image.effect_noise(size, 60).convert("RGB"), io.BytesIO(), Image.Exif()
    if gps:
        exif[0x010F] = "Cameraco\u202e"
        exif.get_ifd(0x8825).update({1: "N", 2: (51.0, 30.0, 0.0), 3: "W", 4: (0.0, 7.0, 30.0)})
    im.save(out, fmt, exif=exif)
    return out.getvalue()


def test_a_picture_is_read_and_remade_without_its_metadata(tmp_path):
    from PIL import Image
    r = run(tmp_path, "image", picture())
    assert (r["format"], r["width"], r["height"]) == ("JPEG", 640, 480)
    assert r["exif"]["GPSPosition"] == "51.500000, -0.125000" and "\u202e" not in r["exif"]["Make"]
    assert len(r["dhash"]) == 16 and r["ocr_state"] in ("done", "unavailable")
    shown = Image.open(io.BytesIO(r["_files"]["display.webp"]))
    assert shown.format == "WEBP" and not dict(shown.getexif())


def test_near_copies_of_a_picture_have_close_hashes(tmp_path):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (800, 600), "white")
    d = ImageDraw.Draw(im)
    for i in range(12):
        d.rectangle([i * 60, (i * 97) % 500, i * 60 + 80, (i * 97) % 500 + 120], fill=(i * 20, 200 - i * 10, 90))
    versions = []
    for size, q in (((800, 600), 95), ((400, 300), 50)):
        out = io.BytesIO()
        im.resize(size).save(out, "JPEG", quality=q)
        versions.append(int(run(tmp_path, "image", out.getvalue())["dhash"], 16))
    assert (versions[0] ^ versions[1]).bit_count() <= 6


def png_claiming(width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(b"\0" * 1000)) + chunk(b"IEND", b"")


@pytest.mark.parametrize("data, why", [
    (png_claiming(60000, 60000), "too large to open safely"), (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "not a picture"),
    (b"GIF89a", "not a picture"), (picture(gps=False)[:5000], "not a picture"), (b"%!PS-Adobe-3.0 EPSF-3.0\n", "not a picture")])
def test_pictures_that_are_not(tmp_path, data, why):
    with pytest.raises(SandboxError, match=why):
        run(tmp_path, "image", data)


# -- conversations --------------------------------------------------------------------------------------------

def chat(tmp_path, data):
    r = run(tmp_path, "chat", data if isinstance(data, bytes) else data)
    return r, [(m["speaker"], m["at"][:16] if m["at"] else None, m["body"]) for m in r["messages"]]


TELEGRAM = {"name": "Crew", "type": "private_supergroup", "id": 1, "messages": [
    {"id": 1, "type": "service", "action": "create_group", "text": ""},
    {"id": 2, "type": "message", "date": "2026-03-01T10:00:00", "date_unixtime": "1772359200", "from": "bit_forge",
     "from_id": "user77", "text": ["selling ", {"type": "bold", "text": "access"}, {"type": "code", "text": "ssh x"}]},
    {"id": 3, "type": "message", "date_unixtime": "1772359260", "from": "lathe", "from_id": "user88", "text": "price?",
     "reply_to_message_id": 2},
    {"id": 4, "type": "message", "date_unixtime": "1772359300", "from": "bit_forge", "from_id": "user77",
     "forwarded_from": "News", "text": "forwarded words"},
    {"id": 5, "type": "message", "date_unixtime": "1772359400", "from": None, "from_id": "user99", "text": "gone"}]}


def test_a_telegram_export(tmp_path):
    r, rows = chat(tmp_path, json.dumps(TELEGRAM))
    assert r["kind"] == "telegram"
    assert rows == [("bit_forge", "2026-03-01T10:00", "selling accessssh x"), ("lathe", "2026-03-01T10:01", "price?"),
                    ("bit_forge", "2026-03-01T10:01", "forwarded words"), ("(deleted account)", "2026-03-01T10:03", "gone")]
    first, reply, forwarded, _ = r["messages"]
    assert first["key"] == "user77" and first["clean"] == "selling access" and reply["reply"] == 2
    assert forwarded["clean"] == "", "forwarded words are not the sender's own"
    both = {"chats": {"list": [TELEGRAM, TELEGRAM]}}
    r, rows = chat(tmp_path, json.dumps(both))
    assert len(rows) == 8 and "2 chats" in r["notes"][0]


@pytest.mark.parametrize("text, expected", [
    ("[2026-03-01 10:00:05] <bit_forge> hi\n[2026-03-01 10:01:00] <lathe> hey\nsecond line\n",
     [("bit_forge", "2026-03-01T10:00", "hi"), ("lathe", "2026-03-01T10:01", "hey\nsecond line")]),
    ("01.03.2026, 10:00 - Bit Forge: hi\n01.03.2026, 10:01 - lathe: hey: you\n",
     [("Bit Forge", "2026-03-01T10:00", "hi"), ("lathe", "2026-03-01T10:01", "hey: you")]),
    ("3/25/26, 9:05 PM - a_b: late\n3/26/26, 9:06 AM - c_d: early\n",
     [("a_b", "2026-03-25T21:05", "late"), ("c_d", "2026-03-26T09:06", "early")]),
    ("Conversation with x@example.test at 2026-03-01 on jabber\n(10:00:01) bit: hi\n(10:00:09) lathe: hey\n",
     [("bit", "2026-03-01T10:00", "hi"), ("lathe", "2026-03-01T10:00", "hey")]),
    ("bit: hi\nlathe: hey\nbit: ok\n", [("bit", None, "hi"), ("lathe", None, "hey"), ("bit", None, "ok")]),
    ("date;author;message\n2026-03-01 10:00;bit;\"hi; there\"\n2026-03-01 10:02;lathe;yo\n",
     [("bit", "2026-03-01T10:00", "hi; there"), ("lathe", "2026-03-01T10:02", "yo")])])
def test_logs_and_tables(tmp_path, text, expected):
    assert chat(tmp_path, text)[1] == expected


def test_a_saved_xenforo_thread(tmp_path):
    post = """<article class="message" data-author="{who}"><div class="message-name"><a data-user-id="{uid}">{who}</a></div>
      <time datetime="2026-03-01T10:0{n}:00+0300"></time>
      <div class="bbWrapper"><blockquote>quoted words</blockquote>{body}</div></article>"""
    r, rows = chat(tmp_path, "<html>" + post.format(who="bit_forge", uid=7, n=0, body="my own words") +
                   post.format(who="lathe", uid=8, n=5, body="reply") + "</html>")
    assert r["kind"] == "xenforo" and rows[0][:2] == ("bit_forge", "2026-03-01T07:00")
    assert r["messages"][0]["key"] == "uid:7" and r["messages"][0]["clean"] == "my own words"


def test_what_is_not_a_conversation_says_so(tmp_path):
    for data in ("just a paragraph of prose without any speakers in it\n" * 5, '{"a": 1}', "[1, 2, 3]", "{broken"):
        with pytest.raises(SandboxError):
            chat(tmp_path, data)


def test_ambiguous_dates_are_read_day_first_and_it_says_so(tmp_path):
    r, rows = chat(tmp_path, "[03/04/2026 10:00] a: x\n[05/04/2026 10:00] b: y\n")
    assert rows[0][1] == "2026-04-03T10:00" and any("two ways" in n for n in r["notes"])


# -- dumps ----------------------------------------------------------------------------------------------------

def archive(files: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def dump(tmp_path, data, *needles, **more):
    return run(tmp_path, "dump", data, filename="d.zip", needles=[{"value": n, "label": n} for n in needles or ["bit_forge"]], **more)


LOG = """URL: https://shop.example.test/login
Username: bit_forge
Password: Tr0ub4dor&3

URL: https://mail.example.test
Username: bystander
Password: hunter2hunter2
"""


def test_only_matching_rows_leave_the_reader_and_secrets_do_not(tmp_path):
    r = dump(tmp_path, archive({"logs/pw.txt": LOG, "combo.txt": "bystander@example.test:pass1\nbit_forge:S3cretPass!\nx:y\n",
                                "cfg.json": '{"user": "bit_forge", "api_key": "k-9931-zz"}\n',
                                "site.txt": "https://a.example.test/login:bit_forge:An0therOne\n", "none.txt": "nothing\n"}))
    text = json.dumps(r, ensure_ascii=False, default=str)
    for kept_out in ("bystander", "hunter2", "Tr0ub4dor", "S3cretPass", "k-9931", "An0therOne", "pass1"):
        assert kept_out not in text
    assert set(r["files"]) == {"d.zip/logs/pw.txt", "d.zip/combo.txt", "d.zip/cfg.json", "d.zip/site.txt"}
    (block,) = r["files"]["d.zip/logs/pw.txt"]
    assert block["text"].splitlines()[:2] == ["URL: https://shop.example.test/login", "Username: bit_forge"]
    assert r["matched"] == 4 and len(r["listing"]) == 5 and not r["truncated"]


def test_archives_inside_archives(tmp_path):
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w:gz") as t:
        info = tarfile.TarInfo("../../etc/cron.d/x")
        info.size = 10
        t.addfile(info, io.BytesIO(b"bit_forge\n"))
        link = tarfile.TarInfo("link")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        t.addfile(link)
    r = dump(tmp_path, archive({"a.tar.gz": tar.getvalue(), "b.txt.gz": gzip.compress(b"x\nbit_forge 2\n")}))
    assert r["matched"] == 2
    assert not any(p.startswith(("/", "..")) for p in r["files"]), "paths stay names"
    deep = b"bit_forge\n"
    for _ in range(6):
        deep = archive({"in.zip": deep})
    r = dump(tmp_path, deep)
    assert r["matched"] == 0 and "nested too deep" in r["listing"][-1]["note"]


def test_an_archive_bomb_is_stopped(tmp_path):
    with pytest.raises(SandboxError, match="archive bomb"):
        dump(tmp_path, archive({"zeros": b"\0" * 160_000_000}))


def test_damaged_and_unsupported_files_are_listed_not_fatal(tmp_path):
    good = bytearray(archive({"a.txt": os.urandom(4000).hex(), "b.txt": "bit_forge\n"}))
    good[60:90] = b"\xff" * 30
    r = dump(tmp_path, bytes(good))
    assert r["matched"] == 1 and "damaged" in r["listing"][0]["note"]
    r = dump(tmp_path, archive({"x.7z": b"7z\xbc\xaf\x27\x1c", "x.bin": b"bit_forge\x00\x01", "x.gz": b"\x1f\x8b\x08junk"}))
    assert [e["note"] for e in r["listing"]] == ["7z and RAR are not read. Repack it as ZIP", "not text, not searched", "damaged archive"]


#: Made with `zip -P example-only`: one file, in.txt, holding "bit_forge was here".
def locked_zip(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("zip"):
        pytest.skip("needs the zip program")
    (tmp_path / "in.txt").write_text("bit_forge was here\n")
    subprocess.run(["zip", "-q", "-P", "example-only", "l.zip", "in.txt"], cwd=tmp_path, check=True)
    return (tmp_path / "l.zip").read_bytes()


def test_a_locked_archive_needs_its_password(tmp_path):
    data = locked_zip(tmp_path)
    assert dump(tmp_path, data)["listing"][0]["note"] == "locked with a password"
    assert dump(tmp_path, data, password="wrong")["matched"] == 0
    assert dump(tmp_path, data, password="example-only")["matched"] == 1


def test_short_handles_are_skipped_and_named(tmp_path):
    r = dump(tmp_path, b"bob is here\nbit_forge too\n", "bob", "bit_forge", "BIT_FORGE")
    assert r["skipped"] == ["bob"] and r["needles"] == ["bit_forge"] and r["matched"] == 1
    with pytest.raises(SandboxError, match="four or more characters"):
        dump(tmp_path, b"bob", "bob")


def test_a_name_inside_another_word_does_not_match(tmp_path):
    assert dump(tmp_path, b"rabbit_forgery\nbit_forge2\nBIT_FORGE,\n")["matched"] == 1


def test_a_needle_is_text_not_a_pattern(tmp_path):
    assert dump(tmp_path, b"aaaa\na.*a\n", "a.*a")["matched"] == 1


# -- group maps -----------------------------------------------------------------------------------------------

def roster(tmp_path, text, source="ROSTER", **params):
    r = run(tmp_path, "roster", text, source=source, **params)
    names = {p["key"]: p["name"] for p in r["parties"]}
    return r, {(names[t["source"]], t["type"], names[t["target"]], t["role"]) for t in r["ties"]}


def test_a_roster_table(tmp_path):
    r, ties = roster(tmp_path, "nick,role,since,jabber\nlathe,Affiliate,2025-01-02,lathe@example.test\nforge2,Owner,,\n", group="Crew A")
    assert ties == {("lathe", "AFFILIATE_OF", "Crew A", "Affiliate"), ("forge2", "LEADS", "Crew A", "Owner")}
    assert r["ties"][0]["from"] == "2025-01-02"
    assert next(p for p in r["parties"] if p["name"] == "lathe")["identifiers"] == ["jabber: lathe@example.test"]
    _, ties = roster(tmp_path, json.dumps({"group": "Crew B", "members": [{"name": "x1", "role": "coder"}]}))
    assert ties == {("x1", "MEMBER_OF", "Crew B", "coder")}


def test_a_staff_list_in_either_order(tmp_path):
    text = "Support: lathe, forge2\n- bit_forge - owner\n@helper_01 (moderator)\n\nDevelopers:\ncoder_a\n\nsome sentence that is not a person at all\n"
    r, ties = roster(tmp_path, text, "STAFF_LIST", group="Crew A")
    assert {(a, t) for a, t, _, _ in ties} == {("lathe", "MEMBER_OF"), ("forge2", "MEMBER_OF"), ("bit_forge", "LEADS"),
                                              ("helper_01", "MEMBER_OF"), ("coder_a", "MEMBER_OF")}
    assert r["notes"] == [] and r["unread"] == ["some sentence that is not a person at all"]
    with pytest.raises(SandboxError, match="which group"):
        roster(tmp_path, text, "STAFF_LIST")


def test_an_escrow_in_a_contact_block_keeps_their_own_contacts(tmp_path):
    r, ties = roster(tmp_path, "Jabber: bit_forge@example.test\nTox: " + TEXT_KEY + "\nEscrow: judge@example.test\nгарант: @garant_x\n",
                     "CONTACT_BLOCK", person="bit_forge")
    mine = next(p for p in r["parties"] if p["name"] == "bit_forge")["identifiers"]
    assert len(mine) == 2 and not any("judge" in i or "garant" in i for i in mine)
    assert {t for _, t, _, _ in ties} == {"ESCROW_FOR", "GUARANTOR_FOR"}


def test_a_stix_bundle(tmp_path):
    a, b = "threat-actor--1", "intrusion-set--2"
    bundle = {"type": "bundle", "objects": [
        {"type": "threat-actor", "id": a, "name": "bit_forge", "resource_level": "individual", "aliases": ["forge.b1"]},
        {"type": "intrusion-set", "id": b, "name": "Crew A"}, {"type": "malware", "id": "malware--3", "name": "m"},
        {"type": "relationship", "source_ref": a, "target_ref": b, "relationship_type": "attributed-to", "start_time": "2025-01-02T00:00:00Z"},
        {"type": "relationship", "source_ref": a, "target_ref": "malware--3", "relationship_type": "uses"}]}
    r, ties = roster(tmp_path, json.dumps(bundle), "STIX")
    assert ties == {("bit_forge", "MEMBER_OF", "Crew A", "")} and len(r["notes"]) == 1
    assert {(p["name"], p["kind"]) for p in r["parties"]} == {("bit_forge", "INDIVIDUAL"), ("Crew A", "GROUP")}


def test_times():
    from correl8.sandbox.common import parse_time
    utc = dt.UTC
    assert parse_time("1772359200") == dt.datetime(2026, 3, 1, 10, tzinfo=utc)
    assert parse_time("1772359200000") == dt.datetime(2026, 3, 1, 10, tzinfo=utc)
    assert parse_time("2026-03-01T13:00:00+03:00") == dt.datetime(2026, 3, 1, 10, tzinfo=utc)
    assert parse_time("10:00") is None and parse_time("nonsense") is None and parse_time("99999999999999") is None
