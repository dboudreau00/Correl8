"""Review 3: what can leave, and who inside may see or do what. Each test states what should be so; those that fail are findings."""
# ruff: noqa: F811
from __future__ import annotations

import json

import firms
import make
import pytest
from api import Browser
from test_sharing import TG, _actor, _claim, _decide, _keys, _rows, _share, pair, three  # noqa: F401

from correl8.db import value

OTHER = {"type": "TELEGRAM_ID", "value": "u:999999999999202"}


def _person(firm, name, role="ANALYST", clearance="RED", **more):
    with firm.tx() as conn:
        u = make.user(conn, role, clearance=clearance, **more)
    with firm.here():
        setattr(firm, name, Browser(u))
    return u


def _said(firm, tid, ours=False) -> dict:
    rows = firm.rows("SELECT body FROM share_state WHERE thread_id = %s AND ours = %s ORDER BY number DESC LIMIT 1", tid, ours)
    return json.loads(bytes(rows[0]["body"])) if rows else None


def _everything(firm) -> str:
    return "\n".join(bytes(r["body"]).decode() for r in firm.rows("SELECT body FROM share_state WHERE NOT ours"))


def _item(firm, pid, label="AMBER", state="LINKED", **more):
    with firm.tx() as conn:
        return make.item(conn, {"id": pid}, firm.analyst, state, classification=label, **more)


def _draft(firm, pid, keys, partner=None):
    return firm.ask("POST", f"/profiles/{pid}/sharing", json={"partner_id": partner or firm.partner, "keys": list(keys)})


def _reaches(a, pid, key, at, to, word) -> bool:
    """Offer one entry to a partner, send it if that is let through, and see whether the words are in the bytes that arrived."""
    got = _draft(a, pid, [key], at)
    if got.status_code == 200:
        firms.send(a, got.json()["id"])
        to.work()
    return word in _everything(to)


# ---- 1. labels ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("label", ["RED", "AMBER_STRICT"])
def test_a_tie_that_rests_on_strict_evidence_does_not_leave(pair, label):
    a, b = pair
    pa = _actor(a)
    i = _item(a, pa, label)
    a.good("POST", f"/profiles/{pa}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "strict_crew__", "item_ids": [str(i["id"])]})
    assert a.rows("SELECT classification FROM claim WHERE section = 'GROUPS'")[0]["classification"] == label
    [row] = [r for r in a.good("GET", f"/profiles/{pa}/sharing")["rows"] if r["type"] == "tie"]
    got = _draft(a, pa, [row["key"]])
    if got.status_code == 200:
        firms.send(a, got.json()["id"])
    assert "strict_crew__" not in _everything(b)


@pytest.mark.parametrize("how", ["profile", "item"])
def test_a_label_raised_after_release_holds_back_what_was_not_fetched(monkeypatch, how):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", closed=("Birch Research",)) as (a, b):
        a.allow(), b.allow()
        a.partner, b.partner = firms.connect(a, b)
        pa = _actor(a)
        i = _item(a, pa)
        with a.tx() as conn:
            from correl8 import claims
            claims.create(conn, a.analyst, pa, section="OVERVIEW", label="Role", value_="Sells the keys__", items=[i["id"]])
        _share(a, pa)
        assert _everything(b) == ""
        if how == "profile":
            a.good("PATCH", f"/profiles/{pa}", json={"classification": "RED"})
        else:
            a.good("PATCH", f"/items/{i['id']}", json={"classification": "RED"})
            assert a.rows("SELECT classification FROM claim")[0]["classification"] == "RED"
        b.good("POST", f"/partners/{b.partner}/call", "boss")
        b.work()
        assert "Sells the keys__" not in _everything(b)


def test_withdrawing_before_it_was_fetched_holds_it_back(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", closed=("Birch Research",)) as (a, b):
        a.allow(), b.allow()
        a.partner, b.partner = firms.connect(a, b)
        tid = _share(a, _actor(a))
        a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "The wrong person."})
        b.good("POST", f"/partners/{b.partner}/call", "boss")
        b.work()
        assert "glass_otter__" not in _everything(b)


