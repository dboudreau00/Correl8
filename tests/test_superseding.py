"""When what a finished version says no longer holds: its reports are marked, its profile reopens, and nobody is told too much."""
from __future__ import annotations

import datetime as dt
import threading
import time

import make

from correl8 import attribution, claims, events, items, policy, profiles, upkeep, versions
from correl8.db import Jsonb, all_rows, one, transaction, value
from correl8.errors import Refused
from correl8.jsonutil import digest

SECRET = "Devout follower of Sect Q"


def finish(conn, u, p, purpose="ACTOR") -> dict:
    """A frozen version of the page as it stands, and a report of it."""
    content = versions.snapshot(conn, u, p, purpose)
    v = one(conn, """INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id, names_person, author_id)
                     VALUES (%s, (SELECT count(*) + 1 FROM profile_version WHERE profile_id = %s), %s, %s, %s, %s, false, %s) RETURNING id""",
            (p["id"], p["id"], purpose, Jsonb(content), digest(content), policy.current(conn)["id"], u.id))
    if purpose != "WORKING":
        conn.execute("UPDATE profile SET work_state = 'COMPLETE' WHERE id = %s", (p["id"],))
    return one(conn, "INSERT INTO report (version_id, profile_id, type, classification, blob_id, created_by) "
               "VALUES (%s, %s, %s, 'AMBER', %s, %s) RETURNING *", (v["id"], p["id"], purpose, make.blob(conn, "reports")["id"], u.id))


def desk(tx, *states, confidence="MODERATE", **more):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        found = [make.item(conn, p, u, s) for s in states or ("SEALED", "LINKED")]
        c = make.claim(conn, p, u, *found, **more)
        make.grade(conn, u, c, confidence)
    return u, p, found, c


def now(tx, p, r):
    with tx() as conn:
        return (value(conn, "SELECT work_state FROM profile WHERE id = %s", (p["id"],)),
                value(conn, "SELECT superseded_reason FROM report WHERE id = %s", (r["id"],)))


CHANGED = ("REOPENED", "A claim in this version changed.")
RULED_OUT = ("REOPENED", "An exhibit this version cites was ruled out.")


def test_neither_report_nor_alert_nor_ledger_quotes_the_claim(tx):
    u, p, _, c = desk(tx, section="IDEOLOGY", label=SECRET, stance="STATED")
    with tx() as conn:
        r = finish(conn, u, p)
    with tx() as conn:
        claims.withdraw(conn, u, c["id"], "It was another person.")
    assert now(tx, p, r) == CHANGED
    with tx() as conn:
        said = all_rows(conn, "SELECT message AS words FROM alert WHERE profile_id = %s", (p["id"],)) + all_rows(
            conn, "SELECT detail::text AS words FROM ledger WHERE profile_id = %s AND action IN ('PROFILE_REOPENED', 'REPORT_SUPERSEDED')", (p["id"],))
    assert len(said) == 3 and not [w for w in said if "Sect Q" in w["words"]]


def test_evidence_lost_under_a_grade_that_holds(tx):
    u, p, (sealed, linked), c = desk(tx)
    with tx() as conn:
        r = finish(conn, u, p)
    with tx() as conn:
        assert items.set_state(conn, u, sealed["id"], "RULED_OUT", reason="It is another person.")["lowered"] == []
    assert now(tx, p, r) == RULED_OUT, "the report says why, and names nothing"

    u, p, (sealed, linked), c = desk(tx)
    with tx() as conn:
        r = finish(conn, u, p)
    with tx() as conn:          # one the version never saw may come and go
        new = make.item(conn, p, u)
        claims.attach(conn, u, c["id"], new["id"], "SUPPORTS")
        claims.detach(conn, u, c["id"], new["id"])
    assert now(tx, p, r) == ("WORKING", None)
    with tx() as conn:
        claims.detach(conn, u, c["id"], linked["id"])
        assert value(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],)) == "MODERATE"
    assert now(tx, p, r)[1] == CHANGED[1]


def test_a_lower_grade_by_hand_supersedes_and_a_higher_one_does_not(tx):
    u, p, _, c = desk(tx)
    with tx() as conn:
        r = finish(conn, u, p)
    with tx() as conn:
        make.grade(conn, u, c, "HIGH")
        make.grade(conn, u, c, "MODERATE")
    assert now(tx, p, r) == ("WORKING", None), "the report never said high"
    with tx() as conn:
        make.grade(conn, u, c, "LOW")
    assert now(tx, p, r)[1]


def test_something_against_a_claim_supersedes(tx):
    u, p, _, c = desk(tx)
    with tx() as conn:
        r = finish(conn, u, p)
    with tx() as conn:
        claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "CONTRADICTS")
    assert now(tx, p, r) == CHANGED


