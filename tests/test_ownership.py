"""Whose an identifier is. One that belongs to an exchange, a mixer or another person stays on the page, says so, and counts for nothing."""
from __future__ import annotations

import make
import psycopg
import pytest
import wallets
from api import Browser, browser, error
from test_gates_versions import submit
from test_profiles import new, page, table, tox, word
from test_reports_exports import fetch, order, text

from correl8 import ownership
from correl8.db import one, value


def add(b, pid, type_, value_, status=200, **more) -> dict:
    r = b.post(f"/profiles/{pid}/accounts", json={"type": type_, "value": value_} | more)
    assert r.status_code == status, r.text
    return r.json()


def hits(b, text_) -> dict:
    return {h["type"]: h for h in b.post("/search/identifiers", json={"text": text_}).json()}


def alerts(tx, pid) -> int:
    with tx() as conn:
        return value(conn, "SELECT count(*) FROM alert WHERE profile_id = %s AND kind = 'SHARED_IDENTIFIER'", (pid,))


def test_the_database_refuses_a_strong_identifier_of_somebody_else(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
    for held, holder, strong in (("EXCHANGE", "Example Exchange", True), ("ACTOR", "Example Exchange", False), ("LANDLORD", "", False)):
        with pytest.raises(psycopg.errors.CheckViolation), tx() as conn:
            conn.execute("""INSERT INTO account (profile_id, type, value, norm, strong, held_by, holder, created_by)
                            VALUES (%s, 'TRON_ADDR', 'x', 'x', %s, %s, %s, %s)""", (p["id"], strong, held, holder, u.id))


def test_an_exchange_address_never_ties_two_actors(tx):
    b, address = browser(), wallets.tron(word())
    one_, two = (new(b, display_name=word()) for _ in range(2))
    for pid in (one_, two):
        a = add(b, pid, "TRON_ADDR", address, held_by="EXCHANGE", holder="Example  Exchange ")
        assert (a["strong"], a["held_by"], a["holder"], a["belongs_to"], a["shared_with"]) == (False, "EXCHANGE", "Example Exchange", "Example Exchange, an exchange", [])
    assert alerts(tx, one_) == alerts(tx, two) == 0
    found = b.get("/compare", params={"a": one_, "b": two}).json()
    assert found["shared_accounts"] == []
    hit = hits(b, f"paid to {address}")["TRON_ADDR"]
    assert hit["profiles"] == [] and {m["profile"]["id"] for m in hit["marked"]} == {one_, two} and hit["marked"][0]["belongs_to"] == "Example Exchange, an exchange"
    assert hit["suggested"] is None, "what is on record is not guessed again"
    # Nor does it stop a third profile being made, match a pasted roster, or count as an identifier of the actor.
    assert error(b.post("/profiles", json={"kind": "INDIVIDUAL", "display_name": word(), "subject_basis": "short", "classification": "AMBER"}), 400)
    third = new(b, display_name=word(), identifiers=[{"type": "TRON_ADDR", "value": address}])
    assert not [e for e in b.get(f"/profiles/{third}/network").json()["edges"]]
    gate = next(g for g in page(b, one_)["gates"] if g["key"] == "primary_identifier")
    assert not gate["ok"]
    group = new(b, kind="GROUP", display_name=word())
    batch = b.post(f"/profiles/{group}/imports", json={"source": "ROSTER", "text": f"name,role,wallet\n{word()},seller,{address}\n"}).json()
    assert batch["parties"][0]["match"] is None or batch["parties"][0]["match"]["id"] == third


def test_saying_that_it_is_an_exchange_takes_back_what_was_concluded(tx):
    b, address = browser(), wallets.btc(word())
    pid, other = new(b), new(b)
    mine = add(b, pid, "BTC_ADDR", address)
    add(b, other, "BTC_ADDR", address)
    assert mine["strong"] and alerts(tx, pid) + alerts(tx, other) == 1, "whoever owns both hears of it once"
    a = b.patch(f"/accounts/{mine['id']}", json={"held_by": "EXCHANGE", "holder": "Example Exchange"}).json()
    assert (a["strong"], a["shared_with"], a["belongs_to"]) == (False, [], "Example Exchange, an exchange")
    assert next(x for x in page(b, other)["accounts"])["shared_with"] == []
    said = [x["message"] for x in b.get("/alerts?limit=200").json()["rows"] if x["kind"] == "SHARED_IDENTIFIER" and x["profile"]["id"] in (pid, other)]
    assert said and all("no longer has it" in m for m in said)
    row = b.get(f"/profiles/{pid}/history").json()["rows"]
    assert any(r["action"] == "ACCOUNT_CHANGED" and r["detail"]["now"]["held_by"] == "EXCHANGE" for r in row)
    # And back: it is strong again, and the two hear of each other again.
    a = b.patch(f"/accounts/{mine['id']}", json={"held_by": "ACTOR"}).json()
    assert a["strong"] and a["holder"] == "" and [p["id"] for p in a["shared_with"]] == [other]


def test_a_finished_report_that_called_it_the_actors_own_is_superseded(tx):
    from test_gates_versions import start
    u, p, _ = start(tx)
    b = Browser(u)
    a = add(b, p["id"], "TRON_ADDR", wallets.tron(word()))
    b.post(f"/profiles/{p['id']}/accounts/reviewed", json={})
    v = submit(u, p)
    r = order(u, v)
    assert "Identifiers of others" not in text(fetch(u, r))
    b = Browser(u)          # a session of its own, as each of the helpers takes one
    b.patch(f"/accounts/{a['id']}", json={"held_by": "MIXER", "holder": "Quiet Pool"})
    row = next(x for x in page(b, p["id"])["reports"] if x["id"] == r["id"])
    assert row["superseded_at"] and "identifier or a payment" in row["superseded_reason"]
    assert any("belong to somebody else" in x for x in order(u, v, status=409)["error"]["reasons"])
    # The next version says it, and the short one does not pass it off as theirs.
    v = submit(u, p)
    full, short = text(fetch(u, order(u, v))), text(fetch(u, order(u, v, "ONE_PAGE")))
    assert "Identifiers of others" in full and "Quiet Pool, a mixer" in full and a["value"] in full.replace(" ", "")
    assert a["value"] not in short.replace(" ", "") and "1 that belong to others" in short
    sheet = table(Browser(u).get(f"/profiles/{p['id']}/export.csv", params={"table": "identifiers"}))
    line = next(x for x in sheet if a["value"] in x)
    assert line[sheet[0].index("belongs_to")] == "Quiet Pool, a mixer" and line[sheet[0].index("strong")] == "no"


def test_naming_a_person_does_not_rest_on_a_wallet_of_somebody_else(tx):
    with tx() as conn:
        u, other = make.user(conn), make.user(conn, "REVIEWER")
        p = make.profile(conn, u)
        for n in range(2):
            conn.execute("INSERT INTO hypothesis (profile_id, statement, created_by) VALUES (%s, %s, %s)", (p["id"], f"Explanation {n}", u.id))
        c = make.claim(conn, p, u, make.item(conn, p, u, "SEALED"), make.item(conn, p, u), section="IDENTITY", label="Real name")
    a = add(Browser(u), p["id"], "ETH_ADDR", wallets.eth(word()))
    with tx() as conn:
        make.grade(conn, u, c)
    assert Browser(other).post(f"/claims/{c['id']}/review", json={}).status_code == 200
    with tx() as conn:
        make.grade(conn, u, c, "HIGH")
    Browser(u).patch(f"/accounts/{a['id']}", json={"held_by": "PERSON", "holder": "Somebody Else"})
    with tx() as conn:
        assert one(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],))["confidence"] == "MODERATE"


