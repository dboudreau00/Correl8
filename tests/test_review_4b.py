"""Review 4, the life around it: backups, closing, pictures, sizes, scripts, people at the same moment, and the record."""
# ruff: noqa: F811
from __future__ import annotations

import threading
import time
import uuid

import conftest
import firms
import psycopg
import pytest
from api import error
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from test_review_4 import _cell, _place, _profile, _receipts, _todo
from test_sharing import TG, _actor, _claim, _decide, _fp, _keys, _logo, _rows, _share, pair, three  # noqa: F401

from correl8 import db, ledger, sharing

# -- a backup put back ---------------------------------------------------------------------------------------

def _copy(firm) -> str:
    """The database as it is now, as a backup would have it."""
    firm.pool.close()
    name = f"{conftest.RUN}_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(conftest.OWNER, autocommit=True) as c:           # the worker keeps a connection of its own
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (firm.database,))
    time.sleep(0.3)
    conftest._admin("CREATE DATABASE {} TEMPLATE {}", name, firm.database)
    _open(firm)
    return name


def _open(firm) -> None:
    firm.pool = ConnectionPool(f"{conftest.APP}/{firm.database}", min_size=1, max_size=6, open=True, kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"})


def _put_back(firm, name: str) -> None:
    firm.pool.close()
    conftest._admin("DROP DATABASE {} WITH (FORCE)", firm.database)
    conftest._admin("CREATE DATABASE {} TEMPLATE {}", firm.database, name)
    _open(firm)


def _call(firm) -> None:
    firm.good("POST", f"/partners/{firm.partner}/call", "boss")
    firm.work()


def test_a_firm_put_back_from_a_backup_gets_again_what_it_had_received_since(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    backup = _copy(b)
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "It was the wrong person."})
    firms.send(a, tid)
    assert b.good("GET", f"/sharing/{tid}")["threads"][0]["status"] == "WITHDRAWN"
    _put_back(b, backup)
    for _ in range(3):
        _call(a), _call(b)
    [t] = b.good("GET", f"/sharing/{tid}")["threads"]
    assert t["theirs"]["withdrawn"] == "It was the wrong person.", (t["status"], t["theirs"]["number"], a.good("GET", f"/sharing/{tid}")["threads"][0]["delivered"])


def test_a_share_that_began_after_the_backup_comes_again(pair):
    a, b = pair
    backup = _copy(b)
    tid = _share(a, _actor(a))
    assert len(b.rows("SELECT 1 FROM share_thread")) == 1
    _put_back(b, backup)
    for _ in range(3):
        _call(a), _call(b)
    assert len(b.rows("SELECT 1 FROM share_thread")) == 1, a.good("GET", f"/sharing/{tid}")["threads"][0]["status"]


def test_what_is_released_after_a_backup_was_put_back_is_not_called_delivered_when_it_was_not(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    backup = _copy(a)
    a.good("PATCH", f"/sharing/{tid}", json={"note": "Sent after the backup was made."})
    firms.send(a, tid)
    _put_back(a, backup)
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "It was the wrong person."})      # the first thing done after the restore
    firms.send(a, tid)
    _call(a), _call(b)
    ours, theirs = a.good("GET", f"/sharing/{tid}")["threads"][0], b.good("GET", f"/sharing/{tid}")["threads"][0]
    said = a.rows("SELECT detail FROM ledger WHERE action = 'SHARE_DELIVERED' ORDER BY seq DESC LIMIT 1")
    assert theirs["theirs"]["withdrawn"] == "It was the wrong person." or not ours["delivered"], (
        ours["status"], ours["delivered"], ours["draft"]["changed"], said, theirs["theirs"]["note"])


def test_a_number_that_jumps_leaves_a_row(pair):
    a, b = pair
    tid = _share(a, _actor(a))
    with b.tx() as conn:
        conn.execute("UPDATE share_thread SET their_number = 7 WHERE id = %s", (tid,))
    before = a.rows("SELECT max(seq) AS n FROM ledger")[0]["n"]
    _call(a)
    assert a.rows("SELECT our_number FROM share_thread")[0]["our_number"] == 7
    assert a.rows("SELECT 1 FROM ledger WHERE seq > %s AND object_type = 'share_thread'", before)


# -- closing -------------------------------------------------------------------------------------------------

