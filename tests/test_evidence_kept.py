"""Evidence that is kept: what is rested on cannot go, deleting is a trash with a way back, the clock warns first, a dead reader
is noticed, a lost file can be put back, and what a reading could not do is said."""
from __future__ import annotations

import datetime as dt
import uuid

import make
import psycopg
import pytest
from api import Browser, browser, error
from test_evidence import actions, judge, read, run_jobs, send, sent
from test_gates_versions import account, start, stored, submit
from test_reports_exports import order
from test_sandbox import archive, locked_zip

from correl8 import claims, items, jobs, policy, store, upkeep
from correl8.db import all_rows, one, value


@pytest.fixture
def desk(tx):
    """An analyst with a profile named bit_forge, and files accepted."""
    with tx() as conn:
        u = make.user(conn)
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'In place', %s)", (key, u.id))
        p = make.profile(conn, u, "bit_forge")
    return Browser(u), u, p


def text(b, p, body=None, **more):
    r = b.post(f"/profiles/{p['id']}/items/text", json={"body": body or f"Selling access, in this story. {uuid.uuid4()}", **more})
    assert r.status_code == 200, r.text
    return r.json()


def trash(b, *ids, status=200):
    r = b.post("/items/trash", json={"ids": [str(i) for i in ids], "reason": "Not about this actor."})
    assert r.status_code == status, r.text
    return r.json()


def admin(tx, role="ADMIN") -> Browser:
    with tx() as conn:
        u = make.user(conn, role)
    return Browser(make.master(u) if role == "ADMIN" else u)


def seen(conn, sql, params=()):
    """As the trash functions see it."""
    conn.execute("SELECT set_config('correl8.trash', 'on', true)")
    return one(conn, sql, params)


# -- the trash ------------------------------------------------------------------------------------------------

def test_deleting_puts_an_item_out_of_sight_everywhere_and_restoring_brings_it_back_as_it_was(tx, desk):
    b, u, p = desk
    card = text(b, p, "A post by somebody else, with the handle zz__unrelated and the address keep@example.test.", title="Unrelated post zz__marker")
    stays = text(b, p, title="Kept post")
    before = read(b, card["id"])
    home = b.get("/home").json()["possibles"]["total"]

    r = trash(b, card["id"])
    assert r["trashed"] == 1 and r["refused"] == [] and r["purge_after"]
    error(b.get(f"/items/{card['id']}"), 404)
    error(b.get(f"/items/{card['id']}/download"), 404)
    error(judge(b, card), 404)
    page = b.get(f"/profiles/{p['id']}").json()
    assert [i["id"] for i in page["items"]] == [stays["id"]] and page["profile"]["possibles"] == 1
    for query in ({}, {"profile_id": p["id"]}, {"q": "zz__marker"}, {"state": "POSSIBLE"}, {"mine": True}, {"expiring": True}):
        assert card["id"] not in [i["id"] for i in b.get("/items", params=query).json()["rows"]], query
    found = b.get("/search", params={"q": "zz__marker"}).json()
    assert card["id"] not in str(found) and b.get("/home").json()["possibles"]["total"] == home - 1
    assert "zz__marker" not in b.get(f"/profiles/{p['id']}/export.csv", params={"table": "evidence"}).text
    assert "zz__marker" not in b.get(f"/profiles/{p['id']}/disclosure.csv").text
    assert card["id"] not in str(b.get(f"/profiles/{p['id']}/timeline").json())
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM item WHERE id = %s", (card["id"],)) == 0, "the database leaves it out, whoever asks"
        assert value(conn, "SELECT count(*) FROM labelled WHERE id = %s", (card["id"],)) == 0
        kept = seen(conn, "SELECT b.deleted_at, i.text_body FROM item i JOIN blob b ON b.id = i.blob_id WHERE i.id = %s", (card["id"],))
        assert kept["deleted_at"] is None and "zz__unrelated" in kept["text_body"], "its file and what was read from it are untouched"

    listed = b.get("/items/trash", params={"profile_id": p["id"]}).json()
    (row,) = listed["rows"]
    assert row["id"] == card["id"] and row["trashed_by"]["id"] == str(u.id) and row["trash_reason"] == "Not about this actor."
    assert listed["total"] == 1 and listed["days"] == 30 and listed["can_purge_now"] is False
    assert dt.datetime.fromisoformat(row["purge_after"]) - dt.datetime.now(dt.UTC) > dt.timedelta(days=29, hours=23)
    assert "in its trash" in error(b.post(f"/profiles/{p['id']}/items/text", json={"body": before["text"], "title": "Again"}), 409)["message"]

    r = b.post("/items/restore", json={"ids": [card["id"]]}).json()
    assert r == {"restored": 1, "refused": []}
    after = read(b, card["id"])
    same = lambda d: {k: v for k, v in d.items() if not k.startswith("custody")}  # noqa: E731
    assert same(after) == same(before)
    assert [r["action"] for r in after["custody"] if r["action"] in ("ITEM_TRASHED", "ITEM_RESTORED")] == ["ITEM_RESTORED", "ITEM_TRASHED"]
    assert b.get("/items/trash", params={"profile_id": p["id"]}).json()["rows"] == [] and b.get(f"/profiles/{p['id']}").json()["profile"]["possibles"] == 2
    assert "It is not in the trash" in b.post("/items/restore", json={"ids": [card["id"]]}).json()["refused"][0]["why"]


