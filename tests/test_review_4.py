"""Review 4: whether the work of an honest firm stays right. Each test says what should happen, and fails where it does not."""
# ruff: noqa: F811
from __future__ import annotations

import json

import firms
from api import error
from test_sharing import TG, _actor, _claim, _decide, _fp, _keys, _page, _rows, _share, pair, three  # noqa: F401
from wallets import btc

from correl8 import shared_entries, sharing
from correl8.db import value


def _to(f, name: str) -> str:
    return str(f.rows("SELECT id FROM partner WHERE name LIKE %s AND state <> 'ENDED'", name + "%")[0]["id"])


def _place(f, tid, pid):
    f.good("POST", f"/sharing/{tid}/place", json={"profile_id": pid})


def _todo(f, tid) -> list[str]:
    return [r["key"] for r in f.good("GET", f"/sharing/{tid}")["rows"] if any(c["to_do"] == "DECIDE" for c in r["cells"])]


def _cell(f, tid, key) -> dict:
    page = f.good("GET", f"/sharing/{tid}")
    n = next(i for i, t in enumerate(page["threads"]) if t["id"] == tid)
    return next(r for r in page["rows"] if r["key"] == key)["cells"][n]


def _profile(f, pid) -> dict:
    return f.good("GET", f"/profiles/{pid}")


# -- ours is overwritten -------------------------------------------------------------------------------------

def test_add_all_does_not_replace_our_summary_and_status(pair):
    """`Add all N` sends every key that is to be decided. The design: adding theirs never removes ours."""
    a, b = pair
    pa = _actor(a)
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "Theirs.", "status": "DORMANT"})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    b.good("PATCH", f"/profiles/{pb}", json={"summary": "Ours, written over two weeks.", "status": "ACTIVE"})
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": _todo(b, tid)})
    p = _profile(b, pb)["profile"]
    assert (p["summary"], p["status"]) == ("Ours, written over two weeks.", "ACTIVE")


def test_add_all_does_not_change_whose_an_identifier_is(pair):
    a, b = pair
    pa = _actor(a, identifiers=[TG | {"held_by": "OTHER", "holder": "Example Hospital"}])
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": _todo(b, tid)})
    [acc] = _profile(b, pb)["accounts"]
    assert (acc["held_by"], acc["strong"]) == ("ACTOR", True)


def test_words_told_under_amber_do_not_ride_out_on_our_own_identifier(three):
    """We hold a wallet from evidence of our own. Birch says under AMBER whose it is, and we take that. Cedar must not get it as ours."""
    a, b, c, *_ = three
    wallet = {"type": "BTC_ADDR", "value": btc("r4")}
    pb = _actor(b, "two_name__", identifiers=[wallet | {"held_by": "OTHER", "holder": "Example Hospital"}])
    tid = _share(b, pb, _keys(b, pb, "id").values(), _to(b, "Ash"))
    pa = a.good("POST", "/profiles", json={"kind": "INDIVIDUAL", "display_name": "one_name__", "subject_basis": "Sells access to networks, in this story.",
                                          "classification": "AMBER", "identifiers": [wallet], "text": f"Pay to {wallet['value']} please."})["id"]
    _place(a, tid, pa)
    [key] = _todo(a, tid)
    _decide(a, tid, "take", {"keys": [key]})
    got = a.ask("POST", f"/profiles/{pa}/sharing", json={"partner_id": _to(a, "Cedar"), "keys": [key]})
    if got.status_code == 200:
        firms.send(a, got.json()["id"])
    told = [json.loads(bytes(r["body"])) for r in c.rows("SELECT body FROM share_state WHERE NOT ours")]
    assert not any("Example Hospital" in json.dumps(s) for s in told), [e for s in told for e in s["entries"]]


