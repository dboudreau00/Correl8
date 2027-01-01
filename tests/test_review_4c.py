"""Review 4, the rest: a second firm that says the same, the clock on receipts, locks, old keys, and what is offered after a withdrawal."""
# ruff: noqa: F811
from __future__ import annotations

import json
import time

import firms
from test_review_4 import _link, _place, _profile, _receipts, _to, _todo
from test_sharing import TG, _actor, _claim, _decide, _fp, _keys, _logo, _rows, _share, pair, three  # noqa: F401

from correl8 import db, store
from correl8.db import value


def test_a_second_firm_that_says_the_same_supports_the_claim_that_is_there(three):
    """Ash and Birch each found it out by themselves. Cedar should end with one claim that has two sources."""
    a, b, c, *_ = three
    pc = _actor(c, "three_name__")
    for f, n in ((a, "one_name__"), (b, "two_name__")):
        p = _actor(f, n)
        _claim(f, p, "Sells access to hospitals")
        tid = _share(f, p, _keys(f, p, "claim").values(), _to(f, "Cedar"))
        _place(c, tid, pc)
        _decide(c, tid, "take", {"keys": list(_keys(f, p, "claim").values())}, ask="ask")
    claims = _profile(c, pc)["claims"]
    assert [len(x["items"]) for x in claims] == [2], [(x["value"], len(x["items"])) for x in claims]


def test_the_text_an_added_name_rests_on_cannot_be_deleted_under_it(pair):
    """The design: an entry that is taken rests on a text that says who told us what and when. Its clock runs out like any possible's."""
    a, b = pair
    tid = _share(a, _actor(a))
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": ["alias:glass_otter__"]})
    [r] = _receipts(b)
    got = b.good("POST", "/items/trash", json={"ids": [str(r["item_id"])], "reason": "Its date was reached."})
    assert got["trashed"] == 0, got


def test_amber_words_about_an_identifier_do_not_land_on_a_green_profile(pair):
    a, b = pair
    pa = _actor(a, identifiers=[TG | {"held_by": "OTHER", "holder": "Example Hospital"}])
    tid = _share(a, pa, _keys(a, pa, "id").values())
    pb = _actor(b, "other_name__", classification="GREEN")
    _place(b, tid, pb)
    got = _decide(b, tid, "take", {"keys": _todo(b, tid)}, ask="ask")
    [acc] = _profile(b, pb)["accounts"]
    with b.tx() as conn:
        import make
        green = make.user(conn, clearance="GREEN")
    with b.here():
        from api import Browser
        seen = Browser(green).get(f"/profiles/{pb}").json()["accounts"]
    assert "Example Hospital" not in json.dumps(seen), (got.status_code, seen[0]["holder"])


def test_an_identifier_from_an_unjudged_receipt_does_not_lift_what_an_identity_may_be_graded(pair):
    a, b = pair
    tid = _share(a, pa := _actor(a), _keys(a, pa, "id").values())
    pb = _actor(b, "other_name__", identifiers=[])
    item = b.good("POST", f"/profiles/{pb}/items/text", json={"title": "Ours", "body": "He signed with a name, in this story."})
    _link(b, item["id"])
    _claim(b, pb, "A name from this story", label="Name", section="IDENTITY", item_ids=[item["id"]])
    why = "Naming a person needs a strong identifier or legal process."
    assert why in _profile(b, pb)["claims"][0]["cap_reasons"]
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": _todo(b, tid)})
    assert why in _profile(b, pb)["claims"][0]["cap_reasons"]


def test_what_is_offered_after_a_withdrawal_goes_or_says_why_not(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "For now."})
    firms.send(a, tid)
    got = a.ask("POST", f"/sharing/{tid}/offer", json={"add": ["alias:glass_otter__"]})
    shown = a.good("GET", f"/sharing/{tid}/preview")
    assert got.status_code == 409 or shown["entries"] or shown["held"], (got.status_code, shown["entries"], shown["held"], shown["withdrawn"])


