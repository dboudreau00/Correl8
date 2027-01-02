"""Two and three firms on one subject. Whatever a partner says, our copy changes only when a person here says so."""
from __future__ import annotations

import json

import firms
import make
import pytest
from api import Browser, error
from wallets import *  # noqa: F403 - addresses that add up and belong to nobody

from correl8 import partners, shared_entries, sharing, signing
from correl8.db import value

TG = {"type": "TELEGRAM_ID", "value": "u:999999999999101"}


@pytest.fixture
def pair(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research") as (a, b):
        a.allow(), b.allow()
        at_a, at_b = firms.connect(a, b)
        a.partner, b.partner = at_a, at_b
        yield a, b


def _decide(firm, tid: str, what: str, body: dict, ask="good", **more):
    """Take, deny, keep or begin with what the page shows now."""
    with firm.tx() as conn:
        number = value(conn, "SELECT their_number FROM share_thread WHERE id = %s", (tid,))
    return getattr(firm, ask)("POST", f"/sharing/{tid}/{what}", json={"number": number} | body, **more)


def _keys(firm, pid: str, *kinds: str) -> dict[str, str]:
    """{what an entry says: its key} of a profile's own entries."""
    rows = firm.good("GET", f"/profiles/{pid}/sharing")["rows"]
    return {r["ours"]["words"]: r["key"] for r in rows if r["ours"] and (not kinds or r["type"] in kinds)}


def _share(firm, pid: str, keys=None, partner=None) -> str:
    tid = firm.good("POST", f"/profiles/{pid}/sharing", json={"partner_id": partner or firm.partner, "keys": list(keys or _keys(firm, pid).values())})["id"]
    firms.send(firm, tid)
    return tid


def _claim(firm, pid: str, text: str = "Initial access broker", label: str = "Role", section: str = "OVERVIEW", **more) -> dict:
    return firm.good("POST", f"/profiles/{pid}/claims", json={"section": section, "label": label, "value": text, **more})


def _rows(firm, tid: str) -> dict[str, dict]:
    return {(r["ours"] or next(c["entry"] for c in r["cells"] if c["entry"]))["words"]: r for r in firm.good("GET", f"/sharing/{tid}")["rows"]}


def _page(firm, pid: str) -> str:
    """Everything on a profile that a partner could want to change, as one text. Opening it is no change."""
    got = firm.good("GET", f"/profiles/{pid}")
    got.pop("timeline", None)
    return json.dumps({k: got[k] for k in ("profile", "aliases", "accounts", "items", "claims", "relationships")}, sort_keys=True)


def _actor(firm, name: str = "glass_otter__", **more) -> str:
    return firms.profile(firm, name, **({"identifiers": [TG], "roles": ["broker"]} | more))


def _both(a, b) -> tuple[str, str, str]:
    """Both know the same actor, and A has shared its own. (A's profile, B's profile, the thread)"""
    pa, pb = _actor(a), _actor(b, "other_name__")
    _claim(a, pa)
    tid = _share(a, pa)
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    return pa, pb, tid


# -- the one rule ----------------------------------------------------------------------------------------------

def test_a_profile_that_we_hold_for_adequate_stays_as_it_is_when_a_partner_says_that_it_is_not(pair):
    """What the owner asked for: A deems a profile adequate, B says it is not, and A keeps its copy."""
    a, b = pair
    pa, _, tid = _both(a, b)
    a.good("PATCH", f"/sharing/{tid}", json={"verdict": "ADEQUATE"})
    firms.send(a, tid)
    before = _page(a, pa)
    b.good("PATCH", f"/sharing/{tid}", json={"verdict": "NOT_ADEQUATE", "verdict_reason": "The role is wrong, and the account changed hands."})
    keys = [r["key"] for r in _rows(b, tid).values() if r["cells"][0]["to_do"] == "DECIDE"]
    _decide(b, tid, "deny", {"keys": keys, "reason": "We saw somebody else use it."})
    firms.send(b, tid)
    a.work()
    assert _page(a, pa) == before
    shown = a.good("GET", f"/sharing/{tid}")
    [t] = shown["threads"]
    assert t["theirs"]["verdict"] == {"value": "NOT_ADEQUATE", "reason": "The role is wrong, and the account changed hands."} and t["verdict_to_answer"]
    _decide(a, tid, "keep", {"key": "verdict", "reason": "Two sources of ours say otherwise."})
    for r in shown["rows"]:
        if r["cells"][0]["to_do"] == "ANSWER":
            _decide(a, tid, "keep", {"key": r["key"]})
    firms.send(a, tid)
    assert _page(a, pa) == before
    [t] = a.good("GET", f"/sharing/{tid}")["threads"]
    assert not t["verdict_to_answer"] and t["attention"] == 0 and t["draft"]["verdict"] == "ADEQUATE"
    b.work()
    [t] = b.good("GET", f"/sharing/{tid}")["threads"]
    assert t["theirs"]["kept_whole"] == "Two sources of ours say otherwise." and t["theirs"]["verdict"]["value"] == "ADEQUATE"


def test_an_objection_that_was_answered_is_not_asked_again_until_it_changes(pair):
    a, b = pair
    _, _, tid = _both(a, b)
    claim = next(r["key"] for r in _rows(b, tid).values() if r["type"] == "claim")
    _decide(b, tid, "deny", {"keys": [claim], "reason": "No."})
    firms.send(b, tid)
    _decide(a, tid, "keep", {"key": claim})
    b.good("PATCH", f"/sharing/{tid}", json={"note": "Something else."})
    firms.send(b, tid)
    asked = lambda: [t["attention"] for t in a.good("GET", "/sharing?which=all")["rows"]]       # noqa: E731
    assert asked() == [0]
    _decide(b, tid, "deny", {"keys": [claim], "reason": "No, and here is why."})
    firms.send(b, tid)
    assert asked() == [1]
    error(_decide(a, tid, "keep", ask="ask", body={"key": "status"}), 409)           # they do not object to that


def test_receiving_cannot_change_a_profile_even_if_the_code_tried(pair, monkeypatch):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    before = _page(b, pb)
    keep = sharing._keep_state

    def meddle(conn, *args):
        keep(conn, *args)
        conn.execute("UPDATE profile SET summary = 'Changed by a partner.'")
    monkeypatch.setattr(sharing, "_keep_state", meddle)
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": list(_keys(a, pa).values())})["id"]
    firms.send(a, tid)
    assert _page(b, pb) == before and b.rows("SELECT 1 FROM share_thread") == []
    monkeypatch.setattr(sharing, "_keep_state", keep)
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    assert len(b.rows("SELECT 1 FROM share_thread")) == 1                  # and it arrives once the code is right again


# -- nothing leaves by itself ----------------------------------------------------------------------------------

def test_nothing_is_sent_before_somebody_presses_send(pair):
    a, b = pair
    pa = _actor(a)
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": list(_keys(a, pa).values())})["id"]
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    assert b.rows("SELECT 1 FROM share_thread") == []
    seen = a.good("GET", f"/sharing/{tid}/preview")
    with a.here():
        a.desk.stale()
    error(a.ask("POST", f"/sharing/{tid}/release", json={"mark": seen["mark"]}), 403, "confirm")
    assert b.rows("SELECT 1 FROM share_thread") == []


def test_what_is_sent_is_what_the_preview_showed(pair):
    a, b = pair
    pa = _actor(a)
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": list(_keys(a, pa).values())})["id"]
    seen = a.good("GET", f"/sharing/{tid}/preview")
    a.good("PATCH", f"/sharing/{tid}", json={"note": "A word more."})
    error(a.ask("POST", f"/sharing/{tid}/release", json={"mark": seen["mark"]}), 409)
    firms.send(a, tid)
    [row] = b.rows("SELECT body FROM share_state")
    body = json.loads(bytes(row["body"]))
    assert sorted(shared_entries.in_words(shared_entries.read(e, "AMBER")) for e in body["entries"]) == sorted(e["words"] for e in seen["entries"])


def test_a_later_change_of_ours_is_not_sent_by_itself(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    a.good("PATCH", f"/profiles/{pa}", json={"display_name": "glass_otter_two__"})
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    assert "glass_otter_two__" not in str(b.rows("SELECT title FROM share_thread"))
    assert a.good("GET", f"/sharing/{tid}")["threads"][0]["draft"]["changed"] is True


def test_while_a_partner_may_get_nothing_nothing_goes_not_even_an_answer(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        at_a, at_b = firms.connect(a, b, most=None)
        a.partner, b.partner = at_a, at_b
        pa = _actor(a)
        said = error(a.ask("POST", f"/profiles/{pa}/sharing", json={"partner_id": at_a, "keys": list(_keys(a, pa).values())}), 409)
        assert "Nothing may leave" in str(said["reasons"])
        a.good("PATCH", f"/partners/{at_a}", "boss", json={"most": "AMBER"})
        tid = _share(a, pa)
        b.good("PATCH", f"/sharing/{tid}", json={"note": "Thank you."})
        seen = b.good("GET", f"/sharing/{tid}/preview")
        assert "Nothing may leave" in seen["why_not"]
        error(b.ask("POST", f"/sharing/{tid}/release", json={"mark": seen["mark"]}), 409)
        assert b.rows("SELECT 1 FROM share_state WHERE ours") == []


def test_lowering_the_limit_holds_back_what_was_released_and_not_yet_fetched(pair):
    a, b = pair
    pa = _actor(a)
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": list(_keys(a, pa).values())})["id"]
    a.good("POST", f"/sharing/{tid}/release", json={"mark": a.good("GET", f"/sharing/{tid}/preview")["mark"]})
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"most": "GREEN"})
    a.work()
    assert b.rows("SELECT 1 FROM share_thread") == []


@pytest.mark.parametrize("label", ["AMBER_STRICT", "RED"])
def test_strict_labels_never_leave(pair, label):
    a, _ = pair
    pa = _actor(a, classification=label)
    page = a.good("GET", f"/profiles/{pa}/sharing")
    assert page["rows"] and all(r["ours"] for r in page["rows"])
    said = error(a.ask("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": [page["rows"][0]["key"]]}), 409)
    assert "never leaves this firm" in str(said["reasons"])


