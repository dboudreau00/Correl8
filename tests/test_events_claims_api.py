"""Events and claims through the API."""
from __future__ import annotations

import uuid

import make
import pytest
from api import Browser, browser, error

from correl8.db import one, value

GRADE = {"confidence": "MODERATE", "reliability": "B", "credibility": "2", "rationale": "Two captured threads say so."}
CLAIM = {"id", "section", "label", "value", "stance", "key_judgement", "confidence", "reliability", "credibility", "basis", "rationale",
         "graded_by", "graded_at", "second_review", "cap", "cap_reasons", "to_raise", "may_raise", "lowered_from", "lowered_reason",
         "has_open_contradiction", "contradiction_note", "stale", "last_reviewed_at", "observed_at", "valid_from", "valid_to", "techniques",
         "classification", "items", "hidden_items", "created_at"}


@pytest.fixture
def desk(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        items = [make.item(conn, p, u, "SEALED"), make.item(conn, p, u)]
    return Browser(u), u, p, items


# -- claims ---------------------------------------------------------------------------------------------------

def test_a_claim_from_first_words_to_withdrawal(tx, desk):
    b, u, p, (sealed, linked) = desk
    c = b.post(f"/profiles/{p['id']}/claims", json={"section": "OVERVIEW", "label": "Role", "value": "Broker", "item_ids": [str(sealed["id"])]})
    assert c.status_code == 200, c.text
    c = c.json()
    assert set(c) == CLAIM and c["confidence"] is None and c["cap"] == "MODERATE" and len(c["items"]) == 1
    url = f"/claims/{c['id']}"
    full = GRADE | {"basis": "DIRECT_OBSERVATION"}
    e = error(b.post(f"{url}/grade", json=full | {"confidence": "HIGH"}), 409, "conflict")
    assert "moderate" in e["message"] and e["reasons"]
    c = b.put(f"{url}/items/{linked['id']}", json={"role": "SUPPORTS", "note": "Second thread"}).json()
    assert c["cap"] == "HIGH" and [i["note"] for i in c["items"]] == ["", "Second thread"]
    c = b.post(f"{url}/grade", json=full | {"confidence": "HIGH"}).json()
    assert c["confidence"] == "HIGH" and c["graded_by"]["name"] == u.name
    error(b.post(f"{url}/review"), 403)
    assert browser("REVIEWER").post(f"{url}/review").json()["second_review"]
    assert b.post(f"{url}/current").status_code == 200
    c = b.delete(f"{url}/items/{linked['id']}").json()
    assert (c["confidence"], c["lowered_from"], c["second_review"]) == ("MODERATE", "HIGH", None)
    c = b.patch(url, json={"value": "Reseller"}).json()
    assert c["value"] == "Reseller" and c["confidence"] is None
    error(b.post(f"{url}/withdraw", json={"reason": " "}), 400)
    assert b.post(f"{url}/withdraw", json={"reason": "Another person."}).status_code == 204
    error(b.patch(url, json={"value": "x"}), 409)


def test_claims_stay_behind_their_section_and_label(tx, desk):
    b, u, p, (sealed, _) = desk
    make_claim = lambda section: b.post(f"/profiles/{p['id']}/claims", json={"section": section, "label": "L", "value": "V"}).json()  # noqa: E731
    name = make_claim("IDENTITY")
    low, viewer = browser(sections=()), browser("VIEWER")
    error(low.patch(f"/claims/{name['id']}", json={"value": "x"}), 404)
    error(low.post(f"/profiles/{p['id']}/claims", json={"section": "IDENTITY", "label": "L", "value": "V"}), 403)
    error(viewer.post(f"/claims/{make_claim('OVERVIEW')['id']}/current"), 403)
    error(b.post(f"/profiles/{p['id']}/claims", json={"section": "GOSSIP", "label": "L", "value": "V"}), 400, "invalid")
    error(b.put(f"/claims/{name['id']}/items/{uuid.uuid4()}", json={"role": "SUPPORTS"}), 404)


def test_null_empties_the_note_and_the_stance_and_nothing_else(tx, desk):
    b, u, p, _ = desk
    c = b.post(f"/profiles/{p['id']}/claims", json={"section": "OVERVIEW", "label": "Role", "value": "Broker", "stance": "OBSERVED"}).json()
    url = f"/claims/{c['id']}"
    assert b.patch(url, json={"contradiction_note": "A copycat."}).json()["contradiction_note"] == "A copycat."
    kept = b.patch(url, json={"key_judgement": True}).json()
    assert kept["contradiction_note"] == "A copycat." and kept["stance"] == "OBSERVED"
    emptied = b.patch(url, json={"contradiction_note": None, "stance": None}).json()
    assert emptied["contradiction_note"] is None and emptied["stance"] is None and emptied["value"] == "Broker"
    for field in ("label", "value", "key_judgement"):
        assert error(b.patch(url, json={field: None}), 400)["reasons"]


# -- events ---------------------------------------------------------------------------------------------------

def event(b, *profiles, **more):
    r = b.post("/events", json={"title": "Sale of access", "kind": "SALE", "starts_on": "2026-03-01", "precision": "DAY",
                                "classification": "AMBER", "participants": [{"profile_id": str(p["id"]), "part": "seller"} for p in profiles]} | more)
    assert r.status_code == 200, r.text
    return r.json()


def test_an_event_is_made_changed_found_and_removed(tx, desk):
    b, u, p, (sealed, _) = desk
    tag = uuid.uuid4().hex[:8]
    e = event(b, p, title=f"Sale {tag}", item_ids=[str(sealed["id"])], participants=[
        {"profile_id": str(p["id"]), "part": "seller"}, {"name": "Shop Ltd", "part": "victim"}])
    assert e["items"] == 1 and e["evidence"][0]["id"] == str(sealed["id"]) and e["can_write"] and e["confidence"] is None
    assert {(x["name"], x["profile"] is None) for x in e["participants"]} == {(p["display_name"], False), ("Shop Ltd", True)}
    for params, hits in (({"q": tag}, 1), ({"q": tag, "from": "2026-03-02"}, 0), ({"q": tag, "to": "2026-03-01", "kind": "SALE"}, 1),
                         ({"profile_id": str(p["id"])}, 1), ({"q": tag, "sort": "title"}, 1)):
        assert b.get("/events", params=params).json()["total"] == hits, params
    error(b.get("/events", params={"sort": "secret"}), 400)
    error(b.patch(f"/events/{e['id']}", json={"ends_on": "2026-02-01"}), 400)
    e = b.patch(f"/events/{e['id']}", json={"ends_on": "2026-03-04", "participants": [{"profile_id": str(p["id"]), "part": "broker"}]}).json()
    assert e["ends_on"] == "2026-03-04" and [x["part"] for x in e["participants"]] == ["broker"]
    with tx() as conn:
        seen = {r["action"] for r in conn.execute("SELECT action FROM ledger WHERE object_id = %s AND profile_id = %s", (e["id"], p["id"]))}
    assert {"EVENT_ADDED", "EVENT_CHANGED"} <= seen
    assert b.delete(f"/events/{e['id']}").status_code == 204
    error(b.get(f"/events/{e['id']}"), 404)


def test_a_graded_event_needs_accepted_evidence_and_loses_its_grade_with_it(tx, desk):
    b, u, p, (_, linked) = desk
    with tx() as conn:
        maybe = make.item(conn, p, u, "POSSIBLE")
    e = event(b, p, item_ids=[str(maybe["id"])])
    url = f"/events/{e['id']}"
    assert error(b.post(f"{url}/grade", json=GRADE), 409)["reasons"]
    b.patch(url, json={"item_ids": [str(maybe["id"]), str(linked["id"])]})
    error(b.post(f"{url}/grade", json=GRADE | {"rationale": " "}), 400)
    assert b.post(f"{url}/grade", json=GRADE).json()["confidence"] == "MODERATE"
    r = b.post(f"/items/{linked['id']}/state", json={"state": "RULED_OUT", "reason": "Somebody else."})
    assert r.status_code == 200, r.text
    assert b.get(url).json()["confidence"] is None
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'EVENT_UNGRADED' AND profile_id = %s", (p["id"],)) == 1
    b.post(f"/items/{linked['id']}/state", json={"state": "LINKED", "relevance": "HIGH", "reason": "It was them."})
    b.post(f"{url}/grade", json=GRADE)
    assert b.patch(url, json={"item_ids": [str(maybe["id"])]}).json()["confidence"] is None
    b.patch(url, json={"item_ids": [str(linked["id"])]})
    b.post(f"{url}/grade", json=GRADE)
    assert b.patch(url, json={"classification": "RED"}).json()["confidence"] == "MODERATE"
    assert b.patch(url, json={"summary": "It went otherwise."}).json()["confidence"] is None


def test_an_event_is_held_to_its_sources_and_seals(tx, desk):
    b, u, p, (sealed, linked) = desk
    url = f"/events/{event(b, p, item_ids=[str(linked['id'])])['id']}"
    e = error(b.post(f"{url}/grade", json=GRADE | {"confidence": "HIGH"}), 409)
    assert "moderate" in e["message"] and any("one independent source" in r for r in e["reasons"]) and any("sealed" in r for r in e["reasons"])
    b.patch(url, json={"item_ids": [str(linked["id"]), str(sealed["id"])]})
    assert b.post(f"{url}/grade", json=GRADE | {"confidence": "HIGH"}).json()["confidence"] == "HIGH"
    b.post(f"/items/{sealed['id']}/state", json={"state": "RULED_OUT", "reason": "Somebody else."})
    assert b.get(url).json()["confidence"] == "MODERATE"
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'EVENT_LOWERED' AND profile_id = %s", (p["id"],)) == 1
        made = make.item(conn, p, u, kind="ANALYSIS", origin="ANALYSIS_STYLE")
    b.patch(url, json={"item_ids": [str(made["id"])]})
    assert b.get(url).json()["confidence"] == "LOW", "a typing comparison alone"


def test_the_last_profile_cannot_be_taken_off_an_event(tx, desk):
    b, u, *_ = desk
    with tx() as conn:
        closed = make.profile(conn, u, visibility="RESTRICTED")
    e = event(b, closed, title="Handover at the harbour")
    for left in ([], [{"name": "Somebody"}]):
        assert "remove the event" in error(b.patch(f"/events/{e['id']}", json={"participants": left}), 409)["message"]
    error(browser().get(f"/events/{e['id']}"), 404)


def test_what_an_event_said_stays_on_record(tx, desk):
    b, u, p, (sealed, _) = desk
    url = f"/events/{event(b, p, item_ids=[str(sealed['id'])])['id']}"
    b.post(f"{url}/grade", json=GRADE)
    b.post(f"{url}/grade", json=GRADE | {"confidence": "LOW", "rationale": "Less sure."})
    b.patch(url, json={"starts_on": "2026-04-01"})
    with tx() as conn:
        said = {r["action"]: r["detail"] for r in conn.execute("SELECT action, detail FROM ledger WHERE object_id = %s ORDER BY seq", (url[8:],))}
    assert said["EVENT_CHANGED"]["was"] == {"starts_on": "2026-03-01"} and said["EVENT_CHANGED"]["now"] == {"starts_on": "2026-04-01"}
    assert said["EVENT_GRADED"]["was"]["rationale"] == GRADE["rationale"] and said["EVENT_GRADED"]["rationale"] == "Less sure."


def test_who_sees_an_event_and_who_in_it(tx, desk):
    b, u, p, (sealed, _) = desk
    with tx() as conn:
        closed = make.profile(conn, u, visibility="RESTRICTED")
        red = make.item(conn, p, u, classification="RED")
    low = browser(clearance="AMBER")
    both, only, raised = event(b, p, closed), event(b, closed), event(b, p, item_ids=[str(red["id"])])
    assert raised["classification"] == "RED", "an event is as secret as what it is made of"
    seen = low.get(f"/events/{both['id']}").json()
    assert [x["name"] for x in seen["participants"]] == [p["display_name"]] and closed["display_name"] not in str(seen)
    for hidden in (only, raised):
        error(low.get(f"/events/{hidden['id']}"), 404)
        error(low.patch(f"/events/{hidden['id']}", json={"title": "x"}), 404)
    assert low.get("/events", params={"profile_id": str(closed["id"])}).json() == {"rows": [], "total": 0}
    # Replacing the participants one can see leaves the one they cannot.
    keep = {"participants": [{"profile_id": str(p["id"]), "part": "buyer"}, {"name": "Somebody"}]}
    assert low.patch(f"/events/{both['id']}", json=keep).status_code == 200
    error(low.patch(f"/events/{both['id']}", json={"participants": [{"name": "Somebody"}]}), 409)
    with tx() as conn:
        assert one(conn, "SELECT 1 FROM event_participant WHERE event_id = %s AND profile_id = %s", (both["id"], closed["id"]))
    error(low.post("/events", json={"title": "x", "kind": "SALE", "starts_on": "2026-03-01", "precision": "DAY", "classification": "AMBER",
                                    "participants": [{"profile_id": str(closed["id"])}]}), 404)
    error(browser("VIEWER").patch(f"/events/{both['id']}", json={"title": "x"}), 403)
