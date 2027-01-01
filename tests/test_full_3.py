"""Full review of 0.5.0, area 3: hostile material going in, and what goes out again."""
from __future__ import annotations

import io
import json
import struct
import subprocess
import sys
import zipfile

import make
import pytest
from api import Browser
from PIL import Image, ImageDraw, ImageFont
from test_custody_case import order, pdf_text
from test_evidence import desk, judge, read, run_jobs, sent  # noqa: F401 - desk is a fixture
from test_gates_versions import ready, submit
from test_reports_exports import fetch
from test_sandbox import run

from correl8 import capture, identifiers, items, reports, sandbox
from correl8.db import one, value

WALLET = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"      # the example of BIP 173, which is nobody's


# -- 1: a picture is shown as something else than what everybody else sees ------------------------------------------

def words(text, ground="white", ink="black"):
    im = Image.new("RGB", (700, 160), ground)
    ImageDraw.Draw(im).text((20, 40), text, fill=ink, font=ImageFont.load_default(64))
    return im


def saved(im, form="PNG", **more):
    out = io.BytesIO()
    im.save(out, form, **more)
    return out.getvalue()


def shown(tmp_path, data):
    r = run(tmp_path, "image", data, ocr=False)
    return r, Image.open(io.BytesIO(r["_files"]["display.webp"])).convert("RGB")


def test_what_is_fully_transparent_is_not_shown_as_a_picture(tmp_path):
    hidden = words("I AM PETRA L").convert("RGBA")
    hidden.putalpha(0)                       # every browser and viewer shows an empty picture
    _, im = shown(tmp_path, saved(hidden))
    assert all(low == high for low, high in im.getextrema()), "the copy shows words that nobody who opened the picture could see"


def test_a_dark_logo_on_a_transparent_ground_can_be_seen(tmp_path):
    logo = Image.new("RGBA", (700, 160), (0, 0, 0, 0))
    logo.putalpha(words("bit forge", "black", "white").convert("L"))
    r, im = shown(tmp_path, saved(logo))
    assert im.getextrema() != ((0, 0),) * 3, "the copy is one black rectangle"
    assert r["dhash"] != "0" * 16, "and no look-alike of it can be found"


def test_a_picture_of_sixteen_bits_is_not_shown_white(tmp_path):
    im = Image.new("I;16", (300, 100), 1000)
    im.paste(40000, (50, 20, 200, 80))
    _, im = shown(tmp_path, saved(im))
    assert im.getextrema()[0] != (255, 255), "the copy is one white rectangle"


def test_a_picture_with_more_frames_says_so(tmp_path):
    frames = saved(words("hello"), "GIF", save_all=True, append_images=[words("PAY ME HERE")], duration=[10, 60000])
    r, _ = shown(tmp_path, frames)
    assert "frame" in json.dumps({k: v for k, v in r.items() if k != "_files"}).lower(), "only the first frame is kept to look at, and nothing says so"


def test_a_lot_of_metadata_does_not_keep_a_picture_from_being_shown(tmp_path):
    n = 5000
    exif = b"Exif\0\0II*\0\x08\0\0\0" + struct.pack("<H", n) + b"".join(
        struct.pack("<HHII", 0x1000 + k, 2, 300, 14 + 12 * n + 300 * k) for k in range(n)) + b"\0\0\0\0" + (b"A" * 299 + b"\0") * n
    shown(tmp_path, saved(words("hello"), exif=exif))


# -- 2: identifiers that are lost or made up -----------------------------------------------------------------------

