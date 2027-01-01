"""The confidence engine: ceilings, grading, lowering, reopening."""
from __future__ import annotations

import uuid

import make
import pytest

from correl8 import claims, items, policy
from correl8.db import one
from correl8.errors import Refused
from correl8.jsonutil import digest

CAPS = policy.parse(policy.default_text())["caps"]


def material(role="SUPPORTS", state="SEALED", group=None, origin="EXTERNAL"):
    return {"role": role, "state": state, "origin": origin, "origin_group": group or uuid.uuid4()}


def cap(*items, section="OVERVIEW", basis="DIRECT_OBSERVATION", stance=None, note=None, person=None):
    return claims.ceiling({"section": section, "basis": basis, "stance": stance, "contradiction_note": note}, list(items),
                          CAPS, person).cap


def test_the_table_in_the_project_map():
    one_source = uuid.uuid4()
    good = (material(), material(state="LINKED"))
    assert cap() is None
    assert cap(material(state="POSSIBLE"), material(state="RULED_OUT"), material(origin="CORREL8_EXPORT")) is None
    assert cap(*good, basis="SELF_CLAIM") == "LOW"
    assert cap(material()) == "MODERATE"
    assert cap(material(group=one_source), material(group=one_source), material(group=one_source)) == "MODERATE"
    assert cap(material(state="LINKED"), material(state="LINKED")) == "MODERATE"
    assert cap(*good, material("CONTRADICTS")) == "MODERATE"
    assert cap(*good, material("CONTRADICTS"), note="The seller misread the date.") == "HIGH"
    assert cap(material(origin="ANALYSIS_STYLE")) == "LOW"
    assert cap(material(origin="ANALYSIS_STYLE"), material()) == "MODERATE", "style adds no independent source"
    assert cap(material(state="LINKED"), material(state="LINKED"), material(origin="ANALYSIS_STYLE")) == "MODERATE", "nor a sealed one"
    assert cap(*good, section="BEHAVIOUR", stance="INFERRED") == "MODERATE"
    assert cap(*good, section="IDEOLOGY", stance="STATED") == "HIGH"
    assert cap(*good) == "HIGH"


def test_naming_a_person_needs_more():
    good = (material(), material(state="LINKED"))
    full = {"strong_identifier": True, "hypotheses": 2, "second_review": True}
    assert cap(*good, section="IDENTITY", person=full) == "HIGH"
    for missing in ({"strong_identifier": False}, {"hypotheses": 1}, {"second_review": False}):
        assert cap(*good, section="IDENTITY", person=full | missing) == "MODERATE"
    assert cap(*good, section="IDENTITY", basis="LEGAL_PROCESS", person=full | {"strong_identifier": False}) == "HIGH"


def test_every_limit_says_why_and_most_say_what_would_lift_it():
    c = claims.ceiling({"section": "OVERVIEW", "basis": "SELF_CLAIM", "stance": None, "contradiction_note": None},
                       [material(state="LINKED"), material("CONTRADICTS")], CAPS)
    assert c.cap == "LOW" and len(c.reasons) == len(c.to_raise) == 4
    assert "own word" in c.reasons[0], "the strictest limit comes first"


def start(tx, *states, **more):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        items = [make.item(conn, p, u, s) for s in states]
        return u, p, items, make.claim(conn, p, u, *items, **more)


def now(tx, c):
    with tx() as conn:
        return one(conn, "SELECT * FROM claim WHERE id = %s", (c["id"],))


def test_a_grade_above_the_ceiling_is_refused_with_reasons(tx):
    u, p, _, c = start(tx, "LINKED")
    with pytest.raises(Refused) as e, tx() as conn:
        make.grade(conn, u, c, "HIGH")
    assert e.value.status == 409 and "moderate" in e.value.message and len(e.value.reasons) >= 2
    with tx() as conn:
        assert make.grade(conn, u, c)["confidence"] == "MODERATE"


def test_possibles_are_allowed_on_an_ungraded_claim_only(tx):
    u, p, (linked, possible), c = start(tx, "LINKED", "POSSIBLE")
    with pytest.raises(Refused, match="not been accepted"), tx() as conn:
        make.grade(conn, u, c)
    with tx() as conn:
        claims.detach(conn, u, c["id"], possible["id"])
        make.grade(conn, u, c)
    with pytest.raises(Refused, match="Accept the item first"), tx() as conn:
        claims.attach(conn, u, c["id"], possible["id"], "SUPPORTS")


