"""What a page, a history, an alert or a refusal tells somebody about things they may not open, and what a merge or a split
leaves behind."""
from __future__ import annotations

import threading
import uuid
from types import SimpleNamespace

import make
import pytest
from api import Browser, browser, error

from correl8 import alerts, ledger, profiles
from correl8.db import Jsonb, all_rows, one, transaction, value


def word() -> str:
    return "v" + uuid.uuid4().hex[:14]


def mail() -> str:
    return f"{word()}@example.test"


@pytest.fixture
def world(tx):
    """One page both may open, somebody cleared for RED who owns it, and somebody cleared for AMBER."""
    with tx() as conn:
        high, low = make.user(conn), make.user(conn, clearance="AMBER")
        page = make.profile(conn, high, word())
        red = make.item(conn, page, high, classification="RED", title="Informant statement")
    return SimpleNamespace(high=high, low=low, b=Browser(high), a=Browser(low), page=page, red=red, at=f"/profiles/{page['id']}")


def sent(response, *codes):
    assert response.status_code in (codes or (200, 204)), response.text
    return response.json() if response.content else None


def actions(b, at, *names) -> list[dict]:
    return [r["detail"] for r in sent(b.get(f"{at}/history?limit=200"))["rows"] if r["action"] in names]


def finished(conn, p: dict, u, claims=(), items=(), number=1, **content) -> dict:
    """A finished version holding these, and a report made from it."""
    body = {"claims": [{"id": str(c), "items": []} for c in claims], "exhibits": [{"id": str(i)} for i in items], "relationships": []} | content
    policy = value(conn, "SELECT id FROM policy_version ORDER BY id DESC LIMIT 1")
    if policy is None:
        from correl8 import policy as rules
        policy = rules.current(conn)["id"]
    v = one(conn, """INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id, names_person, author_id,
                                                  classification, sections, needs_review)
                     VALUES (%s, %s, 'ACTOR', %s, %s, %s, false, %s, 'AMBER', '{OVERVIEW}', false) RETURNING id""",
            (p["id"], number, Jsonb(body), uuid.uuid4().bytes * 2, policy, u.id))
    conn.execute("UPDATE profile SET work_state = 'COMPLETE' WHERE id = %s", (p["id"],))
    return one(conn, "INSERT INTO report (version_id, profile_id, type, classification, blob_id, created_by) VALUES (%s, %s, 'ACTOR', 'AMBER', %s, %s) RETURNING id",
               (v["id"], p["id"], make.blob(conn, "reports")["id"], u.id))


def superseded(conn, report) -> bool:
    return value(conn, "SELECT superseded_at IS NOT NULL FROM report WHERE id = %s", (report["id"],))


# -- identifiers ----------------------------------------------------------------------------------------------

def test_an_identifier_is_known_only_to_those_who_may_open_its_item(world):
    w, address, platform = world, mail(), word()
    sent(w.b.post(f"{w.at}/accounts", json={"type": "EMAIL", "value": address, "platform": platform, "item_id": str(w.red["id"]), "note": "from the informant"}))
    assert [x["value"] for x in sent(w.b.get(w.at))["accounts"]] == [address]
    assert address in w.b.get(f"{w.at}/history").text
    for url in (w.at, f"{w.at}/timeline", f"{w.at}/history", f"{w.at}/export.csv?table=identifiers", f"{w.at}/export.csv?table=timeline"):
        r = w.a.get(url)
        assert r.status_code == 200 and address not in r.text and "informant" not in r.text, url
    for query in ({"q": address}, {"platform": platform}):
        assert sent(w.b.get("/profiles", params=query))["total"] == 1 and sent(w.a.get("/profiles", params=query))["total"] == 0
    assert sent(w.a.post("/search/identifiers", json={"text": address}))[0]["profiles"] == []
    new = {"kind": "INDIVIDUAL", "display_name": word(), "subject_basis": "Sells access to networks, in this story.",
           "identifiers": [{"type": "EMAIL", "value": address}]}
    sent(w.a.post("/profiles", json=new))           # no "a profile like this may exist"
    with transaction() as conn:
        hidden = value(conn, "SELECT id FROM account WHERE profile_id = %s", (w.page["id"],))
    error(w.a.patch(f"/accounts/{hidden}", json={"note": "x"}), 404, "not_found")
    error(w.a.delete(f"/accounts/{hidden}"), 404, "not_found")


