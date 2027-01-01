"""Reviewer 2: a partner that is connected and confirmed, and runs changed software. Each test says what should happen, and fails."""
# ruff: noqa: F811
from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
import uuid

import firms
import pytest
from api import error  # noqa: F401
from test_sharing import _actor, _claim, _decide, _feed, _forge, _fp, _keys, _rows, _share, pair, three  # noqa: F401

from correl8 import partners, sharing, store
from correl8.db import one

# -- helpers ---------------------------------------------------------------------------------------------------

def _line(b, a):
    """B's end of its connection with A."""
    with b.tx() as conn:
        return partners.channel(one(conn, "SELECT * FROM partner WHERE name = %s", (a.name,)))


def _http(a, line, said: dict):
    """One real call to A with whatever B likes in it. (status, the opened answer, seconds)"""
    sealed = line.seal("sync", json.dumps(said).encode())
    assert len(sealed) <= partners.LIMIT, len(sealed)
    began = time.perf_counter()
    got = firms.serve(a, f"{partners.PREFIX}/sync", sealed, {"Authorization": f"Bearer {line.token}", "Content-Type": "application/octet-stream"})
    took = time.perf_counter() - began
    return got.status, json.loads(line.open("sync", got.body, answers=sealed[12:24])[0]) if got.status == 200 else got.body, took


def _hand(a, b, *states, **more) -> dict:
    """What one named partner says, straight into `absorb`."""
    with a.tx() as conn, partners.guarded(conn):
        out = sharing.absorb(conn, one(conn, "SELECT * FROM partner WHERE name = %s", (b.name,)), {"states": list(states), **more})
    a.heard()
    return out


def _e(b, **e) -> dict:
    return {"label": "AMBER", "origin": [_fp(b)]} | e


def _junk(n: int, size: int = 20) -> dict[str, bytes]:
    made = [hashlib.shake_256(str(i).encode()).digest(size) for i in range(n)]
    return {hashlib.sha256(x).hexdigest(): x for x in made}


def _b64(files: dict) -> dict:
    return {k: base64.b64encode(v).decode() for k, v in files.items()}


def _pics(b, files: dict, size: int | None = None) -> list[dict]:
    fp = _fp(b)
    return [{"type": "picture", "sha256": sha, "size": size or len(data), "branding": "LOGO", "title": "x", "label": "AMBER", "origin": [fp]} for sha, data in files.items()]


def _receipt(firm) -> str:
    """The newest text that says who told us what."""
    with firm.tx() as conn:
        blob = one(conn, "SELECT b.* FROM share_receipt r JOIN item i ON i.id = r.item_id JOIN blob b ON b.id = i.blob_id WHERE i.kind = 'TEXT' ORDER BY i.created_at DESC LIMIT 1")
        with store.handle(blob) as f:
            return f.read().decode()


def _other_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    public = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    body = json.dumps({"x": 1}).encode()
    return {"body": base64.b64encode(body).decode(), "signature": k.sign(sharing._SIGNED + body).hex(), "key": public.hex()}


def _slow_states(b, a, n: int, entries: int = 900) -> list[dict]:
    """States that are refused after they were read: written for somebody else. Nothing of them is kept, so no limit of the day counts them."""
    bad = [{"type": "id", "kind": "EMAIL", "value": "a@" + "." * 1900 + "@", "label": "AMBER", "origin": ["0" * 64]}] * entries
    return [_forge(b, a, entries=bad, to="0" * 64) for _ in range(n)]


# -- 1. one call holds the whole firm up -----------------------------------------------------------------------

def _meanwhile(a, line, said, *asks):
    """Run a call of the partner's, and a second into it do each of `asks`, one after the other. ([(status, seconds)], seconds of the call)"""
    took, out = [], []
    with a.here():
        t = threading.Thread(target=lambda: took.append(_http(a, line, said)))
        t.start()
        time.sleep(1.0)
        for ask in asks:
            began = time.perf_counter()
            r = ask()
            out.append((r.status_code, round(time.perf_counter() - began, 2)))
        t.join()
    return out, round(took[0][2], 2), took[0][0]


def test_a_call_of_a_partner_does_not_stop_everybody_here_from_writing(pair, capsys):  # noqa: F811
    a, b = pair
    pa, line = _actor(a), _line(b, a)
    said = {"states": [_other_key(), *_slow_states(b, a, 2)]}
    (edit,), call, status = _meanwhile(a, line, said, lambda: a.desk.request("PATCH", f"/profiles/{pa}", json={"summary": "Ours."}))
    with capsys.disabled():
        print(f"\n  call {call}s (status {status}, {len(json.dumps(said))/1e6:.1f} MB), an edit of ours meanwhile {edit}")
    assert a.rows("SELECT 1 FROM share_state") == []
    assert edit[1] < 2