def _from_a_closed_case(a):
    """An identifier on a TEAM profile that was read from a text on a RESTRICTED one. A colleague who may not open that one does not see it."""
    hidden, pa = firms.profile(a, "hidden_case__", visibility="RESTRICTED"), _actor(a)
    i = _item(a, hidden)
    with a.tx() as conn:
        from correl8 import profiles
        profiles.add_account(conn, a.analyst, pa, **OTHER, item_id=i["id"], elsewhere=True)
    _person(a, "other")
    assert OTHER["value"] not in json.dumps(a.good("GET", f"/profiles/{pa}", "other"))
    return pa


def test_an_account_read_from_a_restricted_profile_does_not_leave_by_another(pair):
    a, b = pair
    assert not _reaches(a, _from_a_closed_case(a), f"id:{OTHER['type']}:{OTHER['value']}", a.partner, b, OTHER["value"])


def test_a_draft_does_not_show_a_colleague_what_was_read_in_a_closed_case(pair):
    a, _ = pair
    pa = _from_a_closed_case(a)
    _draft(a, pa, [f"id:{OTHER['type']}:{OTHER['value']}"])
    assert OTHER["value"] not in json.dumps(a.good("GET", f"/profiles/{pa}/sharing", "other"))


# ---- 2. the relay rule ----------------------------------------------------------------------------------------

def _told(a, b, pa, pb, *, at=None, most="AMBER"):
    """B tells A everything on pb. The thread is put to pa at A."""
    tid = _share(b, pb, partner=at)
    a.work()
    if pa:
        a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    return tid


@pytest.fixture
def relay(three):
    """A in the middle, connected to B and to C."""
    a, b, c, (ab, ba), (ac, ca), _ = three
    a.to_b, a.to_c, b.partner, c.partner = ab, ac, ba, ca
    return a, b, c


@pytest.mark.parametrize("took_the_name", [False, True])
def test_the_name_another_firm_told_us_under_amber_is_not_passed_on_as_title(relay, took_the_name):
    a, b, c = relay
    tid = _told(a, b, None, firms.profile(b, "told_in_confidence__", roles=["broker"]))
    keys = [k for k in (r["key"] for r in _rows(a, tid).values()) if took_the_name or not k.startswith("alias")]
    pid = _decide(a, tid, "profile", {"subject_basis": "Told by a partner.", "keys": keys})["profile_id"]
    _claim(a, pid, "Our own finding")
    own = [k for w, k in _keys(a, pid).items() if "Our own finding" in w]
    _share(a, pid, own, a.to_c)
    c.work()
    assert "told_in_confidence__" not in _everything(c)


def test_the_name_another_firm_told_us_is_no_entry_of_ours_either(relay):
    a, b, c = relay
    tid = _told(a, b, None, firms.profile(b, "told_in_confidence__", roles=["broker"]))
    pid = _decide(a, tid, "profile", {"subject_basis": "Told by a partner.", "keys": ["role:broker"]})["profile_id"]
    got = _draft(a, pid, ["alias:told_in_confidence__"], a.to_c)
    assert got.status_code == 409 or not _reaches(a, pid, "alias:told_in_confidence__", a.to_c, c, '"value":"told_in_confidence__"'), "sent to a third firm as an alias of ours"


def test_denying_a_newer_wording_does_not_make_the_older_one_ours(relay):
    a, b, c = relay
    pb = firms.profile(b, "other_name__")
    b.good("PATCH", f"/profiles/{pb}", json={"summary": "First words of Birch, in confidence."})
    pa = _actor(a)
    tid = _told(a, b, pa, pb)
    _decide(a, tid, "take", {"keys": ["summary"]})
    assert _draft(a, pa, ["summary"], a.to_c).status_code == 409
    b.good("PATCH", f"/profiles/{pb}", json={"summary": "Second words of Birch."})
    firms.send(b, tid)
    a.work()
    _decide(a, tid, "deny", {"keys": ["summary"], "reason": "The first was better."})
    assert a.good("GET", f"/profiles/{pa}")["profile"]["summary"] == "First words of Birch, in confidence."
    assert not _reaches(a, pa, "summary", a.to_c, c, "First words of Birch, in confidence."), "Birch's words under TLP:AMBER reach Cedar"