def test_finding_a_hidden_identifier_again_says_nothing_and_shows_only_ones_own(world):
    w, address = world, mail()
    sent(w.b.post(f"{w.at}/accounts", json={"type": "EMAIL", "value": address, "item_id": str(w.red["id"]), "note": "from the informant"}))
    mine = sent(w.a.post(f"{w.at}/accounts", json={"type": "EMAIL", "value": address, "note": "on the forum"}))
    assert mine["note"] == "on the forum" and mine["item_id"] is None
    assert [x["note"] for x in sent(w.a.get(w.at))["accounts"]] == ["on the forum"]
    assert "informant" not in w.a.get(f"{w.at}/history").text and actions(w.a, w.at, "ACCOUNT_CHANGED") == []
    (was,) = actions(w.b, w.at, "ACCOUNT_CHANGED")
    assert was["was"]["note"] == "from the informant", "the record keeps what it said, for those who may open the item"


def test_an_import_from_a_closed_item_does_not_open_it(world):
    w, address, name = world, mail(), word()
    with transaction() as conn:
        item = make.item(conn, w.page, w.high, classification="RED", kind="CHAT", provenance_class="OPEN_GROUP")
        known = make.profile(conn, w.high, word())
        conn.execute("""INSERT INTO chat_speaker (item_id, speaker_key, speaker, message_count, profile_id) VALUES (%s, 'k', %s, 3, %s)""",
                     (item["id"], name, known["id"]))
    made = sent(w.b.post(f"{w.at}/imports", json={"source": "CHAT", "item_id": str(item["id"])}))
    (party,) = made["parties"]
    assert party["match"]["id"] == str(known["id"])
    with transaction() as conn:
        conn.execute("UPDATE import_row SET identifiers = %s WHERE id = %s",
                     (Jsonb([{"type": "EMAIL", "value": address, "norm": address, "strong": True}]), party["id"]))
    at = f"/imports/{made['id']}"
    sent(w.b.put(f"{at}/decisions", json={"parties": [{"id": party["id"], "decision": "MATCH"}]}))
    e = error(w.b.post(f"{at}/apply"), 409, "conflict")
    assert name in e["message"] and len(e["reasons"]) == 2
    assert sent(w.b.get(f"/profiles/{known['id']}"))["accounts"] == [], "nothing was created"
    sent(w.b.post(f"/profiles/{known['id']}/aliases", json={"value": name}))        # somebody cleared decides that its readers may know
    sent(w.b.post(f"{at}/apply"))
    assert [x["value"] for x in sent(w.b.get(f"/profiles/{known['id']}"))["accounts"]] == [address]
    assert sent(w.a.get(f"/profiles/{known['id']}"))["accounts"] == [] and address not in w.a.get(f"/profiles/{known['id']}/history").text
    hidden, absent = (error(w.a.get(f"/imports/{i}"), 404)["message"] for i in (made["id"], uuid.uuid4()))
    assert hidden == absent


# -- alerts ---------------------------------------------------------------------------------------------------

def told(b) -> str:
    return " ".join(r["message"] for r in sent(b.get("/alerts"))["rows"])


def test_an_alert_gives_away_neither_a_closed_item_nor_a_profile_closed_since(tx, world):
    w, address, other = world, mail(), mail()
    with tx() as conn:
        his = make.profile(conn, w.low, word())
    for x in (address, other):
        sent(w.a.post(f"/profiles/{his['id']}/accounts", json={"type": "EMAIL", "value": x}))
    sent(w.b.post(f"{w.at}/accounts", json={"type": "EMAIL", "value": address, "item_id": str(w.red["id"])}))
    with tx() as conn:          # the same for an item that was read and is not on the page yet
        alerts.shared_identifier(conn, w.page["id"], "EMAIL", address, f"Email address {address}", "RED")
    assert told(w.a) == "" and his["display_name"] in told(w.b), "only the one who is cleared hears of it"

    sent(w.b.post(f"{w.at}/accounts", json={"type": "EMAIL", "value": other}))
    assert w.page["display_name"] in told(w.a) and other in told(w.a)
    sent(w.b.patch(w.at, json={"visibility": "RESTRICTED"}))
    assert w.page["display_name"] not in told(w.a) and "cannot open" in told(w.a)
    sent(w.b.patch(w.at, json={"visibility": "TEAM"}))
    with tx() as conn:
        conn.execute("UPDATE account SET item_id = %s WHERE profile_id = %s", (w.red["id"], w.page["id"]))
    assert w.page["display_name"] not in told(w.a) and other not in told(w.a)