def test_the_database_refuses_a_strict_state_whatever_the_code_says(pair):
    import psycopg
    a, _ = pair
    tid = _share(a, _actor(a))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), a.tx() as conn:
        conn.execute("""INSERT INTO share_state (thread_id, ours, number, label, body, sha256, signature, signed_by) VALUES (%s, true, 9, 'RED', '{"entries": []}', sha256('x'), 'x', sha256('x'))""", (tid,))


@pytest.mark.parametrize("section", ["BEHAVIOUR", "IDEOLOGY", "IDENTITY", "ATTRIBUTION"])
def test_restricted_sections_are_not_even_offered(pair, section):
    a, _ = pair
    pa = _actor(a)
    with a.tx() as conn:
        from correl8 import claims
        claims.create(conn, a.analyst, pa, section=section, label="Kept here", value_="Words that stay in this firm.")
    assert "Kept here" not in json.dumps(a.good("GET", f"/profiles/{pa}/sharing"))


def test_only_the_owner_shares_a_restricted_profile_and_its_name_does_not_leave_by_a_tie(pair):
    a, b = pair
    hidden = firms.profile(a, "hidden_crew__", kind="GROUP", visibility="RESTRICTED")
    pa = _actor(a)
    a.good("POST", f"/profiles/{pa}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_id": hidden})
    [row] = [r for r in a.good("GET", f"/profiles/{pa}/sharing")["rows"] if r["type"] == "tie"]
    error(a.ask("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": [row["key"]]}), 409)
    with a.tx() as conn:
        other = make.user(conn)
        conn.execute("INSERT INTO profile_access (profile_id, user_id, can_write, granted_by) VALUES (%s, %s, true, %s)", (hidden, other.id, a.analyst.id))
    with a.here():
        keys = list(_keys(a, hidden).values())
        error(Browser(other).post(f"/profiles/{hidden}/sharing", json={"partner_id": a.partner, "keys": keys}), 403)
    _share(a, hidden, keys)
    assert b.rows("SELECT title FROM share_thread")[0]["title"] == "hidden_crew__"


def test_no_name_of_a_person_here_and_no_reasoning_leaves(pair):
    a, b = pair
    pa = _actor(a, case_reference="OP-SECRET-12")
    item = a.good("POST", f"/profiles/{pa}/items/text", json={"title": "Our own words about it", "body": "A captured thread, in this story."})
    c = _claim(a, pa, item_ids=[item["id"]])
    a.good("POST", f"/items/{item['id']}/state", json={"state": "LINKED", "relevance": "MODERATE", "reason": "Same handle."})
    a.good("POST", f"/claims/{c['id']}/grade", json={"confidence": "LOW", "reliability": "B", "credibility": "2", "basis": "DIRECT_OBSERVATION",
                                                   "rationale": "REASONING THAT STAYS"})
    _share(a, pa)
    [row] = b.rows("SELECT body FROM share_state")
    said = bytes(row["body"]).decode()
    entry = next(e for e in json.loads(said)["entries"] if e["type"] == "claim")
    assert (entry["confidence"], entry["sources"]) == ("LOW", 1)
    for private in (a.analyst.name, a.analyst.email, a.admin.name, "REASONING THAT STAYS", "OP-SECRET-12", "Our own words", "captured thread", item["id"], pa):
        assert private not in said


# -- what arrives ----------------------------------------------------------------------------------------------

def test_an_overlap_is_flagged_here_and_the_partner_never_learns_of_it(pair):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    tid = _share(a, pa)
    listed = b.good("GET", "/sharing")
    [t] = listed["rows"]
    assert t["id"] == tid and t["status"] == "TO_PLACE" and [s["id"] for s in t["similar"]] == [pb] and "999999999999101" in t["similar"][0]["match"]
    assert b.good("GET", "/auth/me")["counts"]["sharing"] == 1
    [alert] = b.rows("SELECT message FROM alert WHERE kind = 'SHARE'")
    assert "something in common" in alert["message"]
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    assert a.rows("SELECT 1 FROM share_state WHERE NOT ours") == [] and a.rows("SELECT 1 FROM alert WHERE kind = 'SHARE'") == []


def test_somebody_who_may_not_open_the_matching_profile_is_not_told_that_there_is_one(pair):
    a, b = pair
    _actor(b, "other_name__", visibility="RESTRICTED")
    _share(a, _actor(a))
    with b.tx() as conn:
        outsider, low = make.user(conn), make.user(conn, clearance="GREEN")
    with b.here():
        [t] = Browser(outsider).get("/sharing").json()["rows"]
        assert t["similar"] == []
        assert Browser(low).get("/sharing").json()["rows"] == []                       # nor of an AMBER share at all
        error(Browser(low).get(f"/sharing/{t['id']}"), 404)


def test_a_viewer_reads_and_decides_nothing(pair):
    a, b = pair
    _, pb, tid = _both(a, b)
    with b.tx() as conn:
        viewer = make.user(conn, "VIEWER")
    with b.here():
        v = Browser(viewer)
        assert v.get(f"/sharing/{tid}").status_code == 200
        for path, body in (("take", {"keys": ["status"], "number": 1}), ("deny", {"keys": ["status"], "reason": "x", "number": 1}),
                           ("keep", {"key": "verdict", "number": 1}), ("close", {"reason": "x"}),
                           ("offer", {"add": []}), ("place", {"profile_id": pb}), ("withdraw", {"reason": "x"})):
            error(v.post(f"/sharing/{tid}/{path}", json=body), 403)
        error(v.patch(f"/sharing/{tid}", json={"note": "x"}), 403)


