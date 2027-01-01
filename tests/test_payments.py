"""Payments: recorded between identifiers, counted on accepted evidence, and seen only by those who may see them."""
from __future__ import annotations

import datetime as dt

import make
import psycopg
import pytest
import stix2
import wallets
from api import Browser, browser, error
from test_gates_versions import start, stored, submit
from test_ownership import add as identifier
from test_profiles import new, page, table, word
from test_reports_exports import fetch, objects, order, text

from correl8 import payments
from correl8.db import one, value

WHEN = "2026-11-03T14:22:00Z"


def pay(b, pid, sender, receiver, status=200, **more) -> dict:
    """An end is an address, or all that the form sends about one."""
    end = lambda x: x if x is None or isinstance(x, dict) else {"value": x}  # noqa: E731
    body = {"sender": end(sender), "receiver": end(receiver), "amount": "0.4821", "asset": "BTC", "chain": "Bitcoin",
            "paid_at": WHEN} | more
    r = b.post(f"/profiles/{pid}/payments", json=body)
    assert r.status_code == status, r.text
    return r.json()


def item(tx, pid, user, state="LINKED", **more) -> dict:
    with tx() as conn:
        return make.item(conn, one(conn, "SELECT * FROM profile WHERE id = %s", (pid,)), user, state, **more)


def pair(b, **more) -> tuple[str, str, str, str]:
    """Two actors, each with a Bitcoin wallet of their own."""
    a, c = new(b), new(b, **more)
    mine, theirs = wallets.btc(word()), wallets.btc(word())
    identifier(b, a, "BTC_ADDR", mine)
    identifier(b, c, "BTC_ADDR", theirs)
    return a, c, mine, theirs


def network(b, pid, depth=1) -> dict:
    return b.get(f"/profiles/{pid}/network", params={"depth": depth}).json()


def timeline(b, pid) -> list[dict]:
    return [e for e in b.get(f"/profiles/{pid}/timeline").json() if e["kind"] == "PAYMENT"]


# -- recording ------------------------------------------------------------------------------------------------

def test_a_payment_is_on_both_pages_and_in_everything_that_shows_them(tx):
    b = browser()
    a, c, mine, theirs = pair(b)
    txid = wallets.txid(word())
    p = pay(b, a, mine, theirs, txid="0x" + txid.upper(), note="For the second build.", item_ids=[str(item(tx, a, b.user)["id"])])
    assert (p["amount"], p["asset"], p["direction"], p["counts"], p["classification"], p["paid_at"]) == ("0.4821", "BTC", "OUT", True, "AMBER", WHEN)
    assert p["sender"]["type"] == "BTC_ADDR" and [x["id"] for x in p["receiver"]["profiles"]] == [c]
    there = page(b, c)["payments"]
    assert [x["id"] for x in there] == [p["id"]] and there[0]["direction"] == "IN" and there[0]["recorded_on"]["id"] == a
    names = {pid: page(b, pid)["profile"]["display_name"] for pid in (a, c)}
    (out,), (in_,) = timeline(b, a), timeline(b, c)
    assert out["title"] == f"Paid 0.4821 BTC to {names[c]}" and in_["title"] == f"Received 0.4821 BTC from {names[a]}" and out["at"] == WHEN and not out["suggested"]
    for pid in (a, c):
        net = network(b, pid)
        (edge,) = [e for e in net["edges"] if e["kind"] == "PAYMENT"]
        assert (edge["source"], edge["target"], edge["label"], edge["from"]) == (a, c, "paid 0.4821 BTC", "2026-11-03") and not edge["suggested"]
        assert {n["id"] for n in net["nodes"]} == {a, c} and [n["centre"] for n in net["nodes"] if n["id"] == pid] == [True]
        rows = b.get(f"/profiles/{pid}/history").json()["rows"]
        assert any(r["action"] == "PAYMENT_ADDED" and r["label"] == "Payment recorded" and r["detail"]["sender"] == mine for r in rows)
    sheet = table(b.get(f"/profiles/{c}/export.csv", params={"table": "payments"}))
    line = dict(zip(sheet[0], sheet[1], strict=True))
    assert (line["amount"], line["from_holder"], line["to_holder"], line["counts"], line["paid_at_utc"]) == ("0.4821", names[a], names[c], "yes", "2026-11-03 14:22:00Z")
    # Found by the transaction, whole or in part.
    hit = next(h for h in b.post("/search/identifiers", json={"text": txid}).json() if h["type"] == "TXID")
    assert hit["payments"][0]["profile"]["id"] == a and not hit["unsure"]
    assert a in {x["id"] for x in b.get("/search", params={"q": txid[8:30]}).json()["profiles"]}