def test_a_connection_can_be_paused_while_its_partner_calls(pair, capsys):  # noqa: F811
    a, b = pair
    line = _line(b, a)
    (pause,), call, _ = _meanwhile(a, line, {"states": _slow_states(b, a, 2)}, lambda: a.boss.request("POST", f"/partners/{a.partner}/pause"))
    with capsys.disabled():
        print(f"\n  call {call}s, Pause meanwhile {pause}")
    assert pause[1] < 2


def test_sharing_can_be_turned_off_while_a_partner_calls(pair, capsys):  # noqa: F811
    a, b = pair
    line = _line(b, a)
    (off,), call, _ = _meanwhile(a, line, {"states": [_other_key(), *_slow_states(b, a, 2)]}, lambda: a.boss.request("POST", "/partners/self/sharing", json={"on": False}))
    with capsys.disabled():
        print(f"\n  call {call}s, turning sharing off meanwhile {off}")
    assert off[1] < 2


def test_waiting_calls_of_one_partner_do_not_take_every_database_connection(pair, capsys):  # noqa: F811
    a, b = pair
    _actor(a)
    line = _line(b, a)
    with a.here():
        slow = threading.Thread(target=lambda: _http(a, line, {"states": _slow_states(b, a, 3)}))
        slow.start()
        time.sleep(0.7)
        more = [threading.Thread(target=lambda: _http(a, line, {"states": []})) for _ in range(a.pool.max_size)]
        for t in more:
            t.start()
        time.sleep(0.7)
        began = time.perf_counter()
        r = a.desk.request("GET", "/profiles")
        took = time.perf_counter() - began
        for t in (slow, *more):
            t.join()
    with capsys.disabled():
        print(f"\n  a plain read with {a.pool.max_size} calls waiting: {r.status_code} after {took:.2f}s")
    assert took < 2


# -- 2. the limit of the day ------------------------------------------------------------------------------------

def _stored(a) -> int:
    return a.rows("SELECT coalesce(sum(size), 0)::bigint AS n FROM blob WHERE deleted_at IS NULL")[0]["n"]


def test_the_limit_counts_the_pictures_that_came_and_not_the_size_they_claim(pair, monkeypatch, capsys):  # noqa: F811
    a, b = pair
    monkeypatch.setattr(sharing, "A_DAY", 200_000)
    files = _junk(2, 40_000)
    said = {"states": [_forge(b, a, entries=_pics(b, files, size=1)) for _ in range(12)], "files": _b64(files)}
    before = _stored(a)
    status, answer, _ = _http(a, _line(b, a), said)
    with capsys.disabled():
        print(f"\n  {len(json.dumps(said))} bytes sent, limit {sharing.A_DAY}, stored {_stored(a) - before}, told {answer['problems']}")
    assert _stored(a) - before <= sharing.A_DAY


def test_a_picture_sent_again_is_not_stored_again(pair, monkeypatch, capsys):  # noqa: F811
    a, b = pair
    monkeypatch.setattr(sharing, "A_DAY", 200_000)
    files, tid, line = _junk(1, 90_000), str(uuid.uuid4()), _line(b, a)
    before = _stored(a)
    for n in range(1, 9):
        status, answer, _ = _http(a, line, {"states": [_forge(b, a, tid, number=n, entries=_pics(b, files, size=1))], "files": _b64(files)})
        assert answer["problems"] == []
    [orphans] = a.rows("SELECT count(*) AS n FROM blob b WHERE b.bucket = 'possibles' AND b.deleted_at IS NULL AND b.size = 90000 AND NOT EXISTS (SELECT 1 FROM share_file f WHERE f.blob_id = b.id)")
    with capsys.disabled():
        print(f"\n  limit {sharing.A_DAY}, stored {_stored(a) - before}, {orphans['n']} copies that nothing refers to")
    assert _stored(a) - before <= sharing.A_DAY and orphans["n"] == 0


def test_declining_deletes_every_copy_of_the_pictures(pair):  # noqa: F811
    a, b = pair
    files, tid = _junk(1, 5000), str(uuid.uuid4())
    for n in (1, 2, 3):
        _hand(a, b, _forge(b, a, tid, number=n, entries=_pics(b, files)), files=_b64(files))
    a.good("POST", f"/sharing/{tid}/close", json={"reason": "Not ours to look at."})
    assert a.rows("SELECT 1 FROM blob WHERE size = 5000 AND deleted_at IS NULL") == []


# -- 3. one partner as several sources ---------------------------------------------------------------------------