def test_taking_makes_it_ours_with_who_said_so_and_without_their_grade(pair):
    a, b = pair
    pa = _actor(a)
    item = a.good("POST", f"/profiles/{pa}/items/text", json={"title": "Thread", "body": "A captured thread, in this story."})
    c = _claim(a, pa, item_ids=[item["id"]])
    a.good("POST", f"/items/{item['id']}/state", json={"state": "LINKED", "relevance": "MODERATE", "reason": "Same handle."})
    a.good("POST", f"/claims/{c['id']}/grade", json={"confidence": "LOW", "reliability": "B", "credibility": "2", "basis": "DIRECT_OBSERVATION", "rationale": "Seen twice."})
    a.good("POST", "/events", json={"title": "Sold a network", "kind": "SALE", "starts_on": "2026-05-04", "precision": "DAY", "classification": "AMBER", "participants": [{"profile_id": pa, "name": "", "part": "seller"}]})
    a.good("POST", f"/profiles/{pa}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "example_crew__"})
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "Sells access.", "status": "ACTIVE", "languages": ["Russian"]})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__", roles=[])
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    got = _decide(b, tid, "take", {"keys": [r["key"] for r in _rows(b, tid).values() if r["cells"][0]["to_do"] == "DECIDE"]})
    assert got["refused"] == [] and got["threads"][0]["attention"] == 0, got["refused"]
    page = b.good("GET", f"/profiles/{pb}")
    assert "glass_otter__" in [x["value"] for x in page["aliases"]] and page["profile"]["display_name"] == "other_name__"
    assert page["profile"]["summary"] == "Sells access." and page["profile"]["roles"] == ["broker"] and page["profile"]["languages"] == ["Russian"]
    mine = next(x for x in page["claims"] if x["label"] == "Role")
    assert mine["confidence"] is None and len(mine["items"]) == 1 and mine["items"][0]["state"] == "POSSIBLE"
    receipt = b.good("GET", f"/items/{mine['items'][0]['id']}")
    text = json.dumps(receipt)
    assert "Ash Intelligence told us this" in text and "Their grade: low, from 1 source" in text and "THIRD_PARTY" in text
    assert [e["title"] for e in b.good("GET", f"/events?profile_id={pb}")["rows"]] == ["Sold a network"]
    assert [x["other"]["name"] for x in page["relationships"]] == ["example_crew__"]
    firms.send(b, tid)
    cells = {w: r["cells"][0]["answer"] for w, r in _rows(a, tid).items()}
    assert {x["decision"] for x in cells.values() if x} == {"TAKEN"}


def test_what_differs_stands_side_by_side_and_taking_theirs_leaves_ours(pair):
    a, b = pair
    pa, pb, tid = _both(a, b)
    _claim(b, pb, "Ransomware affiliate")
    rows = [r for r in b.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]
    assert [bool(r["ours"]) for r in rows] == [True, False] and rows[0]["group"] == rows[1]["group"]
    _decide(b, tid, "take", {"keys": [rows[1]["key"]]})
    assert sorted(c["value"] for c in b.good("GET", f"/profiles/{pb}")["claims"]) == ["Initial access broker", "Ransomware affiliate"]


def test_a_single_field_changes_only_when_it_is_chosen_and_the_old_words_stay_in_the_record(pair):
    a, b = pair
    pa = _actor(a)
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "Theirs."})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    b.good("PATCH", f"/profiles/{pb}", json={"summary": "Ours."})
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    row = next(r for r in b.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "summary")
    assert (row["ours"]["value"], row["cells"][0]["entry"]["value"], row["cells"][0]["same"]) == ("Ours.", "Theirs.", False)
    others = [r["key"] for r in _rows(b, tid).values() if r["cells"][0]["to_do"] and r["type"] != "summary"]
    _decide(b, tid, "take", {"keys": others})
    assert b.good("GET", f"/profiles/{pb}")["profile"]["summary"] == "Ours."
    _decide(b, tid, "take", {"keys": ["summary"], "replace": True})
    assert b.good("GET", f"/profiles/{pb}")["profile"]["summary"] == "Theirs."
    assert b.rows("SELECT 1 FROM ledger WHERE action = 'PROFILE_CHANGED' AND detail::text LIKE '%%was%%'")


def test_a_denial_needs_a_reason_reaches_them_and_can_be_taken_back(pair):
    a, b = pair
    _, _, tid = _both(a, b)
    key = next(r["key"] for r in _rows(b, tid).values() if r["type"] == "claim")
    error(_decide(b, tid, "deny", ask="ask", body={"keys": [key], "reason": ""}), 400)
    _decide(b, tid, "deny", {"keys": [key], "reason": "We saw the opposite."})
    b.good("POST", f"/sharing/{tid}/undecide", json={"keys": [key]})
    assert next(r for r in _rows(b, tid).values() if r["key"] == key)["cells"][0]["to_do"] == "DECIDE"
    _decide(b, tid, "deny", {"keys": [key], "reason": "We saw the opposite."})
    firms.send(b, tid)
    cell = next(r for r in _rows(a, tid).values() if r["key"] == key)["cells"][0]
    assert cell["answer"] == {"decision": "DENIED", "reason": "We saw the opposite."} and cell["to_do"] == "ANSWER"


def test_a_partner_adds_its_own_and_we_accept_or_refuse_it(pair):
    """B denies what A says and puts its own beside it. A decides on each."""
    a, b = pair
    pa, pb, tid = _both(a, b)
    _claim(b, pb, "Ransomware affiliate")
    _claim(b, pb, "Left the forum in May", label="Last seen", section="ACTIVITY")
    theirs = _keys(b, pb, "claim")
    b.good("POST", f"/sharing/{tid}/offer", json={"add": list(theirs.values())})
    firms.send(b, tid)
    assert a.good("GET", "/sharing")["rows"][0]["attention"] == 2
    _decide(a, tid, "take", {"keys": [theirs["Last seen: Left the forum in May"]]})
    _decide(a, tid, "deny", {"keys": [theirs["Role: Ransomware affiliate"]], "reason": "We hold on to broker."})
    firms.send(a, tid)
    assert sorted(c["value"] for c in a.good("GET", f"/profiles/{pa}")["claims"]) == ["Initial access broker", "Left the forum in May"]
    cells = {r["key"]: r["cells"][0]["answer"] for r in b.good("GET", f"/sharing/{tid}")["rows"]}
    assert cells[theirs["Role: Ransomware affiliate"]] == {"decision": "DENIED", "reason": "We hold on to broker."}
    assert cells[theirs["Last seen: Left the forum in May"]]["decision"] == "TAKEN"


def test_a_new_profile_can_begin_with_what_they_shared(pair):
    a, b = pair
    pa = _actor(a)
    _claim(a, pa)
    tid = _share(a, pa)
    keys = [r["key"] for r in _rows(b, tid).values()]
    got = _decide(b, tid, "profile", {"subject_basis": "Shared by a partner, and active here.", "keys": keys})
    assert {k for k in keys} - set(got["taken"]) == {r["key"] for r in got["refused"]}
    page = b.good("GET", f"/profiles/{got['profile_id']}")
    assert page["profile"]["display_name"] == "glass_otter__" and page["profile"]["classification"] == "AMBER" and len(page["claims"]) == 1
    error(_decide(b, tid, "profile", ask="ask", body={"subject_basis": "Again."}), 409)


def test_taking_cannot_carry_a_label_down(pair):
    a, b = pair
    tid = _share(a, _actor(a))
    pb = _actor(b, "other_name__", classification="GREEN")
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    said = error(_decide(b, tid, "take", ask="ask", body={"keys": ["alias:glass_otter__"]}), 409)
    assert "Raise the profile's label first" in str(said["reasons"])


