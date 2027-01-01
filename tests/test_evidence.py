"""Evidence through the API: in, read, judged, sealed, let go."""
from __future__ import annotations

import io
import json
import shutil
import subprocess
import uuid

import make
import pytest
from api import Browser, error
from test_sandbox import LOG, TELEGRAM, archive, picture

from correl8 import claims, jobs, store
from correl8.db import one, value

KEY = "AB" * 32


def run_jobs():
    """Finish the queue, and say so when a job broke, because a worker only logs it."""
    from correl8.db import transaction
    with transaction() as conn:
        began = value(conn, "SELECT clock_timestamp()")
    jobs.run_all()
    with transaction() as conn:
        assert value(conn, "SELECT string_agg(DISTINCT error, ', ') FROM job WHERE error IS NOT NULL AND started_at >= %s", (began,)) is None


@pytest.fixture
def desk(tx):
    """An analyst with a profile named bit_forge, and files accepted."""
    with tx() as conn:
        u = make.user(conn)
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'In place', %s)", (key, u.id))
        p = make.profile(conn, u, "bit_forge")
    return Browser(u), u, p


def send(b, p, data, kind="FILE", name="note.txt", **fields):
    return b.post(f"/profiles/{p['id']}/items/upload", files={"file": (name, data, "text/plain")}, data={"kind": kind, **fields})


def sent(b, p, data, kind="FILE", name="note.txt", **fields):
    r = send(b, p, data, kind, name, **fields)
    assert r.status_code == 200, r.text
    return r.json()


def read(b, item_id):
    r = b.get(f"/items/{item_id}")
    assert r.status_code == 200, r.text
    return r.json()


def judge(b, item, state="LINKED", **more):
    return b.post(f"/items/{item['id']}/state", json={"state": state, "reason": "Same key.", **({"relevance": "HIGH"} if state == "LINKED" else {}), **more})


def contract(name):
    """The field names of one interface in web/contract/types.ts, with those it extends."""
    import re
    from pathlib import Path
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", (Path(__file__).parents[1] / "web/contract/types.ts").read_text(encoding="utf-8"), flags=re.S)
    extends, body = re.search(rf"interface {name}(?: extends (\w+))? \{{(.*?)\n?\}}\n", text, re.S).groups()
    while (flat := re.sub(r"\{[^{}]*\}", "", body)) != body:
        body = flat
    return set(re.findall(r"(?:^|;)\s*(\w+)\??:", body, re.M)) | (contract(extends) if extends else set())


def test_the_fields_are_those_of_the_contract(desk):
    b, u, p = desk
    card = sent(b, p, json.dumps(TELEGRAM).encode(), "CHAT", "r.json", provenance_class="PARTY")
    run_jobs()
    d = read(b, card["id"])
    assert set(card) == contract("ItemCard") and set(d) == contract("ItemDetail") and set(d["custody"][0]) == contract("CustodyRow")
    assert set(d["chat"]["speakers"][0]) == contract("Speaker") and set(d["found"][0] if d["found"] else contract("FoundIdentifier")) == contract("FoundIdentifier")
    assert set(b.get(f"/items/{card['id']}/messages").json()["rows"][0]) == contract("ChatMessage")
    e = b.post("/events", json={"title": "x", "kind": "SALE", "starts_on": "2026-03-01", "precision": "DAY", "classification": "AMBER",
                                "participants": []}).json()
    assert set(e) == contract("EventDetail") and set(b.get("/events").json()["rows"][0]) == contract("EventCard")


def actions(d):
    return {row["action"] for row in d["custody"]}


# -- taking in ------------------------------------------------------------------------------------------------

def test_files_wait_for_both_declarations_and_text_does_not(tx, desk, monkeypatch):
    from correl8 import items
    b, u, p = desk
    real = items.value
    monkeypatch.setattr(items, "value", lambda conn, sql, params=(): 1 if "FROM declaration" in sql else real(conn, sql, params))
    error(send(b, p, b"words"), 451, "declaration_needed")
    r = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Pasted", "body": "words"})
    assert r.status_code == 200 and r.json()["processing"] == "DONE"