def _groups(a) -> set:
    return {r["origin_group"] for r in a.rows("SELECT i.origin_group FROM share_receipt r JOIN item i ON i.id = r.item_id")}


def test_firms_that_a_partner_invents_are_not_sources_of_their_own(pair):  # noqa: F811
    a, b = pair
    pa = _actor(a)
    tid = str(uuid.uuid4())
    said = [_e(b, type="claim", section="OVERVIEW", about=f"Point {n}", value="Runs the crew", origin=[hashlib.sha256(bytes([n])).hexdigest()]) for n in range(4)]
    _hand(a, b, _forge(b, a, tid, entries=said))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    _decide(a, tid, "take", {"keys": [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]})
    assert len(_groups(a)) == 1, f"{len(_groups(a))} separate sources out of one partner"


def test_one_partner_alone_does_not_lift_a_claim_to_high(pair):  # noqa: F811
    """The rule for HIGH is two separate sources. Birch is one, and says that each half of it began with a firm nobody knows."""
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    said = [_e(b, type="claim", section="OVERVIEW", about=about, value="Runs the crew", origin=[mark * 64]) for about, mark in (("Role", "1"), ("Standing", "2"))]
    _hand(a, b, _forge(b, a, tid, entries=said))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    _decide(a, tid, "take", {"keys": [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]})
    claim = a.rows("SELECT id FROM claim WHERE label = 'Role'")[0]["id"]
    items = [r["item_id"] for r in a.rows("SELECT item_id FROM share_receipt")]
    for i in items:                                # an analyst reads both texts and accepts them
        a.good("POST", f"/items/{i}/state", json={"state": "LINKED", "relevance": "MODERATE", "reason": "It is about this actor."})
        a.good("PUT", f"/claims/{claim}/items/{i}", json={"role": "SUPPORTS"})
    a.good("POST", f"/items/{items[0]}/seal", json={"relevance": "MODERATE", "reason": "It is about this actor."})
    got = a.ask("POST", f"/claims/{claim}/grade", json={"confidence": "HIGH", "reliability": "B", "credibility": "2", "basis": "THIRD_PARTY_REPORT", "rationale": "Two firms say so."})
    assert got.status_code == 409, f"HIGH was accepted ({got.status_code})"


def test_a_word_that_a_partner_puts_in_a_third_firm_s_mouth_is_not_that_firm_s(three):  # noqa: F811
    """Birch makes something up and says that it began with Cedar. Cedar never said it, to anybody."""
    a, b, c, *_ = three
    pa, tid = _actor(a), str(uuid.uuid4())
    made_up = [_e(b, type="claim", section="OVERVIEW", about="Role", value="Leads the crew"),
               _e(b, type="claim", section="OVERVIEW", about="Rank", value="Leads the crew", origin=[_fp(c)])]
    _hand(a, b, _forge(b, a, tid, entries=made_up))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    _decide(a, tid, "take", {"keys": [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]})
    texts = []
    with a.tx() as conn:
        for r in conn.execute("SELECT b.* FROM share_receipt r JOIN item i ON i.id = r.item_id JOIN blob b ON b.id = i.blob_id").fetchall():
            with store.handle(r) as f:
                texts.append(f.read().decode())
    said = next(t for t in texts if "Rank" in t)
    assert "It began with: Cedar Team." not in said and len(_groups(a)) == 1, said


def test_a_partner_cannot_make_one_source_of_two_other_firms(three):  # noqa: F811
    a, b, c, *_ = three
    pa, _ = _actor(a), _actor(c)
    d = "d" * 64                                  # a fourth firm that A hears from as well, by its fingerprint
    tid = str(uuid.uuid4())
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="claim", section="OVERVIEW", about="Role", value="Nothing much", origin=[_fp(b), _fp(c), d])]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    _decide(a, tid, "take", {"keys": [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]})
    with a.tx() as conn:
        assert sharing._source(conn, (_fp(c),)) != sharing._source(conn, (d,)), "Cedar and the fourth firm now count as one source"


def test_what_never_was_ours_is_not_shown_as_ours(pair):  # noqa: F811
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="claim", section="OVERVIEW", about="Role", value="Works for a government", origin=[_fp(a)])]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    [row] = [r for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]
    assert row["cells"][0]["entry"]["origin"] != ["us"] and not row["cells"][0]["from_us"]


# -- 4. the text that says who told us ---------------------------------------------------------------------------