def test_whose_an_account_is_stays_with_who_told_us(relay):
    a, b, c = relay
    pb = firms.profile(b, "other_name__")
    b.good("POST", f"/profiles/{pb}/accounts", json={**OTHER, "held_by": "PERSON", "holder": "told_holder__"})
    pa = _actor(a)
    i = _item(a, pa)
    a.good("POST", f"/profiles/{pa}/accounts", json={**OTHER, "item_id": str(i["id"])})
    tid = _told(a, b, pa, pb)
    key = f"id:{OTHER['type']}:{OTHER['value']}"
    _decide(a, tid, "take", {"keys": [key]})
    got = _draft(a, pa, [key], a.to_c)
    if got.status_code == 200:
        firms.send(a, got.json()["id"])
        c.work()
    assert "told_holder__" not in _everything(c)


def test_an_unjudged_text_does_not_make_their_words_ours(relay):
    a, b, c = relay
    pb = firms.profile(b, "other_name__")
    _claim(b, pb, "Words of Birch in confidence")
    pa = _actor(a)
    tid = _told(a, b, pa, pb)
    key = next(r["key"] for r in _rows(a, tid).values() if r["type"] == "claim")
    _decide(a, tid, "take", {"keys": [key]})
    assert _draft(a, pa, [key], a.to_c).status_code == 409
    i = _item(a, pa, state="POSSIBLE")
    with a.tx() as conn:
        from correl8 import claims
        claims.attach(conn, a.analyst, value(conn, "SELECT id FROM claim WHERE value = 'Words of Birch in confidence'"), i["id"], "SUPPORTS")
    assert not _reaches(a, pa, key, a.to_c, c, "Words of Birch in confidence")


def test_a_split_takes_along_who_told_us(relay):
    a, b, c = relay
    pa = _actor(a)
    tid = _told(a, b, pa, firms.profile(b, "told_in_confidence__"))
    _decide(a, tid, "take", {"keys": ["alias:told_in_confidence__"]})
    alias = next(x["id"] for x in a.good("GET", f"/profiles/{pa}")["aliases"] if x["value"] == "told_in_confidence__")
    new = a.good("POST", f"/profiles/{pa}/split", json={"display_name": "second_person__", "subject_basis": "Another person.", "alias_ids": [alias]})["id"]
    assert not _reaches(a, new, "alias:told_in_confidence__", a.to_c, c, "told_in_confidence__")


def test_green_from_one_firm_is_not_clear_for_the_next(relay):
    a, b, c = relay
    a.good("PATCH", f"/partners/{a.to_c}", "boss", json={"most": "CLEAR"})
    pa = _actor(a, classification="GREEN")
    tid = _told(a, b, pa, firms.profile(b, "told_under_green__", classification="GREEN"))
    _decide(a, tid, "take", {"keys": ["alias:told_under_green__"]})
    a.good("PATCH", f"/profiles/{pa}", json={"classification": "CLEAR"})
    got = _draft(a, pa, ["alias:told_under_green__"], a.to_c)
    if got.status_code == 200:
        firms.send(a, got.json()["id"])
        c.work()
    assert "told_under_green__" not in _everything(c)


# ---- 3. the preview -------------------------------------------------------------------------------------------

def test_the_preview_shows_every_word_that_leaves(pair):
    a, b = pair
    pa = _actor(a)
    a.good("POST", f"/profiles/{pa}/accounts", json={**OTHER, "platform": "platform_word__", "first_seen": "2026-02-03"})
    a.good("POST", "/events", json={"title": "A sale", "kind": "SALE", "starts_on": "2026-05-04", "precision": "DAY", "classification": "AMBER", "summary": "summary_word__", "location": "location_word__",
                                    "participants": [{"profile_id": pa, "part": "part_word__"}]})
    tid = _draft(a, pa, _keys(a, pa).values()).json()["id"]
    shown = json.dumps(a.good("GET", f"/sharing/{tid}/preview"))
    firms.send(a, tid)
    left = _everything(b)
    words = ["platform_word__", "2026-02-03", "summary_word__", "location_word__", "part_word__"]
    assert [w for w in words if w in left and w not in shown] == []


# ---- 4. inside the firm ---------------------------------------------------------------------------------------

ID = f"id:{OTHER['type']}:{OTHER['value']}"