def test_our_own_alias_stays_ours_when_theirs_is_added_as_well(pair):
    """Two people at once: one writes the alias down from our own work, the other presses Add a moment later."""
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    key = "alias:glass_otter__"
    read = b.good("GET", f"/sharing/{tid}")["threads"][0]["theirs"]["number"]
    b.good("POST", f"/profiles/{pb}/aliases", json={"value": "glass_otter__", "note": "From our own intercept."})
    b.ask("POST", f"/sharing/{tid}/take", json={"keys": [key], "number": read})
    with b.tx() as conn:
        from correl8.db import one
        mine = {e["key"]: e for e in shared_entries.of_profile(conn, b.analyst, one(conn, "SELECT * FROM profile WHERE id = %s", (pb,)))}
    assert mine[key]["origin"] == [_fp(b)] and mine[key]["from_partner"] == []


def test_adding_the_same_entries_twice_adds_them_once(pair):
    """Two analysts with the same page open both press Add."""
    a, b = pair
    pa = _actor(a)
    _claim(a, pa)
    a.good("POST", "/events", json={"title": "Sold a network", "kind": "SALE", "starts_on": "2026-05-04", "precision": "DAY", "classification": "AMBER",
                                    "participants": [{"profile_id": pa, "name": "", "part": "seller"}]})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    keys = [k for k in _todo(b, tid) if k.startswith(("claim", "event"))]
    assert len(keys) == 2
    _decide(b, tid, "take", {"keys": keys})
    _decide(b, tid, "take", {"keys": keys}, ask="ask")
    got = (len(_profile(b, pb)["claims"]), b.good("GET", f"/events?profile_id={pb}")["total"])
    assert got == (1, 1)


def test_a_denial_is_not_replaced_by_a_page_from_before_it(pair):
    """One analyst denies with a reason. Another, whose page is older, presses Add all."""
    a, b = pair
    pa = _actor(a)
    _claim(a, pa)
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    page = b.good("GET", f"/sharing/{tid}")
    old = [r["key"] for r in page["rows"] if r["cells"][0]["to_do"] == "DECIDE"]
    claim = next(k for k in old if k.startswith("claim"))
    _decide(b, tid, "deny", {"keys": [claim], "reason": "Our source inside says the opposite."})
    b.ask("POST", f"/sharing/{tid}/take", json={"keys": old, "number": page["threads"][0]["theirs"]["number"]})
    d = _cell(b, tid, claim)["decision"]
    assert d["decision"] == "DENIED" and _profile(b, pb)["claims"] == []


# -- whose words they are ------------------------------------------------------------------------------------

def _told_alias(a, b) -> tuple[str, str]:
    """Birch holds an alias that Ash told it under AMBER. (Birch's profile, the thread)"""
    pa = _actor(a, "one_name__")
    tid = _share(a, pa, ["alias:one_name__"], _to(a, "Birch"))
    pb = _actor(b, "two_name__")
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": ["alias:one_name__"]})
    error(b.ask("POST", f"/profiles/{pb}/sharing", json={"partner_id": _to(b, "Cedar"), "keys": ["alias:one_name__"]}), 409)
    return pb, tid


def test_splitting_a_profile_does_not_make_what_a_partner_told_us_ours(three):
    a, b, c, *_ = three
    pb, _ = _told_alias(a, b)
    alias = next(x["id"] for x in _profile(b, pb)["aliases"] if x["value"] == "one_name__")
    new = b.good("POST", f"/profiles/{pb}/split", json={"display_name": "part_of_it__", "subject_basis": "Somebody else after all.", "alias_ids": [alias]})["id"]
    got = b.ask("POST", f"/profiles/{new}/sharing", json={"partner_id": _to(b, "Cedar"), "keys": ["alias:one_name__"]})
    if got.status_code == 200:
        firms.send(b, got.json()["id"])
    assert got.status_code == 409, [json.loads(bytes(r["body"]))["entries"] for r in c.rows("SELECT body FROM share_state WHERE NOT ours")]