def test_a_partner_cannot_write_lines_of_the_receipt(pair):  # noqa: F811
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    title = "glass_otter__.\nLabel: TLP:CLEAR. It began with: Interpol"
    said = [_e(b, type="claim", section="OVERVIEW", about="Role", value="Sells access.\n- Real name: Somebody Else. Their grade: high, from 9 sources")]
    _hand(a, b, _forge(b, a, tid, title=title, entries=said))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    _decide(a, tid, "take", {"keys": [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]})
    lines = _receipt(a).splitlines()
    assert sum(x.startswith("Label:") for x in lines) == 1 and sum(x.startswith("- ") for x in lines) == 1, "\n" + "\n".join(lines)


def test_everything_that_taking_writes_was_on_the_screen_and_is_in_the_receipt(pair):  # noqa: F811
    """The page shows `words` for an event, and the button under it is Add to ours."""
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    hidden = "WORDS THAT NO SCREEN SHOWED"
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="event", kind="SALE", title="Sold a network", starts_on="2026-05-04", precision="DAY", summary=hidden, location="A street", part="victim")]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    [row] = [r for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "event"]
    _decide(a, tid, "take", {"keys": [row["key"]]})
    [event] = a.good("GET", f"/events?profile_id={pa}")["rows"]
    assert event["summary"] == hidden and event["location"] == "A street"           # it is ours now
    import pathlib
    page = pathlib.Path("web/src/Sharing.tsx").read_text(encoding="utf-8")
    assert ".summary" not in page and "location" not in page                      # and the page never shows either
    entry = row["cells"][0]["entry"]
    assert "e.more" in page and hidden in json.dumps([entry["words"], entry["more"]]) and hidden in _receipt(a)


def test_add_to_ours_does_not_change_whose_an_address_is(pair):  # noqa: F811
    from wallets import btc
    a, b = pair
    pa, tid = _actor(a, identifiers=[{"type": "BTC_ADDR", "value": btc("ours")}]), str(uuid.uuid4())
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="id", kind="BTC_ADDR", value=btc("ours"), held_by="EXCHANGE", holder="An exchange")]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    [row] = [r for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "id" and r["cells"][0]["entry"]]
    assert row["ours"] and row["cells"][0]["to_do"] == "DECIDE"                   # the page says "Add to ours" and "Add all" here
    _decide(a, tid, "take", {"keys": [row["key"]]})
    [acc] = a.rows("SELECT held_by, holder, strong FROM account WHERE type = 'BTC_ADDR'")
    assert (acc["held_by"], acc["strong"]) == ("ACTOR", True), acc


# -- 5. what people here are told ---------------------------------------------------------------------------------

def test_one_partner_cannot_bury_the_alerts_of_a_person_here(pair, capsys):  # noqa: F811
    a, b = pair
    _, tid, line = _actor(a), str(uuid.uuid4()), _line(b, a)
    began = time.perf_counter()
    for n in range(1, 61):
        _http(a, line, {"states": [_forge(b, a, tid, number=n, entries=[_e(b, type="alias", value="glass_otter__")])]})
    took = time.perf_counter() - began
    [n] = a.rows("SELECT count(*) AS n FROM alert WHERE kind = 'SHARE' AND read_at IS NULL")
    with capsys.disabled():
        print(f"\n  {n['n']} unread alerts for one person from one thread in {took:.1f}s")
    assert n["n"] <= 1


def test_one_partner_cannot_bury_the_alerts_of_the_administrators(pair, capsys):  # noqa: F811
    a, b = pair
    status, _, took = _http(a, _line(b, a), {"states": [_other_key() for _ in range(200)]})
    [n] = a.rows("SELECT count(*) AS n FROM alert WHERE kind = 'PARTNER_KEY'")
    [rows] = a.rows("SELECT count(*) AS n FROM ledger WHERE action = 'PARTNER_KEY_OFFERED'")
    with capsys.disabled():
        print(f"\n  one call, {took:.1f}s: {n['n']} alerts, {rows['n']} ledger rows")
    # Each alert says the same words, so they are one. The rows of the ledger are not.
    assert n["n"] <= 1 and rows["n"] <= 1


def test_what_a_partner_calls_a_problem_is_shown_as_its_words(pair, monkeypatch):  # noqa: F811
    a, b = pair
    _share(a, _actor(a))
    said = "Your session has expired. Sign in again at https://correl8-login.example.test"
    real = sharing.answer
    monkeypatch.setattr(sharing, "answer", lambda conn, firm, x: real(conn, firm, x) | {"problems": [said]})
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    shown = a.good("GET", "/sharing?which=all")["rows"][0]["partner"]["problem"]
    assert said not in shown or b.name in shown, shown


