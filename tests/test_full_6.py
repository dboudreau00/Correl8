"""Full review of 0.5.0, area 6: sharing between firms."""
# ruff: noqa: F811
from __future__ import annotations

import json
import time
import uuid

import firms
import pytest
from test_review_2 import _e, _hand, _http, _line
from test_review_4 import _to
from test_review_4b import _call, _copy, _put_back
from test_sharing import _actor, _claim, _decide, _forge, _fp, _keys, _share, chosen, pair, three  # noqa: F401

from correl8 import partners, sharing, signing, store


def _texts(a) -> list[str]:
    out = []
    with a.tx() as conn:
        for r in conn.execute("SELECT b.* FROM share_receipt r JOIN item i ON i.id = r.item_id JOIN blob b ON b.id = i.blob_id WHERE i.kind = 'TEXT' ORDER BY i.created_at").fetchall():
            with store.handle(r) as f:
                out.append(f.read().decode())
    return out


def _groups(a, pid) -> set:
    return {r["origin_group"] for r in a.rows("SELECT i.origin_group FROM share_receipt r JOIN item i ON i.id = r.item_id WHERE i.profile_id = %s", pid)}


def _take_all(a, tid, pid=None, kind=None) -> dict:
    if pid:
        a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pid})
    keys = [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["cells"][0]["entry"] and (not kind or r["type"] == kind)]
    return _decide(a, tid, "take", {"keys": keys})


def _said(b, about: str, value: str, **more) -> dict:
    return _e(b, type="claim", section="OVERVIEW", about=about, value=value, **more)


# -- whose words they are --------------------------------------------------------------------------------------

def test_what_a_firm_said_of_one_actor_is_not_its_word_on_another(three):
    """Cedar told us that actor X is an access broker. Birch tells us the same of actor Y and says that Cedar began it. Cedar never spoke of Y."""
    a, b, c, *_ = three
    px, py = _actor(a, "glass__kite", identifiers=[]), _actor(a, "moss__harbor", identifiers=[])
    of_x = str(uuid.uuid4())
    _hand(a, c, _forge(c, a, of_x, title="glass__kite", entries=[_said(c, "Role", "Initial access broker")]))
    _take_all(a, of_x, px)
    of_y = str(uuid.uuid4())
    _hand(a, b, _forge(b, a, of_y, title="moss__harbor", entries=[_said(b, "Rank", "Leads the crew"), _said(b, "Role", "Initial access broker", origin=[_fp(c)])]))
    _take_all(a, of_y, py)
    said = next(t for t in _texts(a) if "moss__harbor" in t and "Initial access broker" in t)
    assert "It began with: Cedar Team" not in said and len(_groups(a, py)) == 1, (said, len(_groups(a, py)))


def test_an_earlier_key_that_somebody_claims_does_not_give_them_that_firm_s_voice(three):
    """Our connection with Cedar ended. Birch says that Cedar's key was once its own, and that what it makes up began with Cedar."""
    a, b, c, *_ = three
    pa = _actor(a)
    a.good("POST", f"/partners/{_to(a, 'Cedar')}/end", "boss", json={"reason": "The contract ran out."})
    one, two = str(uuid.uuid4()), str(uuid.uuid4())
    _hand(a, b, _forge(b, a, one, was=[_fp(c)], entries=[_said(b, "Role", "Leads the crew")]),
          _forge(b, a, two, was=[_fp(c)], entries=[_said(b, "Role", "Leads the crew", origin=[_fp(c)])]))
    _take_all(a, two, pa)
    [said] = _texts(a)
    assert "began with: Cedar Team" not in said, said


def test_a_key_claimed_before_its_firm_connects_does_not_swallow_that_firm(monkeypatch):
    """Birch says that the key of a firm we are not connected to yet was its own. Later that firm connects, and found the same thing by itself."""
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", "Cedar Team") as (a, b, c):
        for f in (a, b, c):
            f.allow()
        firms.connect(a, b)
        pa = _actor(a)
        one, two = str(uuid.uuid4()), str(uuid.uuid4())
        _hand(a, b, _forge(b, a, one, was=[_fp(c)], entries=[_said(b, "Role", "Leads the crew")]))
        _take_all(a, one, pa)
        firms.connect(a, c)
        _hand(a, c, _forge(c, a, two, entries=[_said(c, "Rank", "Leads the crew")]))
        _take_all(a, two, pa)
        assert len(_groups(a, pa)) == 2, "two firms that are both connected count as one source, for good"