def test_withdrawing_reaches_them_and_deletes_nothing(pair):
    a, b = pair
    pa, pb, tid = _both(a, b)
    _decide(b, tid, "take", {"keys": ["alias:glass_otter__"]})
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "It was the wrong person."})
    firms.send(a, tid)
    [t] = b.good("GET", f"/sharing/{tid}")["threads"]
    assert t["status"] == "WITHDRAWN" and t["theirs"]["withdrawn"] == "It was the wrong person."
    assert "glass_otter__" in [x["value"] for x in b.good("GET", f"/profiles/{pb}")["aliases"]]
    error(_decide(b, tid, "take", ask="ask", body={"keys": ["role:broker"]}), 409)


# -- three firms -----------------------------------------------------------------------------------------------

@pytest.fixture
def three(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", "Cedar Team") as (a, b, c):
        for f in (a, b, c):
            f.allow()
        yield a, b, c, firms.connect(a, b), firms.connect(a, c), firms.connect(b, c)


def _green(firm, name: str) -> str:
    return _actor(firm, name, classification="GREEN")


def test_three_firms_stand_side_by_side_on_one_profile(three):
    a, b, c, (ab, _), (ac, _), _ = three
    pa, pb, pc = _actor(a), _actor(b, "birch_name__"), _actor(c, "cedar_name__")
    _claim(b, pb, "Ransomware affiliate")
    _claim(c, pc, "Initial access broker")
    _claim(a, pa, "Initial access broker")
    tb = b.good("POST", f"/profiles/{pb}/sharing", json={"partner_id": b.rows("SELECT id FROM partner WHERE name LIKE 'Ash%%'")[0]["id"].__str__(), "keys": list(_keys(b, pb).values())})["id"]
    tc = c.good("POST", f"/profiles/{pc}/sharing", json={"partner_id": str(c.rows("SELECT id FROM partner WHERE name LIKE 'Ash%%'")[0]["id"]), "keys": list(_keys(c, pc).values())})["id"]
    firms.send(b, tb), firms.send(c, tc)
    for t in (tb, tc):
        a.good("POST", f"/sharing/{t}/place", json={"profile_id": pa})
    page = a.good("GET", f"/sharing/{tb}")
    assert [t["partner"]["name"] for t in page["threads"]] == ["Birch Research", "Cedar Team"]
    role = {r["ours"]["value"] if r["ours"] else r["cells"][0]["entry"]["value"]: r for r in page["rows"] if r["type"] == "claim"}
    assert [x["same"] for x in role["Initial access broker"]["cells"]] == [False, True] and role["Ransomware affiliate"]["cells"][0]["to_do"] == "DECIDE"
    # B knows Cedar as a partner of its own, and nothing of what A has with Cedar.
    assert all("Cedar" not in json.dumps(t) for t in b.good("GET", f"/profiles/{pb}/sharing")["threads"])


def test_what_began_with_one_firm_is_one_source_whoever_passed_it_on(three):
    a, b, c, *_ = three
    to = lambda f, n: str(f.rows("SELECT id FROM partner WHERE name LIKE %s", n + "%")[0]["id"])  # noqa: E731
    pa, pb, pc = _green(a, "one_name__"), _green(b, "two_name__"), _green(c, "three_name__")
    _claim(a, pa, "Sells access to hospitals")
    key = _keys(a, pa, "claim")["Role: Sells access to hospitals"]
    t_ab, t_ac = _share(a, pa, [key], to(a, "Birch")), _share(a, pa, [key], to(a, "Cedar"))
    b.good("POST", f"/sharing/{t_ab}/place", json={"profile_id": pb})
    _decide(b, t_ab, "take", {"keys": [key]})
    t_bc = _share(b, pb, [key], to(b, "Cedar"))
    for t in (t_ac, t_bc):
        c.good("POST", f"/sharing/{t}/place", json={"profile_id": pc})
    cells = {t["partner"]["name"]: n for n, t in enumerate(c.good("GET", f"/sharing/{t_bc}")["threads"])}
    [row] = [r for r in c.good("GET", f"/sharing/{t_bc}")["rows"] if r["key"] == key]
    assert row["cells"][cells["Birch Research"]]["entry"]["origin"] == ["Ash Intelligence"]
    _decide(c, t_ac, "take", {"keys": [key]})
    with c.tx() as conn:
        ash = value(conn, "SELECT encode(sha256(public_key), 'hex') FROM partner WHERE name LIKE 'Ash%%'")
        assert sharing._source(conn, (ash,)) == value(conn, "SELECT i.origin_group FROM share_receipt r JOIN item i ON i.id = r.item_id")
    # Told a second time, by Birch, it is the same source and not a second one.
    _decide(c, t_bc, "take", {"keys": [key]}, ask="ask")
    groups = c.rows("SELECT i.origin_group, r.origin FROM share_receipt r JOIN item i ON i.id = r.item_id")
    assert len({g["origin_group"] for g in groups}) == 1 and all(g["origin"] == [ash] for g in groups)
    # Put to somebody else it is the word of Birch alone: Ash said nothing of that one.
    other = firms.profile(c, "four_name__", classification="GREEN")
    with c.tx() as conn:
        conn.execute("UPDATE share_thread SET profile_id = %s WHERE id = %s", (other, t_bc))
    [row] = [r for r in c.good("GET", f"/sharing/{t_bc}")["rows"] if r["key"] == key]
    assert [x["entry"]["origin"] for x in row["cells"] if x["entry"]] == [["Birch Research"]]
    # And it does not go back to A, which said it first.
    said = error(b.ask("POST", f"/sharing/{t_ab}/offer", json={"add": [key]}), 409)
    assert "came from this firm" in str(said["reasons"])


def test_what_was_told_to_us_under_amber_is_not_passed_on(three):
    a, b, c, *_ = three
    to = lambda f, n: str(f.rows("SELECT id FROM partner WHERE name LIKE %s", n + "%")[0]["id"])  # noqa: E731
    pa, pb = _actor(a, "one_name__"), _actor(b, "two_name__")
    _claim(a, pa, "Sells access to hospitals")
    key = _keys(a, pa, "claim")["Role: Sells access to hospitals"]
    tid = _share(a, pa, [key, "alias:one_name__"], to(a, "Birch"))
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    _decide(b, tid, "take", {"keys": [key, "alias:one_name__"]})
    for k in (key, "alias:one_name__"):
        said = error(b.ask("POST", f"/profiles/{pb}/sharing", json={"partner_id": to(b, "Cedar"), "keys": [k]}), 409)
        assert "theirs to pass on" in str(said["reasons"])


# -- a partner that misbehaves ---------------------------------------------------------------------------------

def _forge(b, a, tid: str | None = None, *, key=None, number=1, **changes) -> dict:
    """What a partner that runs changed software could send: signed with its own key, and shaped as it likes."""
    import uuid
    with b.tx() as conn:
        k = signing.current(conn)
        body = json.dumps({"v": 1, "thread": tid or str(uuid.uuid4()), "number": number, "at": "2026-12-01T10:00:00+00:00", "from": k.fingerprint, "to": _fp(a), "title": "forged__",
                           "kind": "INDIVIDUAL", "label": "AMBER", "entries": [{"type": "alias", "value": "forged__", "label": "AMBER", "origin": [k.fingerprint]}]} | changes).encode()
        import base64
        return {"body": base64.b64encode(body).decode(), "signature": signing.sign(conn, sharing._SIGNED + body)[1].hex(), "key": (key or k.public).hex()}


def _fp(firm) -> str:
    with firm.tx() as conn:
        return signing.current(conn).fingerprint


def _feed(a, *states, **more) -> dict:
    with a.here():
        from correl8.db import one, transaction
        with transaction() as conn, partners.guarded(conn):
            out = sharing.absorb(conn, one(conn, "SELECT * FROM partner WHERE state = 'ACTIVE'"), {"states": list(states), **more})
        a.heard()
        return out


def _feed_with_key(a, b, *states) -> dict:
    """With the proof a partner sends of the key it signs with now."""
    [row] = a.rows("SELECT token_hash FROM partner WHERE state = 'ACTIVE'")
    with b.tx() as conn:
        proof = partners.key_proof(conn, bytes(row["token_hash"]))
    return _feed(a, *states, proof=proof)


def test_a_state_has_to_be_theirs_for_us_new_and_whole(pair):
    a, b = pair
    good = _forge(b, a)
    assert _feed(a, good) == {"problems": []}
    assert len(a.rows("SELECT 1 FROM share_state")) == 1
    assert _feed(a, good) == {"problems": []} and len(a.rows("SELECT 1 FROM share_state")) == 1                # once
    bad = [_forge(b, a, to="0" * 64), _forge(b, a, label="RED"), _forge(b, a, label="AMBER_STRICT"), _forge(b, a, number=0), _forge(b, a, number=True), _forge(b, a, title=""),
           _forge(b, a, thread="not-an-id"), _forge(b, a, entries=[{}] * (shared_entries.MOST + 1)), good | {"signature": "00" * 64}, good | {"body": "!!"}, {}, "text", None]
    for state in bad:
        assert _feed(a, state)["problems"], state
    assert len(a.rows("SELECT 1 FROM share_state")) == 1


def test_one_partner_cannot_write_into_the_thread_of_another(three):
    a, b, c, *_ = three
    to = lambda f, n: str(f.rows("SELECT id FROM partner WHERE name LIKE %s", n + "%")[0]["id"])  # noqa: E731
    tid = _share(a, _actor(a), partner=to(a, "Birch"))
    with a.here():
        from correl8.db import one, transaction
        with transaction() as conn, partners.guarded(conn):
            said = sharing.absorb(conn, one(conn, "SELECT * FROM partner WHERE name LIKE 'Cedar%%'"), {"states": [_forge(c, a, tid, number=5)]})
    assert said["problems"] == ["A state could not be read."] and a.rows("SELECT 1 FROM share_state WHERE NOT ours") == []


def test_a_new_signing_key_waits_for_a_person(pair):
    a, b = pair
    with b.tx() as conn:
        conn.execute("UPDATE signing_key SET retired_at = now()")
    # A statement alone proves nothing about who holds a key.
    assert "waits for an administrator" in _feed(a, _forge(b, a))["problems"][0] and firms.partner(a, a.partner)["offered_fingerprint"] is None
    assert "waits for an administrator" in _feed_with_key(a, b, _forge(b, a))["problems"][0]
    [p] = a.good("GET", "/partners", "boss")["partners"]
    assert p["offered_fingerprint"] == _fp(b) != p["fingerprint"] and a.rows("SELECT 1 FROM share_state") == []
    assert a.rows("SELECT 1 FROM alert WHERE kind = 'PARTNER_KEY'")
    a.good("POST", f"/partners/{p['id']}/confirm", "boss", json={"fingerprint": p["offered_fingerprint"]})
    assert _feed(a, _forge(b, a)) == {"problems": []}


def test_strange_entries_are_left_out_counted_and_made_harmless(pair):
    a, b = pair
    fp = _fp(b)
    base = {"label": "AMBER", "origin": [fp]}
    bad = [{"type": "payment", "value": "1"}, {"type": "alias"}, {"type": "alias", "value": "x" * 201}, {"type": "id", "kind": "BTC_ADDR", "value": "not an address"},
           {"type": "claim", "section": "IDENTITY", "about": "Name", "value": "Somebody"}, {"type": "claim", "section": "ATTRIBUTION", "about": "Who", "value": "Somebody"},
           {"type": "event", "kind": "SALE", "title": "x", "starts_on": "2026-13-01", "precision": "DAY"}, {"type": "tie", "relation": "OWNS_THE_MOON", "direction": "OUT", "name": "x"},
           {"type": "picture", "sha256": "zz", "size": 1, "branding": "LOGO"}, {"type": "status", "value": "WANTED"}]
    good = {"type": "alias", "value": "nice\u202ename\x07__"}
    mine = {"type": "id", "kind": "TELEGRAM_ID", "value": "u:999999999999102", "key": "alias:somebody_else", "digest": "0" * 32}
    said = _forge(b, a, entries=[x | base for x in [*bad, good, mine]] + [good | {"label": "RED", "origin": [fp]}, good | {"label": "AMBER"}, "text"])
    assert _feed(a, said) == {"problems": []}
    [t] = a.good("GET", "/sharing")["rows"]
    assert t["theirs"]["entries"] == 2 and t["theirs"]["unread"] == len(bad) + 3
    assert set(_rows(a, t["id"])) == {"Also known as: nicename__", "Telegram numeric ID u:999999999999102"}


def test_too_many_new_shares_in_a_day_are_refused(pair, monkeypatch):
    a, b = pair
    monkeypatch.setattr(sharing, "NEW_A_DAY", 3)
    said = _feed(a, *(_forge(b, a) for _ in range(5)))
    assert "No more than 3" in said["problems"][0] and len(a.rows("SELECT 1 FROM share_thread")) == 3


def test_an_installation_put_back_from_an_older_backup_goes_on_after_what_they_have(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    with b.tx() as conn:
        conn.execute("UPDATE share_thread SET their_number = 7 WHERE id = %s", (tid,))     # as B has it from before A was put back
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    a.good("PATCH", f"/sharing/{tid}", json={"note": "After the restore."})
    firms.send(a, tid)
    assert b.rows("SELECT max(number) AS n FROM share_state")[0]["n"] == 8


def test_a_firm_that_nobody_can_call_still_gets_its_answers(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch", closed=("Birch",)) as (a, b):
        a.allow(), b.allow()
        a.partner, b.partner = firms.connect(a, b)
        tid = _share(a, _actor(a))
        assert b.rows("SELECT 1 FROM share_thread") == []                   # A cannot call it
        b.good("POST", f"/partners/{b.partner}/call", "boss")
        b.work()
        assert len(b.rows("SELECT 1 FROM share_thread")) == 1
        b.good("PATCH", f"/sharing/{tid}", json={"note": "Got it."})
        firms.send(b, tid)
        assert a.good("GET", f"/sharing/{tid}")["threads"][0]["theirs"]["note"] == "Got it."
        b.good("POST", f"/partners/{b.partner}/call", "boss")
        b.work()
        assert a.good("GET", f"/sharing/{tid}")["threads"][0]["delivered"] is True


# -- the record ------------------------------------------------------------------------------------------------

def test_the_record_says_what_left_with_its_hash_and_who_pressed_send(pair):
    a, b = pair
    pa, _, tid = _both(a, b)
    [sent] = a.rows("SELECT * FROM ledger WHERE action = 'SHARE_RELEASED'")
    [state] = a.rows("SELECT encode(sha256, 'hex') AS h FROM share_state WHERE ours")
    assert sent["detail"]["sha256"] == state["h"] and str(sent["actor_id"]) == str(a.analyst.id) and str(sent["profile_id"]) == pa
    [got] = b.rows("SELECT * FROM ledger WHERE action = 'SHARE_RECEIVED'")
    assert got["actor_id"] is None and got["actor_name"] == "Ash Intelligence (partner)" and got["detail"]["sha256"] == state["h"]
    shown = a.good("GET", "/ledger?view=partners", "boss")
    assert {"SHARE_RELEASED", "PARTNER_CONFIRMED", "SHARING_ALLOWED"} <= {r["action"] for r in shown["rows"]}


def test_a_merge_takes_the_share_along_and_undoing_it_brings_it_back(pair):
    a, b = pair
    pa, _, tid = _both(a, b)
    other = firms.profile(a, "the_winner__")
    a.good("POST", f"/profiles/{other}/merge", json={"loser_id": pa, "reason": "The same person."})
    assert a.good("GET", f"/sharing/{tid}")["profile"]["id"] == other
    merge = a.good("GET", f"/profiles/{other}")["profile"]["merges"][0]["id"]
    a.good("POST", f"/merges/{merge}/undo")
    assert a.good("GET", f"/sharing/{tid}")["profile"]["id"] == pa


# -- pictures --------------------------------------------------------------------------------------------------

def _logo(firm, pid: str, color=(20, 90, 160)) -> str:
    import io

    from PIL import Image, ImageDraw
    img = Image.new("RGB", (240, 120), color)
    ImageDraw.Draw(img).ellipse((20, 20, 100, 100), fill=(250, 200, 40))
    out = io.BytesIO()
    img.save(out, "PNG")
    with firm.tx() as conn:
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'In this story.', %s)", (key, firm.admin.id))
    got = firm.good("POST", f"/profiles/{pid}/items/upload", files={"file": ("logo.png", out.getvalue(), "image/png")}, data={"kind": "IMAGE", "branding": "LOGO", "title": "Crew logo"})
    firm.work()
    return got["id"]


def test_a_picture_travels_as_the_clean_copy_and_is_read_again_before_it_is_shown(pair):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    original = _logo(a, pa)
    with b.tx() as conn:
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'In this story.', %s)", (key, b.admin.id))
    tid = _share(a, pa)
    [file] = b.rows("SELECT f.*, encode(f.sha256, 'hex') AS sha FROM share_file f")
    [item] = a.rows("SELECT encode(d.sha256, 'hex') AS display, encode(o.sha256, 'hex') AS original FROM item i JOIN blob d ON d.id = i.display_blob_id JOIN blob o ON o.id = i.blob_id WHERE i.id = %s", original)
    assert file["sha"] == item["display"] != item["original"]
    [row] = [r for r in b.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "picture"]
    assert row["cells"][0]["picture"]["shown"] is False
    error(b.ask("GET", f"/sharing/{tid}/pictures/{file['sha']}"), 404)
    b.work()
    shown = b.ask("GET", f"/sharing/{tid}/pictures/{file['sha']}")
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/webp" and shown.content[:4] == b"RIFF"
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    got = _decide(b, tid, "take", {"keys": [row["key"]]})
    assert got["refused"] == []
    b.work()
    [asset] = b.good("GET", f"/profiles/{pb}/branding")["assets"]
    assert asset["title"] == "Crew logo" and asset["branding"] == "LOGO"
    [again] = [r for r in b.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "picture"]
    assert again["ours"] and again["cells"][0]["same"] is True


def test_bytes_that_are_not_what_the_state_names_are_not_kept(pair):
    import base64
    import hashlib
    a, b = pair
    sha = hashlib.sha256(b"the real one").hexdigest()
    entry = {"type": "picture", "sha256": sha, "size": 12, "branding": "LOGO", "title": "Logo", "label": "AMBER", "origin": [_fp(b)]}
    _feed(a, _forge(b, a, entries=[entry]), files={sha: base64.b64encode(b"something else").decode(), "0" * 64: base64.b64encode(b"never named").decode()})
    assert a.rows("SELECT 1 FROM share_file") == []
    _feed(a, _forge(b, a, entries=[entry]), files={sha: base64.b64encode(b"the real one").decode()})
    assert len(a.rows("SELECT 1 FROM share_file")) == 1
    a.work()
    [row] = a.rows("SELECT shown_id, note FROM share_file")
    assert row["shown_id"] is None and row["note"]                  # no picture, so nothing is shown and it says why


# -- what a reader of this code would try ----------------------------------------------------------------------

def test_nobody_accepts_words_that_changed_while_they_were_reading(pair):
    """The key of a summary is the same whatever it says, so the statement a page showed goes with every decision."""
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "What was on the screen."})
    tid = _share(a, pa)
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    read = b.good("GET", f"/sharing/{tid}")["threads"][0]["theirs"]["number"]
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "What came a moment later."})
    firms.send(a, tid)
    for what, body in (("take", {"keys": ["summary"]}), ("deny", {"keys": ["summary"], "reason": "No."}), ("keep", {"key": "verdict"})):
        said = error(b.ask("POST", f"/sharing/{tid}/{what}", json=body | {"number": read}), 409)
        assert "while you were reading" in said["message"]
    assert b.good("GET", f"/profiles/{pb}")["profile"]["summary"] == "" and b.rows("SELECT 1 FROM share_decision") == []
    error(b.ask("POST", f"/sharing/{tid}/take", json={"keys": ["summary"]}), 400)