def test_a_claim_that_moved_still_reaches_the_reports_it_left_behind(tx):
    """A merge moves the claim. The versions that hold it stay where they were."""
    u, p, (sealed, linked), c = desk(tx, confidence="HIGH")
    with tx() as conn:
        r, winner = finish(conn, u, p), make.profile(conn, u)
    with tx() as conn:
        for table in ("claim", "item"):
            conn.execute(f"UPDATE {table} SET profile_id = %s WHERE profile_id = %s", (winner["id"], p["id"]))
        conn.execute("UPDATE profile SET merged_into_id = %s WHERE id = %s", (winner["id"], p["id"]))
    with tx() as conn:
        items.set_state(conn, u, linked["id"], "RULED_OUT", reason="Another person.")
    assert now(tx, p, r) == RULED_OUT


def test_a_tie_recorded_from_the_other_side(tx):
    from correl8 import groups
    u, p, *_ = desk(tx)
    with tx() as conn:
        crew = make.profile(conn, u, kind="GROUP")
        t = groups.add(conn, u, crew["id"], type="MEMBER_OF", direction="IN", other_id=p["id"], item_ids=[make.item(conn, crew, u)["id"]])
        make.grade(conn, u, t["claim"])
        r = finish(conn, u, p)
    with tx() as conn:
        claims.withdraw(conn, u, t["claim"]["id"], "Never a member.")
    assert now(tx, p, r) == CHANGED


def test_events_supersede_as_claims_do(tx):
    def made(confidence="MODERATE"):
        u, p, *_ = desk(tx)
        with tx() as conn:
            far = make.item(conn, make.profile(conn, u), u)         # evidence on another page, which the version does not list
            e = events.create(conn, u, title="Ransomed a hospital", kind="ATTACK", starts_on=dt.date(2026, 5, 1),
                              participants=[{"profile_id": p["id"]}], item_ids=[far["id"]])
            events.grade(conn, u, e["id"], confidence=confidence, reliability="B", credibility="2", rationale="One post.")
            r = finish(conn, u, p)
        return u, p, far, e, r

    changed = ("REOPENED", "An event in this version changed.")
    for act in (lambda conn, u, far, e: events.remove(conn, u, e["id"]),
                lambda conn, u, far, e: events.change(conn, u, e["id"], {"title": "Ransomed a school"}),
                lambda conn, u, far, e: events.change(conn, u, e["id"], {"classification": "RED"}),
                lambda conn, u, far, e: events.grade(conn, u, e["id"], confidence="LOW", reliability="B", credibility="2", rationale="One post."),
                lambda conn, u, far, e: items.set_state(conn, u, far["id"], "RULED_OUT", reason="Another person.")):
        u, p, far, e, r = made()
        with tx() as conn:
            act(conn, u, far, e)
        assert now(tx, p, r) == changed
    u, p, far, e, r = made("LOW")
    with tx() as conn:
        events.grade(conn, u, e["id"], confidence="MODERATE", reliability="B", credibility="2", rationale="One post.")
        events.change(conn, u, e["id"], {"classification": "GREEN", "title": "Ransomed a hospital"})
    assert now(tx, p, r) == ("COMPLETE", None)


def test_every_version_of_a_profile_and_working_exports(tx):
    u, p, _, c = desk(tx)
    with tx() as conn:
        first, rough = finish(conn, u, p), finish(conn, u, p, "WORKING")
        other = finish(conn, u, make.profile(conn, u))
        conn.execute("UPDATE profile SET work_state = 'WORKING' WHERE id = %s", (p["id"],))
    with tx() as conn:
        claims.supersede(conn, u, claim_ids=[], item_ids=[], event_ids=[], why="nothing")
    assert now(tx, p, first) == ("WORKING", None)
    with tx() as conn:
        claims.supersede(conn, u, profile_id=p["id"], why="the profile was given a stricter label")
        claims.supersede(conn, u, profile_id=p["id"], why="the profile was given a stricter label")
        assert value(conn, "SELECT count(*) FROM report WHERE superseded_at IS NOT NULL AND id = ANY(%s)", ([first["id"], rough["id"], other["id"]],)) == 2
        assert value(conn, "SELECT count(*) FROM alert WHERE profile_id = %s AND kind = 'REPORT_SUPERSEDED'", (p["id"],)) == 1
        assert value(conn, "SELECT count(*) FROM ledger WHERE profile_id = %s AND action = 'REPORT_SUPERSEDED'", (p["id"],)) == 2
    assert now(tx, p, first)[0] == "WORKING", "only a finished profile reopens"