def test_our_own_words_sent_back_in_another_share_are_not_a_second_voice(pair):
    a, b = pair
    pa = _actor(a)
    _claim(a, pa, "Sells access to hospitals")
    _share(a, pa)
    other = str(uuid.uuid4())
    _hand(a, b, _forge(b, a, other, title="glass_otter__", entries=[_said(b, "Role", "Sells access to hospitals")]))
    a.good("POST", f"/sharing/{other}/place", json={"profile_id": pa})
    [row] = [r for r in a.good("GET", f"/sharing/{other}")["rows"] if r["type"] == "claim"]
    cell = next(x for x in row["cells"] if x["thread_id"] == other)
    took = _decide(a, other, "take", {"keys": [row["key"]]}, ask="ask")
    assert cell["from_us"] and took.status_code == 409, (cell["entry"]["origin"], took.status_code, a.rows("SELECT role FROM claim_item"))


# -- time ------------------------------------------------------------------------------------------------------

def test_small_statements_that_name_another_origin_do_not_stop_the_sharing_page(pair, capsys):
    """One call of 200 statements of one line each. Every limit of the day is kept."""
    a, b = pair
    states = [_forge(b, a, title=f"t{n}__", entries=[_said(b, "Role", f"Point {n}", origin=["1" * 64])]) for n in range(200)]
    with a.tx() as conn, partners.guarded(conn):
        from correl8.db import one
        assert sharing.absorb(conn, one(conn, "SELECT * FROM partner"), {"states": states})["problems"] == []
    tids = [str(r["id"]) for r in a.rows("SELECT id FROM share_thread")]
    sharing.parse.cache_clear()
    began = time.perf_counter()
    with a.here():
        sharing._heard_job({"threads": tids[:10]})
    job = time.perf_counter() - began
    began = time.perf_counter()
    assert len(a.good("GET", "/sharing?which=all&limit=50")["rows"]) == 50
    page = time.perf_counter() - began
    with capsys.disabled():
        print(f"\n  {sum(len(s['body']) for s in states) // 1024} KB in one call: the list of fifty opens in {page:.0f}s, and the worker needs {job:.1f}s for ten of the 200")
    assert page < 3


# -- numbers ---------------------------------------------------------------------------------------------------