def test_what_we_closed_stays_closed_when_they_send_again(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    _place(b, tid, _actor(b, "other_name__"))
    b.good("POST", f"/sharing/{tid}/close", json={"reason": "We do not work on this any more."})
    a.good("PATCH", f"/sharing/{tid}", json={"note": "One more word."})
    firms.send(a, tid)
    [t] = b.good("GET", f"/sharing/{tid}")["threads"]
    rows = b.rows("SELECT action, detail FROM ledger WHERE object_type = 'share_thread' ORDER BY seq DESC LIMIT 1")
    assert t["closed_at"] and t["closed_reason"] == "We do not work on this any more.", (t["status"], t["closed_reason"], rows)


def test_closing_it_on_both_sides_leaves_it_closed_on_both(pair):
    a, b = pair
    tid = _share(a, _actor(a))
    _place(b, tid, _actor(b, "other_name__"))
    for f in (a, b):
        f.good("POST", f"/sharing/{tid}/close", json={"reason": "Done with it."})
    firms.send(a, tid)
    got = [bool(f.good("GET", f"/sharing/{tid}")["threads"][0]["closed_at"]) for f in (a, b)]
    assert got == [True, True]


# -- pictures ------------------------------------------------------------------------------------------------

def test_a_picture_can_be_asked_for_again_after_a_share_was_declined_by_mistake(pair):
    a, b = pair
    pa = _actor(a)
    _logo(a, pa)
    with b.tx() as conn:
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'In this story.', %s)", (key, b.admin.id))
    tid = _share(a, pa)
    b.work()
    b.good("POST", f"/sharing/{tid}/close", json={"reason": "A slip."})
    b.good("POST", f"/sharing/{tid}/reopen")
    _place(b, tid, _actor(b, "other_name__"))
    key = next(r["key"] for r in _rows(b, tid).values() if r["type"] == "picture")
    said = error(_decide(b, tid, "take", ask="ask", body={"keys": [key]}), 409)
    assert "Ask them to send it again" in str(said["reasons"])
    a.good("PATCH", f"/sharing/{tid}", json={"note": "Here it is again."})
    firms.send(a, tid)
    b.work()
    got = _decide(b, tid, "take", ask="ask", body={"keys": [key]})
    assert got.status_code == 200, got.json()["error"]["reasons"]


# -- sizes and scripts ----------------------------------------------------------------------------------------

def test_what_the_preview_shows_arrives(pair):
    """A claim of ours may hold 20,000 characters, and a part in an event 100. What another firm reads stops at 8,000 and at 80."""
    a, b = pair
    pa = _actor(a)
    _claim(a, pa, "A long account of how he works. " * 300)
    a.good("POST", "/events", json={"title": "Sold a network", "kind": "SALE", "starts_on": "2026-05-04", "precision": "DAY", "classification": "AMBER",
                                    "participants": [{"profile_id": pa, "name": "", "part": "seller of the access, and later the one who negotiated the price with the buyer"}]})
    keys = list(_keys(a, pa, "claim", "event").values())
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": keys})["id"]
    shown = a.good("GET", f"/sharing/{tid}/preview")
    assert len(shown["entries"]) == 2 and shown["held"] == []
    firms.send(a, tid)
    [t] = b.good("GET", "/sharing")["rows"]
    mine = a.good("GET", f"/sharing/{tid}")["threads"][0]
    assert t["theirs"]["entries"] == 2, {"arrived": t["theirs"]["entries"], "unread there": t["theirs"]["unread"], "we are told": (mine["status"], mine["delivered"], mine["draft"]["held"])}


@pytest.mark.parametrize("name", ["سایه\u200cنویس__", "\u0915\u094d\u200d\u0937_actor__"])
def test_a_name_in_persian_or_hindi_is_the_same_at_both_ends(pair, name):
    """These scripts write with characters that join or part letters. They are left out of what arrives and not of ours."""
    a, b = pair
    pa = _actor(a, name)
    key = next(k for k in _keys(a, pa, "alias").values())
    tid = _share(a, pa, [key])
    _place(b, tid, _actor(b, "other_name__"))
    _decide(b, tid, "deny", {"keys": [next(r["key"] for r in _rows(b, tid).values() if r["cells"][0]["to_do"] == "DECIDE")], "reason": "That is somebody else."})
    firms.send(b, tid)
    a.work()
    cell = _cell(a, tid, key)
    assert cell["sent"] is True and cell["answer"] and cell["to_do"] == "ANSWER", cell


def test_numbers_that_differ_by_their_writing_are_not_the_same_claim(pair):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    _claim(a, pa, "Earned 10\u2075 dollars")
    _claim(b, pb, "Earned 105 dollars")
    tid = _share(a, pa)
    _place(b, tid, pb)
    rows = [r for r in b.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]
    assert len(rows) == 2