def test_a_partner_cannot_fill_the_disk(pair, monkeypatch):
    a, b = pair
    monkeypatch.setattr(sharing, "A_DAY", 2000)
    first = _forge(b, a, note="x" * 900)
    assert _feed(a, first) == {"problems": []}
    assert "are taken in a day" in _feed(a, _forge(b, a, note="y" * 900))["problems"][0]
    assert len(a.rows("SELECT 1 FROM share_state")) == 1


def test_a_firm_that_ended_and_connects_anew_goes_on_with_what_was_shared(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    for firm in (a, b):
        firm.good("POST", f"/partners/{firm.partner}/end", "boss", json={"reason": "A break."})
    a.partner, b.partner = firms.connect(a, b)
    b.good("PATCH", f"/sharing/{tid}", json={"note": "Here again."})
    firms.send(b, tid)
    [t] = a.good("GET", f"/profiles/{pa}/sharing")["threads"]
    assert t["id"] == tid and t["partner"]["id"] == a.partner and t["theirs"]["note"] == "Here again."


def test_calls_do_not_pile_up_in_the_queue(pair):
    a, _ = pair
    with a.here():
        sharing.watch()
        sharing.watch()
    assert a.rows("SELECT count(*) AS n FROM job WHERE kind = 'partner_sync' AND state = 'QUEUED'")[0]["n"] <= 1
    a.work()
    with a.tx() as conn:
        conn.execute("UPDATE job SET finished_at = now() - interval '2 days' WHERE kind = 'partner_sync'")
    with a.here():
        sharing.watch()
    assert a.rows("SELECT count(*) AS n FROM job WHERE kind = 'partner_sync' AND state = 'DONE'")[0]["n"] == 0


def test_what_arrives_is_shown_as_text_and_runs_nowhere(pair):
    a, b = pair
    nasty = "<img src=x onerror=alert(1)>"
    _feed(a, _forge(b, a, title=nasty, note=nasty, entries=[{"type": "alias", "value": nasty, "label": "AMBER", "origin": [_fp(b)]}]))
    got = a.ask("GET", "/sharing?which=all")
    assert got.headers["content-type"].startswith("application/json") and got.json()["rows"][0]["title"] == nasty
    assert "script-src 'self'" in got.headers["content-security-policy"]


def test_a_secret_or_a_token_is_in_no_answer_log_or_row(pair, caplog):
    a, b = pair
    with a.tx() as conn:
        from correl8.db import one
        line = partners.channel(one(conn, "SELECT * FROM partner"))
    _both(a, b)
    import base64
    everywhere = a.ask("GET", "/partners", "boss").text + a.ask("GET", "/ledger?limit=200", "boss").text + caplog.text + str(a.rows("SELECT payload FROM job"))
    assert line.token not in everywhere and base64.b32encode(line.secret).decode()[:12] not in everywhere.replace("-", "")


def test_declining_leaves_no_pictures_behind_and_keeps_the_record(pair):
    import base64
    import hashlib
    a, b = pair
    sha = hashlib.sha256(b"unwanted").hexdigest()
    entry = {"type": "picture", "sha256": sha, "size": 8, "branding": "LOGO", "title": "Logo", "label": "AMBER", "origin": [_fp(b)]}
    _feed(a, _forge(b, a, entries=[entry]), files={sha: base64.b64encode(b"unwanted").decode()})
    [t] = a.good("GET", "/sharing")["rows"]
    error(a.ask("POST", f"/sharing/{t['id']}/close", json={"reason": " "}), 400)
    a.good("POST", f"/sharing/{t['id']}/close", json={"reason": "Not ours to look at."})
    assert a.rows("SELECT 1 FROM share_file") == [] and a.rows("SELECT deleted_at FROM blob WHERE size = 8")[0]["deleted_at"]
    [t] = a.good("GET", "/sharing")["rows"]
    assert len(a.rows("SELECT 1 FROM share_state")) == 1 and t["attention"] == 0 and t["unsent"]           # they have yet to be told


def test_what_was_decided_waits_until_it_is_sent(pair):
    a, b = pair
    _, pb, tid = _both(a, b)
    todo = lambda: b.good("GET", "/sharing")["rows"]                                            # noqa: E731
    while keys := [r["key"] for r in _rows(b, tid).values() if r["cells"][0]["to_do"] == "DECIDE"]:
        _decide(b, tid, "deny", {"keys": keys, "reason": "No."})
    assert [(t["attention"], t["unsent"]) for t in todo()] == [(0, True)]
    assert b.good("GET", "/auth/me")["counts"]["sharing"] == 1 and b.good("GET", f"/profiles/{pb}")["sharing"] == 1
    firms.send(b, tid)
    assert todo() == [] and b.good("GET", "/auth/me")["counts"]["sharing"] == 0 and b.good("GET", f"/profiles/{pb}")["sharing"] == 0
    b.good("POST", f"/sharing/{tid}/close", json={"reason": "Done with it."})
    assert [(t["status"], t["unsent"]) for t in todo()] == [("CLOSED", True)]
    b.good("POST", f"/partners/{b.partner}/end", "boss", json={"reason": "No more."})
    assert todo() == []                                                                         # nothing can be sent to them any more


def test_the_preview_says_what_is_new_to_them_and_what_they_lose(pair):
    a, _ = pair
    pa = _actor(a)
    keys = list(_keys(a, pa).values())
    tid = _share(a, pa, keys[:2])
    a.good("POST", f"/sharing/{tid}/offer", json={"add": [keys[2]], "drop": [keys[0]]})
    look = a.good("GET", f"/sharing/{tid}/preview")
    words = {r["key"]: r["ours"]["words"] for r in a.good("GET", f"/profiles/{pa}/sharing")["rows"] if r["ours"]}
    assert {e["words"]: e["new"] for e in look["entries"]} == {words[keys[1]]: False, words[keys[2]]: True}
    assert look["dropped"] == [words[keys[0]]]
    a.good("POST", f"/sharing/{tid}/offer", json={"add": [keys[0]], "drop": [keys[2]]})
    assert a.good("GET", f"/sharing/{tid}")["threads"][0]["unsent"] is False                     # as it was: there is nothing to send
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "All of it."})
    assert a.good("GET", f"/sharing/{tid}/preview")["dropped"] == []