def _locked(conn) -> bool:
    """Whether this transaction holds the ledger, for which every other writer in the installation waits."""
    return bool(value(conn, "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND objid = 824001 LIMIT 1"))


def _declared(f) -> None:
    with f.tx() as conn:
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'In this story.', %s) ON CONFLICT DO NOTHING", (key, f.admin.id))


def test_pictures_are_not_stored_while_everybody_waits_for_the_ledger(pair, monkeypatch):
    """A call that says what they hold by now, and brings a picture as well."""
    import base64
    import hashlib

    from test_sharing import _feed, _forge
    a, b = pair
    pa = _actor(a)
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": list(_keys(a, pa).values())})["id"]
    a.good("POST", f"/sharing/{tid}/release", json={"mark": a.good("GET", f"/sharing/{tid}/preview")["mark"]})
    sha = hashlib.sha256(b"the real one").hexdigest()
    entry = {"type": "picture", "sha256": sha, "size": 12, "branding": "LOGO", "title": "Logo", "label": "AMBER", "origin": [_fp(b)]}
    state = _forge(b, a, entries=[entry])
    seen, put = [], store.put
    monkeypatch.setattr(store, "put", lambda conn, *args, **more: (seen.append(_locked(conn)), put(conn, *args, **more))[1])
    assert _feed(a, state, files={sha: base64.b64encode(b"the real one").decode()}, got={tid: 1}) == {"problems": []}
    assert seen == [False], seen


def test_a_new_profile_from_a_share_does_not_store_files_while_everybody_waits_for_the_ledger(pair, monkeypatch):
    a, b = pair
    pa = _actor(a)
    _claim(a, pa)
    tid = _share(a, pa)
    seen, put = [], store.put
    monkeypatch.setattr(store, "put", lambda conn, *args, **more: (seen.append(_locked(conn)), put(conn, *args, **more))[1])
    _decide(b, tid, "profile", {"subject_basis": "Shared by a partner, and active here.", "keys": [r["key"] for r in _rows(b, tid).values()]})
    assert seen and not any(seen), seen


def test_an_answer_is_not_read_from_storage_while_everybody_waits_for_the_ledger(pair, monkeypatch):
    a, b = pair
    pa = _actor(a)
    _logo(a, pa)
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": list(_keys(a, pa).values())})["id"]
    other = firms.profile(b, "second_one__")
    t2 = b.good("POST", f"/profiles/{other}/sharing", json={"partner_id": b.partner, "keys": ["alias:second_one__"]})["id"]
    a.good("POST", f"/sharing/{tid}/release", json={"mark": a.good("GET", f"/sharing/{tid}/preview")["mark"]})
    from correl8 import sharing
    seen, new = [], sharing._new_pictures
    monkeypatch.setattr(sharing, "_new_pictures", lambda conn, r: (seen.append(_locked(conn)), new(conn, r))[1])
    b.good("POST", f"/sharing/{t2}/release", json={"mark": b.good("GET", f"/sharing/{t2}/preview")["mark"]})
    b.work()                                                              # Birch calls: Ash keeps its state, then reads its own pictures for the answer
    assert seen and not any(seen), seen