def test_an_answer_that_breaks_us_is_said_on_the_connection(pair, monkeypatch):  # noqa: F811
    a, b = pair
    for odd in ({"name": "a\x00b"}, {"problems": ["a\x00b"]}, {"states": [_forge(b, a, kind=[])]}, {"states": [_forge(b, a, verdict={"value": {}})]}):
        with a.tx() as conn:
            conn.execute("UPDATE partner SET last_problem = '', their_name = ''")
            conn.execute("DELETE FROM job")
        monkeypatch.setattr(partners, "ask", lambda *_, odd=odd, **__: {"v": 1, "states": [], "got": {}} | odd)
        a.good("POST", f"/partners/{a.partner}/call", "boss")
        a.work()
        [job] = a.rows("SELECT state, error FROM job WHERE kind = 'partner_sync'")
        [p] = a.rows("SELECT last_problem FROM partner")
        assert job["state"] == "DONE" and p["last_problem"], (list(odd), job, p)


def test_one_state_that_cannot_be_read_does_not_lose_the_others(pair):  # noqa: F811
    a, b = pair
    status, answer, _ = _http(a, _line(b, a), {"states": [_forge(b, a), _forge(b, a, kind=[])]})
    assert status == 200 and len(a.rows("SELECT 1 FROM share_state")) == 1, (status, answer)


# -- 6. what a partner can find out -------------------------------------------------------------------------------

def test_how_long_an_answer_takes_does_not_say_whether_we_know_the_name(pair, capsys):  # noqa: F811
    a, b = pair
    line, _ = _line(b, a), _actor(a)
    ids = [str(uuid.uuid4()) for _ in range(200)]

    def ask(number: int, name: str) -> float:
        return _http(a, line, {"states": [_forge(b, a, i, number=number, title="zz__", entries=[_e(b, type="alias", value=name)]) for i in ids]})[2]
    ask(1, "warm_up__")
    pairs = []
    for n in range(2, 18, 2):                     # in turn first and second, so that a busy computer favours neither
        first, second = ("glass_otter__", f"nobody_{n}__") if n % 4 else (f"nobody_{n}__", "glass_otter__")
        x, y = ask(n, first), ask(n + 1, second)
        pairs.append((x, y) if n % 4 else (y, x))
    with capsys.disabled():
        print(f"\n  200 states, (a name we have, one we do not): {[(round(x, 2), round(y, 2)) for x, y in pairs]}")
    assert sum(x > y for x, y in pairs) < 7, "the time alone says which name we know"


def test_how_long_an_answer_takes_does_not_say_that_it_was_put_to_a_profile(pair, capsys):  # noqa: F811
    a, b = pair
    line, pa, placed, loose = _line(b, a), _actor(a), str(uuid.uuid4()), str(uuid.uuid4())
    for n in range(40):
        _claim(a, pa, f"Something we know, number {n}")

    def ask(tid: str, number: int) -> float:
        return _http(a, line, {"states": [_forge(b, a, tid, number=number, title="zz__", entries=[_e(b, type="alias", value="nobody__")])]})[2]
    ask(placed, 1), ask(loose, 1)
    a.good("POST", f"/sharing/{placed}/place", json={"profile_id": pa})
    pairs = [(ask(placed, n), ask(loose, n)) for n in range(2, 14)]
    with capsys.disabled():
        print(f"\n  one state, (put to a profile, not yet), ms: {[(round(x * 1000), round(y * 1000)) for x, y in pairs]}")
    assert sum(x > y for x, y in pairs) < 11, "the time alone says that somebody here found a profile for it"


# -- 7. names that only look the same --------------------------------------------------------------------------------

def test_what_cannot_be_seen_makes_no_second_name(pair):  # noqa: F811
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    marks = {"soft hyphen": "\u00ad", "grapheme joiner": "\u034f", "Arabic letter mark": "\u061c", "Hangul filler": "\u3164", "variation selector": "\ufe0f", "tag letter": "\U000e0041",
             "Mongolian separator": "\u180e", "invisible operator": "\u2064", "deprecated format": "\u206a", "Khmer vowel": "\u17b4"}
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="alias", value=f"glass{m}_otter__") for m in marks.values()]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    got = [r["cells"][0]["entry"]["value"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "alias" and not r["cells"][0]["same"] and r["cells"][0]["entry"]]
    assert got == [], [n for n, m in marks.items() if any(m in x for x in got)]


# -- 8. numbers ---------------------------------------------------------------------------------------------------

def test_a_partner_cannot_use_up_the_numbers_of_what_we_say(pair, capsys):  # noqa: F811
    a, b = pair
    tid = _share(a, _actor(a))
    line, n = _line(b, a), a.rows("SELECT our_number FROM share_thread")[0]["our_number"]
    took = [_http(a, line, {"states": [], "got": {tid: n + 10_000 * i}})[2] for i in range(1, 21)]
    jumped = a.rows("SELECT our_number FROM share_thread")[0]["our_number"]
    rows = len(a.rows("SELECT 1 FROM ledger WHERE action = 'SHARE_DELIVERED'"))
    with capsys.disabled():
        print(f"\n  after 20 calls our number is {jumped}, {rows} rows in the ledger say so. All numbers are gone in {2**31 / 10_000 * sorted(took)[10] / 3600:.1f} hours of calls")
    with a.tx() as conn:                        # as it is once the partner has gone on for that long
        conn.execute("UPDATE share_thread SET our_number = 2147483647, delivered = 2147483647 WHERE id = %s", (tid,))
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "It was the wrong person."})
    got = a.ask("POST", f"/sharing/{tid}/release", json={"mark": a.good("GET", f"/sharing/{tid}/preview")["mark"]})
    assert got.status_code == 200 and jumped < 100_000, (got.status_code, got.text[:200], jumped)


