"""Reviewer 5: each test asserts what should happen, so a failure shows the fault."""
# ruff: noqa: F811
from __future__ import annotations

import firms
import make
import pytest
from test_admin_cli import aside  # noqa: F401
from test_sharing import TG, _actor, _both, _claim, _decide, _keys, _rows, _share, pair  # noqa: F401

from correl8 import migrate, partners, policy
from correl8.db import one, value


def _event(firm, pid, **more):
    return firm.good("POST", "/events", json={"title": "Sold a network", "kind": "SALE", "starts_on": "2026-05-04", "precision": "DAY", "classification": "AMBER",
                                               "participants": [{"profile_id": pid, "name": "", "part": "seller"}]} | more)


def test_the_preview_shows_every_word_that_leaves(pair):
    a, b = pair
    pa = _actor(a)
    _event(a, pa, summary="SECRETSUMMARY victim Example Hospital, case 12-345, our officer Pat", location="SECRETPLACE", classification="AMBER")
    keys = list(_keys(a, pa).values())
    tid = a.good("POST", f"/profiles/{pa}/sharing", json={"partner_id": a.partner, "keys": keys})["id"]
    seen = a.ask("GET", f"/sharing/{tid}/preview").text
    firms.send(a, tid)
    got = bytes(b.rows("SELECT body FROM share_state WHERE NOT ours")[0]["body"]).decode()
    assert "SECRETSUMMARY" in got and "SECRETPLACE" in got      # it did leave
    assert "SECRETSUMMARY" in seen and "SECRETPLACE" in seen, "left for the partner, and was not in the preview"


def test_add_all_does_not_replace_what_we_say(pair):
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    a.good("PATCH", f"/profiles/{pa}", json={"summary": "Ours: a careful account of years of work.", "status": "ACTIVE"})
    b.good("PATCH", f"/profiles/{pb}", json={"summary": "Theirs: nobody, really.", "status": "DORMANT"})
    tid = _share(a, pa)
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    firms.send(b, tid) if False else None
    b.good("POST", f"/sharing/{tid}/offer", json={"add": list(_keys(b, pb).values()), "drop": []})
    firms.send(b, tid)
    a.work()
    keys = [r["key"] for r in a.good("GET", f"/sharing/{tid}")["rows"] if r["cells"][0]["to_do"] == "DECIDE"]       # the keys the button "Add all N" sends
    _decide(a, tid, "take", {"keys": keys})
    now = a.good("GET", f"/profiles/{pa}")["profile"]
    assert (now["summary"], now["status"]) == ("Ours: a careful account of years of work.", "ACTIVE"), (now["summary"], now["status"])


def test_an_entry_ticked_after_a_withdrawal_is_either_refused_or_sent(pair):
    a, _ = pair
    pa = _actor(a)
    tid = _share(a, pa)
    a.good("POST", f"/sharing/{tid}/withdraw", json={"reason": "Wrong actor."})
    firms.send(a, tid)
    key = next(iter(_keys(a, pa).values()))
    got = a.ask("POST", f"/sharing/{tid}/offer", json={"add": [key], "drop": []})
    if got.status_code == 200:
        cell = next(r for r in got.json()["rows"] if r["key"] == key)["cells"][0]
        seen = a.good("GET", f"/sharing/{tid}/preview")
        assert not cell["offered"] or seen["entries"], "the page says that it goes with the next send, and the preview has nothing"


def test_the_badge_goes_when_the_thing_to_decide_is_gone(pair):
    a, b = pair
    pa, pb, tid = _both(a, b)
    b.good("POST", f"/sharing/{tid}/offer", json={"add": [], "drop": []})
    rows = b.good("GET", f"/sharing/{tid}")["rows"]
    todo = [r for r in rows if r["cells"][0]["to_do"] == "DECIDE"]
    assert todo
    # The analyst adds what was missing by hand, on the profile itself.
    for r in todo:
        e = r["cells"][0]["entry"]
        if e["type"] == "claim":
            _claim(b, pb, e["value"], e["about"], e["section"])
        elif e["type"] == "alias":
            b.good("POST", f"/profiles/{pb}/aliases", json={"value": e["value"]})
        else:
            pytest.fail(f"unexpected {e}")
    page = b.good("GET", f"/sharing/{tid}")
    left = [r for r in page["rows"] if r["cells"][0]["to_do"]]
    [t] = page["threads"]
    assert not left
    assert t["attention"] == 0 and b.good("GET", "/auth/me")["counts"]["sharing"] == 0, f"nothing to decide, and it says {t['status']} {t['attention']}"


def test_an_entry_that_is_not_a_picture_has_no_picture(pair):
    a, b = pair
    _, _, tid = _both(a, b)
    cells = [c for r in b.good("GET", f"/sharing/{tid}")["rows"] for c in r["cells"]]
    assert {c["picture"] for c in cells if c["picture"] is None or not isinstance(c["picture"], dict)} == {None}


def test_a_case_from_0_2_0_is_carried_over_and_sharing_is_off(scratch, connect, monkeypatch):
    app, owner = scratch
    files = migrate.migration_files()
    with connect(owner, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    monkeypatch.setattr(migrate, "migration_files", lambda: [f for f in files if f[0] < "0027"])
    migrate.migrate(owner, app)
    with connect(app) as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        make.item(conn, p, u)
        policy.current(conn)
    monkeypatch.setattr(migrate, "migration_files", lambda: files)
    assert migrate.migrate(owner, app) == [f[0] for f in files if f[0] >= "0027"]
    with connect(app) as conn:
        assert value(conn, "SELECT sharing_allowed()") is False
        assert partners.health(conn) == (True, "Sharing with other firms is off.")
        assert one(conn, "SELECT count(*) AS n FROM installation")["n"] == 0
        conn.execute("SELECT * FROM partner, share_thread, share_state, share_file, share_decision, share_receipt, partner_call LIMIT 1")


def test_the_health_line_counts_a_paused_connection(pair):
    a, _ = pair
    a.good("POST", f"/partners/{a.partner}/pause", "boss")
    with a.tx() as conn:
        ok, said = partners.health(conn)
    assert said != "No other firm is connected.", said


def test_the_demo_does_not_allow_sharing_for_anybody(aside):
    """docs/design/partners.md: nothing starts sharing but a person who answers for the firm, with a fresh code."""
    from correl8 import cli, db
    assert cli.main(["demo"]) == 0
    with db.transaction() as conn:
        assert value(conn, "SELECT sharing_allowed()") is False, "correl8 demo turned sharing with other firms on"