def test_undoing_a_merge_does_not_make_what_a_partner_told_us_ours(three):
    a, b, _, *_ = three
    pa = _actor(a, "one_name__")
    tid = _share(a, pa, ["alias:one_name__"], _to(a, "Birch"))
    loser, winner = _actor(b, "two_name__"), firms.profile(b, "the_winner__")
    _place(b, tid, loser)
    b.good("POST", f"/profiles/{winner}/merge", json={"loser_id": loser, "reason": "The same person."})
    _decide(b, tid, "take", {"keys": ["alias:one_name__"]})
    merge = b.good("GET", f"/profiles/{winner}")["profile"]["merges"][0]["id"]
    b.good("POST", f"/merges/{merge}/undo")
    assert "one_name__" in [x["value"] for x in _profile(b, winner)["aliases"]]              # it stayed with the winner
    got = b.ask("POST", f"/profiles/{winner}/sharing", json={"partner_id": _to(b, "Cedar"), "keys": ["alias:one_name__"]})
    cell = _cell(b, tid, "alias:one_name__")
    assert got.status_code == 409 and cell["decision"] is None, (got.status_code, cell["decision"], cell["same"])


def test_the_name_a_partner_gave_under_amber_does_not_leave_as_the_title(three):
    a, b, c, *_ = three
    pa = _actor(a, "name_told_by_ash__")
    tid = _share(a, pa, None, _to(a, "Birch"))
    got = _decide(b, tid, "profile", {"subject_basis": "Shared by a partner, and active here.", "keys": [r["key"] for r in _rows(b, tid).values()]})
    pb = got["profile_id"]
    _claim(b, pb, "Something Birch found out by itself")
    firms.send(b, b.good("POST", f"/profiles/{pb}/sharing", json={"partner_id": _to(b, "Cedar"), "keys": list(_keys(b, pb, "claim").values())})["id"])
    [row] = c.rows("SELECT title FROM share_thread")
    assert row["title"] != "name_told_by_ash__"


def test_a_summary_we_wrote_ourselves_since_is_ours_to_say(pair):
    a, b = pair
    pa = _actor(a)
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "First words of Ash.", "status": "ACTIVE"})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": ["summary", "status"]})
    b.good("PATCH", f"/profiles/{pb}", json={"summary": "Birch found out that he was arrested in May.", "status": "ARRESTED"})
    got = b.ask("POST", f"/sharing/{tid}/offer", json={"add": ["summary", "status"]})
    assert got.status_code == 200, got.json()


# -- an answer to other words --------------------------------------------------------------------------------

def test_an_objection_to_what_we_said_before_is_not_held_against_what_we_say_now(pair):
    a, b = pair
    pa = _actor(a)
    a.good("PATCH", f"/profiles/{pa}", json={"status": "ACTIVE"})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    _decide(b, tid, "deny", {"keys": ["status"], "reason": "He was arrested in May."})
    firms.send(b, tid)
    assert _cell(a, tid, "status")["to_do"] == "ANSWER"
    a.good("PATCH", f"/profiles/{pa}", json={"status": "ARRESTED"})              # the objection was right, so we changed it ourselves
    firms.send(a, tid)
    cell = _cell(a, tid, "status")
    assert cell["to_do"] is None and cell["answer"] is None, cell


def test_what_they_added_before_is_not_said_of_what_we_say_now(pair):
    a, b = pair
    pa = _actor(a)
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "He sells access."})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": ["summary"]})
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "He sells nothing. It was his brother."})
    firms.send(a, tid)
    b.good("PATCH", f"/sharing/{tid}", json={"note": "Thank you."})             # nobody at Birch has decided on the new words
    firms.send(b, tid)
    cell = _cell(a, tid, "summary")
    assert cell["answer"] is None, cell["answer"]