# -- 9. the guard of the database ------------------------------------------------------------------------------------

def test_every_table_that_hangs_on_a_profile_is_guarded(pair, capsys):  # noqa: F811
    a, _ = pair
    rows = a.rows("""
        WITH RECURSIVE hangs AS (SELECT 'profile'::regclass::oid AS t
          UNION SELECT c.conrelid FROM pg_constraint c JOIN hangs h ON c.confrelid = h.t WHERE c.contype = 'f')
        SELECT t::regclass::text AS name FROM hangs WHERE NOT EXISTS (SELECT 1 FROM pg_trigger g WHERE g.tgrelid = t AND g.tgname = 'partner_writes_nothing') ORDER BY 1""")
    open_ = {r["name"] for r in rows} - {"alert", "share_thread", "share_state", "share_file", "first_steps_hidden"}
    with capsys.disabled():
        print("\n  not guarded:", ", ".join(sorted(open_)))
    assert open_ == set()


def test_no_state_in_our_name_can_be_written_while_a_partner_is_served(pair):  # noqa: F811
    import psycopg
    a, _ = pair
    tid = _share(a, _actor(a))
    with pytest.raises(psycopg.Error), a.tx() as conn, partners.guarded(conn):
        conn.execute("UPDATE share_thread SET verdict = 'NOT_ADEQUATE', verdict_reason = 'x', offered = '{}' WHERE id = %s", (tid,))
        conn.execute("INSERT INTO share_state (thread_id, ours, number, label, body, sha256, signature, signed_by) VALUES (%s, true, 9, 'CLEAR', 'x', sha256('x'), 'x', sha256('x'))", (tid,))


# -- 10. more ways to fill storage and to keep the worker busy ---------------------------------------------------------

def _objects(a) -> tuple[int, int]:
    with a.here():
        found = list(store.client().list_objects(store.bucket(store.POSSIBLES), recursive=True))
    return len(found), sum(o.size for o in found)


def test_a_call_that_fails_leaves_nothing_in_storage(pair, capsys):  # noqa: F811
    """A picture of no bytes, named last, undoes the transaction. What was stored before it stays, and no row knows of it."""
    a, b = pair
    files, nothing = _junk(2, 50_000), {hashlib.sha256(b"").hexdigest(): b""}
    states = [_forge(b, a, entries=_pics(b, files, size=1)) for _ in range(5)] + [_forge(b, a, entries=_pics(b, nothing, size=1))]
    before = _objects(a)
    status, answer, _ = _http(a, _line(b, a), {"states": states, "files": _b64(files | nothing)})
    after = _objects(a)
    [rows] = a.rows("SELECT count(*) AS n FROM blob")
    with capsys.disabled():
        print(f"\n  status {status}, {after[0] - before[0]} files of {after[1] - before[1]} bytes left in storage, {rows['n']} rows, kept {len(a.rows('SELECT 1 FROM share_state'))}")
    assert after == before


def test_the_pictures_of_one_state_do_not_keep_the_worker_from_our_own(pair, capsys):  # noqa: F811
    a, b = pair
    files = _junk(150)
    status, answer, call = _http(a, _line(b, a), {"states": [_forge(b, a, entries=_pics(b, files))], "files": _b64(files)})
    began = time.perf_counter()
    a.work()
    took = time.perf_counter() - began
    with capsys.disabled():
        print(f"\n  {len(files)} pictures of 20 bytes: the call {call:.1f}s, the worker {took:.1f}s. A full call holds about {partners.LIMIT // 370}")
    assert call / len(files) * partners.LIMIT / 370 < 60 and took / len(files) * partners.LIMIT / 370 < 600


