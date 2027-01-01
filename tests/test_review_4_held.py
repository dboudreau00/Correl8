"""Review 4: what was attacked and held. These pass."""
# ruff: noqa: F811
from __future__ import annotations

import threading
import time

import firms
import pytest
from test_review_4 import _link, _place, _receipts, _to, _todo
from test_sharing import TG, _actor, _claim, _decide, _feed, _forge, _fp, _keys, _rows, _share, pair, three  # noqa: F401
from wallets import btc

from correl8 import db, ledger, partners, sharing
from correl8.db import one
from correl8.errors import Refused


def _entries_of_every_kind(f) -> str:
    pid = _actor(f, "Стеклянная Выдра__", roles=["брокер", "Access  Broker"], languages=["Русский"], identifiers=[TG, {"type": "BTC_ADDR", "value": btc("held")},
                 {"type": "JABBER", "value": "Otter__@Jabber.example.test/home"}, {"type": "FORUM_UID", "value": "4242"}])
    f.good("PATCH", f"/profiles/{pid}", json={"summary": "  Продаёт доступ.\n\nSecond  line. ", "status": "DORMANT"})
    for name in ("@Glass_Otter__", "ｗｉｄｅ__", "Éclair__", "i\u0307stanbul__"):
        f.good("POST", f"/profiles/{pid}/aliases", json={"value": name})
    _claim(f, pid, "Продаёт  доступ к сетям", label="Роль")
    f.good("POST", "/events", json={"title": "Продажа сети", "kind": "SALE", "starts_on": "2026-05-01", "ends_on": "2026-05-31", "precision": "MONTH", "classification": "AMBER",
                                    "participants": [{"profile_id": pid, "name": "", "part": "seller"}]})
    f.good("POST", f"/profiles/{pid}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "Пример Crew__", "role": "admin", "valid_from": "2024-01-01"})
    return pid


def test_every_kind_is_the_same_entry_at_both_ends_once_it_was_added(pair):
    a, b = pair
    pa = _entries_of_every_kind(a)
    tid = _share(a, pa)
    pb = firms.profile(b, "other_name__")
    _place(b, tid, pb)
    got = _decide(b, tid, "take", {"keys": _todo(b, tid), "replace": True})
    assert got["refused"] == []
    rows = [r for r in b.good("GET", f"/sharing/{tid}")["rows"] if r["cells"][0]["entry"]]
    assert len(rows) >= 13 and [r["key"] for r in rows if not r["cells"][0]["same"]] == []
    firms.send(b, tid)
    a.work()
    cells = [r["cells"][0] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["ours"]]
    assert all(c["sent"] and c["answer"]["decision"] == "TAKEN" for c in cells)


@pytest.mark.parametrize("how", ["ended and made anew", "a new key compared", "renewed"])
def test_one_firm_stays_one_source_whatever_became_of_the_connection(pair, how):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    _claim(a, pa, "First thing", label="One")
    _claim(a, pa, "Second thing", label="Two")
    one_, two = (_keys(a, pa, "claim")[k] for k in ("One: First thing", "Two: Second thing"))
    tid = _share(a, pa, [one_, two])
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": [one_]})
    if how == "ended and made anew":
        for f in (a, b):
            f.good("POST", f"/partners/{f.partner}/end", "boss", json={"reason": "A break."})
        a.partner, b.partner = firms.connect(a, b)
    elif how == "a new key compared":
        with a.tx() as conn:
            conn.execute("UPDATE signing_key SET retired_at = now()")
        _fp(a)
        a.good("PATCH", f"/sharing/{tid}", json={"note": "Under a new key."})
        firms.send(a, tid)
        b.good("POST", f"/partners/{b.partner}/confirm", "boss", json={"fingerprint": firms.partner(b, b.partner)["offered_fingerprint"]})
    else:
        made = b.good("POST", f"/partners/{b.partner}/renew", "boss")
        a.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"], "most": "AMBER"})
    a.good("PATCH", f"/sharing/{tid}", json={"note": "Once more."})
    firms.send(a, tid)
    _decide(b, tid, "take", {"keys": [two]})
    got = _receipts(b)
    assert len(got) == 2 and len({r["origin_group"] for r in got}) == 1


def test_a_statement_that_arrives_during_a_decision_waits_and_one_before_it_stops_it(pair):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    tid = _share(a, pa)
    _place(b, tid, pb)
    state = _forge(a, b, tid, number=2, entries=[])
    said: list = []

    def arrive():
        with db.transaction() as conn, partners.guarded(conn):
            said.append(sharing.absorb(conn, one(conn, "SELECT * FROM partner WHERE state = 'ACTIVE' FOR NO KEY UPDATE"), {"states": [state]}))
    with b.here():
        t = threading.Thread(target=arrive)
        with db.transaction() as conn:
            sharing.take(conn, b.analyst, tid, ["alias:glass_otter__"], number=1)
            t.start()
            time.sleep(0.5)
            assert said == []
        t.join(20)
        assert said == [{"problems": []}]
        with pytest.raises(Refused), db.transaction() as conn:
            sharing.deny(conn, b.analyst, tid, ["role:broker"], "No.", number=1)
    assert [r["decision"] for r in b.rows("SELECT decision FROM share_decision")] == ["TAKEN"]


def test_both_firms_calling_at_the_same_moment_lose_and_double_nothing(pair):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    ids = []
    for f, p in ((a, pa), (b, pb)):
        tid = f.good("POST", f"/profiles/{p}/sharing", json={"partner_id": f.partner, "keys": list(_keys(f, p, "alias").values())})["id"]
        f.good("POST", f"/sharing/{tid}/release", json={"mark": f.good("GET", f"/sharing/{tid}/preview")["mark"]})
        ids.append(tid)

    def out(f):
        with f.tx() as conn:
            return sharing.outbox(conn, one(conn, "SELECT * FROM partner WHERE state = 'ACTIVE'"))

    def take_in(f, said):
        with f.tx() as conn, partners.guarded(conn):
            assert sharing.absorb(conn, one(conn, "SELECT * FROM partner WHERE state = 'ACTIVE'"), said) == {"problems": []}
    from_a, from_b = out(a), out(b)                      # each wrote its call before it heard the other
    for _ in range(2):                                     # and each arrives as the call and in the answer
        take_in(b, from_a), take_in(a, from_b)
    take_in(a, out(b)), take_in(b, out(a))
    for f in (a, b):
        assert len(f.rows("SELECT 1 FROM share_state")) == 2
        assert all(t["our_number"] == t["delivered"] for t in f.rows("SELECT * FROM share_thread"))


def test_the_ledger_and_the_papers_of_what_came_from_a_partner_hold(pair):
    """A refusal inside an adding rolls back a part of the transaction. The chain is whole after it, and the exhibit's papers can be made."""
    a, b = pair
    pa = _actor(a, roles=["broker"])
    _claim(a, pa)
    tid = _share(a, pa)
    pb = _actor(b, "other_name__", roles=[f"role {n}" for n in range(50)])
    _place(b, tid, pb)
    assert len(_decide(b, tid, "take", {"keys": _todo(b, tid)})["refused"]) == 1
    [r] = _receipts(b)
    _link(b, r["item_id"])
    firms.send(b, tid)
    for f in (a, b):
        with f.tx() as conn:
            assert ledger.verify(conn).intact
    got = b.ask("GET", f"/items/{r['item_id']}/custody.csv")
    assert got.status_code == 200 and "Ash Intelligence" in b.ask("GET", f"/profiles/{pb}/schedule.csv").text + got.text + str(b.good("GET", f"/items/{r['item_id']}"))


def test_two_firms_that_found_it_by_themselves_are_two_sources(three):
    a, b, c, *_ = three
    pc = _actor(c, "three_name__")
    for f, n, words in ((a, "one_name__", "First thing"), (b, "two_name__", "Second thing")):
        p = _actor(f, n)
        _claim(f, p, words)
        key = list(_keys(f, p, "claim").values())
        tid = _share(f, p, key, _to(f, "Cedar"))
        _place(c, tid, pc)
        _decide(c, tid, "take", {"keys": key})
    assert len({r["origin_group"] for r in _receipts(c)}) == 2
