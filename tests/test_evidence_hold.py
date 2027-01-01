"""What evidence survives: outages, half-finished work, copies of itself, our own output coming back, and readers who may not see it."""
from __future__ import annotations

import glob
import hashlib
import io
import tempfile
import threading
import time
import uuid

import make
import pytest
from api import Browser, error
from minio import Minio
from test_evidence import actions, desk, judge, read, run_jobs, send, sent
from test_sandbox import archive

from correl8 import config, items, jobs, sandbox, store
from correl8.db import Jsonb, all_rows, one, value

assert desk          # the fixture

KEY = "AB" * 32


def text(b, p, body, **more):
    r = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Post", "body": body, **more})
    assert r.status_code == 200, r.text
    return r.json()


def origin(tx, item_id):
    with tx() as conn:
        return value(conn, "SELECT origin FROM item WHERE id = %s", (item_id,))


def due_now(tx):
    with tx() as conn:
        conn.execute("UPDATE job SET not_before = now() WHERE state = 'QUEUED'")


@pytest.fixture(autouse=True)
def _jobs(tx):
    """What failed here on purpose is no failure of the next test."""
    yield
    with tx() as conn:
        conn.execute("UPDATE job SET error = NULL, state = CASE WHEN state = 'QUEUED' THEN 'FAILED' ELSE state END")


# -- storage and the reader away ------------------------------------------------------------------------------

@pytest.fixture
def storage(monkeypatch):
    """`storage.away()` gives the real server a wrong key, as after a rotation. `storage.back()` ends it."""
    real = store.client()

    class Storage:
        def away(self):
            s = config.settings()
            wrong = Minio(s.s3_endpoint, s.s3_access_key, "not-the-key", secure=False)
            monkeypatch.setattr(store, "client", lambda: wrong)

        def back(self):
            monkeypatch.setattr(store, "client", lambda: real)
    return Storage()


def test_a_fault_of_the_storage_server_is_not_tampering(tx, desk, storage):
    b, u, p = desk
    card = text(b, p, f"Intact {uuid.uuid4()}")
    storage.away()
    for r in (b.get(f"/items/{card['id']}/download"), b.post(f"/items/{card['id']}/verify")):
        assert r.status_code == 503, r.text
    storage.back()
    d = read(b, card["id"])
    assert not d["integrity_failed"] and "ITEM_INTEGRITY_FAILED" not in actions(d)
    assert b.post(f"/items/{card['id']}/verify").json() == {"matches": True}


@pytest.mark.parametrize("who", ["storage", "reader"])
def test_a_file_waits_for_what_is_away_and_is_read_then(tx, desk, storage, monkeypatch, who):
    b, u, p = desk
    card = sent(b, p, f"words nobody read yet {uuid.uuid4()}".encode())
    run = sandbox.run
    if who == "storage":
        storage.away()
    else:
        monkeypatch.setattr(sandbox, "run", lambda *a: (_ for _ in ()).throw(sandbox.Unavailable("The parser service did not answer.")))
    for _ in range(5):                            # more than the three attempts a job has
        jobs.run_all()
        due_now(tx)
    d = read(b, card["id"])
    assert d["processing"] == "PENDING" and "away" in d["processing_note"]
    storage.back()
    monkeypatch.setattr(sandbox, "run", run)
    jobs.run_all()
    d = read(b, card["id"])
    assert d["processing"] == "DONE" and "nobody read" in d["text"] and d["processing_note"] == ""


def test_the_pauses_grow_and_last_more_than_an_hour(tx, desk, storage):
    b, u, p = desk
    data = f"words {uuid.uuid4()}".encode()
    card = sent(b, p, data)
    storage.away()
    waited = []
    while True:
        jobs.run_all()
        with tx() as conn:
            job = one(conn, "SELECT state, attempts, extract(epoch FROM not_before - now()) AS left FROM job WHERE payload->>'item_id' = %s", (card["id"],))
        if job["state"] != "QUEUED":
            break
        assert job["attempts"] == 0
        waited.append(job["left"])
        due_now(tx)
    assert sum(waited) > 3600 and waited[0] < 20 and all(a <= b + 1 for a, b in zip(waited, waited[1:], strict=False))
    storage.back()
    assert read(b, card["id"])["processing"] == "FAILED"
    assert "read again" in error(send(b, p, data), 409)["message"]
    assert b.post(f"/items/{card['id']}/search-again").status_code == 202
    jobs.run_all()
    d = read(b, card["id"])
    assert d["processing"] == "DONE" and "ITEM_READ_AGAIN" in actions(d)
    error(b.post(f"/items/{card['id']}/search-again"), 409)


# -- deleting -------------------------------------------------------------------------------------------------