def test_a_malformed_grade_is_refused(tx):
    u, p, _, c = start(tx, "LINKED")
    fields = {"confidence": "LOW", "reliability": "B", "credibility": "2", "basis": "DIRECT_OBSERVATION", "rationale": "Seen."}
    for bad in ({"confidence": "SURE"}, {"reliability": "G"}, {"credibility": "0"}, {"basis": "HUNCH"}, {"rationale": " "}):
        with pytest.raises(Refused), tx() as conn:
            claims.grade(conn, u, c["id"], **fields | bad)


def test_losing_support_lowers_at_once_and_tells_the_owner(tx):
    u, p, (a, b), c = start(tx, "SEALED", "LINKED")
    with tx() as conn:
        make.grade(conn, u, c, "HIGH")
        claims.detach(conn, u, c["id"], b["id"])
        row = one(conn, "SELECT * FROM claim WHERE id = %s", (c["id"],))
        alert = one(conn, "SELECT message FROM alert WHERE user_id = %s AND kind = 'CLAIM_LOWERED'", (u.id,))
    assert (row["confidence"], row["lowered_from"]) == ("MODERATE", "HIGH") and row["lowered_reason"]
    assert "from high to moderate" in alert["message"]
    with tx() as conn:
        claims.detach(conn, u, c["id"], a["id"])
    row = now(tx, c)
    assert row["confidence"] is None and row["graded_by"] is None and row["lowered_from"] == "MODERATE"


def test_gaining_support_only_suggests(tx):
    u, p, _, c = start(tx, "SEALED")
    with tx() as conn:
        make.grade(conn, u, c)
        claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "SUPPORTS")
        (read,) = claims.for_profile(conn, u, p["id"], policy.current(conn)["content"])
    assert read["confidence"] == "MODERATE" and read["cap"] == "HIGH" and read["may_raise"]


def test_a_contradiction_caps_until_it_is_explained(tx):
    u, p, _, c = start(tx, "SEALED", "LINKED")
    with tx() as conn:
        make.grade(conn, u, c, "HIGH")
        claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "CONTRADICTS")
    assert now(tx, c)["confidence"] == "MODERATE"
    with tx() as conn:
        claims.edit(conn, u, c["id"], contradiction_note="That post is a known copycat.")
        assert make.grade(conn, u, c, "HIGH")["confidence"] == "HIGH"
        claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "CONTRADICTS")
    row = now(tx, c)
    assert row["confidence"] == "MODERATE" and row["contradiction_note"] is None, "a new contradiction needs its own answer"


def test_rewording_clears_the_grade_and_other_edits_do_not(tx):
    u, p, _, c = start(tx, "LINKED")
    with tx() as conn:
        make.grade(conn, u, c)
        claims.edit(conn, u, c["id"], key_judgement=True, value_=c["value"])
    assert now(tx, c)["confidence"] == "MODERATE"
    with tx() as conn:
        claims.edit(conn, u, c["id"], value_="Something else")
    assert now(tx, c)["confidence"] is None


def identity(tx):
    u, p, _, c = start(tx, "SEALED", "LINKED", section="IDENTITY", label="Real name")
    with tx() as conn:
        other = make.user(conn, "REVIEWER")
        conn.execute("INSERT INTO account (profile_id, type, value, norm, strong, created_by) VALUES (%s, 'TOX_PK', 'x', %s, true, %s)",
                     (p["id"], uuid.uuid4().hex, u.id))
        for text in ("It is the forum owner", "It is a reseller"):
            conn.execute("INSERT INTO hypothesis (profile_id, statement, created_by) VALUES (%s, %s, %s)", (p["id"], text, u.id))
        make.grade(conn, u, c)
    return u, p, c, other


def test_a_reviewed_identity_can_reach_high(tx):
    u, p, c, other = identity(tx)
    with pytest.raises(Refused, match="moderate"), tx() as conn:
        make.grade(conn, u, c, "HIGH")
    with tx() as conn:
        claims.second_review(conn, other, c["id"])
    with tx() as conn:
        assert make.grade(conn, u, c, "HIGH")["confidence"] == "HIGH"
    assert now(tx, c)["second_review_by"] == other.id