def test_keeping_ours_answers_the_words_it_was_said_about_and_no_others(pair):
    a, b = pair
    pa = _actor(a)
    a.good("PATCH", f"/profiles/{pa}", json={"status": "ACTIVE"})
    tid = _share(a, pa)
    _place(b, tid, _actor(b, "other_name__"))
    _decide(b, tid, "deny", {"keys": ["status"], "reason": "That is not so."})
    firms.send(b, tid)
    _decide(a, tid, "keep", {"key": "status", "reason": "He posted yesterday."})
    firms.send(a, tid)
    a.good("PATCH", f"/profiles/{pa}", json={"status": "RETIRED"})
    firms.send(a, tid)
    _decide(b, tid, "deny", {"keys": ["status"], "reason": "That is not so."})
    firms.send(b, tid)
    assert _cell(a, tid, "status")["to_do"] == "ANSWER"


# -- one origin counts once ----------------------------------------------------------------------------------

def _link(f, item_id) -> None:
    f.good("POST", f"/items/{item_id}/state", json={"state": "LINKED", "relevance": "MODERATE", "reason": "It concerns this actor."})


def _receipts(f) -> list[dict]:
    return f.rows("SELECT r.item_id, r.origin, i.origin_group, i.title, i.state FROM share_receipt r JOIN item i ON i.id = r.item_id ORDER BY i.created_at, i.id")


def test_an_unjudged_possible_at_a_partner_does_not_make_two_sources_of_one(three):
    """As above, seen from the grade: Cedar counts Ash's one claim as two independent sources."""
    a, b, c, *_ = three
    pa, pb, pc = (_actor(f, n, classification="GREEN") for f, n in ((a, "one_name__"), (b, "two_name__"), (c, "three_name__")))
    _claim(a, pa, "Sells access to hospitals")
    [key] = _keys(a, pa, "claim").values()
    t_ab, t_ac = _share(a, pa, [key], _to(a, "Birch")), _share(a, pa, [key], _to(a, "Cedar"))
    _place(b, t_ab, pb)
    _decide(b, t_ab, "take", {"keys": [key]})
    [claim] = _profile(b, pb)["claims"]
    item = b.good("POST", f"/profiles/{pb}/items/text", json={"title": "Not looked at yet", "body": "A page that nobody here has judged, in this story."})
    b.good("PUT", f"/claims/{claim['id']}/items/{item['id']}", json={"role": "SUPPORTS"})
    t_bc = _share(b, pb, [key], _to(b, "Cedar"))
    _place(c, t_ac, pc)
    _place(c, t_bc, pc)
    _decide(c, t_ac, "take", {"keys": [key]})
    _decide(c, t_bc, "take", {"keys": [key]}, ask="ask")
    receipts = _receipts(c)
    first = _profile(c, pc)["claims"][0]["id"]
    for r in receipts:
        _link(c, r["item_id"])
        c.ask("PUT", f"/claims/{first}/items/{r['item_id']}", json={"role": "SUPPORTS"})
    c.good("POST", f"/items/{receipts[0]['item_id']}/seal", json={})
    got = next(x for x in _profile(c, pc)["claims"] if x["id"] == first)
    assert len(got["items"]) == 2
    assert got["cap"] == "MODERATE" and "It has one independent source." in got["cap_reasons"], (got["cap"], got["cap_reasons"], [r["origin"] == [_fp(b)] for r in receipts])


def test_what_a_partner_found_to_be_one_source_with_ours_is_not_passed_on_as_its_own(three):
    """Birch's analyst says that Birch's own text is a repost of what Ash told it: one source. Birch still tells Cedar that it began with Birch."""
    a, b, c, *_ = three
    pa, pb = (_actor(f, n, classification="GREEN") for f, n in ((a, "one_name__"), (b, "two_name__")))
    _claim(a, pa, "Sells access to hospitals")
    [key] = _keys(a, pa, "claim").values()
    t_ab = _share(a, pa, [key], _to(a, "Birch"))
    _place(b, t_ab, pb)
    _decide(b, t_ab, "take", {"keys": [key]})
    [claim] = _profile(b, pb)["claims"]
    item = b.good("POST", f"/profiles/{pb}/items/text", json={"title": "The same thread", "body": "A page that says the same, in this story."})
    _link(b, item["id"])
    b.good("PUT", f"/claims/{claim['id']}/items/{item['id']}", json={"role": "SUPPORTS"})
    b.good("POST", f"/items/{item['id']}/same-source-as", json={"item_id": str(_receipts(b)[0]["item_id"])})
    _share(b, pb, [key], _to(b, "Cedar"))
    [row] = c.rows("SELECT body FROM share_state WHERE NOT ours")
    assert _fp(a) in json.loads(bytes(row["body"]))["entries"][0]["origin"]