def test_a_new_profile_can_begin_with_more_entries_than_are_added_in_one_go(pair, monkeypatch):
    a, b = pair
    tid = _share(a, _actor(a))
    keys = [r["key"] for r in _rows(b, tid).values() if r["cells"][0]["entry"]]
    monkeypatch.setattr(sharing, "TAKE_AT_ONCE", 1)
    got = _decide(b, tid, "profile", {"subject_basis": "Shared by a partner, and active here.", "keys": keys})
    assert len(keys) > 1 and not [r for r in got["refused"] if "at a time" in r["why"]]
    assert set(got["taken"]) | {r["key"] for r in got["refused"]} >= set(keys)


def test_a_paused_firm_is_named_and_nothing_is_prepared_for_it(pair):
    a, _ = pair
    pa = _actor(a)
    a.good("POST", f"/partners/{a.partner}/pause", "boss")
    page = a.good("GET", f"/profiles/{pa}/sharing")
    assert [p["state"] for p in page["partners"]] == ["PAUSED"]
    error(a.ask("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": list(_keys(a, pa).values())}), 409)


def test_once_sent_there_is_nothing_left_to_send(pair):
    a, _ = pair
    tid = _share(a, _actor(a))
    [t] = a.good("GET", f"/sharing/{tid}")["threads"]
    assert t["draft"]["changed"] is False and t["delivered"] is True and t["status"] == "UP_TO_DATE"
    a.good("PATCH", f"/sharing/{tid}", json={"note": "One more word."})
    assert a.good("GET", f"/sharing/{tid}")["threads"][0]["draft"]["changed"] is True