def there(tx, item_id) -> bool:
    with tx() as conn:
        conn.execute("SELECT set_config('correl8.trash', 'on', true)")       # what is in the trash is still stored
        b = one(conn, "SELECT b.* FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (item_id,))
    try:
        store.client().stat_object(store.bucket(b["bucket"]), b["object_key"])
        return True
    except Exception:
        return False


def test_a_purge_is_on_record_before_a_byte_is_gone(tx, desk, storage, monkeypatch):
    b, u, p = desk
    ids = [text(b, p, f"Not them {uuid.uuid4()}")["id"] for _ in range(3)]
    assert b.post("/items/trash", json={"ids": ids, "reason": "Not them."}).json()["trashed"] == 3
    with tx() as conn:
        admin = make.user(conn, "ADMIN")
    b = Browser(make.master(admin))
    enqueue = jobs.enqueue
    monkeypatch.setattr(jobs, "enqueue", lambda *a, **k: 1 / 0)          # the very last step fails
    assert b.post("/items/purge", json={"ids": ids, "reason": "Not them."}).status_code == 500
    jobs.run_all()
    store.remove_deleted()
    assert all(there(tx, i) for i in ids)
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = ANY(%s::uuid[]) AND b.deleted_at IS NOT NULL", (ids,)) == 0

    monkeypatch.setattr(jobs, "enqueue", enqueue)
    storage.away()
    assert b.post("/items/purge", json={"ids": ids, "reason": "Not them."}).json()["purged"] == 3
    jobs.run_all()
    storage.back()
    d = read(b, ids[0])
    assert d["purged_at"] and not d["integrity_failed"] and "ITEM_PURGED" in actions(d) and there(tx, ids[0])
    error(b.get(f"/items/{ids[0]}/download"), 410)
    due_now(tx)
    jobs.run_all()
    assert not any(there(tx, i) for i in ids)


def test_a_file_deleted_while_it_is_read_is_not_called_damaged(tx, desk, monkeypatch):
    b, u, p = desk
    card = text(b, p, f"On its way out {uuid.uuid4()}")
    fetch = store.fetch

    def meanwhile(blob):
        with tx() as conn:
            store.delete(conn, blob)
        store.remove_deleted()
        return fetch(blob)

    monkeypatch.setattr(store, "fetch", meanwhile)
    error(b.get(f"/items/{card['id']}/download"), 410)
    assert not read(b, card["id"])["integrity_failed"]


def test_a_download_leaves_nothing_on_disk(tx, desk, tmp_path, monkeypatch):
    b, u, p = desk
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))         # other test runs use the shared one
    data = f"plain evidence {uuid.uuid4()}".encode() * 50_000
    card = sent(b, p, data)
    before = set(glob.glob(tempfile.gettempdir() + "/c8-*"))
    for asked in (None, "bytes=99999999-", "bytes=junk", "bytes=5-2", "bytes=0-3"):
        r = b.get(f"/items/{card['id']}/download", headers={"Range": asked} if asked else {})
        assert r.status_code == 200 and r.content == data, asked
    assert set(glob.glob(tempfile.gettempdir() + "/c8-*")) - before == set()


def test_the_owner_hears_before_the_original_of_a_linked_dump_goes(tx, desk):
    b, u, p = desk
    card = sent(b, p, archive({"a.txt": "bit_forge\n"}), "DUMP", "d.zip")
    run_jobs()
    judge(b, card)
    with tx() as conn:
        conn.execute("UPDATE item SET retention_until = now() + interval '3 days' WHERE id = %s", (card["id"],))
    assert card["id"] in [r["id"] for r in b.get("/items", params={"expiring": True}).json()["rows"]]
    items.drop_dump_originals()
    with tx() as conn:
        assert "original of a dump is deleted after" in value(conn, "SELECT message FROM alert WHERE user_id = %s AND kind = 'RETENTION_DUE'", (u.id,))


# -- one source or several ------------------------------------------------------------------------------------

def test_a_short_repost_is_one_source(desk):
    b, u, p = desk
    words = "bit_forge: selling access to a network in Ohio, 5k, escrow accepted"
    first = text(b, p, words)
    for again in (words.replace(" ", "  "), words.upper() + "!", words.replace(",", "\n-")):
        assert text(b, p, again)["sources_shared_with"] >= 1, again
    assert text(b, p, words + " again")["sources_shared_with"] == 0
    assert b.post(f"/items/{first['id']}/same-source-as", json={"item_id": None}).json()["sources_shared_with"] == 0


