"""Full review of 0.5.0, area 5: what was attacked and held."""
from concurrent.futures import ThreadPoolExecutor

import make
import psycopg
import pytest
from api import Browser, browser
from test_forums import add, call, forum, link, see, submit
from test_full_5 import real, setup, superseded
from test_gates_versions import start
from test_payments import item
from test_profiles import new, page
from test_reports_exports import order

from correl8 import claims, forums
from correl8.db import one, value
from correl8.errors import Refused


def both(*jobs):
    with ThreadPoolExecutor(len(jobs)) as pool:
        out = []
        for f in [pool.submit(j) for j in jobs]:
            try:
                out.append(f.result())
            except Exception as exc:  # noqa: BLE001
                out.append(exc)
        return out


def test_two_people_add_one_account_at_once(tx):
    b = browser()
    pid, name = new(b), forum()
    import datetime as dt

    from correl8.db import transaction

    def go():
        with transaction() as conn:
            return forums.add(conn, b.user, pid, forum=name, uid="4242", seen_at=dt.datetime(2026, 5, 3, tzinfo=dt.UTC))
    got = both(go, go, go)
    assert sum(isinstance(g, Refused) for g in got) == 2 and len(page(b, pid)["forums"]) == 1


def test_two_reasons_for_one_change_at_once(tx):
    from correl8.db import transaction
    b = browser()
    a = see(b, add(b, new(b), forum()), uid="9001")
    c = a["changes"][0]

    def go():
        with transaction() as conn:
            return forums.link(conn, b.user, a["id"], before=c["before"], after=c["after"], basis=["STAFF"], confidence="LOW", reason="x")
    both(go, go)
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM forum_link WHERE account_id = %s AND removed_at IS NULL", (a["id"],)) == 1


def test_a_grade_of_a_link_cannot_be_raised_afterwards(tx):
    b = browser()
    a = link(b, see(b, add(b, new(b), forum()), uid="9001"), ["SIGNED_KEY"], "LOW")
    for sql in ("UPDATE forum_link SET confidence = 'HIGH' WHERE account_id = %s", "UPDATE forum_link SET basis = '{WALLET}' WHERE account_id = %s",
                "DELETE FROM forum_link WHERE account_id = %s"):
        with tx() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql, (a["id"],))


def test_links_follow_a_merge_and_go_with_a_sighting(tx):
    b = browser()
    keep, lose = new(b), new(b)
    a = link(b, see(b, add(b, lose, forum()), uid="9001"), ["PROVIDER"], "HIGH", item_id=str(item(tx, lose, b.user)["id"]))
    call(b, "post", f"/profiles/{keep}/merge", 204, loser_id=lose, reason="The same person.")
    assert page(b, keep)["forums"][0]["changes"][0]["link"]["confidence"] == "HIGH"
    a = call(b, "post", f"/forums/sightings/{a['sightings'][0]['id']}/take-back", reason="Wrong page.")
    assert a["changes"] == []
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM forum_link WHERE account_id = %s AND removed_at IS NULL", (a["id"],)) == 0


def test_ruling_out_or_moving_a_forum_exhibit_ends_the_report(tx):
    for how in ("out", "move"):
        u, p, b, pid = setup(tx)
        i = real(tx, p, u)
        add(b, pid, forum(), item_id=i)
        order(u, submit(u, p), "ACTOR")
        if how == "out":
            call(b, "post", f"/items/{i}/state", state="RULED_OUT", reason="Not him.")
        else:
            call(b, "post", f"/items/{i}/move", profile_id=new(b), reason="Somebody else.")
        assert superseded(tx, pid) == [True], how


def test_a_reader_with_less_clearance_is_not_told_of_a_hidden_sighting(tx):
    b, low = browser(), browser(clearance="GREEN")
    pid = new(b, classification="GREEN")
    a = add(b, pid, forum(), uid="1")
    see(b, a, uid="2", seen_at="2026-05-06T00:00:00Z", classification="RED")
    see(b, a, uid="1", seen_at="2026-05-10T00:00:00Z")
    [x] = page(low, pid)["forums"]
    assert x["changes"] == [] and len(x["sightings"]) == 2 and "\"2\"" not in low.get(f"/profiles/{pid}").text


def test_who_graded_the_name_reviews_neither_the_claim_nor_the_version(tx):
    from test_gates_versions import ready
    with tx() as conn:
        u, r = make.user(conn), make.user(conn, "REVIEWER")
        p, _ = ready(conn, u)
        s = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],))
        c = make.claim(conn, p, u, s, section="IDENTITY", label="Real name")
        make.grade(conn, r, c)
        with pytest.raises(Refused):
            claims.second_review(conn, r, c["id"])
    v = submit(u, p, purpose="ATTRIBUTION", include_identity=True)
    for who in (u, r):
        assert Browser(who).post(f"/versions/{v['id']}/review", json={"decision": "APPROVED", "note": ""}).status_code == 403


def test_approving_while_an_exhibit_is_ruled_out(tx):
    from correl8 import items, versions
    from correl8.db import transaction
    for _ in range(4):
        u, p, c = start(tx)
        with tx() as conn:
            r = make.user(conn, "REVIEWER")
            i = value(conn, "SELECT item_id FROM claim_item WHERE claim_id = %s LIMIT 1", (c["id"],))
        v = submit(u, p, purpose="ATTRIBUTION")

        def approve():
            with transaction() as conn:
                return versions.review(conn, r, v["id"], decision="APPROVED")

        def out():
            with transaction() as conn:
                return items.set_state(conn, u, i, "RULED_OUT", reason="Not him.")
        both(approve, out)
        with tx() as conn:
            assert value(conn, "SELECT work_state FROM profile WHERE id = %s", (p["id"],)) != "COMPLETE"