def test_a_review_does_not_outlive_what_was_reviewed(tx):
    """The reviewer agreed to these words, on this footing and this support."""
    def reviewed():
        u, p, c, other = identity(tx)
        with tx() as conn:
            claims.second_review(conn, other, c["id"])
            make.grade(conn, u, c, "HIGH")
        return u, p, c, other

    u, p, c, other = reviewed()
    with pytest.raises(Refused, match="moderate"), tx() as conn:
        make.grade(conn, u, c, "HIGH", basis="ANALYST_INFERENCE")
    with tx() as conn:          # more support leaves it standing
        more = make.item(conn, p, u)
        claims.attach(conn, u, c["id"], more["id"], "SUPPORTS")
    assert now(tx, c)["confidence"] == "HIGH"
    with tx() as conn:          # taking some away does not
        claims.detach(conn, u, c["id"], more["id"])
    row = now(tx, c)
    assert row["second_review_by"] is None and row["confidence"] == "MODERATE"

    u, p, c, other = reviewed()
    with tx() as conn:          # somebody else takes the grade over
        make.grade(conn, make.user(conn), c, "MODERATE")
    assert now(tx, c)["second_review_by"] is None


def contradicted(tx):
    """An identity graded MODERATE and reviewed, with an item against it."""
    u, p, c, other = identity(tx)
    with tx() as conn:
        x = make.item(conn, p, u)
        claims.attach(conn, u, c["id"], x["id"], "CONTRADICTS")
        claims.second_review(conn, other, c["id"])
    return u, p, c, x


def test_a_review_ends_when_the_contradiction_is_answered_or_turned_round(tx):
    u, p, c, x = contradicted(tx)
    with tx() as conn:
        claims.edit(conn, u, c["id"], contradiction_note="Never mind it.")
    assert now(tx, c)["second_review_by"] is None
    with pytest.raises(Refused, match="moderate"), tx() as conn:
        make.grade(conn, u, c, "HIGH")

    u, p, c, x = contradicted(tx)
    with tx() as conn:
        claims.attach(conn, u, c["id"], x["id"], "SUPPORTS")
    assert now(tx, c)["second_review_by"] is None


def test_a_review_survives_a_raise_and_not_other_reasoning(tx):
    u, p, c, other = identity(tx)
    with tx() as conn:
        claims.second_review(conn, other, c["id"])
    with tx() as conn:
        make.grade(conn, u, c)
    assert now(tx, c)["second_review_by"] == other.id, "the same grade for the same reason"
    with tx() as conn:
        claims.grade(conn, u, c["id"], confidence="MODERATE", reliability="B", credibility="2", basis="DIRECT_OBSERVATION", rationale="A new idea.")
    assert now(tx, c)["second_review_by"] is None


def test_a_contradiction_accepted_again_needs_a_new_answer(tx):
    u, p, _, c = start(tx, "SEALED", "LINKED")
    with tx() as conn:
        x = make.item(conn, p, u)
        claims.attach(conn, u, c["id"], x["id"], "CONTRADICTS")
        items.set_state(conn, u, x["id"], "RULED_OUT", reason="A copycat.")
        claims.edit(conn, u, c["id"], contradiction_note="Ruled out, a copycat wrote it.")
        make.grade(conn, u, c, "HIGH")
    with tx() as conn:
        items.set_state(conn, u, x["id"], "LINKED", relevance="HIGH", reason="It was them after all.")
    row = now(tx, c)
    assert row["confidence"] == "MODERATE" and row["contradiction_note"] is None


def test_what_a_claim_said_and_why_it_was_graded_stay_on_record(tx):
    def rows(c, action):
        with tx() as conn:
            return [r["detail"] for r in conn.execute("SELECT detail FROM ledger WHERE object_id = %s AND action = %s ORDER BY seq", (c["id"], action))]

    for section in ("OVERVIEW", "BEHAVIOUR"):
        u, p, _, c = start(tx, "LINKED", section=section)
        with tx() as conn:
            make.grade(conn, u, c)
            claims.grade(conn, u, c["id"], confidence="LOW", reliability="C", credibility="3", basis="DIRECT_OBSERVATION", rationale="Less sure.")
            claims.edit(conn, u, c["id"], contradiction_note="First answer.")
            claims.edit(conn, u, c["id"], contradiction_note="Second answer.", value_="Reseller")
        graded, changed = rows(c, "CLAIM_GRADED")[1], rows(c, "CLAIM_CHANGED")[1]
        if section == "OVERVIEW":
            assert graded["was"] == {"confidence": "MODERATE", "grade": "B2", "basis": "DIRECT_OBSERVATION", "rationale": "Two captured threads say so."}
            assert graded["rationale"] == "Less sure."
            assert changed["was"] == {"value": "Initial access broker", "contradiction_note": "First answer."}
            assert changed["now"] == {"value": "Reseller", "contradiction_note": "Second answer."}
        else:
            assert set(graded["was"]["rationale"]) == set(changed["was"]["value"]) == {"sha256"}
            assert not [w for w in ("broker", "answer", "sure", "threads") if w in str([graded, changed])]