def test_a_page_of_links_does_not_hide_a_wallet(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        other = make.profile(conn, u)
        from correl8 import profiles
        profiles.add_account(conn, u, other["id"], type="BTC_ADDR", value=WALLET)
    body = "\n".join(f"http://x{n}.example.test/" for n in range(2000)) + f"\nPay to {WALLET}"
    r = b.post(f"/profiles/{p['id']}/items/text", json={"body": body})
    d = read(b, r.json()["id"])
    with tx() as conn:
        told = value(conn, "SELECT count(*) FROM alert WHERE item_id = %s AND kind LIKE 'SHARED%%'", (r.json()["id"],))
    assert any(f["value"] == WALLET for f in d["found"]) and told, f"{len(d['found'])} identifiers, no wallet, no alert, and the note is {d['processing_note']!r}"


def test_no_skype_name_is_not_a_name_two_people_share(tx, desk):  # noqa: F811
    b, u, p = desk
    blocks = ["Skype: none\nJabber: vex__marrow@example.test", "ICQ: 999999991\nSkype: none"]
    with tx() as conn:
        pages = [make.profile(conn, u) for _ in blocks]
    got = [b.post(f"/profiles/{x['id']}/imports", json={"source": "CONTACT_BLOCK", "text": t}).json() for x, t in zip(pages, blocks, strict=True)]
    with tx() as conn:
        from correl8 import profiles
        found = [[f for k in g["parties"] for f in k["identifiers"]] for g in got]
        for f in found[0]:
            profiles.add_account(conn, u, pages[0]["id"], type=f["type"], value=f["value"])
    with tx() as conn:
        third = b.post(f"/profiles/{p['id']}/items/text", json={"body": blocks[1]}).json()
        told = one(conn, "SELECT message FROM alert WHERE item_id = %s", (third["id"],))
    assert told is None, told["message"]


@pytest.mark.parametrize("block, type_, norm", [("Jabber:\nICQ: 999999991", "ICQ", "999999991"), ("Skype:\nICQ: 999999991", "ICQ", "999999991")])
def test_an_empty_line_of_a_contact_block_does_not_take_the_next_one(block, type_, norm):
    found = {(f.type, f.norm) for f in identifiers.extract(block)}
    assert found == {(type_, norm)}


# -- 3: a chat that says what was not said -------------------------------------------------------------------------

def message(id_, who, key, text, at=1772359200, **more):
    return {"id": id_, "type": "message", "date_unixtime": str(at + id_), "from": who, "from_id": key, "text": text, **more}


def test_an_answer_to_a_picture_is_no_answer_to_somebody_in_another_chat(tx, desk):  # noqa: F811
    b, u, p = desk
    a, v, z = ("vexmarrow", "user999999999999101"), ("Petra L", "user999999999999202"), ("quillfen", "user999999999999303")
    family = [message(n, *v, f"dinner {n}") for n in (1, 2, 3)] + [message(4, *z, "hi"), message(5, *z, "hi again"), message(6, *z, "there")]
    # In the second chat ids begin again. What is answered there are pictures without words, which are left out.
    shop = [message(n, *z, "", photo="x.jpg") for n in (1, 2, 3)] + [message(10 + n, *a, "how much", reply_to_message_id=n) for n in (1, 2, 3)]
    data = json.dumps({"chats": {"list": [{"name": "Family", "type": "private_supergroup", "messages": family},
                                          {"name": "Shop", "type": "private_supergroup", "messages": shop}]}})
    item = sent(b, p, data, "CHAT", "result.json", provenance_class="SEIZED", authority="Warrant 7")
    run_jobs()
    rows = b.get(f"/items/{item['id']}/messages?limit=100").json()["rows"]
    wrong = [(r["speaker"], "answers", next(x["speaker"] for x in rows if x["seq"] == r["reply_to"])) for r in rows if r["reply_to"] is not None]
    assert wrong == [], "nobody in the second chat answered anybody in the first"


@pytest.mark.parametrize("name, data", [
    ("csv", "nick,date,message\nvexmarrow,2026-03-01 10:00,hello\n"),
    ("telegram", json.dumps({"type": "personal_chat", "messages": [{"id": 1, "type": "message", "date": "2026-03-01T10:00:00", "from": "vexmarrow",
                                                                    "from_id": "user999999999999101", "text": "hello"}]}))])
def test_a_time_without_a_zone_is_said_to_be_read_as_utc(tmp_path, name, data):
    r = run(tmp_path, "chat", data)
    assert r["messages"][0]["at"] == "2026-03-01T10:00:00+00:00" and any("UTC" in n for n in r["notes"]), r["notes"]


def test_a_message_that_was_cut_says_so(tmp_path):
    r = run(tmp_path, "chat", json.dumps([{"nick": "a", "message": "word " * 20_000}]))
    assert len(r["messages"][0]["body"]) == 100_000 or any("cut" in n or "first" in n for n in r["notes"]), \
        f"{len(r['messages'][0]['body']):,} of 100,000 characters are kept, and the notes are {r['notes']}"


# -- 4: dumps ------------------------------------------------------------------------------------------------------

def packed(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            z.writestr(name, data)
    return out.getvalue()


def dump(tmp_path, data, **more):
    return run(tmp_path, "dump", data, needles=[{"value": "bit__forge", "label": "bit__forge"}], filename="d.zip", **more)


def test_what_was_found_before_the_time_ran_out_is_kept(tmp_path, monkeypatch):
    """Ten seconds stand for the ten minutes. 10 million empty lines took 11 seconds here, so some 28 such files, 560 KB together, take the ten minutes."""
    monkeypatch.setitem(sandbox.TASKS, "dump", 10)
    data = packed([("good.txt", "bit__forge: seen here\n"), *((f"{n}.txt", "\n" * 20_000_000) for n in range(2))])
    assert len(data) < 50_000
    r = dump(tmp_path, data)
    assert r["matched"] == 1 and r["truncated"]


def test_a_file_named_as_a_folder_is_on_the_list(tmp_path):
    r = dump(tmp_path, packed([("a.txt", "nothing\n"), ("passwords.txt/", "bit__forge: seen here\n")]))
    assert any("passwords" in f["path"] for f in r["listing"]), r["listing"]


def test_a_report_does_not_promise_more_masking_than_there_is(tmp_path):
    from importlib.resources import files
    row = dump(tmp_path, '("bit__forge","petra.l@example.test","203.0.113.7","https://example.test/u/petra","hi")\n')["files"]["d.zip"][0]["text"]
    page = (files("correl8") / "templates" / "custom.html").read_text(encoding="utf-8")
    assert "petra" not in row or "other people's details in them are masked" not in page, row


def test_a_text_in_utf_32_is_not_said_to_hold_nothing(tmp_path):
    r = dump(tmp_path, packed([("a.txt", "bit__forge: seen here\n".encode("utf-32"))]))
    assert r["matched"] or r["listing"][0]["note"], "searched, and nothing found, is what the list says of it"


@pytest.mark.parametrize("line", ["Login: alice hunter2xyz", "Site: shop.example.test hunter2xyz"])
def test_a_password_after_a_login_on_one_line_is_masked(tmp_path, line):
    r = dump(tmp_path, packed([("a.txt", f"{line}\nUser: bit__forge\n")]))
    assert "hunter2xyz" not in json.dumps(r["files"]), r["files"]


# -- 5: what is cut is not said ------------------------------------------------------------------------------------

def test_a_long_text_that_was_not_read_to_its_end_says_so(desk):  # noqa: F811
    b, _, p = desk
    data = "word " * 420_000 + f"\nJabber: vex__marrow@example.test\nPay to {WALLET}"
    item = sent(b, p, data)
    run_jobs()
    d = read(b, item["id"])
    assert d["found"] or d["processing_note"], "the end of the file was not read, its identifiers are not listed, and nothing says so"


# -- 6: a page that was not captured -------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["refused", "no answer"])
def test_a_report_says_that_the_page_was_not_captured_when_it_could_not_be(tx, monkeypatch, how):
    def fetch_(url):
        raise capture.Blocked("That address is private, local or a cloud metadata address, so it was not fetched.") if how == "refused" else OSError("away")
    monkeypatch.setattr(capture, "enabled", lambda: True)
    monkeypatch.setattr(capture, "fetch", fetch_)
    with tx() as conn:
        u = make.user(conn)
        p, c = ready(conn, u)
    b = Browser(u)
    link = b.post(f"/profiles/{p['id']}/items/link", json={"url": "http://forum.example.test/t/1", "title": "The sale thread"}).json()
    from correl8 import jobs
    jobs.run_all()
    if how == "no answer":              # tried until it is given up on
        with tx() as conn:
            assert value(conn, "SELECT state FROM job WHERE kind = 'capture_link' AND payload->>'item_id' = %s", (link["id"],)) == "FAILED"
    assert judge(b, link).status_code == 200
    with tx() as conn:
        conn.execute("INSERT INTO claim_item (claim_id, item_id, role, created_by) VALUES (%s, %s, 'SUPPORTS', %s)", (c["id"], link["id"], u.id))
    v = submit(u, p)
    with tx() as conn:
        note = one(conn, "SELECT derived->>'note' AS n FROM item WHERE id = %s", (link["id"],))["n"]
    assert "the page itself was not captured" in pdf_text(fetch(u, order(u, v))), f"the item says: {note}"


def test_a_page_that_answered_with_an_error_is_not_just_captured(tx, monkeypatch):
    """The ledger row has the number. Neither the item nor a report says that the forum answered "not found"."""
    monkeypatch.setattr(capture, "enabled", lambda: True)
    monkeypatch.setattr(capture, "fetch", lambda url: capture.Captured(url, 404, "text/html", b"<html>No such thread.</html>", None))
    with tx() as conn:
        u = make.user(conn)
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'In place', %s)", (key, u.id))
        p = make.profile(conn, u)
    b = Browser(u)
    link = b.post(f"/profiles/{p['id']}/items/link", json={"url": "http://forum.example.test/t/2", "title": "The sale thread"}).json()
    run_jobs()
    note = read(b, link["id"])["processing_note"]
    assert "404" in note, note


# -- 7: hidden characters ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("ch", ["\u034f", "\u3164", "\u115f", "\uffa0", "\u2800", "\ufe0f", "\U000e0100", "\u180b"])
def test_a_character_that_cannot_be_seen_is_written_out_in_a_report(ch):
    assert reports.show(f"vex{ch}marrow") == f"vex[U+{ord(ch):04X}]marrow"


@pytest.mark.parametrize("ch", ["\x9b", "\x85", "\u061c", "\u2028", "\ufeff", "\xad", "\u2060"])
def test_a_title_has_no_control_or_direction_character(ch):
    assert ch not in items._title(f"vex{ch}31mmarrow")


# -- 8: the pack's own check ---------------------------------------------------------------------------------------

def test_a_file_added_to_a_pack_is_noticed_wherever_it_is(tx, tmp_path):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
    v = submit(u, p)
    with zipfile.ZipFile(io.BytesIO(fetch(u, order(u, v, "EVIDENCE_PACK")))) as z:
        z.extractall(tmp_path)
    check = lambda: subprocess.run([sys.executable, str(tmp_path / "verify.py")], capture_output=True, text=True)  # noqa: E731
    assert check().returncode == 0
    (tmp_path / "exhibits" / "__pycache__").mkdir()
    (tmp_path / "exhibits" / "__pycache__" / "E2.txt").write_text("I confess. vexmarrow")
    assert check().returncode == 1, check().stdout