def test_stricter_rules_lower_at_once_and_milder_ones_raise_nothing(scratch, connect):
    app, _ = scratch
    with connect(app) as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        found = [make.item(conn, p, u, s) for s in ("SEALED", "LINKED")]
        c = make.claim(conn, p, u, *found)
        make.grade(conn, u, c, "HIGH")
        e = events.create(conn, u, title="Sale", kind="SALE", starts_on=dt.date(2026, 5, 1), participants=[{"profile_id": p["id"]}],
                          item_ids=[i["id"] for i in found])
        events.grade(conn, u, e["id"], confidence="HIGH", reliability="B", credibility="2", rationale="Two posts.")
        r = finish(conn, u, p)
        text = policy.default_text()
        strict = text.replace("2027.1", "2027.2").replace("no_independent_sources = 2", "no_independent_sources = 3")
        for edition in (text, strict, text.replace("2027.1", "2027.3")):
            upkeep.load_policy(conn, edition, u)
            live = (value(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],)), value(conn, "SELECT confidence FROM event WHERE id = %s", (e["id"],)))
            assert live == (("HIGH", "HIGH") if edition is text else ("MODERATE", "MODERATE"))
        assert value(conn, "SELECT lowered_reason FROM claim WHERE id = %s", (c["id"],)) == "the rules changed"
        assert value(conn, "SELECT superseded_at FROM report WHERE id = %s", (r["id"],)) is not None


# -- two people at once ---------------------------------------------------------------------------------------

def behind(first, second):
    """What `second` meets when it starts while `first` has changed things and not committed."""
    met = []

    def go():
        try:
            with transaction() as conn:
                second(conn)
        except Refused as exc:
            met.append(exc)

    other = threading.Thread(target=go)
    with transaction() as conn:
        first(conn)
        other.start()
        time.sleep(0.4)
        assert other.is_alive(), "it waits"
    other.join(20)
    assert not other.is_alive()
    return met


def test_a_change_that_waited_sees_the_claim_as_it_is_now(tx):
    u, p, (sealed, linked), c = desk(tx)
    (said,) = behind(lambda conn: claims.withdraw(conn, u, c["id"], "Wrong."), lambda conn: make.grade(conn, u, c))
    assert said.status == 409 and "withdrawn" in said.message

    u, p, (sealed, linked), c = desk(tx)
    with tx() as conn:
        extra = make.item(conn, p, u)
    (said,) = behind(lambda conn: profiles.split(conn, u, p["id"], display_name="other half", subject_basis="Somebody else, in a test.",
                                                 item_ids=[sealed["id"], linked["id"]], claim_ids=[c["id"]]),
                     lambda conn: claims.attach(conn, u, c["id"], extra["id"], "SUPPORTS"))
    assert said.status == 409 and "moved to another profile" in said.message

    with tx() as conn:
        h = attribution.add(conn, u, p["id"], "Two people share it.")
    (said,) = behind(lambda conn: attribution.remove(conn, u, h["id"]), lambda conn: attribution.change(conn, u, h["id"], status="LEADING"))
    assert said.status == 404


def test_a_review_that_waited_is_a_review_of_what_is_there_now(tx):
    u, p, _, c = desk(tx)
    with tx() as conn:
        reviewer = make.user(conn, "REVIEWER")
        against = make.item(conn, p, u)
    (said,) = behind(lambda conn: claims.attach(conn, u, c["id"], against["id"], "CONTRADICTS"),
                     lambda conn: claims.second_review(conn, reviewer, c["id"]))
    assert said.status == 409 and "Read it again" in said.message
    assert behind(lambda conn: claims.second_review(conn, reviewer, c["id"]),
                  lambda conn: claims.attach(conn, u, c["id"], against["id"], "CONTRADICTS")) == []
    with tx() as conn:
        assert value(conn, "SELECT second_review_by FROM claim WHERE id = %s", (c["id"],)) is None


def test_two_profiles_bound_by_a_report_do_not_wait_for_each_other(tx):
    """One change reaches the other profile's report while somebody works there and then needs the ledger."""
    from correl8 import groups
    u, p, *_ = desk(tx)
    with tx() as conn:
        crew = make.profile(conn, u, kind="GROUP")
        t = groups.add(conn, u, crew["id"], type="MEMBER_OF", direction="IN", other_id=p["id"], item_ids=[make.item(conn, crew, u)["id"]])
        make.grade(conn, u, t["claim"])
        r = finish(conn, u, p)
    assert behind(lambda conn: make.claim(conn, p, u, label="Another"),
                  lambda conn: claims.withdraw(conn, u, t["claim"]["id"], "Never a member.")) == []
    assert now(tx, p, r)[1]