def _green_page(a):
    """A GREEN profile with an identifier read from a TLP:AMBER text, and somebody cleared for GREEN who may open the profile."""
    pa = _actor(a, classification="GREEN")
    i = _item(a, pa, "AMBER")
    a.good("POST", f"/profiles/{pa}/accounts", json={**OTHER, "item_id": str(i["id"])})
    _person(a, "low", clearance="GREEN")
    assert OTHER["value"] not in json.dumps(a.good("GET", f"/profiles/{pa}", "low")) + json.dumps(a.good("GET", f"/profiles/{pa}/history", "low"))
    return pa


def test_a_draft_does_not_name_what_its_reader_may_not_open(pair):
    a, _ = pair
    pa = _green_page(a)
    tid = _draft(a, pa, [ID]).json()["id"]
    assert OTHER["value"] not in json.dumps(a.good("GET", f"/sharing/{tid}", "low"))


def test_the_preview_does_not_name_what_its_reader_may_not_open(pair):
    a, _ = pair
    pa = _green_page(a)
    tid = _draft(a, pa, [ID]).json()["id"]
    assert OTHER["value"] not in json.dumps(a.good("GET", f"/sharing/{tid}/preview", "low"))


def _amber_on_green(a, b):
    """B tells A, under TLP:AMBER, something that A takes onto a GREEN profile. Somebody cleared for GREEN opens that profile."""
    pa = _actor(a, classification="GREEN")
    pb = firms.profile(b, "told_in_confidence__", identifiers=[OTHER])
    b.good("POST", f"/profiles/{pb}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "told_crew__"})
    tid = _share(b, pb)
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    _person(a, "low", clearance="GREEN")
    assert a.ask("GET", f"/sharing/{tid}", "low").status_code == 404
    return pa, tid


def test_the_history_of_a_profile_does_not_say_what_a_closed_share_holds(pair):
    a, b = pair
    pa, tid = _amber_on_green(a, b)
    _decide(a, tid, "take", {"keys": [ID]})
    _decide(a, tid, "deny", {"keys": [next(r["key"] for r in _rows(a, tid).values() if r["type"] == "tie")], "reason": "reason_word__"})
    assert OTHER["value"] not in json.dumps(a.good("GET", f"/profiles/{pa}", "low"))
    seen = json.dumps(a.good("GET", f"/profiles/{pa}/history", "low"))
    assert [w for w in (OTHER["value"], "told_crew__", "reason_word__", tid, "Birch") if w in seen] == []


def test_the_ledger_does_not_say_what_a_closed_share_holds(pair):
    a, b = pair
    pa, tid = _amber_on_green(a, b)
    _decide(a, tid, "take", {"keys": [ID]})
    _person(a, "reviewer", "REVIEWER", clearance="GREEN")
    seen = json.dumps(a.good("GET", "/ledger?view=partners&limit=200", "reviewer"))
    assert [w for w in (OTHER["value"], "told_crew__") if w in seen] == []


def test_taking_what_is_here_under_a_stricter_label_says_nothing_of_it(pair):
    """`profiles._insert_account` takes the new source and words, because a refusal would say that it is there."""
    a, b = pair
    pa = _green_page(a)
    tid = _share(b, firms.profile(b, "other_name__", identifiers=[OTHER], classification="GREEN"))
    a.good("POST", f"/sharing/{tid}/place", "low", json={"profile_id": pa})
    got = _decide(a, tid, "take", {"keys": [ID]}, "ask", who="low").json()
    assert got.get("taken") == [ID], got


def test_the_count_does_not_differ_from_what_the_reader_sees(pair):
    a, b = pair
    pa = _green_page(a)
    tid = _share(b, firms.profile(b, "other_name__", identifiers=[OTHER], classification="GREEN"))
    a.good("POST", f"/sharing/{tid}/place", "low", json={"profile_id": pa})
    page = a.good("GET", f"/sharing/{tid}", "low")
    assert page["threads"][0]["attention"] == sum(r["cells"][0]["to_do"] == "DECIDE" for r in page["rows"])


def test_an_owner_is_not_told_of_an_overlap_with_what_they_may_not_open(pair):
    a, b = pair
    low = _person(a, "low", clearance="GREEN")
    with a.here():
        pa = a.low.post("/profiles", json={"kind": "INDIVIDUAL", "display_name": "glass_otter__", "subject_basis": "In this story.", "classification": "GREEN"}).json()["id"]
    i = _item(a, pa, "RED")
    a.good("POST", f"/profiles/{pa}/accounts", json={**OTHER, "item_id": str(i["id"])})
    _share(b, firms.profile(b, "other_name__", identifiers=[OTHER], classification="GREEN"))
    assert a.rows("SELECT message FROM alert WHERE user_id = %s AND kind = 'SHARE'", low.id) == []


def test_whoever_only_reads_a_restricted_profile_cannot_take_its_share_away(pair):
    """Put to a TEAM profile, the thread and everything said on it is open to the whole firm."""
    a, b = pair
    hidden = firms.profile(a, "hidden_case__", visibility="RESTRICTED")
    tid = _share(b, _actor(b))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": hidden})
    a.good("PATCH", f"/sharing/{tid}", json={"note": "note_of_the_case__"})
    a.good("POST", f"/sharing/{tid}/offer", json={"add": ["alias:hidden_case__"]})
    firms.send(a, tid)
    reader = _person(a, "reader")
    _person(a, "other")
    with a.tx() as conn:
        conn.execute("INSERT INTO profile_access (profile_id, user_id, can_write, granted_by) VALUES (%s, %s, false, %s)", (hidden, reader.id, a.analyst.id))
    assert a.ask("POST", f"/sharing/{tid}/deny", "reader", json={"keys": ["role:broker"], "reason": "x", "number": 1}).status_code == 403
    assert a.ask("GET", f"/sharing/{tid}", "other").status_code == 404
    mine = a.good("POST", "/profiles", "reader", json={"kind": "INDIVIDUAL", "display_name": "another_one__", "subject_basis": "In this story.", "classification": "AMBER"})["id"]
    moved = a.ask("POST", f"/sharing/{tid}/place", "reader", json={"profile_id": mine})
    seen = a.ask("GET", f"/sharing/{tid}", "other")
    assert "note_of_the_case__" not in seen.text, f"moved with {moved.status_code}, and a colleague reads what was said on the case"
    assert moved.status_code == 403


def test_a_writer_who_is_not_the_owner_cannot_take_a_restricted_share_away_either(pair):
    a, b = pair
    hidden = firms.profile(a, "hidden_case__", visibility="RESTRICTED")
    tid = _share(b, _actor(b))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": hidden})
    a.good("POST", f"/sharing/{tid}/offer", json={"add": ["alias:hidden_case__"]})
    firms.send(a, tid)
    _person(a, "other")
    team = firms.profile(a, "another_one__")
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": team})
    a.good("GET", f"/sharing/{tid}", "other")
    seen = json.dumps(a.good("GET", f"/profiles/{team}/history", "other")) + json.dumps(a.good("GET", f"/sharing/{tid}", "other"))
    assert "hidden_case__" not in seen


# ---- 5. who may call what --------------------------------------------------------------------------------------

_KEYS = {"keys": ["role:broker"]}
_CONSOLE = [("GET", "/partners", None), ("PATCH", "/partners/self", {"name": "X"}), ("POST", "/partners/self/sharing", {"on": False}), ("POST", "/partners", {"name": "X"}),
            ("POST", "/partners/join", {"invitation": "x", "secret": "x"}), ("PATCH", "/partners/{p}", {"most": "AMBER"}), ("POST", "/partners/{p}/confirm", {"fingerprint": "0" * 64}),
            ("POST", "/partners/{p}/pause", None), ("POST", "/partners/{p}/resume", None), ("POST", "/partners/{p}/renew", None), ("POST", "/partners/{p}/end", {"reason": "x"}),
            ("POST", "/partners/{p}/call", None)]
_THREAD = [("GET", "", None), ("PATCH", "", {"note": "x"}), ("POST", "/offer", {"add": ["role:broker"]}), ("POST", "/take", _KEYS | {"number": 1}),
           ("POST", "/deny", _KEYS | {"number": 1, "reason": "x"}), ("POST", "/undecide", _KEYS), ("POST", "/keep", {"key": "verdict", "number": 1}), ("GET", "/preview", None),
           ("POST", "/release", {"mark": "0" * 64}), ("POST", "/withdraw", {"reason": "x"}), ("POST", "/close", {"reason": "x"}), ("POST", "/reopen", None),
           ("POST", "/profile", {"subject_basis": "x", "number": 1}), ("GET", "/pictures/" + "0" * 64, None)]


def test_nobody_but_an_administrator_with_a_fresh_code_reaches_the_console(pair):
    a, _ = pair
    before = a.rows("SELECT state, most, token_hash FROM partner"), a.rows("SELECT name, sharing FROM installation")
    for who, role in (("viewer", "VIEWER"), ("plain", "ANALYST"), ("reviewer", "REVIEWER"), ("plain_admin", "ADMIN")):
        _person(a, who, role)
    for method, path, body in _CONSOLE:
        for who in ("viewer", "plain", "reviewer"):
            got = a.ask(method, path.format(p=a.partner), who, json=body)
            assert got.status_code == 403, (who, method, path, got.text)
    got = a.ask("POST", "/partners/self/sharing", "plain_admin", json={"on": False})
    assert got.status_code == 403 and "master" in got.text
    for who in ("plain_admin", "boss"):
        with a.here():
            getattr(a, who).stale()
        for method, path, body in _CONSOLE:
            if method != "GET" and not path.endswith("/call"):
                got = a.ask(method, path.format(p=a.partner), who, json=body)
                assert got.status_code == 403, (who, method, path, got.text)
    assert before == (a.rows("SELECT state, most, token_hash FROM partner"), a.rows("SELECT name, sharing FROM installation"))


def test_a_thread_that_somebody_may_not_open_answers_as_one_that_is_not_there(pair):
    import uuid
    a, b = pair
    hidden = firms.profile(a, "hidden_case__", visibility="RESTRICTED")
    closed = _share(b, _actor(b))
    a.good("POST", f"/sharing/{closed}/place", json={"profile_id": hidden})
    a.good("POST", f"/sharing/{closed}/offer", json={"add": ["alias:hidden_case__"]})
    _person(a, "other"), _person(a, "low", clearance="GREEN"), _person(a, "plain_admin", "ADMIN")
    for who in ("other", "low", "plain_admin"):
        assert a.good("GET", "/sharing?which=all", who)["total"] == 0 and a.good("GET", "/auth/me", who)["counts"]["sharing"] == 0
        assert closed not in json.dumps(a.good("GET", "/alerts", who))
        for method, path, body in _THREAD:
            one, none = (a.ask(method, f"/sharing/{t}{path}", who, json=body) for t in (closed, uuid.uuid4()))
            assert (one.status_code, one.text) == (none.status_code, none.text) and one.status_code == 404, (who, method, path, one.text)
        got = [a.ask(m, f"/profiles/{i}/sharing", who, json=j).text for i in (hidden, uuid.uuid4()) for m, j in (("GET", None), ("POST", {"partner_id": a.partner, "keys": ["status"]}))]
        assert got[:2] == got[2:]
    seen = a.good("GET", "/ledger?view=partners&limit=200", "plain_admin")
    assert "hidden_case__" not in json.dumps(seen)


def test_a_viewer_changes_nothing_on_a_thread(pair):
    a, b = pair
    tid = _share(b, _actor(b))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": _actor(a, "other_name__")})
    _person(a, "viewer", "VIEWER")
    before = a.rows("SELECT * FROM share_thread"), a.rows("SELECT * FROM share_decision")
    for method, path, body in _THREAD:
        if method != "GET":
            got = a.ask(method, f"/sharing/{tid}{path}", "viewer", json=body)
            assert got.status_code == 403, (method, path, got.text)
    assert before == (a.rows("SELECT * FROM share_thread"), a.rows("SELECT * FROM share_decision"))


def test_an_installation_that_upgrades_does_not_share(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence") as (a,):
        assert a.rows("SELECT * FROM installation") == [] and a.rows("SELECT sharing_allowed() AS on") == [{"on": False}]
        plain = _person(a, "plain_admin", "ADMIN")
        a.good("PATCH", "/partners/self", "plain_admin", json={"name": "Ash"})
        assert a.rows("SELECT sharing FROM installation") == [{"sharing": False}]
        assert a.ask("POST", "/partners/self/sharing", "plain_admin", json={"on": True}).status_code == 403
        assert a.ask("POST", "/partners", "plain_admin", json={"name": "B", "most": "AMBER"}).status_code == 409
        assert firms.serve(a, "/api/partner/v1/sync", b"x" * 50, {"authorization": "Bearer " + "x" * 43}).status == 404
        assert plain


def test_a_reviewer_cleared_for_green_does_not_read_an_amber_share_that_is_with_no_profile(pair):
    a, b = pair
    pb = firms.profile(b, "told_in_confidence__", identifiers=[OTHER])
    tid = _share(b, pb)
    _decide(a, tid, "deny", {"keys": [ID, "alias:told_in_confidence__"], "reason": "reason_word__"})
    _person(a, "reviewer", "REVIEWER", clearance="GREEN")
    assert a.ask("GET", f"/sharing/{tid}", "reviewer").status_code == 404
    seen = json.dumps(a.good("GET", "/ledger?view=partners&limit=200", "reviewer"))
    assert [w for w in (OTHER["value"], "told_in_confidence__", "reason_word__") if w in seen] == []


def test_starting_a_share_does_not_say_that_there_is_a_closed_one(pair):
    a, b = pair
    pa, _ = _amber_on_green(a, b)
    got = a.ask("POST", f"/profiles/{pa}/sharing", "low", json={"partner_id": a.partner, "keys": ["role:broker"]})
    assert got.status_code == 200, got.text


def test_detached_and_reworded_their_claim_is_still_theirs(relay):
    a, b, c = relay
    pb = firms.profile(b, "other_name__")
    _claim(b, pb, "Words of Birch in confidence")
    pa = _actor(a)
    tid = _told(a, b, pa, pb)
    _decide(a, tid, "take", {"keys": [next(r["key"] for r in _rows(a, tid).values() if r["type"] == "claim")]})
    with a.tx() as conn:
        from correl8 import claims
        from correl8.db import one
        r = one(conn, "SELECT claim_id, item_id FROM claim_item")
        claims.detach(conn, a.analyst, r["claim_id"], r["item_id"])
        claims.edit(conn, a.analyst, r["claim_id"], value_="Words of Birch, in confidence")
    key = next(k for w, k in _keys(a, pa).items() if "Words of Birch" in w)
    assert not _reaches(a, pa, key, a.to_c, c, "Words of Birch, in confidence")


def test_our_name_for_it_goes_only_when_somebody_chose_it(pair):
    """On a share that the partner began, the title it keeps is its own. Ours is sent all the same."""
    a, b = pair
    pa = _actor(a, "our_name_for_it__")
    tid = _share(b, _actor(b))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    _claim(a, pa, "Our own finding")
    a.good("POST", f"/sharing/{tid}/offer", json={"add": [k for w, k in _keys(a, pa).items() if "Our own finding" in w]})
    firms.send(a, tid)
    b.work()
    assert "our_name_for_it__" not in _everything(b)


# ---- 6. what held ------------------------------------------------------------------------------------------------

def test_held_what_was_taken_stays_theirs_when_it_is_edited_or_merged(relay):
    a, b, c = relay
    pb = firms.profile(b, "other_name__", identifiers=[OTHER], roles=["told_role__"])
    _claim(b, pb, "Words of Birch in confidence")
    b.good("POST", f"/profiles/{pb}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_name": "told_crew__"})
    b.good("POST", "/events", json={"title": "told_event__", "kind": "SALE", "starts_on": "2026-05-04", "precision": "DAY", "classification": "AMBER", "summary": "",
                                    "participants": [{"profile_id": pb, "part": ""}]})
    pa = _actor(a)
    tid = _told(a, b, pa, pb)
    _decide(a, tid, "take", {"keys": [r["key"] for r in _rows(a, tid).values() if r["cells"][0]["to_do"] == "DECIDE"]})
    claim = next(x["id"] for x in a.good("GET", f"/profiles/{pa}")["claims"] if x["value"] == "Words of Birch in confidence")
    a.good("PATCH", f"/claims/{claim}", json={"value": "Words of Birch, put otherwise"})
    event = a.rows("SELECT id FROM event")[0]["id"]
    a.good("PATCH", f"/events/{event}", json={"title": "told_event__ and more"})
    winner = firms.profile(a, "the_winner__")
    a.good("POST", f"/profiles/{winner}/merge", json={"loser_id": pa, "reason": "The same person."})
    page = a.good("GET", f"/profiles/{winner}/sharing")
    theirs = {w: k for w, k in _keys(a, winner).items() if any(x in w for x in ("told_", "Words of Birch", OTHER["value"], "other_name__"))}
    assert len(theirs) == 5, page          # a merge leaves the roles of the one that was merged behind
    got = {w: _draft(a, winner, [k], a.to_c).status_code for w, k in theirs.items()}
    assert set(got.values()) == {409}, got


def test_held_off_paused_and_lowered_between_release_and_delivery(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", closed=("Birch Research",)) as (a, b):
        a.allow(), b.allow()
        a.partner, b.partner = firms.connect(a, b)
        _share(a, _actor(a))

        def fetch():
            b.ask("POST", f"/partners/{b.partner}/call", "boss")
            b.work()
            return _everything(b)
        a.good("PATCH", f"/partners/{a.partner}", "boss", json={"most": "GREEN"})
        assert fetch() == ""
        a.good("PATCH", f"/partners/{a.partner}", "boss", json={"most": None})
        assert fetch() == ""
        a.good("PATCH", f"/partners/{a.partner}", "boss", json={"most": "AMBER"})
        a.good("POST", f"/partners/{a.partner}/pause", "boss")
        assert fetch() == ""
        a.good("POST", f"/partners/{a.partner}/resume", "boss")
        a.good("POST", "/partners/self/sharing", "boss", json={"on": False})
        assert fetch() == ""
        a.good("POST", "/partners/self/sharing", "boss", json={"on": True})
        assert "glass_otter__" in fetch()


def test_held_a_profile_that_was_raised_or_closed_after_the_preview_is_not_released(pair):
    a, b = pair
    pa = _actor(a)
    tid = _draft(a, pa, _keys(a, pa).values()).json()["id"]
    mark = a.good("GET", f"/sharing/{tid}/preview")["mark"]
    a.good("PATCH", f"/profiles/{pa}", json={"classification": "RED"})
    assert a.ask("POST", f"/sharing/{tid}/release", json={"mark": mark}).status_code == 409
    a.good("PATCH", f"/profiles/{pa}", json={"classification": "AMBER"})
    with a.tx() as conn:
        other = make.user(conn)
        conn.execute("UPDATE profile SET visibility = 'RESTRICTED', owner_id = %s WHERE id = %s", (other.id, pa))
        conn.execute("INSERT INTO profile_access (profile_id, user_id, can_write, granted_by) VALUES (%s, %s, true, %s)", (pa, a.analyst.id, other.id))
    assert a.ask("POST", f"/sharing/{tid}/release", json={"mark": mark}).status_code == 409
    with a.here():
        a.desk.stale()
    assert a.ask("POST", f"/sharing/{tid}/release", json={"mark": mark}).status_code == 403
    assert _everything(b) == ""


def test_held_a_database_from_the_release_before_does_not_share_after_the_upgrade(scratch, connect, monkeypatch):
    from correl8 import migrate, partners
    from correl8.errors import Refused
    app, owner = scratch
    files = migrate.migration_files()
    with connect(owner, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    monkeypatch.setattr(migrate, "migration_files", lambda: [f for f in files if f[0] < "0027"])
    migrate.migrate(owner, app)
    with connect(app) as conn:
        u = make.user(conn, "ADMIN")
        make.profile(conn, u)
    with connect(owner, autocommit=True) as conn:
        conn.execute("UPDATE app_user SET is_master = true")
    monkeypatch.setattr(migrate, "migration_files", lambda: files)
    assert any(f.startswith("0027") for f in migrate.migrate(owner, app))
    with connect(app) as conn:
        assert not partners.allowed(conn) and value(conn, "SELECT count(*) FROM partner") == 0
        with pytest.raises(Refused):
            partners.invite(conn, u, name="Birch Research", most="AMBER")