def test_what_was_released_under_the_old_key_arrives_after_the_new_one_was_compared(pair):
    a, b = pair
    pb = _actor(b, "other_name__")
    tid = b.good("POST", f"/profiles/{pb}/sharing", json={"partner_id": b.partner, "keys": list(_keys(b, pb).values())})["id"]
    b.good("POST", f"/sharing/{tid}/release", json={"mark": b.good("GET", f"/sharing/{tid}/preview")["mark"]})     # not called yet
    with b.tx() as conn:
        conn.execute("DELETE FROM job WHERE kind = 'partner_sync'")
        conn.execute("UPDATE signing_key SET retired_at = now() WHERE retired_at IS NULL")
    _fp(b)
    made = a.good("POST", f"/partners/{a.partner}/renew", "boss")
    b.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"], "most": "AMBER"})
    at_a = firms.partner(a, a.partner)
    a.good("POST", f"/partners/{a.partner}/confirm", "boss", json={"fingerprint": at_a["offered_fingerprint"] or at_a["fingerprint"]})
    for _ in range(2):
        b.good("POST", f"/partners/{b.partner}/call", "boss")
        b.work()
    t, mine = b.good("GET", f"/sharing/{tid}")["threads"][0], firms.partner(a, a.partner)
    assert len(a.rows("SELECT 1 FROM share_thread")) == 1, {"status at Birch": t["status"], "a button to send again": t["draft"]["changed"], "Ash is asked to confirm": mine["offered_fingerprint"],
                                                            "which is the key from before": mine["offered_fingerprint"] != _fp(b)}


def test_adding_many_entries_does_not_hold_everybody_up(pair):
    """1000 entries, and up to 2000 are allowed. Somebody else, who only opens a page, waits for the ledger all the while."""
    import threading

    from correl8 import ledger, sharing
    a, b = pair
    pa = _actor(a)
    with a.tx() as conn:
        conn.execute("""INSERT INTO claim (profile_id, section, label, value, classification, created_by)
                        SELECT %s, 'OVERVIEW', 'Point ' || n, 'Statement number ' || n, 'AMBER', %s FROM generate_series(1, 1000) n""", (pa, a.analyst.id))
    tid = _share(a, pa, _keys(a, pa, "claim").values())
    _place(b, tid, _actor(b, "other_name__"))
    keys, waited, done = _todo(b, tid), [], threading.Event()
    number = b.good("GET", f"/sharing/{tid}")["threads"][0]["theirs"]["number"]

    def somebody():
        while not done.is_set():
            t = time.monotonic()
            with db.transaction() as conn:
                ledger.record(conn, b.admin, "PROFILES_LISTED")
            waited.append(time.monotonic() - t)
            time.sleep(0.2)

    with b.here():
        t = threading.Thread(target=somebody)
        t.start()
        for i in range(0, len(keys), sharing.TAKE_AT_ONCE):          # as the page sends them
            with db.transaction() as conn:
                sharing.take(conn, b.analyst, tid, keys[i:i + sharing.TAKE_AT_ONCE], number=number)
        done.set()
        t.join()
    assert max(waited) < 3, f"{max(waited):.1f} s"


def test_merging_does_not_make_a_name_of_ours_theirs(pair):
    a, b = pair
    tid = _share(a, _actor(a))
    loser, winner = _actor(b, "other_name__"), firms.profile(b, "the_winner__")
    b.good("POST", f"/profiles/{winner}/aliases", json={"value": "glass_otter__", "note": "From our own intercept."})
    _place(b, tid, loser)
    _decide(b, tid, "take", {"keys": ["alias:glass_otter__"]})
    b.good("POST", f"/profiles/{winner}/merge", json={"loser_id": loser, "reason": "The same person."})
    from correl8 import shared_entries
    with b.tx() as conn:
        mine = {e["key"]: e for e in shared_entries.of_profile(conn, b.analyst, db.one(conn, "SELECT * FROM profile WHERE id = %s", (winner,)))}
    assert mine["alias:glass_otter__"]["origin"] == [_fp(b)]


def test_add_all_does_not_mark_our_finished_report_as_superseded(pair):
    from test_superseding import finish
    a, b = pair
    pa = _actor(a, identifiers=[TG | {"held_by": "OTHER", "holder": "Somebody else"}])
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    with b.tx() as conn:
        v = finish(conn, b.analyst, db.one(conn, "SELECT * FROM profile WHERE id = %s", (pb,)))
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": _todo(b, tid)})
    rows = b.rows("SELECT type, superseded_at, superseded_reason FROM report WHERE profile_id = %s", pb)
    assert rows and not any(r["superseded_at"] for r in rows), (v, rows)