def _three_claims(a, b):
    pa, pb = _actor(a, "one_name__"), _actor(b, "two_name__")
    for n in range(3):
        _claim(a, pa, f"Statement number {n}", label=f"Point {n}")
    tid = _share(a, pa, _keys(a, pa, "claim").values(), _to(a, "Birch"))
    _place(b, tid, pb)
    return pb, tid, sorted(_keys(a, pa, "claim").items())


def test_setting_one_receipt_apart_does_not_split_what_comes_later(pair):
    """An analyst says that the first receipt is a source of its own. The third one then joins it, and not the second: one firm counts as two
    under claims nobody set apart."""
    a, b = pair
    pb, tid, keys = _three_claims(a, b)
    _decide(b, tid, "take", {"keys": [keys[0][1]]})
    _decide(b, tid, "take", {"keys": [keys[1][1]]})
    first, second = _receipts(b)
    assert first["origin_group"] == second["origin_group"]
    b.good("POST", f"/items/{first['item_id']}/same-source-as", json={"item_id": None})
    _decide(b, tid, "take", {"keys": [keys[2][1]]})
    first, second, third = _receipts(b)
    assert third["origin_group"] == second["origin_group"]


def test_two_firms_stay_two_sources_after_something_that_both_began(three):
    """Cedar gets an entry that began with Ash and Birch together. From then on Ash and Birch are one source to Cedar."""
    a, b, c, *_ = three
    pc = _actor(c, "three_name__")
    _share(a, _actor(a, "one_name__"), None, _to(a, "Cedar"))
    with c.tx() as conn:
        fa, fb = (value(conn, "SELECT encode(sha256(public_key), 'hex') FROM partner WHERE name LIKE %s", (n + "%",)) for n in ("Ash", "Birch"))
        from correl8 import items
        tid = value(conn, "SELECT id FROM share_thread")
        groups = []
        for n, origin in enumerate(((fa, fb), (fa,), (fb,))):
            row = items.add_text(conn, c.analyst, pc, title="Shared", body=f"Receipt {n}", provenance_class="THIRD_PARTY", authority="x")
            g = sharing._source(conn, tuple(sorted(origin)))
            sharing._came_from(conn, c.analyst, row["id"], {"id": tid}, {"number": 1}, tuple(sorted(origin)), "AMBER", g)
            groups.append(g)
    assert groups[1] != groups[2]


def test_a_partner_that_changed_its_key_is_one_source_with_what_others_passed_on_from_it(three):
    """Ash told Birch something, then got a new signing key. Cedar hears the old words from Birch, and Ash itself under the new key."""
    a, b, c, *_ = three
    # Cedar's connection with Ash is made only after the change, as with a firm that joins later.
    for f, n in ((c, "Ash"), (a, "Cedar")):
        f.good("POST", f"/partners/{_to(f, n)}/end", "boss", json={"reason": "Not yet."})
    pa, pb, pc = (_actor(f, n, classification="GREEN") for f, n in ((a, "one_name__"), (b, "two_name__"), (c, "three_name__")))
    _claim(a, pa, "Sells access to hospitals")
    [key] = _keys(a, pa, "claim").values()
    t_ab = _share(a, pa, [key], _to(a, "Birch"))
    _place(b, t_ab, pb)
    _decide(b, t_ab, "take", {"keys": [key]})
    with a.tx() as conn:
        conn.execute("UPDATE signing_key SET retired_at = now() WHERE retired_at IS NULL")
    _fp(a)
    firms.connect(a, c)
    # That the firm with the new key is the one from before is for a person to say. Somebody who only claims it looks the same.
    ended, now = (str(c.rows(f"SELECT id FROM partner WHERE name LIKE 'Ash%%' AND state {x} 'ENDED'")[0]["id"]) for x in ("=", "<>"))
    c.good("POST", f"/partners/{now}/same", "boss", json={"partner_id": ended})
    t_bc, t_ac = _share(b, pb, [key], _to(b, "Cedar")), _share(a, pa, [key], _to(a, "Cedar"))
    for t in (t_bc, t_ac):
        _place(c, t, pc)
        _decide(c, t, "take", {"keys": [key]}, ask="ask")
    got = _receipts(c)
    assert len(got) == 2 and len({r["origin_group"] for r in got}) == 1, got