def test_it_counts_only_once_something_accepted_shows_it(tx):
    b = browser()
    a, c, mine, theirs = pair(b)
    i = item(tx, a, b.user, "POSSIBLE")
    p = pay(b, a, mine, theirs, item_ids=[str(i["id"])])
    assert not p["counts"] and timeline(b, c)[0]["suggested"] and "No accepted evidence" in timeline(b, c)[0]["detail"]
    assert not [e for e in network(b, a)["edges"] if e["kind"] == "PAYMENT"]
    b.post(f"/items/{i['id']}/state", json={"state": "LINKED", "relevance": "HIGH", "reason": "Their own receipt."})
    assert page(b, c)["payments"][0]["counts"] and [e for e in network(b, a)["edges"] if e["kind"] == "PAYMENT"]


def test_pasting_keeps_the_text_and_whose_the_wallets_are(tx):
    b = browser()
    a, mine, exchange = new(b), wallets.tron(word()), wallets.tron(word())
    identifier(b, a, "TRON_ADDR", mine)
    txid = wallets.txid(word())
    said = f"On 3 Nov 2026 at 14:22 UTC he sent 1,200.50 USDT from {mine} to his Example Exchange deposit address {exchange}, tx {txid}"
    d = b.post(f"/profiles/{a}/payments/read", json={"text": said}).json()
    assert (d["amount"], d["asset"], d["chain"], d["txid"], d["paid_at"], d["precision"]) == ("1200.50", "USDT", "Tron", txid, WHEN, "TIME")
    assert d["sender"]["value"] == mine and d["sender"]["profiles"][0]["id"] == a
    assert d["receiver"]["value"] == exchange and d["receiver"]["suggested"] == {"held_by": "EXCHANGE", "holder": "Example Exchange"} and not d["recorded"]
    p = pay(b, a, mine, {"value": exchange, "held_by": "EXCHANGE", "holder": "Example Exchange"}, amount=d["amount"], asset=d["asset"], chain=d["chain"],
            txid=txid, text=said, relevance="HIGH", reason="Their own words.")
    assert p["counts"] and p["receiver"]["belongs_to"] == "Example Exchange, an exchange" and p["items"][0]["state"] == "LINKED"
    kept = next(x for x in page(b, a)["accounts"] if x["value"] == exchange)
    assert (kept["held_by"], kept["strong"], kept["item_id"]) == ("EXCHANGE", False, p["items"][0]["id"])
    net = network(b, a)
    assert [(n["name"], n["profiled"]) for n in net["nodes"] if not n["centre"]] == [("Example Exchange", False)]
    again = b.post(f"/profiles/{a}/payments/read", json={"text": said}).json()
    assert again["recorded"][0]["id"] == p["id"] and again["receiver"]["belongs_to"] == "Example Exchange, an exchange"
    assert "on record already" in pay(b, a, mine, exchange, amount="1200.50", asset="USDT", txid=txid, status=409)["error"]["message"]


@pytest.mark.parametrize("said, at, precision", [
    ("2026-11-03 14:22", WHEN, "TIME"), ("2026-11-03T14:22:00Z", WHEN, "TIME"), ("Nov-03-2026 02:22:00 PM UTC", WHEN, "TIME"), ("Nov 3, 2026, 2:22 PM", WHEN, "TIME"),
    ("3 November 2026 16:22 +02:00", WHEN, "TIME"), ("2026-11-03T09:22-0500", WHEN, "TIME"), ("3 Nov 2026", "2026-11-03T00:00:00Z", "DAY"),
    ("2026-11-03", "2026-11-03T00:00:00Z", "DAY"), ("03/11/2026 14:22", None, "TIME"), ("31 Feb 2026", None, "TIME")])