def test_a_file_is_hashed_stored_read_and_recorded(tx, desk):
    b, u, p = desk
    data = f"Contact me\nTox: {KEY}\nJabber: bit_forge@example.test\n".encode()
    card = sent(b, p, data, name="../../etc/pass\u202ewd.txt", title="Contact page", source_url="https://forum.example.test/t/1")
    assert (card["state"], card["processing"], card["classification"]) == ("POSSIBLE", "PENDING", "AMBER") and card["retention_until"]
    run_jobs()
    d = read(b, card["id"])
    assert d["processing"] == "DONE" and "Contact me" in d["text"] and d["sha256"] == __import__("hashlib").sha256(data).hexdigest()
    assert {(f["type"], f["strong"]) for f in d["found"]} >= {("TOX_PK", True)}
    assert {"ITEM_ADDED", "ITEM_READ", "ITEM_OPENED"} <= actions(d) and d["custody"][-1]["detail"]["sha256"] == d["sha256"]
    e = error(send(b, p, data), 409, "conflict")
    assert "Contact page" in e["message"] and e["existing"] == {"id": card["id"], "title": "Contact page", "state": "POSSIBLE"}
    r = b.get(f"/items/{card['id']}/download")
    assert r.content == data and r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment;") and "/" not in d["filename"] and "\u202e" not in d["filename"]
    assert "ITEM_DOWNLOADED" in actions(read(b, card["id"]))
    assert b.post(f"/items/{card['id']}/verify").json() == {"matches": True}


def test_what_an_upload_has_to_say(desk):
    b, u, p = desk
    for fields, words in (({"kind": "CHAT"}, "footing"), ({"kind": "CHAT", "provenance_class": "SEIZED"}, "authority"),
                          ({"kind": "FILE", "source_url": "javascript:alert(1)"}, "http"), ({"kind": "FILE", "password": "x"}, "dump"),
                          ({"kind": "TEXT"}, ""), ({"kind": "FILE", "surprise": "x"}, "")):
        e = error(send(b, p, uuid.uuid4().bytes, **fields), 400, "invalid")
        assert words in e["message"]
    error(send(b, p, b""), 400)


def test_a_link_is_a_reference_and_two_to_one_page_are_one_source(desk):
    b, u, p = desk
    add = lambda **more: b.post(f"/profiles/{p['id']}/items/link", json={"url": "https://forum.example.test/t/99", "note": "Sale thread"} | more)  # noqa: E731
    first = add().json()
    e = error(add(), 409, "conflict")
    assert e["existing"] == {"id": first["id"], "title": first["title"], "state": "POSSIBLE"}
    second = add(force=True).json()
    assert first["title"] == "forum.example.test/t/99" and first["processing"] == "DONE" and first["source_url"].endswith("/99")
    assert second["sources_shared_with"] == 1
    error(b.post(f"/profiles/{p['id']}/items/link", json={"url": "file:///etc/passwd"}), 400, "invalid")


def test_a_picture_is_shown_only_as_its_remade_copy(tx, desk):
    b, u, p = desk
    data = picture()
    card = sent(b, p, data, "IMAGE", "desk.jpg")
    run_jobs()
    d = read(b, card["id"])
    assert d["has_image"] and d["image"]["width"] == 640 and "GPSPosition" in d["image"]["exif"]
    r = b.get(f"/items/{card['id']}/image")
    assert r.headers["content-type"] == "image/webp" and r.content[:4] == b"RIFF" and r.content != data
    bad = sent(b, p, b"<svg/>", "IMAGE", "x.png")
    run_jobs()
    d = read(b, bad["id"])
    assert d["processing"] == "FAILED" and "not a picture" in d["processing_note"]
    error(b.get(f"/items/{bad['id']}/image"), 404)


def test_a_strong_identifier_held_elsewhere_alerts_both_owners(tx, desk):
    b, u, p = desk
    with tx() as conn:
        other = make.user(conn)
        q = make.profile(conn, other)
        conn.execute("INSERT INTO account (profile_id, type, value, norm, strong, created_by) VALUES (%s, 'TOX_PK', %s, %s, true, %s)",
                     (q["id"], KEY, KEY, other.id))
    d = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Block", "body": f"Tox: {KEY}"}).json()
    (found,) = [f for f in read(b, d["id"])["found"] if f["type"] == "TOX_PK"]
    assert q["display_name"] in [r["display_name"] for r in found["also_on"]] and not found["on_profile"]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'SHARED_IDENTIFIER' AND user_id = ANY(%s)", ([u.id, other.id],)) >= 2