def test_the_same_words_are_the_same_whatever_else_each_firm_noted(pair):
    """Seen on a screen: one firm had said how it knows, the other had not, and the page offered to add the claim a second time."""
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    _claim(a, pa, "Sells access to company networks", stance="OBSERVED", valid_from="2026-02-01")
    _claim(b, pb, "  sells access to Company networks ", stance="STATED")
    for firm, pid, role in ((a, pa, "admin"), (b, pb, "")):
        firm.good("POST", f"/profiles/{pid}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "example_crew__", "role": role})
    for firm, pid, end in ((a, pa, "2026-05-09"), (b, pb, None)):
        firm.good("POST", "/events", json={"title": "Sold a network", "kind": "SALE", "starts_on": "2026-05-04", "ends_on": end, "precision": "DAY", "classification": "AMBER",
                                           "participants": [{"profile_id": pid, "name": "", "part": "seller"}]})
    tid = _share(a, pa)
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    rows = b.good("GET", f"/sharing/{tid}")["rows"]
    for kind in ("claim", "tie"):
        [row] = [r for r in rows if r["type"] == kind]
        assert row["ours"] and row["cells"][0]["same"] is True and row["cells"][0]["to_do"] is None
    # Another end is another thing to say, and stands beside ours.
    assert sorted(bool(r["ours"]) for r in rows if r["type"] == "event") == [False, True]


# -- a key is made for chosen profiles and groups ---------------------------------------------------------------

@pytest.fixture
def chosen(monkeypatch):
    """Ash made its key for Birch with one actor and one group with its members. `make(name)` adds a profile at Ash."""
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research") as (a, b):
        a.allow(), b.allow()
        a.one = firms.profile(a, "chosen__one")
        a.crew = firms.profile(a, "chosen__crew", kind="GROUP")
        a.member = firms.profile(a, "crew__member")
        a.other = firms.profile(a, "never__chosen")
        a.good("POST", f"/profiles/{a.member}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_id": a.crew})
        a.partner, b.partner = firms.connect(a, b, scope=[{"profile_id": a.one}, {"profile_id": a.crew, "members": True}])
        yield a, b


def _try(firm, pid: str):
    return firm.ask("POST", f"/profiles/{pid}/sharing", json={"partner_id": firm.partner, "keys": list(_keys(firm, pid, "alias").values())})


def test_a_key_carries_only_the_profiles_and_groups_it_was_made_for(chosen):
    a, b = chosen
    assert [(s["profile"]["display_name"], s["members"]) for s in firms.partner(a, a.partner)["scope"]] == [("chosen__crew", True), ("chosen__one", False)]
    for pid in (a.one, a.crew, a.member):
        tid = _try(a, pid)
        assert tid.status_code == 200, tid.text
        firms.send(a, tid.json()["id"])
    assert "was not chosen for this firm" in error(_try(a, a.other), 409)["message"]
    assert {r["title"] for r in b.rows("SELECT title FROM share_thread")} == {"chosen__one", "chosen__crew", "crew__member"}
    page = a.good("GET", f"/profiles/{a.other}/sharing")
    assert [p["covers"] for p in page["partners"]] == [False]