def test_times_as_people_and_explorers_write_them(said, at, precision):
    got = payments._time_in(f"paid {said} to him")
    assert (got[0] and got[0].strftime("%Y-%m-%dT%H:%M:%SZ"), got[1]) == (at, precision)


@pytest.mark.parametrize("said, amount, asset", [
    ("0.4821 BTC", "0.4821", "BTC"), ("1,200 USDT", "1200", "USDT"), ("12 000.5 usdt", "12000.5", "USDT"), ("0,75 eth", "0.75", "ETH"), ("USD 1,234.56", "1234.56", "USD"),
    ("50000 sats", "50000", "sats"), ("0 BTC and then 2 BTC", "2", "BTC"), ("version 1.2.3", None, ""), ("lot 7", None, "")])
def test_amounts_as_people_write_them(said, amount, asset):
    assert payments._amount_in(f"he paid {said} that day") == (amount, asset)


def test_a_hostile_paste_is_read_in_reasonable_time():
    import time
    start = time.perf_counter()
    for sent in ("111 " * 50_000, "1,111" * 40_000, "1" * 200_000, "Jan 1 " * 33_000, "2026-11-03 " * 18_000, "from " * 40_000):
        payments._amount_in(sent)
        payments._time_in(sent)
    assert time.perf_counter() - start < 5


def test_one_address_is_the_sender_when_it_is_their_own_and_the_words_decide_before_that():
    b = browser()
    a, mine = new(b), wallets.btc(word())
    identifier(b, a, "BTC_ADDR", mine)
    other = wallets.btc(word())
    read = lambda said: b.post(f"/profiles/{a}/payments/read", json={"text": said}).json()  # noqa: E731
    assert read(f"{mine}")["sender"]["value"] == mine and read(f"{other}")["receiver"]["value"] == other
    d = read(f"to {mine} from {other}, 2026-11-03 14:22")
    assert d["receiver"]["value"] == mine and d["sender"]["value"] == other and d["asset"] == "BTC" and "read as UTC" in d["notes"][0]
    assert read("nothing in here")["sender"] is None
    d = read(f"from {mine} to {wallets.tron(word())}")
    assert "different chains, Bitcoin and Tron" in d["notes"][0]
    assert read("Cardano: addr1inventedinvented")["receiver"]["type"] == "WALLET" and read("Cardano: addr1inventedinvented")["chain"] == "Cardano"
    assert pay(b, a, mine, "Cardano: addr1inventedinvented")["receiver"]["norm"] == "cardano:addr1inventedinvented"


# -- what is refused --------------------------------------------------------------------------------------------

def test_what_is_not_a_payment_is_refused(tx):
    b = browser()
    a, c, mine, theirs = pair(b)
    for said, more in (("at least one end", {"sender": None, "receiver": None}), ("the same", {"receiver": {"value": mine.upper()}}),
                       ("number above nothing", {"amount": "-1"}), ("number above nothing", {"amount": "0.000"}), ("number above nothing", {"amount": "1e9"}),
                       ("what was paid", {"asset": ""}), ("not a transaction id", {"txid": "abc"}), ("typing slip", {"sender": {"value": wallets.slip(mine)}}),
                       ("typing slip", {"sender": {"type": "BTC_ADDR", "value": wallets.slip(mine)}}), ("cannot send or receive", {"sender": {"type": "HASH_SHA256", "value": wallets.sha256()}}),
                       ("between 2000", {"paid_at": "1999-01-01T00:00:00Z"})):
        assert said in pay(b, a, **({"sender": mine, "receiver": theirs} | more), status=400)["error"]["message"], said
    away, out, ours = item(tx, c, b.user), item(tx, a, b.user, "RULED_OUT"), item(tx, a, b.user, origin="CORREL8_EXPORT")
    pay(b, a, mine, theirs, item_ids=[str(away["id"])], status=404)
    assert "ruled out" in pay(b, a, mine, theirs, item_ids=[str(out["id"])], status=409)["error"]["message"]
    assert "exported by Correl8" in pay(b, a, mine, theirs, item_ids=[str(ours["id"])], status=409)["error"]["message"]
    pay(browser("VIEWER"), a, mine, theirs, status=403)
    assert page(b, a)["payments"] == [], "nothing of it stayed"