def test_who_may_review(tx):
    u, p, _, c = start(tx, "LINKED")
    with tx() as conn:
        analyst, reviewer = make.user(conn), make.user(conn, "REVIEWER")
    with pytest.raises(Refused, match="graded claim"), tx() as conn:
        claims.second_review(conn, reviewer, c["id"])
    with tx() as conn:
        make.grade(conn, reviewer, c)
    for who in (analyst, reviewer):
        with pytest.raises(Refused), tx() as conn:
            claims.second_review(conn, who, c["id"])


def test_withdrawing_needs_a_reason_and_ends_it(tx):
    u, p, _, c = start(tx, "LINKED")
    with pytest.raises(Refused), tx() as conn:
        claims.withdraw(conn, u, c["id"], " ")
    with tx() as conn:
        claims.withdraw(conn, u, c["id"], "It was another person.")
        assert claims.for_profile(conn, u, p["id"], policy.current(conn)["content"]) == []
    with pytest.raises(Refused, match="withdrawn"), tx() as conn:
        make.grade(conn, u, c)


def finish(conn, p, u, *cs):
    """A completed version and its report, in the shape claims.py looks for."""
    content = {"claims": [{"id": str(c["id"])} for c in cs]}
    v = one(conn, """INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id, names_person, author_id)
                     VALUES (%s, 1, 'ACTOR', %s, %s, %s, false, %s) RETURNING id""",
            (p["id"], claims_json(content), digest(content), policy.current(conn)["id"], u.id))
    conn.execute("UPDATE profile SET work_state = 'COMPLETE' WHERE id = %s", (p["id"],))
    return one(conn, "INSERT INTO report (version_id, profile_id, type, classification, blob_id, created_by) "
               "VALUES (%s, %s, 'ACTOR', 'AMBER', %s, %s) RETURNING id", (v["id"], p["id"], make.blob(conn, "reports")["id"], u.id))


def claims_json(content):
    from correl8.db import Jsonb
    return Jsonb(content)


def state(tx, p, r):
    with tx() as conn:
        return (one(conn, "SELECT work_state FROM profile WHERE id = %s", (p["id"],))["work_state"],
                one(conn, "SELECT superseded_reason FROM report WHERE id = %s", (r["id"],))["superseded_reason"])


def test_losing_support_reopens_a_finished_profile(tx):
    u, p, (a, b), c = start(tx, "SEALED", "LINKED")
    with tx() as conn:
        make.grade(conn, u, c, "HIGH")
        r = finish(conn, p, u, c)
    with tx() as conn:
        claims.detach(conn, u, c["id"], b["id"])
    work, why = state(tx, p, r)
    assert work == "REOPENED" and why == "A claim in this version changed."


def test_ordinary_edits_leave_a_finished_report_alone(tx):
    u, p, _, c = start(tx, "SEALED")
    with tx() as conn:
        make.grade(conn, u, c)
        r = finish(conn, p, u, c)
    with tx() as conn:
        make.claim(conn, p, u, label="Another")
    assert state(tx, p, r) == ("WORKING", None)


def test_what_a_reader_may_not_open_is_counted_or_absent(tx):
    with tx() as conn:
        u = make.user(conn)
        low = make.user(conn, clearance="AMBER", sections=())
        p = make.profile(conn, u)
        c = make.claim(conn, p, u, make.item(conn, p, u), label="Open")
        # A secret item labels its claim, so hide one under a claim that stays readable.
        secret = make.item(conn, p, u, classification="RED")
        conn.execute("INSERT INTO claim_item (claim_id, item_id, role, created_by) VALUES (%s, %s, 'SUPPORTS', %s)",
                     (c["id"], secret["id"], u.id))
        hidden = [make.claim(conn, p, u, label="Name", section="IDENTITY"), make.claim(conn, p, u, label="Red", classification="RED"),
                  make.claim(conn, p, u, secret, label="Labelled by its item")]
        seen = claims.for_profile(conn, low, p["id"], policy.current(conn)["content"])
    assert [(s["label"], len(s["items"]), s["hidden_items"]) for s in seen] == [("Open", 1, 1)]
    for h in hidden:
        with pytest.raises(Refused) as e, tx() as conn:
            claims.open_claim(conn, low, h["id"])
        assert e.value.status == 404