def test_the_trash_is_for_those_who_could_open_the_item_and_deleting_is_for_those_who_may_write(tx, desk):
    b, u, p = desk
    secret = text(b, p, title="Strictly held")
    assert b.patch(f"/items/{secret['id']}", json={"classification": "RED"}).status_code == 200
    plain = text(b, p, title="Plainly held")
    viewer, low = browser("VIEWER"), browser(clearance="AMBER")
    error(viewer.post("/items/trash", json={"ids": [plain["id"]], "reason": "No."}), 403)
    assert "does not exist" in trash(low, secret["id"])["refused"][0]["why"], "what a reader may not open is absent, in the refusal too"
    assert trash(b, secret["id"], plain["id"])["trashed"] == 2
    here = {"profile_id": p["id"]}
    assert [r["title"] for r in low.get("/items/trash", params=here).json()["rows"]] == ["Plainly held"]
    assert {r["title"] for r in viewer.get("/items/trash", params=here).json()["rows"]} == {"Plainly held", "Strictly held"}
    error(viewer.post("/items/restore", json={"ids": [plain["id"]]}), 403)
    assert low.post("/items/restore", json={"ids": [secret["id"]]}).json()["restored"] == 0
    error(b.post("/items/trash", json={"ids": [plain["id"]], "reason": "  "}), 400)


def test_what_a_report_a_version_or_a_claim_rests_on_cannot_be_deleted_by_anybody(tx):
    u, p, c = start(tx)
    b = Browser(u)
    with tx() as conn:
        linked = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'LINKED'", (p["id"],))
        lone = stored(conn, p, u, b"another thread " + uuid.uuid4().bytes, title="Named under a claim")
        claims.attach(conn, u, c["id"], lone["id"], "SUPPORTS")
    v = submit(u, p)
    report = order(u, v)
    b = Browser(u)                               # each Browser of a person signs them in anew
    assert judge(b, linked, "RULED_OUT").status_code == 200 and judge(b, lone, "RULED_OUT").status_code == 200
    (row,) = b.get(f"/reports?profile_id={p['id']}&superseded=true").json()["rows"]
    assert row["id"] == report["id"] and row["superseded_reason"] == "An exhibit this version cites was ruled out."

    why = {x["id"]: x["why"] for x in trash(b, linked["id"], lone["id"])["refused"]}
    assert "Actor profile of version 1 cites it" in why[str(linked["id"])] and "A finished report is permanent" in why[str(linked["id"])]
    assert why[str(linked["id"])].count("permanent") == 1, "said once, however many reports cite it"
    assert "Version 1 of this profile cites it" in why[str(lone["id"])]
    boss = admin(tx)
    assert trash(boss, linked["id"])["trashed"] == 0, "an administrator cannot either"
    assert boss.post("/items/purge", json={"ids": [str(linked["id"])], "reason": "Must go."}).json()["purged"] == 0
    for change in ("trashed_at = now(), trashed_by = created_by, trash_reason = 'x', purge_after = now()", "purged_at = now()"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="a finished report cites this item"), tx() as conn:
            conn.execute(f"UPDATE item SET {change} WHERE id = %s", (linked["id"],))
    assert read(b, linked["id"])["purged_at"] is None and b.get(f"/items/{linked['id']}/download").status_code == 200