def test_the_database_keeps_the_rules_by_itself(tx):
    b = browser()
    a, _, mine, theirs = pair(b)
    p = pay(b, a, mine, theirs)
    ours = item(tx, a, b.user, origin="CORREL8_EXPORT")
    for sql, args, wrong in (("DELETE FROM payment WHERE id = %s", (p["id"],), psycopg.errors.InsufficientPrivilege),
                             ("INSERT INTO payment_item VALUES (%s, %s)", (p["id"], ours["id"]), psycopg.errors.CheckViolation),
                             ("UPDATE payment SET from_norm = to_norm WHERE id = %s", (p["id"],), psycopg.errors.CheckViolation),
                             ("UPDATE payment SET created_at = now() + interval '1 day' WHERE id = %s", (p["id"],), psycopg.errors.InsufficientPrivilege),
                             ("UPDATE payment SET from_type = NULL WHERE id = %s", (p["id"],), psycopg.errors.CheckViolation)):
        with pytest.raises(wrong), tx() as conn:
            conn.execute(sql, args)


# -- who may see it ---------------------------------------------------------------------------------------------

def test_an_end_held_by_a_closed_profile_looks_like_one_nobody_holds(tx):
    owner = browser()
    a, secret, mine, theirs = pair(owner, visibility="RESTRICTED")
    # Its owner is sent to the closed page, so that the payment stays with those who may open it.
    refused = pay(owner, a, mine, theirs, status=409)["error"]["message"]
    assert "Record the payment there" in refused
    i = item(tx, secret, owner.user)
    p = pay(owner, secret, mine, theirs, item_ids=[str(i["id"])])
    assert [x["id"] for x in page(owner, a)["payments"]] == [p["id"]]
    reader = browser()
    assert page(reader, a)["payments"] == [] and timeline(reader, a) == [] and network(reader, a)["edges"] == []
    assert not [r for r in reader.get(f"/profiles/{a}/history").json()["rows"] if r["object_type"] == "payment"]
    assert len(table(reader.get(f"/profiles/{a}/export.csv", params={"table": "payments"}))) == 1
    error(reader.patch(f"/payments/{p['id']}", json={"note": "x"}), 404)
    error(reader.delete(f"/payments/{p['id']}"), 404)
    # Somebody who records one with that address learns nothing: not when it is added, and not from its being shown.
    unheld = wallets.btc(word())
    probe, control = (pay(reader, a, mine, x, amount=n) for x, n in ((theirs, "2"), (unheld, "3")))
    assert probe["receiver"] == control["receiver"] | {"value": theirs, "norm": theirs} and probe["classification"] == control["classification"]
    assert {x["id"] for x in page(reader, a)["payments"]} == {probe["id"], control["id"]}
    d = reader.post(f"/profiles/{a}/payments/read", json={"text": theirs}).json()
    assert d["receiver"]["profiles"] == [] and d["receiver"]["belongs_to"] == ""


def test_a_stricter_label_reaches_it(tx):
    b, low = browser(), browser(clearance="AMBER")
    a, c, mine, theirs = pair(b)
    i = item(tx, a, b.user)
    p = pay(b, a, mine, theirs, item_ids=[str(i["id"])])
    assert page(low, c)["payments"]
    assert b.patch(f"/items/{i['id']}", json={"classification": "RED"}).status_code == 200
    assert page(b, c)["payments"][0]["classification"] == "RED" and page(low, c)["payments"] == [] and page(low, a)["payments"] == []
    assert not [e for e in network(low, a)["edges"] if e["kind"] == "PAYMENT"]
    error(low.patch(f"/payments/{p['id']}", json={"note": "x"}), 404)
    # And it starts no lower than the strictest thing it touches.
    red = new(b, classification="RED")
    far = wallets.btc(word())
    identifier(b, red, "BTC_ADDR", far)
    assert pay(b, a, mine, far)["classification"] == "RED"


# -- when something changes --------------------------------------------------------------------------------------