def test_what_is_there_already_is_not_quietly_kept_as_it_was(tx):
    b, address = browser(), wallets.sol(word())
    pid = new(b)
    add(b, pid, "SOL_ADDR", address)
    assert add(b, pid, "SOL_ADDR", address)["strong"], "the same again changes nothing"
    assert "as their own" in error(b.post(f"/profiles/{pid}/accounts", json={"type": "SOL_ADDR", "value": address, "held_by": "EXCHANGE"}), 409)["message"]
    assert "cannot be their own" in error(b.post(f"/profiles/{pid}/accounts", json={"type": "ETH_ADDR", "value": wallets.eth(), "holder": "X"}), 400)["message"]


def test_a_mark_on_a_closed_profile_is_not_known_to_others(tx):
    owner, address = browser(), wallets.tron(word())
    pid = new(owner, visibility="RESTRICTED")
    add(owner, pid, "TRON_ADDR", address, held_by="EXCHANGE", holder="Secret Desk")
    stranger = browser()
    assert hits(stranger, address)["TRON_ADDR"]["marked"] == [] and "Secret Desk" not in stranger.get("/search", params={"q": address}).text
    assert hits(owner, address)["TRON_ADDR"]["marked"][0]["holder"] == "Secret Desk"


def test_pasted_identifiers_keep_the_text_they_came_from(tx):
    b, mine, theirs = browser(), wallets.btc(word()), wallets.tron(word())
    pid = new(b)
    said = f"Send the rest to {mine}, and my Example Exchange deposit address is {theirs}."
    found = {h["type"]: h for h in b.post("/search/identifiers", json={"text": said}).json()}
    assert found["TRON_ADDR"]["suggested"] == {"held_by": "EXCHANGE", "holder": "Example Exchange"} and found["BTC_ADDR"]["suggested"] is None
    body = {"text": said, "cluster": "October wallets", "accounts": [{"type": "BTC_ADDR", "value": mine}, {"type": "TRON_ADDR", "value": theirs, "held_by": "EXCHANGE",
                                                                                                          "holder": "Example Exchange"}]}
    r = b.post(f"/profiles/{pid}/accounts/paste", json=body).json()
    assert (r["added"], r["changed"], r["unchanged"], r["item"]["state"]) == (2, 0, 0, "POSSIBLE")
    p = page(b, pid)
    assert {a["item_id"] for a in p["accounts"]} == {r["item"]["id"]} and {a["cluster"] for a in p["accounts"]} == {"October wallets"}
    assert b.get(f"/items/{r['item']['id']}").json()["text"] == said
    # Once more with something put right: the item is the one there is, accepted this time.
    body["accounts"][0] |= {"held_by": "PERSON", "holder": "A cousin"}
    r = b.post(f"/profiles/{pid}/accounts/paste", json=body | {"relevance": "HIGH", "reason": "Their own post."}).json()
    assert (r["added"], r["changed"], r["unchanged"], r["item"]["state"]) == (0, 1, 1, "LINKED") and len(page(b, pid)["items"]) == 1
    bad = error(b.post(f"/profiles/{pid}/accounts/paste", json={"text": "x", "accounts": [{"type": "BTC_ADDR", "value": wallets.slip(mine)}]}), 400)
    assert "nothing was added" in bad["message"] and len(bad["reasons"]) == 1
    error(browser("VIEWER").post(f"/profiles/{pid}/accounts/paste", json=body), 403)