def test_what_is_named_under_a_claim_an_event_or_an_identifier_is_held_until_it_is_taken_off(tx, desk):
    b, u, p = desk
    with tx() as conn:
        under, free = make.item(conn, p, u, "POSSIBLE", title="Under a claim"), make.item(conn, p, u, "RULED_OUT", title="Nothing rests on it")
        c = make.claim(conn, p, u, under, label="Language")
        source = make.item(conn, p, u, "POSSIBLE", title="Where the handle was read")
        account(conn, p, u, norm="999999999999104", item_id=source["id"])
        picture = make.item(conn, p, u, "POSSIBLE", title="The face of the page", kind="IMAGE")
        conn.execute("UPDATE profile SET avatar_item_id = %s WHERE id = %s", (picture["id"], p["id"]))
    r = trash(b, under["id"], free["id"], source["id"], picture["id"])
    why = {x["id"]: x["why"] for x in r["refused"]}
    assert r["trashed"] == 1 and "The claim “Language” lists it" in why[str(under["id"])]
    assert "The identifier “999999999999104” was read from it" in why[str(source["id"])]
    assert "It is the profile's picture" in why[str(picture["id"])]
    with tx() as conn:
        claims.detach(conn, u, c["id"], under["id"])
    assert trash(b, under["id"])["trashed"] == 1


def test_the_daily_job_purges_the_trash_after_its_days_and_a_day_after_saying_so(tx, desk):
    b, u, p = desk
    other = admin(tx, "ANALYST")
    card = text(other, p, title="Deleted by a colleague")
    trash(other, card["id"])
    with tx() as conn:
        blob = seen(conn, "SELECT blob_id FROM item WHERE id = %s", (card["id"],))["blob_id"]
    assert items.purge_trash() == 0
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'TRASH_PURGE'") == 0, "29 days to go"
        conn.execute("SELECT set_config('correl8.trash', 'on', true)")
        conn.execute("UPDATE item SET purge_after = now() - interval '1 minute' WHERE id = %s", (card["id"],))
    assert items.purge_trash() == 0, "a worker that was away purges nothing on its first day back"
    with tx() as conn:
        told = all_rows(conn, "SELECT user_id, message FROM alert WHERE kind = 'TRASH_PURGE' AND profile_id = %s", (p["id"],))
        assert {t["user_id"] for t in told} == {u.id, other.user.id} and "Deleted by a colleague" not in told[0]["message"]
        assert value(conn, "SELECT deleted_at FROM blob WHERE id = %s", (blob,)) is None
        conn.execute("SELECT set_config('correl8.trash', 'on', true)")
        conn.execute("UPDATE item SET trash_warned_at = now() - interval '21 hours', trashed_at = now() - interval '30 days 1 hour' WHERE id = %s", (card["id"],))
    assert items.purge_trash() == 1 and items.purge_trash() == 0
    d = read(b, card["id"])
    assert d["purged_at"] and d["title"] == "Deleted by a colleague" and d["text"] == "", "the title, the hash and the history stay"
    error(b.get(f"/items/{card['id']}/download"), 410)
    with tx() as conn:
        row = one(conn, "SELECT actor_name, detail FROM ledger WHERE object_id = %s AND action = 'ITEM_PURGED'", (card["id"],))
        assert row["actor_name"] == "system" and row["detail"]["cause"] == "30 days in the trash" and row["detail"]["reason"] == "Not about this actor."
        assert row["detail"]["deleted_by"] == other.user.name and value(conn, "SELECT removed_at FROM blob WHERE id = %s", (blob,))
    assert b.get("/items/trash", params={"profile_id": p["id"]}).json()["rows"] == []