def test_why_a_profile_was_reopened_never_quotes_a_claim_to_the_uncleared(tx, world):
    w = world
    with tx() as conn:
        auditor = make.user(conn, "REVIEWER", clearance="AMBER")
        conn.execute("UPDATE profile SET owner_id = %s WHERE id = %s", (w.low.id, w.page["id"]))
        claim = make.claim(conn, w.page, w.high, w.red, label="Runs a source inside agency X")
        finished(conn, w.page, w.high, [claim["id"]])
        # As it was written before the reasons were neutral.
        ledger.record(conn, w.high, "PROFILE_REOPENED", "profile", w.page["id"], w.page["id"], reason="“Runs a source inside agency X” was withdrawn")
        alerts.tell_owner(conn, w.page["id"], "REOPENED", "The profile was reopened: “Runs a source inside agency X” was withdrawn.")
    sent(w.b.post(f"/claims/{claim['id']}/withdraw", json={"reason": "No longer held"}))
    audit = Browser(auditor)
    for r in (w.a.get("/alerts"), w.a.get(w.at), w.a.get(f"{w.at}/history"), audit.get("/ledger", params={"profile_id": str(w.page["id"])})):
        assert r.status_code == 200 and "agency X" not in r.text
    assert "reopened" in told(w.a) and sent(w.a.get(w.at))["profile"]["reopened_reason"]


# -- relationships --------------------------------------------------------------------------------------------

def test_the_claim_of_a_tie_names_the_other_profile_only_to_those_who_see_the_tie(tx, world):
    w = world
    with tx() as conn:
        other = make.profile(conn, w.high, f"zmey{word()}")
        item = make.item(conn, w.page, w.high)
    r = sent(w.b.post(f"{w.at}/relationships", json={"type": "COMMUNICATES_WITH", "direction": "BOTH", "other_id": str(other["id"]), "role": "police source",
                                                    "item_ids": [str(item["id"])]}))
    said = f"{other['display_name']} (police source)"
    assert [c["value"] for c in sent(w.a.get(w.at))["claims"]] == [said] and said in w.a.get(f"{w.at}/export.csv?table=claims").text
    sent(w.b.patch(f"/profiles/{other['id']}", json={"visibility": "RESTRICTED"}))
    for url in (w.at, f"{w.at}/timeline", f"{w.at}/export.csv?table=claims", f"{w.at}/history"):
        assert "zmey" not in (text := w.a.get(url).text) and "police" not in text, url
    assert sent(w.a.get("/profiles", params={"q": other["display_name"]}))["total"] == 0
    with tx() as conn:
        reviewer = make.user(conn, "REVIEWER", clearance="AMBER")
        make.grade(conn, w.high, {"id": r["claim"]["id"]}, "LOW")
        report = finished(conn, w.page, w.high, [r["claim"]["id"]])
    rows = [x for x in sent(Browser(reviewer).get("/ledger", params={"profile_id": str(w.page["id"])}))["rows"] if x["action"] == "RELATIONSHIP_ADDED"]
    assert [x["detail"] for x in rows] == [{}], "the auditor sees that something was recorded, and not what"

    # Its grade was given to these dates.
    assert sent(w.b.patch(f"/relationships/{r['id']}", json={"valid_from": "2025-01-01"}))["claim"]["confidence"] is None
    with tx() as conn:
        assert superseded(conn, report)
    assert actions(w.b, w.at, "RELATIONSHIP_CHANGED")[0]["grade_removed"] == "LOW"


def test_claims_written_before_are_put_the_same_way(tx, world):
    from correl8.migrate import migration_files
    w = world
    with tx() as conn:
        other = make.profile(conn, w.high, word(), kind="GROUP")
    r = sent(w.b.post(f"{w.at}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_id": str(other["id"]), "role": "coder"}))
    with tx() as conn:
        conn.execute("UPDATE claim SET value = %s WHERE id = %s", (f"{other['display_name']} (coder)", r["claim"]["id"]))
        conn.execute(dict(migration_files())["0012_visibility.sql"])
        assert value(conn, "SELECT value FROM claim WHERE id = %s", (r["claim"]["id"],)) == "A group with a profile of its own"
    assert sent(w.b.get(w.at))["claims"][0]["value"] == f"{other['display_name']} (coder)"