def finished(tx) -> tuple:
    """A profile ready for a report, with a payment to another actor that rests on a stored file."""
    u, p, _ = start(tx, display_name=word())
    b = Browser(u)
    other = new(b)
    mine, theirs = wallets.eth(word()), wallets.eth(word())
    identifier(b, p["id"], "ETH_ADDR", mine)
    identifier(b, other, "ETH_ADDR", theirs)
    with tx() as conn:
        i = stored(conn, p, u, word().encode(), title="Receipt")
    made = pay(b, p["id"], mine, theirs, asset="USDT", chain="Ethereum", amount="1200", txid="0x" + wallets.txid(word()), item_ids=[str(i["id"])],
               note="Half now, half when it runs.")
    b.post(f"/profiles/{p['id']}/accounts/reviewed", json={})
    return u, p, other, made, i, mine, theirs


def test_reports_give_payments_in_a_section_of_their_own(tx):
    u, p, other, made, i, mine, theirs = finished(tx)
    v = submit(u, p)
    said = text(fetch(u, order(u, v)))
    assert said.index("Activity timeline") < said.index("Payments When From To Amount") < said.index("Groups and associates")
    name = page(Browser(u), other)["profile"]["display_name"]
    for wanted in ("3 Nov 2026, 14:22 UTC", "1,200 USDT", "The subject", name, "Half now, half when it runs."):
        assert wanted in said, wanted
    assert made["txid"] in said.replace(" ", "") and mine in said.replace(" ", "") and "Receipt" in said
    offered = Browser(u).get(f"/versions/{v['id']}/report-options").json()
    part = next(x for x in offered["parts"] if x["key"] == "PAYMENTS")
    assert part == {"key": "PAYMENTS", "label": "Payments", "group": "STANDARD", "on": True, "available": True, "why": "", "needs_reason": False, "count": 1}
    ask = {"title": "For the exchange", "recipient": "", "introduction": "", "reason": None, "appendices": []}
    custom = text(fetch(u, Browser(u).post(f"/versions/{v['id']}/reports/custom", json=ask | {"parts": ["PAYMENTS"]}).json()))
    assert "1,200 USDT" in custom and "Receipt" in custom and made["txid"] in custom.replace(" ", "")
    without = text(fetch(u, Browser(u).post(f"/versions/{v['id']}/reports/custom", json=ask | {"parts": ["IDENTIFIERS"]}).json()))
    assert "1,200 USDT" not in without and "Payments" in without, "named as left out"


def test_a_payment_leaves_as_stix(tx):
    u, p, other, made, _, mine, theirs = finished(tx)
    lost = pay(Browser(u), p["id"], mine, None, asset="ETH", amount="1")          # nothing supports it, and it has one end
    with tx() as conn:
        red = stored(conn, p, u, word().encode(), title="An informer's receipt", classification="RED")
    secret = pay(Browser(u), p["id"], mine, theirs, asset="ETH", amount="77", item_ids=[str(red["id"])])
    o = objects(fetch(u, order(u, submit(u, p), "STIX")))
    (rel,) = [r for r in o["relationship"] if "Paid" in r.get("description", "")]
    ends = {x["id"]: x["user_id"] for x in o["user-account"] if "user_id" in x}
    assert (ends[rel["source_ref"]], ends[rel["target_ref"]]) == (mine.lower(), theirs.lower())
    assert "1,200 USDT on Ethereum" in rel["description"] and rel["start_time"] == dt.datetime(2026, 11, 3, 14, 22, tzinfo=stix2.utils.STIXdatetime.now(dt.UTC).tzinfo)
    assert {r["source_name"]: r["external_id"] for r in rel["external_references"]} == {"correl8": made["id"], "transaction": made["txid"]}
    assert lost["id"] not in str(o) and secret["classification"] == "RED" and secret["id"] not in str(o) and "77 ETH" not in str(o), "nothing above AMBER leaves"