def test_purging_now_is_for_an_administrator_with_a_fresh_code_and_only_from_the_trash(tx, desk):
    b, u, p = desk
    card, kept = text(b, p, title="Must not be kept"), text(b, p, title="Still in use")
    trash(b, card["id"])
    body = {"ids": [card["id"], kept["id"]], "reason": "Prohibited content."}
    assert "Only the master administrator" in error(b.post("/items/purge", json=body), 403)["message"]
    boss = admin(tx)
    assert boss.get("/items/trash").json()["can_purge_now"] is True
    error(boss.stale().post("/items/purge", json=body), 403, "confirm")
    with tx() as conn:
        conn.execute("UPDATE session SET mfa_at = now() WHERE id = %s", (boss.user.session_id,))
    r = boss.post("/items/purge", json=body).json()
    assert r["purged"] == 1 and "It is not in the trash" in r["refused"][0]["why"]
    d = read(b, card["id"])
    assert d["purged_at"] and "ITEM_PURGED" in actions(d)
    assert "by a person or after its time in the trash" in error(b.get(f"/items/{card['id']}/download"), 410)["message"]


def test_the_days_in_the_trash_are_in_the_policy_and_an_older_edition_means_thirty(tx):
    words = policy.default_text()
    assert policy.parse(words)["retention"]["trash_days"] == 30
    older = words.replace("trash_days = 30", "# no trash yet")
    assert "trash_days" not in policy.parse(older)["retention"]
    for bad in ("0", "3651", '"soon"', "true"):
        with pytest.raises(Exception, match="not loaded"):
            policy.parse(words.replace("trash_days = 30", f"trash_days = {bad}"))
    with tx() as conn:
        assert items.trash_days(conn) in (30, policy.parse(upkeep.policy_text(conn, policy.current(conn)))["retention"].get("trash_days", 30))


# -- the clock on a dump's original ---------------------------------------------------------------------------

def due(tx, item, **columns):
    columns = {"retention_until": dt.datetime.now(dt.UTC) - dt.timedelta(days=1)} | columns
    with tx() as conn:
        conn.execute(f"UPDATE item SET {', '.join(f'{k} = %s' for k in columns)} WHERE id = %s", (*columns.values(), item["id"]))


def dump(b, p, handle="bit_forge"):
    card = sent(b, p, archive({"members.txt": f"{handle}\nsomebody_else\n", "salt.txt": uuid.uuid4().hex}), "DUMP", "members-leak.zip")
    run_jobs()
    return card


def original_gone(tx, item) -> bool:
    with tx() as conn:
        return value(conn, "SELECT b.deleted_at FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (item["id"],)) is not None


def test_the_clock_never_takes_what_a_claim_rests_on_and_says_so_once(tx, desk):
    b, u, p = desk
    boss = admin(tx)
    card = dump(b, p)
    assert judge(b, card).status_code == 200
    with tx() as conn:
        c = make.claim(conn, p, u, card, label="Membership")
        make.grade(conn, u, c, "LOW")
    due(tx, card, retention_warned_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=30))
    assert items.drop_dump_originals() == 0 and items.drop_dump_originals() == 0
    assert not original_gone(tx, card) and b.get(f"/items/{card['id']}/download").status_code == 200
    with tx() as conn:
        for who in (u.id, boss.user.id):
            told = all_rows(conn, "SELECT message FROM alert WHERE user_id = %s AND kind = 'RETENTION_HELD'", (who,))
            assert len(told) == 1 and "is kept, because" in told[0]["message"] and "members-leak" not in told[0]["message"]
        conn.execute("UPDATE alert SET read_at = now() WHERE kind = 'RETENTION_HELD'")
    items.drop_dump_originals()
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE user_id = %s AND kind = 'RETENTION_HELD'", (u.id,)) == 1, "not every morning"


