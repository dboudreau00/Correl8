"""The first steps on Home: in order, ticked from real data, and silent about what the reader may not open."""
from __future__ import annotations

import dataclasses

import make
import pytest
from api import Browser, error
from test_gates_versions import ready, submit

from correl8 import first_steps, upkeep
from correl8.config import settings
from correl8.db import value

CASE = ["first_actor", "first_evidence", "first_judged", "first_claim", "first_report"]


@pytest.fixture
def empty(scratch, connect):
    """A connection to an installation nobody has used yet."""
    with connect(scratch[0]) as conn:
        yield conn


def steps(conn, user) -> dict:
    return {s["key"]: s for s in first_steps.read(conn, user)["steps"]}


def ticked(conn, user) -> list[str]:
    return [k for k, s in steps(conn, user).items() if s["done"]]


def test_an_administrator_starts_with_security_and_an_analyst_with_an_actor(empty):
    admin, analyst, viewer = (make.user(empty, r) for r in ("ADMIN", "ANALYST", "VIEWER"))
    assert list(steps(empty, admin)) == ["declarations", "second_person", "keys", "backup", "https", *CASE]
    assert list(steps(empty, analyst)) == CASE and steps(empty, viewer) == {}
    assert ticked(empty, admin) == ["keys", "https"], "nothing is stored under a missing key, and localhost goes nowhere"


def test_each_line_ticks_itself_off_and_leads_to_the_place(empty):
    admin, u = make.user(empty, "ADMIN"), make.user(empty)
    for n, key in enumerate(upkeep.DECLARATIONS):
        assert steps(empty, admin)["declarations"]["detail"].startswith(f"{n} of 3")
        upkeep.declare(empty, admin, key, "Invented for a test")
    assert "declarations" in ticked(empty, admin) and "second_person" not in ticked(empty, admin)
    make.user(empty, "REVIEWER")
    assert "second_person" in ticked(empty, admin)

    assert steps(empty, u)["first_evidence"]["to"] == "/evidence?new=evidence"
    p = make.profile(empty, u)
    assert ticked(empty, u) == CASE[:1] and steps(empty, u)["first_evidence"]["to"] == f"/actors/{p['id']}?new=evidence"
    i = make.item(empty, p, u, "POSSIBLE")
    assert ticked(empty, u) == CASE[:2]
    empty.execute("UPDATE item SET state = 'LINKED', relevance = 'LOW', relevance_reason = 'Same key' WHERE id = %s", (i["id"],))
    assert ticked(empty, u) == CASE[:3]
    c = make.claim(empty, p, u, i)
    assert ticked(empty, u) == CASE[:3], "a claim nobody graded is not finished"
    make.grade(empty, u, c, "LOW")
    assert ticked(empty, u) == CASE[:4]
    assert steps(empty, u)["first_report"]["to"] == f"/actors/{p['id']}?tab=reports#step-submit"


def test_a_finished_report_ends_the_list(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
    v = submit(u, p)
    assert Browser(u).post(f"/versions/{v['id']}/reports", json={"type": "ONE_PAGE"}).status_code == 200
    got = Browser(u).get("/first-steps").json()
    assert all(s["done"] for s in got["steps"]) and got["hidden"] is False


def test_what_a_reader_may_not_open_does_not_tick_anything(empty):
    u, low = make.user(empty), make.user(empty, clearance="GREEN")
    for more in ({"classification": "RED"}, {"classification": "CLEAR", "visibility": "RESTRICTED"}):
        p = make.profile(empty, u, **more)
        make.grade(empty, u, make.claim(empty, p, u, make.item(empty, p, u)), "LOW")
    assert ticked(empty, u) == CASE[:4] and ticked(empty, low) == []
    assert steps(empty, low)["first_evidence"]["to"] == "/evidence?new=evidence", "nor is there an address in it"
    # One they may read and not change is not where their next step is.
    empty.execute("INSERT INTO profile_access (profile_id, user_id, can_write, granted_by) VALUES (%s, %s, false, %s)", (p["id"], low.id, u.id))
    assert "first_actor" in ticked(empty, low) and str(p["id"]) not in str(steps(empty, low))


def test_another_health_check_gets_a_line_by_itself(empty, monkeypatch):
    admin = make.user(empty, "ADMIN")
    monkeypatch.setattr(upkeep, "CHECKS", (*upkeep.CHECKS, ("backup", "Automatic backup", lambda conn: (False, "No backup yet."))))
    assert list(steps(empty, admin))[2:5] == ["keys", "backup", "https"]
    line = steps(empty, admin)["backup"]
    assert line == {"key": "backup", "label": "Automatic backup", "to": "/settings?tab=health#step-backup", "done": False, "detail": "No backup yet."}


def test_it_is_put_away_for_one_person_and_brought_back(tx):
    with tx() as conn:
        u, other = make.user(conn), make.user(conn)
    web = Browser(u)
    assert web.put("/first-steps", json={"hidden": True}).json()["hidden"] is True
    assert web.put("/first-steps", json={"hidden": True}).json()["hidden"] is True
    assert web.get("/first-steps").json()["hidden"] is True and Browser(other).get("/first-steps").json()["hidden"] is False
    assert web.put("/first-steps", json={"hidden": False}).json()["hidden"] is False
    with tx() as conn:
        assert value(conn, "SELECT array_agg(action ORDER BY seq) FROM ledger WHERE actor_id = %s", (u.id,)) == ["FIRST_STEPS_HIDDEN", "FIRST_STEPS_SHOWN"]
    error(Browser().get("/first-steps"), 401)


@pytest.mark.parametrize("url, ok", [("https://cases.example.test", True), ("http://localhost:8080", True), ("http://127.0.0.1:8080", True),
                                     ("http://cases.example.test", False), ("http://localhost.example.test", False)])
def test_an_unencrypted_address_is_a_problem_unless_it_stays_on_this_computer(monkeypatch, url, ok):
    here = dataclasses.replace(settings(), base_url=url)
    monkeypatch.setattr(upkeep, "settings", lambda: here)
    assert upkeep._https(None)[0] is ok