def test_a_key_made_without_choosing_carries_nothing(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        pid = firms.profile(a, "chosen__one")
        made = a.good("POST", "/partners", "boss", json={"name": "Birch", "most": "AMBER"})
        assert made["partner"]["everything"] is False and made["partner"]["scope"] == []
        b.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"]})
        a.partner = made["partner"]["id"]
        a.good("POST", f"/partners/{a.partner}/confirm", "boss", json={"fingerprint": firms.partner(a, a.partner)["fingerprint"]})
        error(_try(a, pid), 409)


def test_a_group_without_its_members_is_the_group_alone_and_a_member_who_left_is_out(chosen):
    a, _ = chosen
    later = firms.profile(a, "joined__later")
    error(_try(a, later), 409)
    tie = a.good("POST", f"/profiles/{later}/relationships", json={"type": "AFFILIATE_OF", "direction": "OUT", "other_id": a.crew})
    assert _try(a, later).status_code == 200
    a.good("PATCH", f"/relationships/{tie['id']}", json={"valid_to": "2026-01-01"})
    error(a.ask("POST", f"/profiles/{later}/sharing", json={"partner_id": a.partner, "keys": ["alias:joined__later"]}), 409)
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"scope": [{"profile_id": a.crew, "members": False}]})
    error(_try(a, a.member), 409)
    assert _try(a, a.crew).status_code == 200
    # A tie that a machine suggested, or that points the other way, makes nobody a member.
    with a.tx() as conn:
        rival = make.profile(conn, a.analyst, "rival__one")
        conn.execute("UPDATE partner_scope SET members = true")
        conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, suggested, explanation, created_by)
                        VALUES (%s, 'rival__one', %s, 'chosen__crew', 'MEMBER_OF', 1, true, 'Found in a list.', %s)""", (rival["id"], a.crew, a.analyst.id))
        assert value(conn, "SELECT partner_may_get(%s, %s)", (a.partner, rival["id"])) is False


def test_taking_a_profile_off_the_key_holds_back_what_was_released_and_still_lets_a_withdrawal_out(chosen):
    a, b = chosen
    tid = _try(a, a.one).json()["id"]
    a.good("POST", f"/sharing/{tid}/release", json={"mark": a.good("GET", f"/sharing/{tid}/preview")["mark"]})
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"scope": []})
    a.work()
    assert b.rows("SELECT 1 FROM share_thread") == []
    shown = a.good("GET", f"/sharing/{tid}")
    assert shown["threads"][0]["partner"]["covers"] is False and all("not chosen" in r["cells"][0]["stays"] for r in shown["rows"] if r["ours"])
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"scope": [{"profile_id": a.one}]})
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    assert len(b.rows("SELECT 1 FROM share_state")) == 1
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"scope": []})
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "It was not meant for them."})
    firms.send(a, tid)
    assert b.good("GET", "/sharing?which=all")["rows"][0]["theirs"]["withdrawn"] == "It was not meant for them."


def test_the_database_refuses_an_unchosen_profile_whatever_the_code_says(chosen):
    import psycopg
    a, _ = chosen
    tid = _try(a, a.one).json()["id"]
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"scope": []})
    for body, refused in (('{"entries": [{"type": "alias"}]}', True), ('{"entries": [], "title": "chosen__one"}', True), ('{"entries": [], "title": ""}', False)):
        try:
            with a.tx() as conn:
                conn.execute("""INSERT INTO share_state (thread_id, ours, number, label, body, sha256, signature, signed_by)
                                VALUES (%s, true, 9, 'CLEAR', %s, sha256('x'), 'x', sha256('x'))""", (tid, body.encode()))
            assert not refused, body
        except psycopg.errors.InsufficientPrivilege as exc:
            assert refused and "was not chosen" in str(exc)


def test_answering_what_they_sent_needs_no_profile_of_ours_on_the_key(chosen):
    a, b = chosen
    pb = firms.profile(b, "theirs__one")
    tid = _share(b, pb)
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": a.other})
    a.good("PATCH", f"/sharing/{tid}", json={"note": "Nothing of ours to add."})
    _decide(a, tid, "deny", {"keys": ["alias:theirs__one"], "reason": "Not the same person."})
    firms.send(a, tid)
    [row] = a.rows("SELECT body, holds FROM share_state WHERE ours")
    assert row["holds"] is False and "never__chosen" not in bytes(row["body"]).decode()
    assert b.good("GET", f"/sharing/{tid}")["threads"][0]["theirs"]["note"] == "Nothing of ours to add."


def test_the_choice_keeps_the_rules_of_who_may_see_what(chosen):
    """An administrator who may not open a chosen profile is not told of it, and does not take it off by saving what they see."""
    a, _ = chosen
    hidden = firms.profile(a, "hidden__one", visibility="RESTRICTED")
    error(a.ask("PATCH", f"/partners/{a.partner}", "boss", json={"scope": [{"profile_id": hidden}]}), 404)
    with a.tx() as conn:
        conn.execute("INSERT INTO partner_scope (partner_id, profile_id, added_by) VALUES (%s, %s, %s)", (a.partner, hidden, a.admin.id))
    assert "hidden__one" not in a.ask("GET", "/partners", "boss").text and hidden not in a.ask("GET", "/partners", "boss").text
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"scope": []})
    assert [str(r["profile_id"]) for r in a.rows("SELECT profile_id FROM partner_scope")] == [hidden]
    error(a.ask("PATCH", f"/partners/{a.partner}", "boss", json={"scope": [{"profile_id": a.one, "members": True}]}), 400)        # an actor has no members
    error(a.ask("PATCH", f"/partners/{a.partner}", "desk", json={"scope": []}), 403)
    with a.here():
        a.boss.stale()
    error(a.ask("PATCH", f"/partners/{a.partner}", "boss", json={"everything": True}), 403, "confirm")


def test_each_profile_has_it_in_its_history_when_it_was_opened_for_a_firm(chosen):
    a, _ = chosen
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"scope": [{"profile_id": a.crew, "members": True}]})
    said = [(r["detail"]["name"], r["detail"]["chosen"]) for r in a.rows("SELECT detail FROM ledger WHERE action = 'PARTNER_SCOPE' AND profile_id = %s ORDER BY seq", a.one)]
    assert said == [("Birch Research", True), ("Birch Research", False)]
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"everything": True})
    assert _try(a, a.other).status_code == 200
    assert a.rows("SELECT detail FROM ledger WHERE action = 'PARTNER_CHANGED' ORDER BY seq DESC LIMIT 1")[0]["detail"]["now"] == {"everything": True}


@pytest.mark.parametrize("label", ["AMBER_STRICT", "RED"])
def test_a_tie_is_as_secret_as_what_it_rests_on(pair, label):
    """Evidence raises the label of a tie's claim and not of the tie, so reading only the tie let it out under TLP:AMBER."""
    a, b = pair
    pa = _actor(a)
    item = a.good("POST", f"/profiles/{pa}/items/text", json={"title": "A list", "body": "Who belongs to whom, in this story."})
    a.good("PATCH", f"/items/{item['id']}", json={"classification": label})
    a.good("POST", f"/profiles/{pa}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "strict_crew__", "item_ids": [item["id"]]})
    [row] = [r for r in a.good("GET", f"/profiles/{pa}/sharing")["rows"] if r["type"] == "tie"]
    assert row["ours"]["label"] == label
    said = error(a.ask("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": [row["key"]]}), 409)
    assert "never leaves this firm" in str(said["reasons"])
    _share(a, pa, _keys(a, pa, "alias").values())
    assert "strict_crew__" not in bytes(b.rows("SELECT body FROM share_state")[0]["body"]).decode()