def test_the_clock_warns_the_owner_and_the_administrators_a_week_before_it_deletes(tx, desk):
    b, u, p = desk
    boss = admin(tx)
    card = dump(b, p)
    due(tx, card)
    assert items.drop_dump_originals() == 0 and not original_gone(tx, card), "after an outage the first run warns and deletes nothing"
    with tx() as conn:
        for who in (u.id, boss.user.id):
            assert "deleted after" in value(conn, "SELECT message FROM alert WHERE user_id = %s AND kind = 'RETENTION_DUE' AND message LIKE %s",
                                            (who, "%original of%"))
        assert value(conn, "SELECT retention_warned_at FROM item WHERE id = %s", (card["id"],)) is not None
    due(tx, card, retention_warned_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=6))
    assert items.drop_dump_originals() == 0, "six days are not a week"

    later = (dt.datetime.now(dt.UTC) + dt.timedelta(days=40)).isoformat()
    assert b.post(f"/items/{card['id']}/retention", json={"until": later, "reason": "The trial is in March."}).status_code == 200
    with tx() as conn:
        assert value(conn, "SELECT retention_warned_at FROM item WHERE id = %s", (card["id"],)) is None, "a new date is warned of anew"
    due(tx, card, retention_warned_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=8))
    assert items.drop_dump_originals() == 1 and original_gone(tx, card)
    d = read(b, card["id"])
    assert d["original_deleted"] and d["dump"]["original_deleted"] and d["children"] == 1
    (listed,) = [i for i in b.get(f"/profiles/{p['id']}").json()["items"] if i["id"] == card["id"]]
    assert listed["original_deleted"], "the list says so, not only the opened item"
    assert "no file left to keep longer" in error(b.post(f"/items/{card['id']}/retention", json={"until": later, "reason": "Too late."}), 409)["message"]
    assert "nothing left to seal" in error(b.post(f"/items/{card['id']}/seal", json={"relevance": "HIGH", "reason": "x", "accept_third_party_data": True}), 409)["message"]
    assert "when its time was up" in error(b.get(f"/items/{card['id']}/download"), 410)["message"]
    assert card["id"] not in [i["id"] for i in b.get("/items", params={"expiring": True}).json()["rows"]]


def test_a_claim_says_when_the_original_it_names_is_gone(tx, desk):
    b, u, p = desk
    card = dump(b, p)
    assert judge(b, card).status_code == 200
    due(tx, card, retention_warned_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=8))
    assert items.drop_dump_originals() == 1
    with tx() as conn:                           # as in a database from before: a claim on a dump whose original went
        make.claim(conn, p, u, card, label="Membership")
    (claim,) = [c for c in b.get(f"/profiles/{p['id']}").json()["claims"] if c["label"] == "Membership"]
    assert [i["original_deleted"] for i in claim["items"]] == [True]


# -- a reader that died ---------------------------------------------------------------------------------------

def test_a_job_whose_worker_died_is_taken_again_at_once_and_the_item_says_so(tx, desk, monkeypatch):
    b, u, p = desk
    run_jobs()
    card = sent(b, p, b"The handle bit_forge was seen here. " + uuid.uuid4().bytes.hex().encode(), "FILE", "seen.txt")
    with tx() as conn:                           # taken by a worker that is no more: marked as running, and nobody holds its lock
        job = one(conn, """UPDATE job SET state = 'RUNNING', started_at = now(), attempts = 1
                            WHERE kind = 'read_item' AND payload->>'item_id' = %s RETURNING id""", (card["id"],))
        stamp = value(conn, "SELECT clock_timestamp()")
    assert b.get(f"/items/{card['id']}/processing").json() == {"processing": "PENDING", "processing_note": items.READER_GONE}
    assert read(b, card["id"])["processing_note"] == items.READER_GONE, "the page that waits says that nothing reads"
    taken = []
    with monkeypatch.context() as m:             # a worker whose reader only notes what it was given, so the item can be looked at
        m.setitem(jobs._handlers, "read_item", (taken.append, None))
        assert jobs.run_one(), "the next worker takes it on its first look, not thirty minutes later"
    assert [t["item_id"] for t in taken] == [card["id"]]
    with tx() as conn:
        assert "reader stopped" in value(conn, "SELECT derived->>'note' FROM item WHERE id = %s", (card["id"],))
        assert value(conn, "SELECT finished_at - %s < interval '1 minute' FROM job WHERE id = %s", (stamp, job["id"]))
    assert b.post(f"/items/{card['id']}/search-again").status_code == 202, "nothing reads it now, so a person may ask"
    run_jobs()
    d = read(b, card["id"])
    assert d["processing"] == "DONE" and "bit_forge" in d["text"] and d["processing_note"] == ""