def test_a_hidden_tie_is_not_given_away_by_the_history_or_by_a_refusal(tx, world):
    w = world
    with tx() as conn:
        group = make.profile(conn, w.high, word(), kind="GROUP")
    tie = {"type": "MEMBER_OF", "direction": "OUT", "other_id": str(group["id"])}
    sent(w.b.post(f"{w.at}/relationships", json=tie | {"role": "paid informant", "item_ids": [str(w.red["id"])]}))
    assert sent(w.a.get(w.at))["relationships"] == [] and "informant" not in w.a.get(f"{w.at}/history").text
    sent(w.a.post(f"{w.at}/relationships", json=tie))
    assert len(sent(w.a.get(w.at))["relationships"]) == 1 and len(sent(w.b.get(w.at))["relationships"]) == 2
    error(w.a.post(f"{w.at}/relationships", json=tie), 409, "conflict")


# -- the history and the ledger -------------------------------------------------------------------------------

def test_who_was_given_access_is_for_those_who_manage_it(tx, world):
    w = world
    with tx() as conn:
        liaison = make.user(conn)
        viewer = make.user(conn, "REVIEWER")
    people = [{"user_id": str(w.low.id), "can_write": False}, {"user_id": str(viewer.id), "can_write": False}, {"user_id": str(liaison.id), "can_write": True}]
    sent(w.b.put(f"{w.at}/access", json={"people": people}))
    sent(w.b.patch(w.at, json={"visibility": "RESTRICTED"}))
    assert str(liaison.id) in str(actions(w.b, w.at, "ACCESS_CHANGED"))
    assert actions(w.a, w.at, "ACCESS_CHANGED") == [{}]
    assert str(liaison.id) not in Browser(viewer).get("/ledger", params={"profile_id": str(w.page["id"])}).text


def test_the_ledger_hides_the_ids_that_the_history_hides(tx, world):
    w = world
    with tx() as conn:
        reviewer = make.user(conn, "REVIEWER", clearance="AMBER")
        closed = make.profile(conn, w.high, visibility="RESTRICTED")
        there, here = make.item(conn, closed, w.high), make.item(conn, w.page, w.high)
        ledger.record(conn, w.high, "ITEM_SOURCE_SET", "item", here["id"], w.page["id"], same_as=str(there["id"]))
        ledger.record(conn, w.high, "CHAT_SPEAKER_SET", "item", here["id"], w.page["id"], speaker="kai", is_profile=str(closed["id"]))
    for text in (Browser(reviewer).get("/ledger", params={"profile_id": str(w.page["id"])}).text, w.a.get(f"{w.at}/history").text):
        assert str(there["id"]) not in text and str(closed["id"]) not in text and "kai" in text
    assert str(there["id"]) in w.b.get(f"{w.at}/history").text


def test_a_change_records_what_it_was_for_those_it_was_written_for(tx, world):
    w = world
    basis = "Named by the informant as the seller."
    sent(w.b.patch(w.at, json={"classification": "RED"}))
    sent(w.b.patch(w.at, json={"subject_basis": basis, "status": "DORMANT"}))
    sent(w.b.patch(w.at, json={"subject_basis": "Sells access on two forums.", "classification": "AMBER"}))
    mine = actions(w.b, w.at, "PROFILE_CHANGED")
    assert [d["was"].get("subject_basis") for d in mine] == [basis, w.page["subject_basis"], None] and "then" not in mine[0]
    theirs = actions(w.a, w.at, "PROFILE_CHANGED")
    assert basis not in str(theirs) and theirs[1]["fields"] == ["status", "subject_basis"] and theirs[1]["now"] == {"status": "DORMANT"}
    sent(w.b.patch(w.at, json={"summary": "Seen on two forums."}))
    assert actions(w.a, w.at, "PROFILE_CHANGED")[0]["now"] == {"summary": "Seen on two forums."}