def test_one_line_in_two_dumps_is_one_source(tx, desk):
    b, u, p = desk
    for name in "ab":
        sent(b, p, archive({"leak.txt": "bit_forge sold access number 7 to buyer 31\n", "readme.txt": uuid.uuid4().hex}), "DUMP", f"{name}.zip")
        run_jobs()
    rows = b.get("/items", params={"profile_id": str(p["id"]), "kind": "DUMP_MATCH"}).json()["rows"]
    with tx() as conn:
        groups = {r["origin_group"] for r in all_rows(conn, "SELECT origin_group FROM item WHERE profile_id = %s", (p["id"],))}
    assert len(rows) == 2 and len(groups) == 1


def test_a_dump_of_two_leaks_does_not_make_them_one(tx, desk):
    """Each match counts with the leak it is a copy of, and the two leaks stay apart."""
    b, u, p = desk
    one_, two = "The first shop was run by bit_forge in May.\n", "The second shop was run by bit_forge in June.\n"
    made = []
    for name, held in (("a", {"one.txt": one_}), ("b", {"two.txt": two}), ("c", {"one.txt": one_, "two.txt": two})):
        made.append(sent(b, p, archive(held | {"readme.txt": uuid.uuid4().hex}), "DUMP", f"{name}.zip")["id"])
        run_jobs()
    with tx() as conn:
        rows = all_rows(conn, "SELECT title, parent_id, origin_group FROM item WHERE parent_id = ANY(%s::uuid[])", (made,))
    of = {(r["title"].split("/")[-1], made.index(str(r["parent_id"]))): r["origin_group"] for r in rows}
    assert of["one.txt", 0] == of["one.txt", 2] and of["two.txt", 1] == of["two.txt", 2] and of["one.txt", 0] != of["two.txt", 1]


# -- our own output -------------------------------------------------------------------------------------------

def test_what_comes_out_of_our_own_output_is_our_own(tx, desk):
    b, u, p = desk
    pack = archive({"README.txt": f"About bit_forge {uuid.uuid4()}\n"})
    with tx() as conn:
        make.blob(conn, "reports", hashlib.sha256(pack).digest())
    card = sent(b, p, pack, "DUMP", "pack.zip")
    run_jobs()
    (child,) = b.get("/items", params={"profile_id": str(p["id"]), "kind": "DUMP_MATCH"}).json()["rows"]
    assert origin(tx, card["id"]) == origin(tx, child["id"]) == "CORREL8_EXPORT"


def test_our_own_file_inside_somebody_elses_archive_is_known(tx, desk, monkeypatch):
    b, u, p = desk
    ours = hashlib.sha256(uuid.uuid4().bytes)
    with tx() as conn:
        make.blob(conn, "reports", ours.digest())
        dump = one(conn, "SELECT i.* FROM item i WHERE id = %s", (make.item(conn, p, u, kind="DUMP")["id"],))
        row = lambda n: [{"line": n, "text": f"bit_forge {n}", "needle": "bit_forge"}]  # noqa: E731
        found = items._store_matches(conn, dump, {"listing": [{"path": "a", "sha256": ours.hexdigest()}, {"path": "b"}],
                                                  "files": {"a": row(1), "b": row(2)}})
    assert {m["path"]: m["ours"] for m in found} == {"a": True, "b": False}


def test_our_own_words_are_known_however_they_come_back(tx, desk):
    b, u, p = desk
    words = f"Typing signature compared, in this story. {uuid.uuid4()}"
    with tx() as conn:
        q = make.profile(conn, u)
        made = items.add_generated(conn, u, p["id"], title="Typing signature", body=words, origin="ANALYSIS_STYLE", derived={})
    data = b.get(f"/items/{made['id']}/download").content
    back = [sent(b, q, data)["id"], text(b, q, "Somebody else's words, in this story.")["id"]]
    assert [origin(tx, i) for i in back] == ["CORREL8_EXPORT", "EXTERNAL"]


# -- who hears what -------------------------------------------------------------------------------------------

def test_an_owner_is_not_told_what_is_in_material_above_them(tx, desk):
    b, u, p = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        q = make.profile(conn, low)
        conn.execute("INSERT INTO account (profile_id, type, value, norm, strong, created_by) VALUES (%s, 'TOX_PK', %s, %s, true, %s)",
                     (q["id"], KEY, KEY, low.id))
    told = lambda: value(conn, "SELECT count(*) FROM alert WHERE user_id = %s AND kind = 'SHARED_IDENTIFIER'", (low.id,))  # noqa: E731
    sent(b, p, f"Tox: {KEY}\n".encode(), classification="RED")
    run_jobs()
    with tx() as conn:
        assert told() == 0
    text(b, p, f"Tox: {KEY} in the open")
    with tx() as conn:
        assert told() == 1


