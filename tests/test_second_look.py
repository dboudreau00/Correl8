"""A second reviewer on request, and reviews of single claims, which approving a version says nothing about."""
from __future__ import annotations

import json

import make
from api import Browser, error
from test_gates_versions import ready
from test_reports_exports import fetch, text

from correl8 import versions
from correl8.db import all_rows, one


def good(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def submit(web, p, status=200, **body):
    return good(web.post(f"/profiles/{p['id']}/versions", json={"purpose": "ACTOR"} | body), status)


def test_an_actor_profile_goes_to_a_reviewer_when_somebody_asks(tx):
    with tx() as conn:
        u, other = make.user(conn), make.user(conn, "REVIEWER")
        p, _ = ready(conn, u)
    v = submit(Browser(u), p, request_review=True)
    assert v["state"] == "IN_REVIEW" and v["review"]["allowed"] is None
    assert Browser(u).get(f"/versions/{v['id']}").json()["can_report"] == []
    assert [x["id"] for x in Browser(other).get("/home").json()["reviews"] if x["profile"]["id"] == str(p["id"])] == [v["id"]]
    good(Browser(other).post(f"/versions/{v['id']}/review", json={"decision": "APPROVED", "note": "Read"}))
    said = text(fetch(u, good(Browser(u).post(f"/versions/{v['id']}/reports", json={"type": "ACTOR"}))))
    assert f"Approved by {other.name}" in said and "No second reviewer" not in said
    assert submit(Browser(u), p)["state"] == "COMPLETE", "only when somebody asks"
    with tx() as conn:
        asked = [r["detail"].get("review_requested") for r in all_rows(
            conn, "SELECT detail FROM ledger WHERE profile_id = %s AND action = 'VERSION_SUBMITTED' ORDER BY seq", (p["id"],))]
    assert asked == [True, False]


def test_nobody_asks_for_a_reviewer_and_signs_past_one_at_once(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
    signed = [{"gate": "reviewed", "reason": "Nobody else is on shift tonight."}]
    error(Browser(u).post(f"/profiles/{p['id']}/versions", json={"purpose": "ATTRIBUTION", "overrides": signed, "request_review": True}), 400)


def named(tx):
    """A version that names a person, its one identity claim not reviewed by anybody, and a reviewer."""
    with tx() as conn:
        u, other = make.user(conn), make.user(conn, "REVIEWER")
        p, _ = ready(conn, u)
        c = _named_claim(conn, u, p)
    return u, other, p, c, submit(Browser(u), p, include_identity=True)


def _named_claim(conn, u, p):
    sealed = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED' LIMIT 1", (p["id"],))
    c = make.claim(conn, p, u, sealed, section="IDENTITY", label="Real name")
    return make.grade(conn, u, c, "LOW") and c


def test_a_review_of_the_name_reaches_the_report_of_a_version_made_before_it(tx):
    u, other, p, c, v = named(tx)
    they = Browser(other)
    left = they.get(f"/versions/{v['id']}").json()["unreviewed"]
    assert left[0] == {"id": str(c["id"]), "label": "Real name", "value": "Initial access broker", "section": "IDENTITY", "allowed": True, "why": ""}
    mine = Browser(u).get(f"/versions/{v['id']}").json()["unreviewed"][0]
    assert mine["allowed"] is False and "did not grade" in mine["why"]
    good(they.post(f"/versions/{v['id']}/review", json={"decision": "APPROVED"}))
    order = {"type": "ACTOR"}
    assert "Claim not reviewed by a second person" in text(fetch(u, good(Browser(u).post(f"/versions/{v['id']}/reports", json=order))))
    good(they.post(f"/claims/{c['id']}/review"))
    d = they.get(f"/versions/{v['id']}").json()
    assert all(x["id"] != str(c["id"]) for x in d["unreviewed"])
    assert next(x for x in d["claims"] if x["id"] == str(c["id"]))["second_review"]["name"] == other.name
    said = text(fetch(u, good(Browser(u).post(f"/versions/{v['id']}/reports", json=order))))
    assert f"Claim reviewed by {other.name}" in said and "not reviewed by a second person" not in said


def test_a_review_of_a_claim_that_moved_on_says_nothing_about_the_version(tx):
    u, other, p, c, v = named(tx)
    with tx() as conn:
        more = make.item(conn, p, u)
    good(Browser(u).put(f"/claims/{c['id']}/items/{more['id']}", json={"role": "SUPPORTS"}))
    good(Browser(other).post(f"/claims/{c['id']}/review"))
    with tx() as conn:
        content = versions.content_of(conn, versions.load(conn, v["id"]))
        assert str(c["id"]) not in versions.reviewed_since(conn, content)
    left = next(x for x in Browser(other).get(f"/versions/{v['id']}").json()["unreviewed"] if x["id"] == str(c["id"]))
    assert left["allowed"] is False and "new version" in left["why"]


def test_the_list_of_what_nobody_reviewed_keeps_closed_claims_closed(tx):
    u, other, p, c, v = named(tx)
    with tx() as conn:
        shut = make.user(conn, "REVIEWER", sections=())
    d = Browser(shut).get(f"/versions/{v['id']}").json()
    assert [x["section"] for x in d["unreviewed"]] == ["OVERVIEW"] and "Real name" not in json.dumps(d)


def test_a_version_says_why_a_report_cannot_be_made_from_it(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        make.claim(conn, p, u, label="Left open")
    signed = [{"gate": "claims_graded", "reason": "The second one is not ours to grade."}]
    web = Browser(u)
    d = web.get(f"/versions/{submit(web, p, overrides=signed)['id']}").json()
    assert "STIX" not in d["can_report"] and d["cannot_report"] == [{"type": "STIX", "why": "Claims graded: 1 claim still to grade."}]
    waiting = web.get(f"/versions/{submit(web, p, overrides=signed, request_review=True)['id']}").json()
    assert waiting["can_report"] == waiting["cannot_report"] == [], "then the review is what it waits for"