def test_two_claims_in_the_same_words_about_two_periods_both_leave(pair):
    a, b = pair
    pa = _actor(a)
    _claim(a, pa, "Moderator", label="Role on the forum", valid_from="2019-01-01", valid_to="2020-01-01")
    _claim(a, pa, "Moderator", label="Role on the forum", valid_from="2024-01-01")
    page = a.good("GET", f"/profiles/{pa}/sharing")
    assert len([r for r in page["rows"] if r["type"] == "claim"]) == 2


# -- people at the same moment --------------------------------------------------------------------------------

def test_an_opinion_on_the_whole_is_given_on_the_statement_that_was_read(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    _place(b, tid, _actor(b, "other_name__"))
    read = b.good("GET", f"/sharing/{tid}")["threads"][0]["theirs"]["number"]
    b.good("PATCH", f"/sharing/{tid}", json={"verdict": "ADEQUATE"})
    mark = b.good("GET", f"/sharing/{tid}/preview")["mark"]
    _claim(a, pa, "He is a minister of the interior")
    a.good("POST", f"/sharing/{tid}/offer", json={"add": list(_keys(a, pa, "claim").values())})
    firms.send(a, tid)                                                   # arrives while somebody at Birch has the preview open
    got = b.ask("POST", f"/sharing/{tid}/release", json={"mark": mark})
    b.work()
    t = a.good("GET", f"/sharing/{tid}")["threads"][0]
    assert read == 1 and got.status_code == 409, (got.status_code, t["theirs"]["verdict"], "on our statement", t["ours"]["number"])


def test_an_adding_and_somebody_at_work_on_the_profile_it_was_split_from_do_not_block_each_other(pair):
    """Locks: profiles first, the ledger last. Adding whose an identifier is locks another profile after it wrote to the ledger."""
    a, b = pair
    pa = _actor(a, identifiers=[TG | {"held_by": "OTHER", "holder": "Somebody else"}])
    tid = _share(a, pa)
    first = _actor(b, "other_name__")
    b.good("POST", f"/profiles/{first}/reports/working")                   # a copy that holds the identifier
    acc = _profile(b, first)["accounts"][0]["id"]
    second = b.good("POST", f"/profiles/{first}/split", json={"display_name": "part_of_it__", "subject_basis": "Somebody else after all.", "account_ids": [acc]})["id"]
    _place(b, tid, second)
    key = next(k for k in _todo(b, tid) if k.startswith("id:"))
    number = b.good("GET", f"/sharing/{tid}")["threads"][0]["theirs"]["number"]
    wrong: list = []

    def take():
        try:
            with db.transaction() as conn:
                sharing.take(conn, b.analyst, tid, [key], number=number)
        except Exception as exc:  # noqa: BLE001
            wrong.append(("take", type(exc).__name__))

    with b.here():
        t = threading.Thread(target=take)
        try:
            with db.transaction() as conn:
                from correl8 import access
                access.open_profile(conn, b.analyst, first, write=True)
                t.start()
                time.sleep(2)
                ledger.record(conn, b.analyst, "PROFILE_CHANGED", "profile", first, first, fields=[])
        except Exception as exc:  # noqa: BLE001
            wrong.append(("the other", type(exc).__name__))
        t.join(30)
    assert wrong == []


def test_what_waits_is_counted_again_when_our_own_page_changes(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa, ["alias:glass_otter__"])
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    b.good("POST", f"/profiles/{pb}/aliases", json={"value": "glass_otter__"})
    assert _todo(b, tid) == []
    assert b.good("GET", "/sharing")["total"] == 0, b.good("GET", "/sharing")["rows"][0]["status"]


# -- the record ----------------------------------------------------------------------------------------------

def test_the_ledger_and_the_custody_of_what_came_from_a_partner_hold(pair):
    """Held: refusals inside an adding, a receipt linked, ruled out, moved about, and the chain is whole."""
    a, b = pair
    pa = _actor(a, roles=["broker"])
    _claim(a, pa)
    tid = _share(a, pa)
    pb = _actor(b, "other_name__", roles=[f"role {n}" for n in range(50)])
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": _todo(b, tid)})
    [r] = _receipts(b)
    b.good("POST", f"/items/{r['item_id']}/state", json={"state": "LINKED", "relevance": "MODERATE", "reason": "It concerns this actor."})
    firms.send(b, tid)
    for f in (a, b):
        with f.here(), db.transaction() as conn:
            assert ledger.verify(conn).intact
    got = b.ask("GET", f"/items/{r['item_id']}/custody?format=csv")
    assert got.status_code in (200, 404)