def test_a_new_profile_can_say_at_once_that_an_address_is_an_exchange(tx):
    """The first way in, and where the wrong attribution was found: a post pasted into New actor."""
    b, address = browser(), wallets.tron(word())
    body = {"kind": "INDIVIDUAL", "subject_basis": "Cashes out for others, in this story.", "classification": "AMBER",
            "identifiers": [{"type": "TRON_ADDR", "value": address, "held_by": "EXCHANGE", "holder": "Example Exchange"}]}
    first = b.post("/profiles", json=body | {"display_name": word()}).json()["id"]
    a = page(b, first)["accounts"][0]
    assert (a["held_by"], a["belongs_to"], a["strong"]) == ("EXCHANGE", "Example Exchange, an exchange", False)
    # The same exchange address does not make the next one look like a duplicate. A wallet of their own would.
    second = b.post("/profiles", json=body | {"display_name": word()})
    assert second.status_code == 200, second.text
    own = wallets.tron(word())
    body["identifiers"] = [{"type": "TRON_ADDR", "value": own}]
    assert b.post("/profiles", json=body | {"display_name": word()}).status_code == 200
    error(b.post("/profiles", json=body | {"display_name": word()}), 409, "duplicate")
    assert "Put the chain in front" in error(b.post("/profiles", json=body | {"display_name": word(), "identifiers": [{"type": "WALLET", "value": "addr1x"}]}), 400)["reasons"][0]