def test_ruling_out_the_receipt_ends_it_everywhere(tx):
    u, p, other, made, i, *_ = finished(tx)
    far = Browser(u)
    with tx() as conn:          # the other actor has a finished version too, which holds the payment and not its item
        o = one(conn, "SELECT * FROM profile WHERE id = %s", (other,))
        from test_gates_versions import assess
        sealed = stored(conn, o, u, word().encode(), "SEALED")
        make.grade(conn, u, make.claim(conn, o, u, sealed, key_judgement=True))
        assess(conn, o, u, "GROUPS", "STYLE", "BEHAVIOUR", "IDEOLOGY")
    far.post(f"/profiles/{other}/accounts/reviewed", json={})
    there = submit(u, o)
    report = order(u, there)
    said = text(fetch(u, report))
    assert f"On the profile of {p['display_name']}" in said and "1,200 USDT" in said
    b = Browser(u)
    assert b.post(f"/items/{i['id']}/state", json={"state": "RULED_OUT", "reason": "Somebody else's receipt."}).status_code == 200
    assert not page(b, other)["payments"][0]["counts"] and not [e for e in network(b, other)["edges"] if e["kind"] == "PAYMENT"]
    assert next(r for r in page(b, other)["reports"] if r["id"] == report["id"])["superseded_at"]
    assert any("payments were changed" in x for x in order(u, there, status=409)["error"]["reasons"])


@pytest.mark.parametrize("how", ["change", "remove", "holder"])
def test_a_report_with_a_payment_that_changed_is_superseded(tx, how):
    u, p, other, made, *_ = finished(tx)
    v = submit(u, p)
    r = order(u, v)
    b = Browser(u)
    if how == "change":
        now = b.patch(f"/payments/{made['id']}", json={"amount": "12000"}).json()
        assert now["amount"] == "12000" and now["note"] == made["note"] and now["sender"]["value"] == made["sender"]["value"]
        row = next(x for x in b.get(f"/profiles/{p['id']}/history").json()["rows"] if x["action"] == "PAYMENT_CHANGED")
        assert row["detail"]["was"] == {"amount": "1200"} and row["detail"]["now"] == {"amount": "12000"}
    elif how == "remove":
        assert b.delete(f"/payments/{made['id']}").status_code == 204
        assert page(b, p["id"])["payments"] == page(b, other)["payments"] == []
    else:
        theirs = page(b, other)["accounts"][0]["id"]
        b.delete(f"/accounts/{theirs}")
    row = next(x for x in page(b, p["id"])["reports"] if x["id"] == r["id"])
    assert bool(row["superseded_at"]) is (how != "holder"), "who holds the far end is asked when the version is used again"
    assert any("payment" in x for x in order(u, v, status=409)["error"]["reasons"])


def test_changing_only_what_was_sent_and_what_it_rests_on(tx):
    b = browser()
    a, _, mine, theirs = pair(b)
    first, second = (item(tx, a, b.user) for _ in range(2))
    p = pay(b, a, mine, theirs, item_ids=[str(first["id"])])
    p = b.patch(f"/payments/{p['id']}", json={"item_ids": [str(second["id"])], "precision": "DAY"}).json()
    assert [i["id"] for i in p["items"]] == [str(second["id"])] and p["paid_at"] == "2026-11-03T00:00:00Z" and p["amount"] == "0.4821"
    assert not b.patch(f"/payments/{p['id']}", json={"item_ids": []}).json()["counts"]
    p = b.patch(f"/payments/{p['id']}", json={"sender": None, "amount": None, "asset": ""}).json()
    assert p["sender"] is None and p["amount"] is None and p["direction"] is None
    error(b.patch(f"/payments/{p['id']}", json={"receiver": None}), 400)


def test_it_goes_with_a_merge_comes_back_and_follows_its_evidence_in_a_split(tx):
    b = browser()
    a, c, mine, theirs = pair(b)
    i = item(tx, a, b.user)
    p = pay(b, a, mine, theirs, item_ids=[str(i["id"])])
    into = new(b)
    assert b.post(f"/profiles/{into}/merge", json={"loser_id": a, "reason": "The same seller."}).status_code == 204
    there = page(b, into)
    assert [x["id"] for x in there["payments"]] == [p["id"]] and there["payments"][0]["counts"] and there["payments"][0]["direction"] == "OUT"
    assert page(b, c)["payments"][0]["sender"]["profiles"][0]["id"] == into
    assert b.post(f"/merges/{there['profile']['merges'][0]['id']}/undo", json={}).status_code == 204
    assert page(b, into)["payments"] == [] and page(b, a)["payments"][0]["counts"]
    account = page(b, a)["accounts"][0]["id"]
    made = b.post(f"/profiles/{a}/split", json={"display_name": word(), "subject_basis": "Turned out to be two people.", "alias_ids": [], "claim_ids": [],
                                                "account_ids": [account], "item_ids": [str(i["id"])]}).json()["id"]
    assert page(b, a)["payments"] == [] and page(b, made)["payments"][0]["recorded_on"]["id"] == made and page(b, made)["payments"][0]["counts"]