def test_a_source_count_does_not_say_what_a_closed_case_holds(tx, world):
    w, group = world, uuid.uuid4()
    with tx() as conn:
        closed = make.profile(conn, w.high, visibility="RESTRICTED")
        make.item(conn, closed, w.high, group=group)
        make.item(conn, w.page, w.high, group=group)
    count = [{i["title"]: i["sources_shared_with"] for i in sent(x.get(w.at))["items"]} for x in (w.a, w.b)]
    assert set(count[0].values()) == {0} and max(count[1].values()) == 1


# -- merging and splitting ------------------------------------------------------------------------------------

def merged(w, winner, loser) -> str:
    sent(w.b.post(f"/profiles/{winner}/merge", json={"loser_id": str(loser), "reason": "The same key signs both."}))
    with transaction() as conn:
        return value(conn, "SELECT id FROM profile_merge WHERE loser_id = %s AND reversed_at IS NULL", (loser,))


def test_undoing_a_merge_keeps_the_label_when_anything_was_written_under_it(tx, world):
    w = world
    with tx() as conn:
        lost = [make.profile(conn, w.high, word(), classification="RED") for _ in range(2)]
    sent(w.b.post(f"/merges/{merged(w, w.page['id'], lost[0]['id'])}/undo"))
    assert sent(w.b.get(w.at))["profile"]["classification"] == "AMBER", "nobody wrote anything"
    assert lost[0]["display_name"] not in w.a.get(f"{w.at}/history").text, "nor does the history keep the name of the other"
    audit = browser("REVIEWER", clearance="AMBER")
    assert lost[0]["display_name"] not in audit.get("/ledger", params={"profile_id": str(w.page["id"])}).text

    m = merged(w, w.page["id"], lost[1]["id"])
    sent(w.b.get(w.at))         # reading is not writing
    sent(w.b.post(f"{w.at}/tasks", json={"title": "Ask agent K about the other case"}))
    sent(w.b.post(f"/merges/{m}/undo"))
    assert sent(w.b.get(w.at))["profile"]["classification"] == "RED"
    error(w.a.get(w.at), 404)


def test_the_name_from_a_merge_stays_hidden_when_it_is_taken_off(tx, world):
    w = world
    with tx() as conn:
        lost = make.profile(conn, w.high, word(), visibility="RESTRICTED")
    sent(w.b.patch(w.at, json={"visibility": "RESTRICTED"}))
    m = merged(w, w.page["id"], lost["id"])
    (alias,) = sent(w.b.get(w.at))["aliases"]
    sent(w.b.delete(f"/aliases/{alias['id']}"))
    sent(w.b.post(f"/merges/{m}/undo"))
    sent(w.b.patch(w.at, json={"visibility": "TEAM"}))
    assert lost["display_name"] not in w.a.get(f"{w.at}/history").text
    assert lost["display_name"] in w.b.get(f"{w.at}/history").text


def test_reports_follow_what_they_say_through_a_merge_and_back(tx, world):
    w = world
    with tx() as conn:
        lost = make.profile(conn, w.high, word())
        own = make.claim(conn, w.page, w.high)
        item = make.item(conn, lost, w.high)
        claim = make.claim(conn, lost, w.high, item)
        before, mine = finished(conn, lost, w.high, [claim["id"]]), finished(conn, w.page, w.high, [own["id"]])
    m = merged(w, w.page["id"], lost["id"])
    with tx() as conn:
        assert superseded(conn, before) and not superseded(conn, mine)
        # Made while the two were one. It names an identifier of the other and none of its claims.
        during = finished(conn, w.page, w.high, number=2)
    sent(w.b.post(f"/merges/{m}/undo"))
    with tx() as conn:
        assert superseded(conn, during)
        assert value(conn, "SELECT work_state FROM profile WHERE id = %s", (lost["id"],)) == "REOPENED"


def test_undoing_a_merge_leaves_earlier_reports_alone(tx, world):
    w = world
    with tx() as conn:
        lost = make.profile(conn, w.high, word())
        mine = finished(conn, w.page, w.high, [make.claim(conn, w.page, w.high)["id"]])
    sent(w.b.post(f"/merges/{merged(w, w.page['id'], lost['id'])}/undo"))
    with tx() as conn:
        assert not superseded(conn, mine)