def test_almost_the_same_text_is_one_source(desk):
    b, u, p = desk
    words = " ".join(f"word{i} says thing{i * 7}" for i in range(400))
    add = lambda t: b.post(f"/profiles/{p['id']}/items/text", json={"title": "Post", "body": t}).json()  # noqa: E731
    first, copy, other = add(words), add(words + " edited"), add(" ".join(f"different{i} line{i}" for i in range(400)))
    assert copy["sources_shared_with"] == 1 and other["sources_shared_with"] == 0
    r = b.post(f"/items/{copy['id']}/same-source-as", json={"item_id": None}).json()
    assert r["sources_shared_with"] == 0
    assert b.post(f"/items/{other['id']}/same-source-as", json={"item_id": first["id"]}).json()["sources_shared_with"] == 1


def test_our_own_report_come_back_supports_nothing(tx, desk):
    b, u, p = desk
    body = f"Exported {uuid.uuid4()}"
    with tx() as conn:
        make.blob(conn, "reports", __import__("hashlib").sha256(body.encode()).digest())
    card = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Report", "body": body}).json()
    with tx() as conn:
        assert one(conn, "SELECT origin FROM item WHERE id = %s", (card["id"],))["origin"] == "CORREL8_EXPORT"


# -- chats ----------------------------------------------------------------------------------------------------

def test_a_chat_becomes_messages_and_speakers_once(tx, desk):
    b, u, p = desk
    # Half an emoji, as some exports contain, must not lose the chat.
    chat = json.dumps(TELEGRAM | {"messages": TELEGRAM["messages"] + [
        {"id": 6, "type": "message", "date_unixtime": "1772359500", "from": "lathe", "from_id": "user88", "text": "ok \ud83d"}]})
    card = sent(b, p, chat.encode(), "CHAT", "result.json", provenance_class="OPEN_GROUP")
    with tx() as conn:
        payload = one(conn, "SELECT payload FROM job WHERE payload->>'item_id' = %s", (card["id"],))["payload"]
    run_jobs()
    from correl8 import items
    items.read_item(payload)
    d = read(b, card["id"])
    assert d["chat"]["kind"] == "telegram" and d["chat"]["messages"] == 5
    assert {s["key"]: s["messages"] for s in d["chat"]["speakers"]} == {"user77": 2, "user88": 2, "user99": 1}
    page = b.get(f"/items/{card['id']}/messages", params={"speaker": "user88"}).json()
    assert page["total"] == 2 and page["rows"][0]["body"] == "price?" and page["rows"][0]["reply_to"] == 0
    assert b.get(f"/items/{card['id']}/messages", params={"q": "forwarded", "limit": 1}).json()["total"] == 1
    s = b.put(f"/items/{card['id']}/speakers", json={"key": "user77", "profile_id": str(p["id"]), "incidental": False}).json()
    assert s["profile"]["display_name"] == "bit_forge"
    error(b.put(f"/items/{card['id']}/speakers", json={"key": "nobody", "profile_id": None, "incidental": True}), 404)


# -- dumps ----------------------------------------------------------------------------------------------------

def test_a_dump_leaves_only_matching_rows(tx, desk):
    b, u, p = desk
    data = archive({"logs/pw.txt": LOG, "other.txt": "bystander@example.test:x\n", "more.txt": "lathe_x was here\nbit_forge:S3cretPass!\n"})
    card = sent(b, p, data, "DUMP", "d.zip")
    run_jobs()
    d = read(b, card["id"])
    assert d["dump"]["matched"] == 2 and d["children"] == 2 and len(d["dump"]["files"]) == 3 and not d["dump"]["original_deleted"]
    rows = b.get("/items", params={"profile_id": str(p["id"]), "kind": "DUMP_MATCH"}).json()["rows"]
    texts = [read(b, r["id"])["text"] for r in rows]
    assert {r["parent_id"] for r in rows} == {card["id"]} and any("Username: bit_forge" in t for t in texts)
    with tx() as conn:
        everything = value(conn, """SELECT string_agg(i.text_body || i.derived::text || i.description, ' ') FROM item i
                                     WHERE i.profile_id = %s""", (p["id"],))
    assert not any(secret in everything for secret in ("bystander", "Tr0ub4dor", "S3cretPass"))
    # A new name finds new rows, and brings back none that were already there.
    with tx() as conn:
        conn.execute("INSERT INTO alias (profile_id, value, norm, created_by) VALUES (%s, 'lathe_x', 'lathe_x', %s)", (p["id"], u.id))
    for _ in range(2):
        assert b.post(f"/items/{card['id']}/search-again").status_code == 202
        error(b.post(f"/items/{card['id']}/search-again", json={}), 409)
        run_jobs()
    d = read(b, card["id"])
    assert d["dump"]["matched"] == 3 and d["children"] == 3
    error(b.post(f"/items/{rows[0]['id']}/search-again"), 409)