def test_an_item_that_moves_to_another_profile_no_longer_supports_it(tx):
    b = browser()
    a, c, mine, theirs = pair(b)
    i = item(tx, a, b.user)
    p = pay(b, a, mine, theirs, item_ids=[str(i["id"])])
    assert b.post(f"/items/{i['id']}/move", json={"profile_id": c, "reason": "It is their receipt."}).status_code == 200
    left = page(b, a)["payments"][0]
    assert left["id"] == p["id"] and not left["counts"] and left["items"] == []
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM payment_item WHERE payment_id = %s", (p["id"],)) == 0


def test_the_kind_of_a_file_it_rests_on_stays(tx):
    b = browser()
    a, _, mine, theirs = pair(b)
    with tx() as conn:
        i = stored(conn, one(conn, "SELECT * FROM profile WHERE id = %s", (a,)), b.user, b"half now", kind="FILE")
    pay(b, a, mine, theirs, item_ids=[str(i["id"])])
    refused = error(b.patch(f"/items/{i['id']}", json={"kind": "IMAGE"}), 409)
    assert refused["reasons"] == ["A payment of 0.4821 BTC rests on it. Take it off the payment first."]


# -- the network ------------------------------------------------------------------------------------------------

def test_a_wallet_two_actors_hold_is_drawn_as_a_suggestion_and_named_on_both_timelines(tx):
    b, address = browser(), wallets.eth(word())
    a, c = new(b), new(b)
    for pid in (a, c):
        identifier(b, pid, "ETH_ADDR", address)
    names = {pid: page(b, pid)["profile"]["display_name"] for pid in (a, c)}
    for here, there in ((a, c), (c, a)):
        (edge,) = network(b, here)["edges"]
        assert edge["kind"] == "SHARED" and edge["suggested"] and {edge["source"], edge["target"]} == {a, c} and edge["label"].startswith("has the same Ethereum address: 0x")
        entry = next(e for e in b.get(f"/profiles/{here}/timeline").json() if e["kind"] == "ACCOUNT")
        assert f"Also held by {names[there]}" in entry["detail"]
    # A wallet of a kind Correl8 does not know is no strong identifier, and still worth a look. A shared handle is not.
    d, e = new(b), new(b)
    for pid in (d, e):
        identifier(b, pid, "WALLET", "Cardano: addr1inventedinventedinvented")
        identifier(b, pid, "TELEGRAM_USER", "@shared__handle")
    (edge,) = network(b, d)["edges"]
    assert "Other wallet" in edge["label"]
    hidden = new(b, visibility="RESTRICTED")
    identifier(b, hidden, "ETH_ADDR", address)
    assert len(network(browser(), a)["edges"]) == 1 and len(network(b, a)["edges"]) == 3


def test_payments_between_two_holders_are_one_line_and_go_two_steps_out(tx):
    b = browser()
    a, c, mine, theirs = pair(b)
    far, last = new(b), wallets.btc(word())
    identifier(b, far, "BTC_ADDR", last)
    i, j = str(item(tx, a, b.user)["id"]), str(item(tx, c, b.user)["id"])
    for n, (asset, amount) in enumerate((("BTC", "0.5"), ("BTC", "1"), ("USDT", "1200"))):
        pay(b, a, mine, theirs, amount=amount, asset=asset, item_ids=[i], paid_at=f"2026-11-0{n + 1}T10:00:00Z")
    pay(b, c, theirs, last, amount="0.2", item_ids=[j])
    near, wide = network(b, a), network(b, a, 2)
    (edge,) = near["edges"]
    assert edge["label"] == "paid 3 times: 1.5 BTC, 1,200 USDT" and (edge["from"], edge["to"]) == ("2026-11-01", "2026-11-03")
    assert {n["id"] for n in near["nodes"]} == {a, c} and {n["id"] for n in wide["nodes"]} == {a, c, far} and len(wide["edges"]) == 2
    assert near["clusters"] == []