def test_a_split_supersedes_what_was_said_of_both_and_records_the_answers_it_drops(tx, world):
    w = world
    with tx() as conn:
        item = make.item(conn, w.page, w.high)
        name = one(conn, "INSERT INTO alias (profile_id, value, norm, created_by) VALUES (%s, 'x1', 'x1', %s) RETURNING id", (w.page["id"], w.high.id))
        report = finished(conn, w.page, w.high)
    h = sent(w.b.post(f"{w.at}/hypotheses", json={"statement": "They are one person."}))
    sent(w.b.put(f"/hypotheses/{h['id']}/items/{item['id']}", json={"stance": "INCONSISTENT"}))
    sent(w.b.post(f"{w.at}/split", json={"display_name": word(), "subject_basis": "A second person used the same name.",
                                         "item_ids": [str(item["id"])], "alias_ids": [str(name["id"])]}))
    with tx() as conn:
        assert superseded(conn, report), "the name it lists belongs to somebody else"
    dropped = actions(w.b, w.at, "HYPOTHESIS_WEIGHED")[0]
    assert dropped["stance"] is None and dropped["was"] == "INCONSISTENT" and dropped["item"] == str(item["id"]) and dropped["why"]


# -- waiting for each other -----------------------------------------------------------------------------------

def test_a_locked_profile_can_still_be_pointed_at(tx, world):
    """What deadlocked: one held the ledger and named a profile, the other held that profile and wanted the ledger."""
    from correl8 import access
    with tx() as holder:
        access.open_profile(holder, world.high, world.page["id"], write=True)
        profiles.change(holder, world.high, world.page["id"], {"status": "DORMANT"})
        with tx() as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            conn.execute("INSERT INTO alert (user_id, profile_id, kind, message, dedupe) VALUES (%s, %s, 'T', 'x', 'x')", (world.high.id, world.page["id"]))


def test_an_import_waits_for_its_profiles_before_it_holds_the_ledger(tx, world):
    w, names = world, [word(), word()]
    with tx() as conn:
        crew = make.profile(conn, w.high, word(), kind="GROUP")
        known = make.profile(conn, w.high, names[1])
    made = sent(w.b.post(f"/profiles/{crew['id']}/imports", json={"source": "ROSTER", "text": f"nick,role,jabber\n{names[0]},coder,\n{names[1]},coder,{mail()}\n"}))
    sent(w.b.put(f"/imports/{made['id']}/decisions", json={
        "parties": [{"id": p["id"], "decision": "MATCH" if p["match"] else "NEW"} for p in made["parties"]],
        "ties": [{"id": t["id"], "decision": "ACCEPT"} for t in made["ties"]]}))
    got = []
    worker = threading.Thread(target=lambda: got.append(w.b.post(f"/imports/{made['id']}/apply")))
    with tx() as holder:
        holder.execute("SELECT 1 FROM profile WHERE id = %s FOR NO KEY UPDATE", (known["id"],))
        worker.start()
        worker.join(1.5)
        assert worker.is_alive(), "it waits for the profile"
        with tx() as conn:
            conn.execute("SET LOCAL lock_timeout = '2s'")
            ledger.record(conn, w.high, "TEST_STEP")
    worker.join(20)
    assert sent(got[0]) == {"created": 1, "matched": 1, "ties": 2}


def test_a_part_that_went_while_somebody_waited_is_gone(tx, world):
    w, got = world, []
    note = sent(w.b.post(f"{w.at}/aliases", json={"value": word()}))
    worker = threading.Thread(target=lambda: got.append(w.b.delete(f"/aliases/{note['id']}")))
    with tx() as holder:
        holder.execute("SELECT 1 FROM profile WHERE id = %s FOR NO KEY UPDATE", (w.page["id"],))
        worker.start()
        worker.join(1)
        holder.execute("DELETE FROM alias WHERE id = %s", (note["id"],))
    worker.join(20)
    error(got[0], 404, "not_found")
    with tx() as conn:
        assert all_rows(conn, "SELECT 1 FROM ledger WHERE object_id = %s AND action = 'ALIAS_REMOVED'", (note["id"],)) == []


def test_the_ledger_check_says_when_storage_did_not_answer(monkeypatch):
    from correl8 import store

    def away(*_, **__):
        raise store.Away("No answer.")

    monkeypatch.setattr(store, "list_anchors", away)
    assert "storage" in error(browser("REVIEWER").post("/ledger/verify"), 503)["message"]