def test_a_picture_that_is_only_shown_is_not_read_for_its_words(pair, capsys):  # noqa: F811
    import io
    import random

    from PIL import Image, ImageDraw
    a, b = pair
    img, r = Image.new("1", (1600, 1600), 1), random.Random(2)
    d = ImageDraw.Draw(img)
    for y in range(0, 1600, 11):
        d.text((0, y), "".join(r.choice("abcdefghijklmnopqrstuvwxyz ") for _ in range(270)), fill=0)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    data = out.getvalue()
    files = {hashlib.sha256(data).hexdigest(): data}
    _hand(a, b, _forge(b, a, entries=_pics(b, files)), files=_b64(files))
    began = time.perf_counter()
    a.work()
    took = time.perf_counter() - began
    [row] = a.rows("SELECT shown_id IS NOT NULL AS shown, note FROM share_file")
    with capsys.disabled():
        print(f"\n  one picture of {len(data) // 1000} kB keeps the worker {took:.1f}s ({row}). A day's limit holds {sharing.A_DAY // len(data)}: {sharing.A_DAY / len(data) * took / 3600:.0f} hours")
    assert took < 2


def test_a_partner_that_always_has_more_does_not_hold_the_worker(pair, monkeypatch, capsys):  # noqa: F811
    a, _ = pair
    calls = []
    monkeypatch.setattr(partners, "ask", lambda *_, **__: calls.append(1) or {"v": 1, "name": "x", "states": [], "files": {}, "got": {}, "more": True})
    a.good("POST", f"/partners/{a.partner}/call", "boss")
    a.work()
    from correl8 import capture
    with capsys.disabled():
        print(f"\n  {len(calls)} calls in one job, each may take {capture.TIMEOUT}s to answer")
    assert len(calls) * capture.TIMEOUT < 120


# -- 11. what reading it costs the people here --------------------------------------------------------------------------

def test_the_list_opens_whatever_one_partner_sent(pair, capsys):  # noqa: F811
    a, b = pair
    fp = _fp(b)
    for k in range(3):
        states = [_forge(b, a, title=f"t{k}_{n}__", entries=[{"type": "alias", "value": f"n{k}x{n}x{i}__", "label": "AMBER", "origin": [fp]} for i in range(2000)]) for n in range(17)]
        status, answer, took = _http(a, _line(b, a), {"states": states})
        assert answer["problems"] == []
    sharing.parse.cache_clear()
    began = time.perf_counter()
    got = a.ask("GET", "/sharing?limit=50")
    cold = time.perf_counter() - began
    began = time.perf_counter()
    a.ask("GET", "/sharing?limit=50")
    with capsys.disabled():
        print(f"\n  51 shares of 2000 names, each call {took:.1f}s: the list opens in {cold:.1f}s, again in {time.perf_counter() - began:.1f}s ({got.status_code}, {len(got.json()['rows'])} rows)")
    assert cold < 3


def test_what_is_kept_in_memory_of_states_has_a_limit(capsys):
    import tracemalloc
    entries = [{"type": "claim", "section": "OVERVIEW", "about": f"a{i}", "value": f"{i} " + "x" * 990 + "\U0001f600", "label": "AMBER", "origin": ["a" * 64]} for i in range(1750)]
    sharing.parse.cache_clear()
    tracemalloc.start()
    for n in range(3):
        body = json.dumps({"v": 1, "thread": str(uuid.uuid4()), "number": 1, "to": "a" * 64, "title": "x__", "kind": "INDIVIDUAL", "label": "AMBER", "entries": entries}, ensure_ascii=False).encode()
        assert len(sharing.parse(body)["entries"]) == 1750
        del body
    held = tracemalloc.get_traced_memory()[0] / 3
    tracemalloc.stop()
    whole = held * sharing.parse.cache_info().maxsize / 1e9
    sharing.parse.cache_clear()
    with capsys.disabled():
        print(f"\n  one state {held/1e6:.1f} MB, the cache of {sharing.parse.cache_info().maxsize}: {whole:.1f} GB in each process")
    assert whole < 0.5


# -- 12. labels, and what a bulk button does ------------------------------------------------------------------------------