def test_a_job_that_a_living_worker_holds_is_left_alone(tx, desk, connect):
    from correl8 import config
    b, u, p = desk
    card = sent(b, p, b"Words. " + uuid.uuid4().bytes.hex().encode(), "FILE", "held.txt")
    with connect(config.settings().database_url, autocommit=True) as worker:
        job = worker.execute(f"""UPDATE job SET state = 'RUNNING', started_at = now(), attempts = 1 WHERE kind = 'read_item'
                                  AND payload->>'item_id' = %s RETURNING id, pg_advisory_lock({jobs._HELD}) IS NOT NULL AS held""", (card["id"],)).fetchone()
        mine = lambda moved: [j["state"] for j in moved if j["payload"]["item_id"] == card["id"]]  # noqa: E731
        assert mine(jobs._recover(jobs._holder())) == []
        assert b.get(f"/items/{card['id']}/processing").json()["processing_note"] == "", "a worker holds it: it is being read"
        assert "being read now" in error(b.post(f"/items/{card['id']}/search-again"), 409)["message"]
        with tx() as conn:
            assert value(conn, "SELECT state FROM job WHERE id = %s", (job["id"],)) == "RUNNING"
    assert mine(jobs._recover(jobs._holder())) == ["QUEUED"], "the connection closed, as when a worker is killed"
    run_jobs()
    assert read(b, card["id"])["processing"] == "DONE"


def test_a_reading_that_has_no_reader_can_be_asked_for_again_and_health_says_how_long_it_ran(tx, desk):
    b, u, p = desk
    card = sent(b, p, b"Words to read. " + uuid.uuid4().bytes.hex().encode(), "FILE", "stalled.txt")
    with tx() as conn:
        conn.execute("""UPDATE job SET state = 'RUNNING', started_at = now() - interval '11 minutes', attempts = 1
                         WHERE kind = 'read_item' AND payload->>'item_id' = %s""", (card["id"],))
        ok, said = upkeep._worker(conn)
        assert not ok and "1 job has been running for more than ten minutes" in said
    assert b.post(f"/items/{card['id']}/search-again").status_code == 202
    run_jobs()
    assert read(b, card["id"])["processing"] == "DONE"


# -- what a reading could not do ------------------------------------------------------------------------------