def test_the_same_leak_posted_twice_is_one_source(tx, desk):
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u, "bit_forge")
    leak = "".join(f"bit_forge sold access number {i} to buyer{i * 31}\n" for i in range(60))
    first = sent(b, p, archive({"leak.txt": leak}), "DUMP", "a.zip")
    run_jobs()
    again = sent(b, q, archive({"leak.txt": leak, "readme.txt": uuid.uuid4().hex}), "DUMP", "b.zip")
    run_jobs()
    assert read(b, first["id"])["sources_shared_with"] == read(b, again["id"])["sources_shared_with"] == 3


def test_a_zip_password_is_used_once_and_kept_nowhere(tx, desk, tmp_path):
    if not shutil.which("zip"):
        pytest.skip("needs the zip program")
    b, u, p = desk
    (tmp_path / "in.txt").write_text("bit_forge was here\n")
    subprocess.run(["zip", "-q", "-P", "example-only", "l.zip", "in.txt"], cwd=tmp_path, check=True)
    card = sent(b, p, (tmp_path / "l.zip").read_bytes(), "DUMP", "l.zip", password="example-only")
    look = "SELECT payload FROM job WHERE payload->>'item_id' = %s"
    with tx() as conn:
        before = one(conn, look, (card["id"],))["payload"]
    assert "secret" in before and "example-only" not in json.dumps(before)
    run_jobs()
    with tx() as conn:
        assert not {"secret", "kek"} & set(one(conn, look, (card["id"],))["payload"])
        assert value(conn, "SELECT count(*) FROM ledger WHERE detail::text LIKE '%%example-only%%'") == 0
    assert read(b, card["id"])["dump"]["matched"] == 1


def test_the_original_of_a_dump_goes_when_its_time_is_up(tx, desk):
    from correl8 import items
    b, u, p = desk
    card = sent(b, p, archive({"a.txt": "bit_forge\n"}), "DUMP", "d.zip")
    run_jobs()
    assert judge(b, card).status_code == 200
    with tx() as conn:
        conn.execute("UPDATE item SET retention_until = now() - interval '1 day' WHERE id = %s", (card["id"],))
    assert items.drop_dump_originals() == 0, "nobody was warned yet, so nothing goes"
    with tx() as conn:
        conn.execute("UPDATE item SET retention_warned_at = now() - interval '8 days' WHERE id = %s", (card["id"],))
    assert items.drop_dump_originals() == 1 and items.drop_dump_originals() == 0
    d = read(b, card["id"])
    assert d["dump"]["original_deleted"] and d["dump"]["matched"] == 1 and d["children"] == 1
    error(b.get(f"/items/{card['id']}/download"), 410)
    error(b.post(f"/items/{card['id']}/search-again"), 409)


# -- judging --------------------------------------------------------------------------------------------------

def test_ruling_out_a_source_drops_what_rested_on_it(tx, desk):
    b, u, p = desk
    with tx() as conn:
        a, c2, lone = make.item(conn, p, u, "SEALED"), make.item(conn, p, u), make.item(conn, p, u)
        both = make.claim(conn, p, u, a, c2, label="Role")
        make.grade(conn, u, both, "HIGH")
        make.grade(conn, u, make.claim(conn, p, u, lone, label="Language"))
    r = judge(b, c2, "RULED_OUT").json()
    assert r["lowered"] == ["Role"] and r["item"]["state"] == "RULED_OUT" and r["item"]["retention_until"]
    with tx() as conn:
        row = one(conn, "SELECT confidence, lowered_from FROM claim WHERE id = %s", (both["id"],))
    assert (row["confidence"], row["lowered_from"]) == ("MODERATE", "HIGH")
    assert judge(b, lone, "POSSIBLE").json()["lowered"] == ["Language"]
    with tx() as conn:
        assert value(conn, "SELECT confidence FROM claim WHERE label = 'Language' AND profile_id = %s", (p["id"],)) is None


def test_a_second_review_ends_with_the_support_it_relied_on(tx, desk):
    b, u, p = desk
    with tx() as conn:
        items = [make.item(conn, p, u, "SEALED"), make.item(conn, p, u), make.item(conn, p, u)]
        c = make.claim(conn, p, u, *items)
        make.grade(conn, u, c)
        claims.second_review(conn, make.user(conn, "REVIEWER"), c["id"])
    assert judge(b, items[1], "RULED_OUT").json()["lowered"] == []
    with tx() as conn:
        assert one(conn, "SELECT second_review_by FROM claim WHERE id = %s", (c["id"],))["second_review_by"] is None


