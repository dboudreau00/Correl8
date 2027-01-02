"""Full review of 0.5.0: what was closed beside the findings, and what one fix had to hold for another."""
from __future__ import annotations

import uuid

import firms
import psycopg
import pytest
from api import browser
from test_forums import KEY, add, call, forum, link, see
from test_full_6 import _forge, _hand, _said
from test_payments import item
from test_profiles import new, page
from test_sharing import _actor, pair  # noqa: F401

from correl8 import sharing
from correl8.db import value


def test_what_was_merged_twice_is_as_closed_as_the_last_one():
    b, stranger = browser(), browser()
    first, second, third = new(b), new(b), new(b)
    call(b, "post", f"/profiles/{second}/merge", 204, loser_id=first, reason="The same person.")
    call(b, "post", f"/profiles/{third}/merge", 204, loser_id=second, reason="The same person.")
    assert stranger.get(f"/profiles/{first}").status_code == 200
    b.patch(f"/profiles/{third}", json={"visibility": "RESTRICTED"})
    assert [stranger.get(f"/profiles/{i}").status_code for i in (first, second, third)] == [404] * 3
    assert b.get(f"/profiles/{first}").status_code == 200


def test_a_merge_raises_what_the_lower_page_took_part_in():
    b, low = browser(clearance="RED"), browser(clearance="AMBER")
    keep, lose, other = new(b), new(b, classification="RED"), new(b)
    e = call(b, "post", "/events", title="A sale", kind="SALE", precision="DAY", starts_on="2026-05-03", classification="AMBER",
             participants=[{"profile_id": keep, "part": "Seller"}, {"profile_id": other, "part": "Buyer"}])
    assert low.get(f"/events/{e['id']}").status_code == 200
    call(b, "post", f"/profiles/{keep}/merge", 204, loser_id=lose, reason="The same person.")
    assert low.get(f"/events/{e['id']}").status_code == 404 and "A sale" not in low.get(f"/profiles/{other}").text


def test_a_reason_counts_as_low_while_its_evidence_does_not_stand_and_as_given_again_after(tx):
    b = browser()
    pid = new(b)
    proof = str(item(tx, pid, b.user)["id"])
    a = link(b, see(b, add(b, pid, forum()), uid="9001"), ["SIGNED_KEY"], "HIGH", item_id=proof)
    grade = lambda: (lambda x: (x["confidence"], x["given"]))(page(b, pid)["forums"][0]["changes"][0]["link"])  # noqa: E731
    assert grade() == ("HIGH", "HIGH") and a["doubts"] == []
    call(b, "post", f"/items/{proof}/state", state="RULED_OUT", reason="Not his key.")
    assert grade() == ("LOW", "HIGH") and page(b, pid)["forums"][0]["doubts"]
    call(b, "post", f"/items/{proof}/state", state="LINKED", relevance="HIGH", reason="It is his key after all.")
    assert grade() == ("HIGH", "HIGH")
    got = b.post("/items/trash", json={"ids": [proof], "reason": "Cleaning up."}).json()
    assert got["trashed"] == 0, "it is what a reason rests on"


def test_the_database_holds_that_a_reason_above_low_has_evidence(tx):
    b = browser()
    a = see(b, add(b, new(b), forum(), key_fpr=KEY), uid="9001")
    c = a["changes"][0]
    with pytest.raises(psycopg.errors.CheckViolation), tx() as conn:
        conn.execute("""INSERT INTO forum_link (account_id, before_id, after_id, what, basis, confidence, reason, created_by)
                        VALUES (%s, %s, %s, '[{"name": "user ID"}]', '{WALLET}', 'HIGH', 'x', %s)""", (a["id"], c["before"], c["after"], b.user.id))


def test_who_may_not_see_the_evidence_of_a_reason_does_not_see_the_reason(tx):
    b, low = browser(), browser(clearance="GREEN")
    pid = new(b, classification="GREEN")
    a = add(b, pid, forum(), classification="GREEN")
    a = see(b, a, uid="9001", classification="GREEN")
    link(b, a, ["SEIZED"], "HIGH", item_id=str(item(tx, pid, b.user, classification="RED")["id"]), reason="Found on the informer's laptop.")
    seen = low.get(f"/profiles/{pid}")
    assert seen.json()["forums"][0]["changes"][0]["link"] is None and "informer" not in seen.text
    assert "informer" not in low.get(f"/profiles/{pid}/history").text


def test_a_partner_sends_so_many_statements_in_a_day_and_no_more(pair, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sharing, "STATES_A_DAY", 3)
    a, b = pair
    got = _hand(a, b, *(_forge(b, a, str(uuid.uuid4()), title=f"t{n}__", entries=[_said(b, "Role", f"Point {n}")]) for n in range(5)))
    assert len(a.rows("SELECT 1 FROM share_state")) == 3 and any("No more than 3 statements" in p for p in got["problems"])


def test_two_connections_are_one_firm_only_where_an_administrator_may_say_so(pair):  # noqa: F811
    a, _ = pair
    before = a.partner
    assert a.ask("POST", f"/partners/{before}/same", "boss", json={"partner_id": before}).status_code == 404
    assert a.ask("POST", f"/partners/{before}/same", json={"partner_id": before}).status_code == 403
    assert firms.partner(a, before)["follows"] is None


def test_the_new_signing_key_is_made_by_a_command_that_has_to_be_meant(capsys):
    from correl8 import cli
    assert cli.main(["new-signing-key"]) == 2 and "cannot be undone" in capsys.readouterr().err


def test_the_history_of_a_reason_keeps_which_change_it_was_for(tx):
    b = browser()
    a = link(b, see(b, add(b, new(b), forum()), uid="9001"), ["STAFF"], "LOW")
    with tx() as conn:
        said = value(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'FORUM_LINKED'", (a["changes"][0]["link"]["id"],))
    assert said["what"] == ["user ID"] and said["confidence"] == "LOW"