def test_a_label_for_a_set_of_wallets(tx):
    b = browser()
    pid, other = new(b), new(b)
    ids = [add(b, pid, "ETH_ADDR", wallets.eth(word()))["id"] for _ in range(3)]
    rows = b.put(f"/profiles/{pid}/clusters", json={"cluster": "  Cash  out ", "account_ids": ids[:2]}).json()
    assert sorted(a["cluster"] for a in rows) == ["", "Cash out", "Cash out"]
    b.put(f"/profiles/{pid}/clusters", json={"cluster": "", "account_ids": ids[:1]})
    assert sorted(a["cluster"] for a in page(b, pid)["accounts"]) == ["", "", "Cash out"]
    strange = add(b, other, "ETH_ADDR", wallets.eth(word()))["id"]
    error(b.put(f"/profiles/{pid}/clusters", json={"cluster": "x", "account_ids": [ids[0], strange]}), 404)
    error(browser("VIEWER").put(f"/profiles/{pid}/clusters", json={"cluster": "x", "account_ids": ids}), 403)


def test_a_dump_is_not_searched_for_what_belongs_to_others(tx):
    from correl8 import items
    b, mine, theirs = browser(), wallets.btc(word()), wallets.btc(word())
    pid = new(b)
    add(b, pid, "BTC_ADDR", mine)
    add(b, pid, "BTC_ADDR", theirs, held_by="EXCHANGE")
    with tx() as conn:
        needles = {n["value"] for n in items._needles(conn, pid, "RED")[0]}
    assert mine in needles and theirs not in needles


@pytest.mark.parametrize("said, held, holder", [
    ("my Example Exchange deposit address {}", "EXCHANGE", "Example Exchange"), ("sent to an exchange at {}", "EXCHANGE", ""),
    ("He put it through the Quiet Pool mixer, {}", "MIXER", "Quiet Pool"), ("through a tumbler: {}", "MIXER", ""),
    ("{} is a deposit address", "EXCHANGE", ""), ("{}, the Paylane payment processor", None, None), ("the Paylane payment processor uses {}", "PAYMENT_SERVICE", "Paylane"),
    ("He left the exchange last year. Pay {}", None, None), ("pay me at {}", None, None)])
def test_what_the_words_around_it_say(said, held, holder):
    address = wallets.tron()
    found = ownership.hint(said.format(address), address)
    assert (found and found["held_by"], found and found["holder"]) == (held, holder)


def test_tox_keys_still_come_first_when_they_stand_alone():
    b, key = browser(), tox()
    found = b.post("/search/identifiers", json={"text": f"\n{key}\n"}).json()
    assert [h["type"] for h in found] == ["TOX_PK", "HASH_SHA256", "TXID"] and all(h["unsure"] for h in found)
    pid = new(b)
    add(b, pid, "TXID", key)
    assert [(h["type"], h["unsure"]) for h in b.post("/search/identifiers", json={"text": f"\n{key}\n"}).json()] == [("TXID", False)], "on record as one of them"