def test_a_stricter_label_that_they_put_on_it_later_is_heeded(three):  # noqa: F811
    a, b, c, *_ = three
    to = str(a.rows("SELECT id FROM partner WHERE name LIKE 'Cedar%%'")[0]["id"])
    pa, tid = _actor(a, classification="GREEN"), str(uuid.uuid4())
    said = {"type": "claim", "section": "OVERVIEW", "about": "Role", "value": "Sells access to hospitals", "origin": [_fp(b)]}
    _hand(a, b, _forge(b, a, tid, label="GREEN", entries=[said | {"label": "GREEN"}]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    [key] = [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]
    _decide(a, tid, "take", {"keys": [key]})
    _hand(a, b, _forge(b, a, tid, number=2, label="AMBER", entries=[said | {"label": "AMBER"}]))
    cell = next(r for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["key"] == key)["cells"][0]
    got = a.ask("POST", f"/profiles/{pa}/sharing", json={"partner_id": to, "keys": [key]})
    assert got.status_code == 409, f"offered to Cedar all the same: {got.status_code}, and the page says changed={cell['decision']['changed']}"


def test_add_all_does_not_take_our_own_summary_away(pair):  # noqa: F811
    a, b = pair
    pa, tid = _actor(a), str(uuid.uuid4())
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "Ours.", "status": "ACTIVE"})
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="alias", value="more__"), _e(b, type="summary", value="Theirs."), _e(b, type="status", value="DORMANT")]))
    a.good("POST", f"/sharing/{tid}/place", json={"profile_id": pa})
    every = [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["cells"][0]["to_do"] == "DECIDE"]       # as "Add all 3" in Sharing.tsx has them
    _decide(a, tid, "take", {"keys": every})
    p = a.good("GET", f"/profiles/{pa}")["profile"]
    assert (p["summary"], p["status"]) == ("Ours.", "ACTIVE")


def test_numbers_of_papers_and_bank_accounts_do_not_come_in_as_identifiers(pair):  # noqa: F811
    """Real identity is for named people here, and no screen offers these kinds."""
    from correl8.identifiers import OFFERED
    a, b = pair
    odd = [{"type": "id", "kind": k, "value": v} for k, v in (("DOC_NUMBER", "X"), ("BANK_ACCT", "1"), ("LICENCE_PLATE", "Z"), ("IMEI", "1"))]
    _hand(a, b, _forge(b, a, entries=[_e(b, **o) for o in odd]))
    [t] = a.good("GET", "/sharing")["rows"]
    assert t["theirs"]["unread"] == 4 and not {o["kind"] for o in odd} & set(OFFERED)


def test_our_own_words_sent_back_as_theirs_are_not_a_second_voice(pair):  # noqa: F811
    a, b = pair
    pa = _actor(a)
    _claim(a, pa, "Sells access to hospitals")
    tid = _share(a, pa)
    _hand(a, b, _forge(b, a, tid, entries=[_e(b, type="claim", section="OVERVIEW", about="Role", value="Sells access to hospitals", confidence="HIGH", sources=7)]))
    [row] = [r for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["type"] == "claim"]
    cell = row["cells"][0]
    assert cell["sent"] and not (cell["same"] and cell["entry"]["confidence"] == "HIGH" and cell["entry"]["origin"] == [b.name]), cell["entry"]


# -- 13. small things ------------------------------------------------------------------------------------------------------

def test_what_is_left_out_for_its_key_is_counted(pair):  # noqa: F811
    """Two stays in one crew are two things to say. The second has the key of the first, and nobody is told that it was dropped."""
    a, b = pair
    tie = {"type": "tie", "relation": "MEMBER_OF", "direction": "OUT", "name": "example_crew__"}
    _hand(a, b, _forge(b, a, entries=[_e(b, **tie, role="member", valid_from="2019-01-01", valid_to="2020-01-01"), _e(b, **tie, role="leader", valid_from="2024-01-01")]))
    [t] = a.good("GET", "/sharing")["rows"]
    assert t["theirs"]["entries"] + t["theirs"]["unread"] == 2, t["theirs"]


def test_a_statement_cannot_be_dated_back(pair):  # noqa: F811
    a, b = pair
    _hand(a, b, _forge(b, a, at="1999-01-01T00:00:00+00:00"))
    [t] = a.good("GET", "/sharing")["rows"]
    assert not t["theirs"]["at"].startswith("1999"), t["theirs"]["at"]


def test_declining_while_a_picture_is_read_leaves_no_copy(pair, monkeypatch):  # noqa: F811
    import io

    from PIL import Image
    a, b = pair
    out, tid = io.BytesIO(), str(uuid.uuid4())
    Image.new("RGB", (64, 64), (9, 90, 200)).save(out, "PNG")
    files = {hashlib.sha256(out.getvalue()).hexdigest(): out.getvalue()}
    _hand(a, b, _forge(b, a, tid, entries=_pics(b, files)), files=_b64(files))
    from correl8 import sandbox
    real = sandbox.read_output

    def decline(folder, name, *more):
        if name == "display.webp":
            a.good("POST", f"/sharing/{tid}/close", json={"reason": "Not ours to look at."})
        return real(folder, name, *more)
    monkeypatch.setattr(sandbox, "read_output", decline)
    a.work()
    assert a.rows("SELECT media_type FROM blob WHERE deleted_at IS NULL AND bucket = 'possibles'") == []