def test_a_damaged_archive_is_not_a_search_that_found_nothing(desk, tmp_path):
    b, u, p = desk
    whole = archive({"members.txt": "bit_forge\n" * 400, "more.txt": uuid.uuid4().hex * 200})
    cut = sent(b, p, whole[:len(whole) // 2], "DUMP", "cut.zip")
    run_jobs()
    d = read(b, cut["id"])
    assert d["processing"] == "FAILED" and "damaged and could not be opened, so nothing in it was searched" in d["processing_note"]
    assert "matched" not in d["processing_note"] and "ITEM_READ_FAILED" in actions(d)
    assert b.post(f"/items/{cut['id']}/search-again").status_code == 202, "what was not read can be asked for again"

    locked = sent(b, p, locked_zip(tmp_path), "DUMP", "locked.zip")
    run_jobs()
    d = read(b, locked["id"])
    assert d["processing"] == "FAILED" and "locked with a password, so nothing was searched" in d["processing_note"]


def test_a_dump_says_how_many_of_its_files_could_not_be_read(desk):
    b, u, p = desk
    inner = archive({"x.txt": "bit_forge\n" * 300, "y.txt": uuid.uuid4().hex * 300})
    card = sent(b, p, archive({"list.txt": f"nobody_here {uuid.uuid4()}\n", "broken.zip": inner[:len(inner) // 2]}), "DUMP", "mixed.zip")
    run_jobs()
    d = read(b, card["id"])
    assert d["processing"] == "DONE" and "1 of 2 files inside could not be read" in d["processing_note"]
    assert "Nothing in what was read matched this profile" in d["processing_note"]


def test_a_link_says_that_the_page_itself_was_not_kept(tx, desk):
    b, u, p = desk
    r = b.post(f"/profiles/{p['id']}/items/link", json={"url": f"https://forum.example.test/thread/{uuid.uuid4().hex}", "note": "The sale."})
    assert r.status_code == 200 and r.json()["processing_note"] == items.NOT_CAPTURED
    assert read(b, r.json()["id"])["processing_note"] == "Only the address and the time were recorded. The page itself was not captured."


def test_the_name_a_file_came_under_is_kept_as_it_was(tx, desk):
    b, u, p = desk
    raw = "../../etc/pass\u202ewd \x07.txt"
    card = sent(b, p, b"root:x:0:0 " + uuid.uuid4().bytes.hex().encode(), "FILE", raw)
    d = read(b, card["id"])
    assert "/" not in d["filename"] and d["filename"].isprintable() and d["filename"].startswith("pass")
    assert d["name_received"].startswith("../../etc/pass\\u202ewd ") and d["name_received"].isprintable(), "as it came, with the hidden character written out"
    with tx() as conn:
        detail = value(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'ITEM_ADDED'", (card["id"],))
    assert detail["name_received"] == d["name_received"] and detail["blake3"] == d["blake3"], "in the chain, where nobody can edit it"
    plain = sent(b, p, b"plain " + uuid.uuid4().bytes.hex().encode(), "FILE", "plain.txt")
    assert read(b, plain["id"])["name_received"] is None, "said only where it differs"
    assert len(items.as_received("x" * 900)) == 500


def test_an_empty_file_is_taken_in_only_when_the_sender_says_it_is_empty(tx, desk):
    b, u, p = desk
    e = error(send(b, p, b"", "FILE", "empty.log"), 400, "empty_file")
    assert "This file is empty" in e["message"]
    card = sent(b, p, b"", "FILE", "empty.log", allow_empty="true")
    run_jobs()
    d = read(b, card["id"])
    assert d["size"] == 0 and d["sha256"] == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    got = b.get(f"/items/{card['id']}/download")
    assert got.status_code == 200 and got.content == b"" and d["processing"] == "DONE"


def test_an_intake_receipt_holds_the_hashes_and_the_ledger_row(tx, desk):
    b, u, p = desk
    card = sent(b, p, b"handed over at the counter " + uuid.uuid4().bytes.hex().encode(), "FILE", "seized phone/notes.txt", exhibit_ref="JB/7")
    d = read(b, card["id"])
    with tx() as conn:
        row = one(conn, "SELECT seq, hash FROM ledger WHERE object_id = %s AND action = 'ITEM_ADDED'", (card["id"],))
    for part in ("Correl8 intake receipt", "Exhibit reference: JB/7", "Name as received: seized phone/notes.txt", f"Size: {d['size']} bytes",
                 f"SHA-256: {d['sha256']}", f"BLAKE3: {d['blake3']}", f"by {u.name}", f"Ledger row: {row['seq']}", f"Row hash: {bytes(row['hash']).hex()}"):
        assert part in d["receipt"], part


# -- putting a lost file back ---------------------------------------------------------------------------------

def lose(tx, item):
    with tx() as conn:
        blob = one(conn, "SELECT b.* FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (item["id"],))
    store.client().remove_object(store.bucket(blob["bucket"]), blob["object_key"])


def test_a_lost_file_is_put_back_from_a_copy_with_the_hashes_on_record(tx, desk):
    b, u, p = desk
    data = b"notes taken at the time " + uuid.uuid4().bytes.hex().encode()
    card = sent(b, p, data, "FILE", "notes.txt")
    run_jobs()
    boss = admin(tx)
    give = lambda who, content: who.post(f"/items/{card['id']}/repair", files={"file": ("copy.txt", content, "text/plain")})  # noqa: E731
    assert "nothing to put back" in error(give(boss, data), 409)["message"]
    lose(tx, card)
    assert b.post(f"/items/{card['id']}/verify").json() == {"matches": False}
    assert "an administrator can put this copy back" in error(send(b, p, data), 409)["message"]
    error(give(browser(), data), 403)
    assert "That is not the file that was taken in" in error(give(boss, data + b"!"), 409)["message"]
    error(give(boss.stale(), data), 403, "confirm")
    with tx() as conn:
        conn.execute("UPDATE session SET mfa_at = now() WHERE id = %s", (boss.user.session_id,))
        before = one(conn, "SELECT b.* FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (card["id"],))
    fixed = give(boss, data)
    assert fixed.status_code == 200 and fixed.json()["integrity_failed"] is False
    assert b.get(f"/items/{card['id']}/download").content == data and b.post(f"/items/{card['id']}/verify").json() == {"matches": True}
    with tx() as conn:
        assert one(conn, "SELECT * FROM blob WHERE id = %s", (before["id"],)) == before, "no record of the file changed"
        row = one(conn, "SELECT actor_name, detail FROM ledger WHERE object_id = %s AND action = 'ITEM_FILE_RESTORED'", (card["id"],))
        assert row["actor_name"] == boss.user.name and row["detail"]["size"] == len(data)


def test_every_file_is_checked_on_request_and_the_day_it_was_done_is_on_record(tx, desk):
    b, u, p = desk
    good = sent(b, p, b"kept " + uuid.uuid4().bytes.hex().encode(), "FILE", "kept.txt")
    lost = sent(b, p, b"lost " + uuid.uuid4().bytes.hex().encode(), "FILE", "lost.txt")
    binned = text(b, p, title="In the trash, and still stored")
    run_jobs()
    trash(b, binned["id"])
    lose(tx, lost)
    error(b.get("/evidence/check"), 403)
    boss = admin(tx)
    error(boss.stale().post("/evidence/check"), 403, "confirm")
    with tx() as conn:
        conn.execute("UPDATE session SET mfa_at = now() WHERE id = %s", (boss.user.session_id,))
    asked = boss.post("/evidence/check")
    assert asked.status_code == 202 and asked.json()["running"] is True
    error(boss.post("/evidence/check"), 409)
    jobs.run_all()
    last = boss.get("/evidence/check").json()
    assert last["running"] is False and last["last"]["by"] == boss.user.name and last["last"]["failed"] >= 1
    assert last["last"]["files"] == last["last"]["matched"] + last["last"]["failed"] + last["last"]["unreachable"]
    with tx() as conn:
        detail = value(conn, "SELECT detail FROM ledger WHERE action = 'EVIDENCE_VERIFIED_ALL' ORDER BY seq DESC LIMIT 1")
        ids = {f["id"] for f in detail["failed_files"]}
        assert str(lost["id"]) in ids and str(good["id"]) not in ids and str(binned["id"]) not in ids
    assert read(b, lost["id"])["integrity_failed"] and not read(b, good["id"])["integrity_failed"]


def test_the_command_checks_every_file_and_fails_when_one_does_not_match(tx, desk, capsys):
    from correl8 import cli
    b, u, p = desk
    lost = sent(b, p, b"lost to the command " + uuid.uuid4().bytes.hex().encode(), "FILE", "lost-too.txt")
    run_jobs()
    lose(tx, lost)
    assert cli.main(["evidence", "verify", "--all"]) == 1
    said = capsys.readouterr()
    assert "stored files match the hash taken when they arrived" in said.out and f"does not match: item {lost['id']}" in said.err
    with tx() as conn:
        assert value(conn, "SELECT actor_name FROM ledger WHERE action = 'EVIDENCE_VERIFIED_ALL' ORDER BY seq DESC LIMIT 1") == "command line"


def test_the_daily_job_purges_the_trash_among_its_steps(monkeypatch):
    done = []
    monkeypatch.setattr(items, "purge_trash", lambda: done.append("trash"))
    upkeep._trash()
    assert done == ["trash"] and "_trash" in upkeep.daily.__code__.co_names


# -- sealing what a version cites -----------------------------------------------------------------------------

def test_what_a_version_cites_is_sealed_in_one_step_and_a_dump_keeps_its_confirmation(tx):
    u, p, c = start(tx)
    with tx() as conn:
        claims.attach(conn, u, c["id"], stored(conn, p, u, b"rows of strangers " + uuid.uuid4().bytes, kind="DUMP", title="A dump under the claim")["id"], "SUPPORTS")
        aside = stored(conn, p, u, b"not cited " + uuid.uuid4().bytes, title="Linked, and cited by nothing")
    v = submit(u, p)
    r = Browser(u).post(f"/versions/{v['id']}/seal-cited")
    assert r.status_code == 200, r.text
    done = r.json()
    assert done["sealed"] == 1 and done["remaining"] == 0 and [x["title"] for x in done["left"]] == ["A dump under the claim"]
    assert "other people's data" in done["left"][0]["why"]
    with tx() as conn:
        states = {r["title"]: r["state"] for r in all_rows(conn, "SELECT title, state FROM item WHERE profile_id = %s", (p["id"],))}
    assert states[aside["title"]] == "LINKED" and sorted(states.values()).count("SEALED") == 2
    assert Browser(u).post(f"/versions/{v['id']}/seal-cited").json()["sealed"] == 0
    order(u, v)                                  # sealing what it cites takes nothing from the version
    error(browser("VIEWER").post(f"/versions/{v['id']}/seal-cited"), 403)