def test_what_dropped_is_not_named_to_somebody_who_may_not_read_it(tx, desk):
    b, u, p = desk
    with tx() as conn:
        i = make.item(conn, p, u)
        make.grade(conn, u, make.claim(conn, p, u, i, section="IDENTITY", label="Real name"))
        low = make.user(conn, sections=())
    assert read(Browser(low), i["id"])["used_by"] == []
    assert judge(Browser(low), i, "RULED_OUT").json()["lowered"] == []


def test_judging_needs_a_reason_and_a_relevance(tx, desk):
    b, u, p = desk
    with tx() as conn:
        i, s = make.item(conn, p, u, "POSSIBLE"), make.item(conn, p, u, "SEALED")
    error(judge(b, i, relevance=None), 400)
    error(judge(b, i, reason=" "), 400)
    error(judge(b, s, "POSSIBLE"), 409)
    assert judge(b, s, "RULED_OUT").json()["item"]["state"] == "RULED_OUT"
    assert judge(b, s).json()["item"]["state"] == "SEALED", "the locked copy was there all along"


def test_sealing(tx, desk):
    b, u, p = desk
    card = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Post", "body": f"Sale {uuid.uuid4()}"}).json()
    url = f"/items/{card['id']}/seal"
    error(b.post(url, json={}), 400)
    error(b.post(url, json={"days": 30, "relevance": "HIGH", "reason": "Same key."}), 400)
    r = b.post(url, json={"relevance": "HIGH", "reason": "Same key."})
    assert r.status_code == 200 and r.json()["state"] == "SEALED" and r.json()["retention_until"] is None
    first = read(b, card["id"])["locked_until"]
    error(b.post(url, json={}), 409)
    assert b.post(url, json={"days": 800}).status_code == 200 and read(b, card["id"])["locked_until"] > first
    error(b.patch(f"/items/{card['id']}", json={"title": "Other"}), 409)
    assert b.patch(f"/items/{card['id']}", json={"pinned": True}).json()["pinned"]
    assert b.get(f"/items/{card['id']}/download").content.startswith(b"Sale")


def test_sealing_a_dump_has_to_be_meant(desk):
    b, u, p = desk
    card = sent(b, p, archive({"a.txt": f"bit_forge {uuid.uuid4()}\n"}), "DUMP", "d.zip")
    body = {"relevance": "HIGH", "reason": "Posted by them."}
    assert "other people's data" in error(b.post(f"/items/{card['id']}/seal", json=body), 409)["message"]
    assert b.post(f"/items/{card['id']}/seal", json=body | {"accept_third_party_data": True}).json()["state"] == "SEALED"
    run_jobs()
    assert read(b, card["id"])["children"] == 1, "sealing does not stop the search"