def test_ruling_out_does_not_quote_a_closed_profile(tx, desk):
    b, u, p = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        closed = make.profile(conn, u, visibility="RESTRICTED")
        read_ = make.item(conn, p, u)
        made = make.item(conn, closed, u, kind="ANALYSIS", origin="ANALYSIS_STYLE")
        c = make.claim(conn, closed, u, made, section="ATTRIBUTION", label="Same hand as the undercover case")
        make.grade(conn, u, c, "LOW")
        row = one(conn, """INSERT INTO style_comparison (profile_id, other_id, language, words, other_words, background, score, band, reasons,
                                                         inputs, created_by)
                           VALUES (%s, %s, 'en', 5000, 5000, 9, 0.9, 'CONSISTENT', '[]', %s, %s) RETURNING id""",
                  (closed["id"], p["id"], Jsonb([str(read_["id"])]), u.id))
        conn.execute("INSERT INTO style_saved (comparison_id, item_id) VALUES (%s, %s)", (row["id"], made["id"]))
    r = judge(Browser(low), read_, "RULED_OUT")
    assert r.status_code == 200 and r.json()["lowered"] == []
    with tx() as conn:
        assert value(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],)) is None, "it dropped all the same"


def test_custody_does_not_name_what_a_reader_may_not_open(tx, desk):
    b, u, p = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        i, secret = make.item(conn, p, u), make.item(conn, p, u, classification="RED")
    assert b.post(f"/items/{i['id']}/same-source-as", json={"item_id": str(secret["id"])}).status_code == 200
    assert str(secret["id"]) in str(read(b, i["id"])["custody"]) and str(secret["id"]) not in str(read(Browser(low), i["id"]))


# -- what the ledger says -------------------------------------------------------------------------------------

def test_a_change_to_an_item_says_what_was_there(tx, desk):
    b, u, p = desk
    card = text(b, p, f"A post {uuid.uuid4()}", occurred_at="2026-03-01T10:00:00Z")
    b.patch(f"/items/{card['id']}", json={"title": "Another name", "occurred_at": "2024-01-01T00:00:00Z", "written_by_subject": True,
                                          "description": "Found by hand."})
    with tx() as conn:
        d = value(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'ITEM_CHANGED'", (card["id"],))
    assert d["was"] | d["now"] and d["was"]["title"] == "Post" and d["now"]["title"] == "Another name"
    assert d["was"]["occurred_at"].startswith("2026-03-01") and d["now"]["written_by_subject"] is True
    assert "Found by hand" not in str(d) and d["now"]["description"] == hashlib.sha256(b"Found by hand.").hexdigest()


def test_listing_evidence_is_one_row_each_time(tx, desk):
    b, u, p = desk
    for _ in range(3):
        text(b, p, f"secret words {uuid.uuid4()}")
    rows = lambda: all_rows(conn, "SELECT detail, profile_id FROM ledger WHERE actor_id = %s AND action = 'EVIDENCE_SEARCHED'", (u.id,))  # noqa: E731
    assert b.get("/items", params={"q": "nothing has these words"}).json()["total"] == 0
    with tx() as conn:
        assert rows() == []
    assert b.get("/items", params={"q": "secret words", "profile_id": str(p["id"]), "limit": 2}).json()["total"] == 3
    with tx() as conn:
        (row,) = rows()
    # Where from, which session and the words searched for are on every such row now; what it found is unchanged.
    assert {k: row["detail"][k] for k in ("shown", "total", "q")} == {"shown": 2, "total": 3, "q": "secret words"} and row["profile_id"] == p["id"]


def test_an_item_that_moved_while_somebody_waited_is_not_changed_through_its_old_profile(tx, desk):
    b, u, p = desk
    with tx() as conn:
        i, q = make.item(conn, p, u), make.profile(conn, u)
    answers = []
    t = threading.Thread(target=lambda: answers.append(b.patch(f"/items/{i['id']}", json={"title": "Changed"})))
    with tx() as conn:
        conn.execute("SELECT 1 FROM profile WHERE id = %s FOR NO KEY UPDATE", (p["id"],))
        t.start()
        time.sleep(0.5)
        conn.execute("UPDATE item SET profile_id = %s WHERE id = %s", (q["id"], i["id"]))
    t.join()
    assert "moved" in error(answers[0], 409)["message"]


def test_a_date_no_calendar_holds_is_refused_in_words(desk):
    b, u, p = desk
    error(b.post(f"/profiles/{p['id']}/items/text", json={"title": "x", "body": "y", "occurred_at": "0001-01-01T00:00:00+14:00"}), 400, "invalid")


def test_bytes_that_changed_still_count_as_damage(tx, desk):
    b, u, p = desk
    card = text(b, p, f"Original {uuid.uuid4()}")
    with tx() as conn:
        key = value(conn, "SELECT b.object_key FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (card["id"],))
    store.client().put_object(store.bucket("possibles"), key, io.BytesIO(b"junk" * 10), 40)
    assert b.post(f"/items/{card['id']}/verify").json() == {"matches": False} and read(b, card["id"])["integrity_failed"]