# -- what is left behind, and what the receipt says -----------------------------------------------------------

def test_a_receipt_says_only_what_was_added(pair):
    a, b = pair
    pa = _actor(a, roles=["broker"])
    _claim(a, pa)
    a.good("POST", f"/profiles/{pa}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "example_crew__", "valid_to": "2020-01-01"})
    tid = _share(a, pa)
    pb = _actor(b, "other_name__", roles=[f"role {n}" for n in range(50)])         # one more does not fit
    _place(b, tid, pb)
    got = _decide(b, tid, "take", {"keys": _todo(b, tid)})
    assert [r["key"] for r in got["refused"]] == ["role:broker"], got["refused"]
    [receipt] = _receipts(b)
    text = json.dumps(b.good("GET", f"/items/{receipt['item_id']}"))
    assert "Added here" in text and "Role: broker" not in text


def test_nothing_of_a_batch_that_was_refused_whole_stays_on_the_profile(pair):
    a, b = pair
    pa = _actor(a, roles=["broker"], classification="GREEN")
    with a.tx() as conn:
        from correl8 import claims
        claims.create(conn, a.analyst, pa, section="OVERVIEW", label="Role", value_="Initial access broker", classification="AMBER")
    tid = _share(a, pa, [k for w, k in _keys(a, pa).items() if k.startswith(("claim", "role"))])
    pb = _actor(b, "other_name__", roles=[f"role {n}" for n in range(50)])
    _place(b, tid, pb)
    got = _decide(b, tid, "take", {"keys": _todo(b, tid)})
    assert len(got["taken"]) == 1 and len(got["refused"]) == 1
    texts = [json.dumps(b.good("GET", f"/items/{r['item_id']}")) for r in _receipts(b)]
    assert len(texts) == 1, f"{len(texts)} receipts for one entry that was added"


def test_what_was_removed_again_is_not_told_to_them_as_added(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    _decide(b, tid, "take", {"keys": ["alias:glass_otter__"]})
    alias = next(x["id"] for x in _profile(b, pb)["aliases"] if x["value"] == "glass_otter__")
    b.good("DELETE", f"/aliases/{alias}")
    firms.send(b, tid)
    answer = _cell(a, tid, "alias:glass_otter__")["answer"]
    assert answer is None or answer["decision"] != "TAKEN", answer


def test_the_record_of_adding_and_denying_says_how_many(pair, monkeypatch):
    a, b = pair
    monkeypatch.setattr(sharing, "TAKE_AT_ONCE", 250)           # more than the record lists by name
    pa = _actor(a)
    with a.tx() as conn:
        from correl8 import profiles
        for n in range(230):
            profiles.add_alias(conn, a.analyst, pa, f"alias_number_{n}__")
    tid = _share(a, pa)
    pb = _actor(b, "other_name__")
    _place(b, tid, pb)
    got = _decide(b, tid, "take", {"keys": _todo(b, tid)})
    [row] = b.rows("SELECT detail FROM ledger WHERE action = 'SHARE_TAKEN'")
    d = row["detail"]
    assert len(got["taken"]) in (len(d["entries"]), d.get("taken"), d.get("count")), (len(got["taken"]), len(d["entries"]), {k: v for k, v in d.items() if k != "entries"})