def test_a_file_that_changed_in_storage_is_refused_and_everybody_hears(tx, desk):
    b, u, p = desk
    card = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Post", "body": f"Original {uuid.uuid4()}"}).json()
    with tx() as conn:
        blob = one(conn, "SELECT b.* FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (card["id"],))
        make.user(conn, "ADMIN")
    store.client().put_object(store.bucket("possibles"), blob["object_key"], io.BytesIO(b"junk" * 10), 40)
    error(b.get(f"/items/{card['id']}/download"), 409)
    d = read(b, card["id"])
    assert d["integrity_failed"] and "ITEM_INTEGRITY_FAILED" in actions(d) and "ITEM_DOWNLOADED" not in actions(d)
    assert b.post(f"/items/{card['id']}/verify").json() == {"matches": False}
    error(judge(b, card), 409)
    error(b.post(f"/items/{card['id']}/seal", json={"relevance": "HIGH", "reason": "x"}), 409)
    with tx() as conn:
        assert value(conn, "SELECT count(DISTINCT user_id) FROM alert WHERE kind = 'INTEGRITY_FAILED' AND profile_id = %s", (p["id"],)) >= 2


# -- letting go -----------------------------------------------------------------------------------------------

def test_purging_deletes_the_bytes_and_keeps_the_record(tx, desk):
    b, u, p = desk
    gone = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Not them", "body": f"jabber: x@example.test {uuid.uuid4()}"}).json()
    with tx() as conn:
        linked, sealed = make.item(conn, p, u), make.item(conn, p, u, "SEALED")
        blob = one(conn, "SELECT b.* FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (gone["id"],))
    judge(b, sealed, "RULED_OUT")
    body = {"ids": [gone["id"], str(linked["id"]), str(sealed["id"]), str(uuid.uuid4())], "reason": "Somebody else."}
    r = b.post("/items/trash", json=body).json()
    why = {x["id"]: x["why"] for x in r["refused"]}
    assert r["trashed"] == 1 and len(why) == 3 and "linked" in why[str(linked["id"])] and "locked until" in why[str(sealed["id"])]
    error(Browser(u).stale().post("/items/purge", json=body), 403, "confirm")
    error(Browser(make_fresh(tx, u)).post("/items/purge", json=body), 403)        # an analyst deletes, and does not destroy before its time
    with tx() as conn:
        admin = make.user(conn, "ADMIN")
    b = Browser(make.master(admin))
    r = b.post("/items/purge", json=body).json()
    assert r["purged"] == 1 and len(r["refused"]) == 3
    d = read(b, gone["id"])
    assert d["purged_at"] and d["title"] == "Not them" and d["text"] == "" and d["found"] == [] and "ITEM_PURGED" in actions(d)
    assert d["sha256"] == bytes(blob["sha256"]).hex()
    error(b.get(f"/items/{gone['id']}/download"), 410)
    error(judge(b, gone), 409)


def make_fresh(tx, u):
    with tx() as conn:
        conn.execute("UPDATE session SET mfa_at = now() WHERE id = %s", (u.session_id,))
    return u


def test_keeping_a_possible_longer_needs_a_reason(tx, desk):
    b, u, p = desk
    with tx() as conn:
        i, linked = make.item(conn, p, u, "POSSIBLE"), make.item(conn, p, u)
    url = f"/items/{i['id']}/retention"
    assert b.post(url, json={"until": "2027-06-01", "reason": "Waiting for a reply."}).json()["retention_until"].startswith("2027-06-01")
    error(b.post(url, json={"until": "2027-06-01", "reason": ""}), 400)
    error(b.post(url, json={"until": "2020-06-01", "reason": "Old."}), 400)
    error(b.post(f"/items/{linked['id']}/retention", json={"until": "2027-06-01", "reason": "x"}), 409)


# -- who may see it -------------------------------------------------------------------------------------------

def test_what_is_above_a_reader_is_not_there(tx, desk):
    b, u, p = desk
    with tx() as conn:
        secret, plain = make.item(conn, p, u, classification="RED"), make.item(conn, p, u, text_body="plain words")
        closed = make.item(conn, make.profile(conn, u, visibility="RESTRICTED"), u)
        low, viewer = make.user(conn, clearance="AMBER"), make.user(conn, "VIEWER")
    low, viewer = Browser(low), Browser(viewer)
    for hidden in (secret, closed):
        for method, tail in (("GET", ""), ("GET", "/download"), ("GET", "/image"), ("GET", "/messages"), ("POST", "/verify")):
            error(low.request(method, f"/items/{hidden['id']}{tail}"), 404, "not_found")
        error(judge(low, hidden), 404)
        error(low.post(f"/items/{plain['id']}/same-source-as", json={"item_id": str(hidden["id"])}), 404)
    rows = low.get("/items", params={"profile_id": str(p["id"])}).json()
    assert [r["id"] for r in rows["rows"]] == [str(plain["id"])] and rows["total"] == 1 and rows["rows"][0]["profile"]["display_name"] == "bit_forge"
    assert low.get("/items", params={"q": "plain words", "profile_id": str(p["id"])}).json()["total"] == 1
    assert viewer.get(f"/items/{plain['id']}").status_code == 200
    error(judge(viewer, plain, "RULED_OUT"), 403)
    error(send(viewer, p, b"x"), 403)


def test_raising_a_label_raises_what_rests_on_it(tx, desk):
    b, u, p = desk
    with tx() as conn:
        i = make.item(conn, p, u)
        c = make.claim(conn, p, u, i)
    assert b.patch(f"/items/{i['id']}", json={"classification": "RED"}).json()["classification"] == "RED"
    with tx() as conn:
        assert one(conn, "SELECT classification FROM claim WHERE id = %s", (c["id"],))["classification"] == "RED"
    error(b.patch(f"/items/{i['id']}", json={"classification": "CLEAR"}), 409)