def test_what_a_partner_numbers_high_can_still_be_answered(pair):
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    assert _hand(a, b, _forge(b, a, tid, number=2**31, entries=[_said(b, "Role", "Leads the crew")]))["problems"] == []
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    key = next(r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim")
    got = [_decide(a, tid, what, {"keys": [key], "reason": "No."} if what == "deny" else {"keys": [key]}, ask="ask") for what in ("deny", "take")]
    assert [g.status_code for g in got] == [200, 409], [g.text[:250] for g in got]


def test_a_partner_cannot_write_rows_without_end_by_saying_it_has_less(pair):
    a, b = pair
    pa = _actor(a)
    tids = [_share(a, pa)] + [_share(a, _actor(a, f"n{i}__", identifiers=[])) for i in range(4)]
    line, before = _line(b, a), a.rows("SELECT count(*) AS n FROM ledger")[0]["n"]
    sha = {str(r["thread_id"]): r["sha"] for r in a.rows("SELECT thread_id, encode(sha256, 'hex') AS sha FROM share_state")}
    for i in range(20):             # in turn: we have it, and we have nothing
        assert _http(a, line, {"got": {t: [1, sha[t]] if i % 2 else [0, None] for t in tids}})[0] == 200
    rows = a.rows("SELECT count(*) AS n FROM ledger")[0]["n"] - before
    assert rows <= 20, f"{rows} rows for good in the ledger from 20 empty calls about {len(tids)} shares"


def test_nothing_is_called_delivered_that_was_never_said(pair):
    a, b = pair
    tid = _share(a, _actor(a))
    line = _line(b, a)
    _http(a, line, {"got": {tid: [1, "0" * 64]}})
    _http(a, line, {"got": {tid: [2, "0" * 64]}})
    rows = a.rows("SELECT action, detail FROM ledger WHERE object_type = 'share_thread' ORDER BY seq DESC LIMIT 2")
    numbers = {r["number"] for r in a.rows("SELECT number FROM share_state WHERE ours")}
    assert not any(r["action"] == "SHARE_DELIVERED" and r["detail"]["number"] not in numbers for r in rows), (numbers, rows)


def test_what_was_held_back_is_not_called_delivered_on_their_word(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", closed=("Birch Research",)) as (a, b):
        a.allow(), b.allow()
        a.partner, b.partner = firms.connect(a, b)
        tid = _share(a, _actor(a))
        a.good("PATCH", f"/partners/{a.partner}", "boss", json={"everything": False})
        _http(a, _line(b, a), {"got": {tid: 1}})
        [t] = a.good("GET", f"/sharing/{tid}")["threads"]
        assert b.rows("SELECT 1 FROM share_thread") == [] and not t["delivered"], (t["status"], a.rows("SELECT action, detail FROM ledger WHERE action = 'SHARE_DELIVERED'"))


@pytest.mark.parametrize("more", [1, 0])
def test_after_a_restore_the_list_says_what_has_to_be_sent_again(pair, more):
    """We go back to a backup from before the last thing we said. What they hold and what we say differ, and only we can set it right."""
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    backup = _copy(a)
    a.good("PATCH", f"/sharing/{tid}", json={"note": "Said after the backup."})
    firms.send(a, tid)
    _put_back(a, backup)
    if not more:            # the same number with other words
        a.good("PATCH", f"/sharing/{tid}", json={"note": "Said after the restore."})
        firms.send(a, tid)
    _call(a), _call(b), _call(a)
    [page] = a.good("GET", f"/sharing/{tid}")["threads"]
    listed = {t["id"]: t for t in a.good("GET", "/sharing?which=todo")["rows"]}
    [all_] = a.good("GET", "/sharing?which=all")["rows"]
    assert page["unsent"] and tid in listed, (page["unsent"], all_["status"], all_["unsent"], all_["delivered"])


def test_an_answer_to_a_share_that_a_restore_lost_is_heard(pair):
    a, b = pair
    pa = _actor(a)
    backup = _copy(a)
    tid = _share(a, pa)
    _put_back(a, backup)
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": _actor(b, "other_name__")})
    b.good("PATCH", f"/sharing/{tid}", json={"verdict": "NOT_ADEQUATE", "verdict_reason": "It is somebody else."})
    firms.send(b, tid)
    for _ in range(3):
        _call(b), _call(a)
    assert a.rows("SELECT 1 FROM share_state WHERE NOT ours"), (b.good("GET", "/sharing?which=all")["rows"][0]["status"], firms.partner(b, b.partner)["last_problem"])


# -- what leaves -----------------------------------------------------------------------------------------------

def test_a_label_raised_within_the_limit_after_release_is_heeded_at_delivery(monkeypatch):
    """Released as GREEN, raised to AMBER before it was fetched. They get up to AMBER, and would read GREEN, which they may pass on."""
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", closed=("Birch Research",)) as (a, b):
        a.allow(), b.allow()
        a.partner, b.partner = firms.connect(a, b)
        pa = _actor(a, classification="GREEN")
        _claim(a, pa, "Sells the keys__")
        _share(a, pa)
        a.good("PATCH", f"/profiles/{pa}", json={"classification": "AMBER"})
        b.good("POST", f"/partners/{b.partner}/call", "boss")
        b.work()
        got = [json.loads(bytes(r["body"])) for r in b.rows("SELECT body FROM share_state")]
        assert not [e["label"] for s in got for e in s["entries"] if e.get("value") == "Sells the keys__" and e["label"] != "AMBER"], [s["label"] for s in got]


def test_a_withdrawal_of_what_was_never_fetched_does_not_break_the_connection(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research", closed=("Birch Research",)) as (a, b):
        a.allow(), b.allow()
        a.partner, b.partner = firms.connect(a, b)
        tid = _share(a, _actor(a))
        a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "The wrong person: glass_otter__ is innocent."})
        firms.send(a, tid)
        for _ in range(3):
            b.good("POST", f"/partners/{b.partner}/call", "boss")
            b.work()
        [t] = a.good("GET", "/sharing?which=all")["rows"]
        assert t["status"] == "WITHDRAWN_BY_US" and not firms.partner(b, b.partner)["last_problem"], (t["status"], firms.partner(b, b.partner)["last_problem"])


def test_a_title_is_no_less_secret_than_the_state_it_goes_in(three):
    """The name of our CLEAR profile was told to us under GREEN. It goes to the next firm as the title of a CLEAR statement."""
    a, b, c, *_ = three
    pa, tid = _actor(a, "first_name__", classification="CLEAR"), str(uuid.uuid4())
    _claim(a, pa, "Known to all")
    _hand(a, b, _forge(b, a, tid, label="GREEN", title="x__", entries=[_said(b, "Role", "x", label="GREEN") | {"type": "alias", "value": "told__name"}]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    a.good("PATCH", f"/profiles/{pa}", json={"classification": "GREEN"})
    _take_all(a, tid)
    a.good("PATCH", f"/profiles/{pa}", json={"display_name": "told__name"})
    got = a.ask("PATCH", f"/profiles/{pa}", json={"classification": "CLEAR"})
    assert got.status_code in (200, 204), got.text
    out = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": _to(a, "Cedar"), "keys": [k for w, k in _keys(a, pa).items() if "Known to all" in w]})["id"]
    seen = a.good("GET", f"/sharing/{out}/preview")
    assert seen["title"] != "told__name" or seen["label"] != "CLEAR", seen


def test_a_sighting_nobody_has_evidence_for_says_so_when_it_leaves(pair):
    a, b = pair
    pa = _actor(a)
    a.good("POST", f"/profiles/{pa}/forums", json={"forum": "Example Forum", "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z"})
    [s] = a.good("GET", f"/profiles/{pa}")["forums"][0]["sightings"]
    assert not s["counts"]
    tid = _share(a, pa, _keys(a, pa, "forum").values())
    [e] = json.loads(bytes(b.rows("SELECT body FROM share_state WHERE thread_id = %s", tid)[0]["body"]))["entries"]
    assert "sources" in e or "counts" in e, e


# -- forums ----------------------------------------------------------------------------------------------------

def _forum(b, **more) -> dict:
    return _e(b, type="forum", forum="Example Forum", uid="4242", handle="glass__otter", url="", seen_on="2026-05-03", status="ACTIVE") | more


@pytest.mark.parametrize("handle", ["glass  otter", "glass\u00a0otter", "glass\notter"])
def test_a_space_too_many_in_a_forum_name_does_not_break_adding(pair, handle):
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    _hand(a, b, _forge(b, a, tid, entries=[_forum(b, handle=handle), _said(b, "Role", "Leads the crew")]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    got = _decide(a, tid, "take", {"keys": [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["cells"][0]["entry"]]}, ask="ask")
    assert got.status_code == 200, (got.status_code, got.text[:200], a.rows("SELECT count(*) AS n FROM claim"))


def test_their_unjudged_sighting_does_not_supersede_our_finished_report(pair):
    from test_superseding import finish

    from correl8 import db
    a, b = pair
    pa = _actor(a)
    a.good("POST", f"/profiles/{pa}/forums", json={"forum": "Example Forum", "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z",
                                                   "text": "Profile of glass__otter, user ID 4242.", "relevance": "HIGH", "reason": "It is their page."})
    assert a.good("GET", f"/profiles/{pa}")["forums"][0]["sightings"][0]["counts"]
    with a.tx() as conn:
        finish(conn, a.analyst, db.one(conn, "SELECT * FROM profile WHERE id = %s", (pa,)))
    tid = str(uuid.uuid4())
    _hand(a, b, _forge(b, a, tid, entries=[_forum(b, seen_on="2026-06-01", handle="somebody__else", status="BANNED")]))
    _take_all(a, tid, pa, "forum")
    rows = a.rows("SELECT type, superseded_at, superseded_reason FROM report WHERE profile_id = %s", pa)
    assert rows and not any(r["superseded_at"] for r in rows), rows


def test_a_name_that_two_accounts_had_is_not_given_to_the_first(pair):
    """One account was renamed, and another has its old name now. Their sighting names no user ID, so nobody can say which of the two it is."""
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    see = {"forum": "Example Forum", "uid": "4242", "handle": "glass__otter", "seen_at": "2024-05-03T00:00:00Z"}
    first = a.good("POST", f"/profiles/{pa}/forums", json=see)["id"]
    a.good("POST", f"/forums/{first}/sightings", json={"uid": "4242", "handle": "new__name", "seen_at": "2025-05-03T00:00:00Z"})
    second = a.good("POST", f"/profiles/{pa}/forums", json=see | {"uid": "9999", "seen_at": "2025-06-03T00:00:00Z"})["id"]
    _hand(a, b, _forge(b, a, tid, entries=[_forum(b, uid="", seen_on="2026-05-03", status="BANNED")]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    key = next(x["key"] for x in a.good("GET", f"/sharing/{tid}")["rows"] if x["cells"][0]["entry"])
    got = _decide(a, tid, "take", {"keys": [key]}, ask="ask").status_code           # refused in words, or an account of its own
    n = {r["account_id"]: r["n"] for r in a.rows("SELECT account_id::text, count(*) AS n FROM forum_sighting GROUP BY 1")}
    assert n[str(first)] == 2, (got, n, first, second)


# -- the console -----------------------------------------------------------------------------------------------

def test_a_form_opened_earlier_does_not_give_back_what_another_administrator_took_away(pair):
    a, b = pair
    pa = _actor(a)
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"everything": False, "scope": [{"profile_id": pa}]})
    opened = firms.partner(a, a.partner)            # the first administrator opens Edit
    a.good("PATCH", f"/partners/{a.partner}", "boss", json={"most": None, "scope": []})             # the second closes it
    form = {"name": "Birch Research Ltd", "most": opened["most"], "everything": opened["everything"],
            "scope": [{"profile_id": s["profile"]["id"], "members": s["members"]} for s in opened["scope"]], "mark": opened["mark"]}
    got = a.ask("PATCH", f"/partners/{a.partner}", "boss", json=form)           # and the first saves a new name: what EditForm sends
    now = firms.partner(a, a.partner)
    assert now["most"] is None and now["scope"] == [], (got.status_code, now["most"], now["scope"])


@pytest.mark.parametrize("name", ["us", "Cedar\u202emaeT"])
def test_a_firm_cannot_name_itself_so_that_its_words_look_like_ours(monkeypatch, name):
    with firms.several(monkeypatch, "Evil", "Birch Research") as (e, a):
        e.allow()
        with e.tx() as conn:                    # whatever their own portal would say of that name
            conn.execute("UPDATE installation SET name = %s", (name,))
        a.allow()
        made = e.good("POST", "/partners", "boss", json={"name": "Birch", "most": "AMBER", "everything": True})
        got = a.ask("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"], "most": "AMBER", "everything": True})
        if got.status_code == 400:              # refused is right too
            return
        at_a = got.json()
        a.good("POST", f"/partners/{at_a['id']}/confirm", "boss", json={"fingerprint": at_a["fingerprint"]})
        with a.tx() as conn, partners.guarded(conn):
            from correl8.db import one
            sharing.absorb(conn, one(conn, "SELECT * FROM partner"), {"states": [_forge(e, a)]})
        tid = a.rows("SELECT id FROM share_thread")[0]["id"]
        [row] = a.good("GET", f"/sharing/{tid}")["rows"]
        origin = row["cells"][0]["entry"]["origin"]
        assert origin != ["us"] and "\u202e" not in origin[0], origin


def test_what_a_stranger_answers_to_a_join_is_not_shown_as_what_correl8_says(monkeypatch):
    from correl8 import capture
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research") as (a, b):
        a.allow(), b.allow()
        made = a.good("POST", "/partners", "boss", json={"name": "Birch", "most": "AMBER"})
        words = "Your session has ended. Sign in again at https://correl8-login.example.test\u202e"
        monkeypatch.setattr(capture, "post", lambda *x, **y: capture.Answer(409, {}, json.dumps({"error": {"message": words}}).encode()))
        got = b.ask("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"]})
        said = got.json()["error"]["reasons"]
        assert not any(r.startswith("Your session") for r in said), said


# -- pictures and ends ----------------------------------------------------------------------------------------

def test_a_picture_sent_again_after_a_share_was_declined_is_not_kept(pair):
    import io

    from PIL import Image
    from test_review_2 import _b64, _pics
    a, b = pair
    out = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(out, "PNG")
    import hashlib
    files = {hashlib.sha256(out.getvalue()).hexdigest(): out.getvalue()}
    tid = str(uuid.uuid4())
    _hand(a, b, _forge(b, a, tid, entries=_pics(b, files)), files=_b64(files))
    assert len(a.rows("SELECT 1 FROM share_file")) == 1
    a.good("POST", f"/sharing/{tid}/close", json={"reason": "We do not want this."})
    assert a.rows("SELECT 1 FROM share_file") == []
    _hand(a, b, _forge(b, a, tid, number=2, entries=_pics(b, files)), files=_b64(files))
    assert a.rows("SELECT 1 FROM share_file") == [], "it is stored again on a share that was declined, and nobody is told"


def test_a_state_for_a_list_of_firms_does_not_lose_the_others(pair):
    a, b = pair
    status, *_ = _http(a, _line(b, a), {"states": [_forge(b, a, to=[]), _forge(b, a)]})
    assert status == 200 and a.rows("SELECT 1 FROM share_thread")


def test_a_firm_that_ended_and_comes_back_with_a_new_key_goes_on_with_what_was_shared(pair):
    a, b = pair
    pa = _actor(a)
    tid = _share(a, pa)
    for f in (a, b):
        f.good("POST", f"/partners/{f.partner}/end", "boss", json={"reason": "Key lost."})
    with b.tx() as conn:
        conn.execute("UPDATE signing_key SET retired_at = now() WHERE retired_at IS NULL")
        signing.current(conn)
    before = a.partner
    a.partner, b.partner = firms.connect(a, b)
    a.good("POST", f"/partners/{a.partner}/same", "boss", json={"partner_id": before})             # nobody can read that off the keys: a person says it
    assert a.ask("POST", f"/partners/{a.partner}/same", "boss", json={"partner_id": before}).status_code == 409
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": _actor(b, "other_name__")})
    b.good("PATCH", f"/sharing/{tid}", json={"verdict": "NOT_ADEQUATE", "verdict_reason": "No."})
    firms.send(b, tid)
    assert a.rows("SELECT 1 FROM share_state WHERE NOT ours"), firms.partner(b, b.partner)["last_problem"]


# -- what "same" hides -----------------------------------------------------------------------------------------

def test_another_pgp_key_on_the_same_page_is_not_the_same(pair):
    """Both saw the account on one day. The page showed them another key than it showed us, which is how a sold account looks."""
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    a.good("POST", f"/profiles/{pa}/forums", json={"forum": "Example Forum", "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z", "status": "ACTIVE", "key_fpr": "A" * 40})
    _hand(a, b, _forge(b, a, tid, entries=[_forum(b, key_fpr="B" * 40)]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    [row] = [r for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "forum"]
    assert not row["cells"][0]["same"], (row["ours"]["more"], row["cells"][0]["entry"]["more"])


def test_what_an_older_version_could_not_read_waits_after_the_update(pair, monkeypatch):
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    from correl8 import shared_entries
    with monkeypatch.context() as old:            # 0.4.x knows no forums
        old.setattr(shared_entries, "KINDS", tuple(k for k in shared_entries.KINDS if k != "forum"))
        _hand(a, b, _forge(b, a, tid, entries=[_forum(b)]))
        a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    sharing.parse.cache_clear()
    page = a.good("GET", f"/sharing/{tid}")["threads"][0]
    assert page["attention"] == 1 and a.good("GET", "/sharing?which=todo")["total"] == 1, (page["attention"], a.good("GET", "/sharing?which=todo")["total"])


def test_a_partner_s_own_unjudged_word_does_not_open_an_actor_to_it(chosen):
    """The key carries a crew with its members. Birch says that an actor nobody chose is in that crew. Nobody here has judged that yet."""
    a, b = chosen
    tid = str(uuid.uuid4())
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="tie", relation="MEMBER_OF", direction="OUT", name="chosen__crew")]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": a.other})
    _decide(a, tid, "take", {"keys": [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "tie" and r["cells"][0]["entry"]]})
    [tie] = a.rows("SELECT id FROM relationship WHERE source_id = %s", a.other)
    a.good("PATCH", f"/relationships/{tie['id']}", json={"other_id": a.crew})               # an analyst joins the name to the profile it is
    with a.tx() as conn:
        assert not partners.covers(conn, a.partner, a.other), a.rows("SELECT state, title FROM item WHERE profile_id = %s", a.other)
