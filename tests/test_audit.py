"""The audit log as the master administrator needs it: refusals and reads leave rows, every row says where from, the master
reads all of it and nobody else does, the filters answer an auditor's questions, and what matters raises an alert."""
from __future__ import annotations

import dataclasses
import os
import uuid

import make
import psycopg
import pytest
from api import Browser, browser, error

from correl8 import accounts, audit, ledger
from correl8.api.core import SESSION
from correl8.db import all_rows, one, value


def master(**more) -> Browser:
    """An administrator with the master flag, which only the owner of the tables can set."""
    b = browser("ADMIN", **more)
    with psycopg.connect(os.environ["CORREL8_OWNER_DATABASE_URL"], autocommit=True) as conn:
        conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (b.user.id,))
    b.user = dataclasses.replace(b.user, master=True)
    return b


def rows_of(tx, who, action: str) -> list[dict]:
    with tx() as conn:
        return all_rows(conn, "SELECT * FROM ledger WHERE actor_id = %s AND action = %s ORDER BY seq", (who.id, action))


def alerts_for(tx, who, kind: str) -> list[str]:
    with tx() as conn:
        return [r["message"] for r in all_rows(conn, "SELECT message FROM alert WHERE user_id = %s AND kind = %s ORDER BY created_at", (who.id, kind))]


# -- refusals -------------------------------------------------------------------------------------------------

def test_a_refused_request_leaves_a_row_with_who_what_and_where_from(tx):
    analyst, owner = browser(clearance="GREEN"), browser()
    with tx() as conn:
        closed = make.profile(conn, owner.user, classification="RED")
        item = make.item(conn, closed, owner.user)
    error(analyst.get(f"/profiles/{closed['id']}"), 404)
    error(analyst.get(f"/items/{item['id']}/download"), 404)
    error(analyst.get("/users"), 403)
    error(analyst.post("/users", json={"name": "Me", "email": "me@example.test", "role": "ADMIN", "clearance": "RED", "sections": [],
                                       "password": "a secret that must not be kept"}), 400)      # a form to correct is not a refusal
    error(analyst.post("/users", json={"name": "Me", "email": "me@example.test", "role": "ADMIN", "clearance": "RED", "sections": []}), 403)
    error(analyst.patch(f"/users/{analyst.user.id}", json={"role": "ADMIN"}), 403)
    error(analyst.post(f"/profiles/{closed['id']}/notes", json={"body": "hidden words"}, headers={"X-CSRF-Token": "wrong"}), 403)
    rows = rows_of(tx, analyst.user, "ACCESS_REFUSED")
    said = [(r["detail"]["method"], r["detail"]["route"], r["detail"]["status"], r["detail"].get("asked_kind"), r["detail"].get("asked_for")) for r in rows]
    assert said == [("GET", "/profiles/{id}", 404, "profile", str(closed["id"])), ("GET", "/items/{id}/download", 404, "item", str(item["id"])),
                    ("GET", "/users", 403, None, None), ("POST", "/users", 403, None, None),
                    ("PATCH", "/users/{id}", 403, "user", str(analyst.user.id)), ("POST", "/profiles/{id}/notes", 403, "profile", str(closed["id"]))]
    assert all(r["object_id"] is None for r in rows), "a refusal is not an event in the custody of the thing asked for"
    assert owner.get(f"/items/{item['id']}").json()["custody"] == [] or "ACCESS_REFUSED" not in str(owner.get(f"/items/{item['id']}").json()["custody"])
    assert all(r["detail"]["address"] == "testclient" and r["detail"]["session"] == str(analyst.user.session_id) for r in rows)
    assert "secret" not in str(rows) and "hidden words" not in str(rows) and "me@example.test" not in str(rows), "what was sent is never kept"

    error(analyst.get(f"/profiles/{closed['id']}"), 404)
    assert len(rows_of(tx, analyst.user, "ACCESS_REFUSED")) == len(rows), "the same refusal again within a minute is the same row"


def test_a_stranger_and_a_forged_cookie_leave_rows_and_the_portals_own_probe_does_not(tx, monkeypatch):
    monkeypatch.setattr(audit, "MOST_ANONYMOUS", 10 ** 6)       # every test of this run comes from the one address
    target, stranger, forged = uuid.uuid4(), Browser(), Browser()
    forged.cookies.set(SESSION, f"forged-{uuid.uuid4().hex}")
    before = lambda: value(conn, "SELECT coalesce(max(seq), 0) FROM ledger")      # noqa: E731
    with tx() as conn:
        start = before()
    error(stranger.get("/auth/me"), 401)
    error(stranger.get(f"/profiles/{target}"), 401)
    error(forged.get(f"/profiles/{target}"), 401)
    with tx() as conn:
        rows = all_rows(conn, "SELECT * FROM ledger WHERE seq > %s AND action = 'ACCESS_REFUSED' AND detail->>'asked_for' = %s ORDER BY seq", (start, str(target)))
        assert value(conn, "SELECT count(*) FROM ledger WHERE seq > %s AND detail->>'route' = '/auth/me'", (start,)) == 0
    assert [(r["actor_name"], r["actor_id"], r["object_id"], r["detail"]["reason"]) for r in rows] == [
        ("not signed in", None, None, "no session"), ("not signed in", None, None, "unknown session cookie")]
    error(forged.get("/ledger/state"), 401)
    error(browser().get(f"/items/{uuid.uuid4()}/image", headers={"If-None-Match": "x"}), 404)
    assert "forged-" not in str(rows)

    ended = browser()
    with tx() as conn:
        conn.execute("UPDATE session SET revoked_at = now() WHERE id = %s", (ended.user.session_id,))
    error(ended.get(f"/profiles/{target}"), 401)
    with tx() as conn:
        row = one(conn, "SELECT * FROM ledger WHERE action = 'ACCESS_REFUSED' AND detail->>'of_account' = %s", (str(ended.user.id),))
    assert row["actor_id"] is None and row["object_id"] is None and row["detail"]["reason"] == "session ended"
    assert row["detail"]["session"] == str(ended.user.session_id), "an old cookie names its account, and nobody as the one who used it"


def test_refusals_cannot_flood_the_ledger_and_the_flood_is_an_alert(tx, monkeypatch):
    monkeypatch.setattr(audit, "MOST_REFUSALS", 5)
    admin, walker = browser("ADMIN"), browser()
    for _ in range(12):
        error(walker.get(f"/profiles/{uuid.uuid4()}"), 404)
    rows = rows_of(tx, walker.user, "ACCESS_REFUSED")
    assert len(rows) == 6 and rows[-1]["detail"] == {"not_listed": "more refusals in this minute than are listed", "address": "testclient",
                                                    "session": str(walker.user.session_id)}
    assert any(walker.user.name in m and "more than 5 times" in m for m in alerts_for(tx, admin.user, "REFUSALS"))


def test_an_auditor_who_could_not_open_it_is_not_told_which_thing_was_asked_for(tx):
    owner, analyst = browser(), browser(clearance="GREEN")
    low, chief = browser("ADMIN", clearance="GREEN"), master(clearance="GREEN")
    with tx() as conn:
        closed = make.profile(conn, owner.user, classification="RED")
    error(analyst.get(f"/profiles/{closed['id']}"), 404)
    (seen,) = low.get("/ledger", params={"action": "ACCESS_REFUSED", "actor": str(analyst.user.id)}).json()["rows"]
    assert seen["object_id"] is None and seen["object"] is None and seen["detail"]["route"] == "/profiles/{id}" and seen["address"] == "testclient"
    (whole,) = chief.get("/ledger", params={"action": "ACCESS_REFUSED", "actor": str(analyst.user.id)}).json()["rows"]
    assert whole["object"] == {"type": "profile", "id": str(closed["id"]), "label": closed["display_name"]}


# -- where from, and reads ------------------------------------------------------------------------------------

def test_every_row_of_a_request_says_where_from_and_which_session(tx):
    b = browser()
    with tx() as conn:
        p = make.profile(conn, b.user)
    assert b.get(f"/profiles/{p['id']}").status_code == 200
    assert b.get(f"/profiles/{p['id']}/export.csv", params={"table": "claims"}).status_code == 200
    for action in ("PROFILE_OPENED", "PROFILE_EXPORTED"):
        (row,) = rows_of(tx, b.user, action)
        assert row["detail"]["address"] == "testclient" and row["detail"]["session"] == str(b.user.session_id)
    history = b.get(f"/profiles/{p['id']}/history").json()["rows"]
    assert all(r["address"] is None and r["session"] is None and "session" not in r["detail"] for r in history), "an analyst is not shown addresses"
    assert {r["actor_id"] for r in history} == {str(b.user.id)} and all(r["actor_email"] is None for r in history)


def test_reads_that_left_no_row_leave_one_and_searches_keep_their_words(tx):
    b, chief, admin = browser(), master(), browser("ADMIN")
    with tx() as conn:
        p = make.profile(conn, b.user, name=f"vex_{uuid.uuid4().hex[:6]}")
    word = f"nothing-{uuid.uuid4().hex[:8]}"
    for path, params in (("/profiles", {"q": "vex", "kind": "INDIVIDUAL"}), ("/profiles/similar", {"name": "vex marrow"}), ("/events", {"q": "buyer"}),
                         ("/reports", {}), (f"/profiles/{p['id']}/timeline", {}), ("/search", {"q": word}), ("/items", {"q": word})):
        assert b.get(path, params=params).status_code == 200, path
    with tx() as conn:
        rows = all_rows(conn, "SELECT action, detail, object_id FROM ledger WHERE actor_id = %s ORDER BY seq", (b.user.id,))
    said = [(r["action"], r["detail"].get("q"), r["detail"].get("filters"), r["detail"].get("route")) for r in rows]
    assert said == [("PROFILES_LISTED", "vex", {"kind": "INDIVIDUAL"}, None), ("PROFILES_LISTED", "vex marrow", None, "/profiles/similar"),
                    ("EVENTS_LISTED", "buyer", None, None), ("REPORTS_LISTED", None, None, None), ("PROFILE_OPENED", None, None, None),
                    ("SEARCHED", word, None, "/search"), ("SEARCHED", word, None, "/items")]
    assert rows[4]["object_id"] == p["id"]
    assert b.get("/profiles", params={"q": "vex", "kind": "INDIVIDUAL"}).status_code == 200
    assert len(rows_of(tx, b.user, "PROFILES_LISTED")) == 2, "the same list again within ten minutes is the same row"

    error(b.get("/users"), 403)
    assert admin.get("/users").status_code == 200 and admin.get("/ledger", params={"actor": str(b.user.id)}).status_code == 200
    assert [r["action"] for r in rows_of(tx, admin.user, "USERS_LISTED") + rows_of(tx, admin.user, "LEDGER_READ")] == ["USERS_LISTED", "LEDGER_READ"]
    (read,) = rows_of(tx, admin.user, "LEDGER_READ")
    assert read["detail"]["filters"] == {"actor": str(b.user.id)} and "whole" not in read["detail"]

    seen = {r["action"]: r["detail"] for r in admin.get("/ledger", params={"actor": str(b.user.id)}).json()["rows"]}
    assert "q" not in seen["SEARCHED"] and "q" not in seen["PROFILES_LISTED"], "what somebody searched for is the master's to read"
    whole = {r["action"]: r["detail"] for r in chief.get("/ledger", params={"actor": str(b.user.id)}).json()["rows"]}
    assert whole["SEARCHED"]["q"] == word
    assert rows_of(tx, chief.user, "LEDGER_READ")[0]["detail"]["whole"] is True, "that the master read the whole log is a row too"


def test_what_is_pasted_into_the_identifier_lookup_is_still_not_kept(tx):
    b = browser()
    pasted = f"Tox: {uuid.uuid4().hex * 2}{uuid.uuid4().hex[:12]}"
    assert b.post("/search/identifiers", json={"text": pasted}).status_code == 200
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE actor_id = %s AND detail::text LIKE %s", (b.user.id, f"%{pasted[5:40]}%")) == 0


# -- the master's view ----------------------------------------------------------------------------------------

def test_a_restricted_profile_is_no_blind_spot_for_the_master_and_stays_one_for_an_administrator(tx):
    ida, friend = browser(), browser()
    chief, admin = master(clearance="AMBER", sections=()), browser("ADMIN", clearance="AMBER", sections=())
    with tx() as conn:
        p = make.profile(conn, ida.user, classification="RED", visibility="RESTRICTED", name=f"closed_{uuid.uuid4().hex[:6]}")
        item = make.item(conn, p, ida.user, title="Screenshot of the listing")
    assert ida.put(f"/profiles/{p['id']}/access", json={"people": [{"user_id": str(friend.user.id), "can_write": False}]}).status_code == 200
    assert ida.get(f"/items/{item['id']}").status_code == 200

    for auditor in (admin, chief):
        error(auditor.get(f"/profiles/{p['id']}"), 404)           # neither may open the evidence
    error(admin.get("/ledger", params={"profile_id": str(p["id"])}), 404, "not_found")
    blind = admin.get("/ledger", params={"actor": str(ida.user.id)}).json()["rows"]
    closed = [r for r in blind if r["action"] in ("ACCESS_CHANGED", "ITEM_OPENED")]
    assert len(closed) == 2 and all(r["profile"] is None and r["detail"] == {} and r["object"] is None and r["object_id"] is None for r in closed)
    assert p["display_name"] not in str(blind) and "Screenshot" not in str(blind) and str(friend.user.id) not in str(blind)

    rows = chief.get("/ledger", params={"profile_id": str(p["id"])}).json()["rows"]
    by = {r["action"]: r for r in rows}
    assert by["ACCESS_CHANGED"]["profile"]["display_name"] == p["display_name"]
    assert by["ACCESS_CHANGED"]["detail"]["added"] == [{"user": str(friend.user.id), "can_write": False}] and by["ACCESS_CHANGED"]["detail"]["removed"] == []
    assert by["ITEM_OPENED"]["object"] == {"type": "item", "id": str(item["id"]), "label": "Screenshot of the listing"}
    assert by["ITEM_OPENED"]["actor_id"] == str(ida.user.id) and by["ITEM_OPENED"]["actor_email"] == ida.user.email
    assert by["ITEM_OPENED"]["address"] == "testclient" and by["ITEM_OPENED"]["session"] == str(ida.user.session_id)
    assert len(by["ITEM_OPENED"]["at"]) >= 19, "the time is given to the second at least"


def test_the_log_answers_an_auditors_questions(tx):
    b, chief = browser(), master()
    with tx() as conn:
        p = make.profile(conn, b.user)
        item = make.item(conn, p, b.user)
        ledger.record(conn, b.user, "ITEM_TRASHED", "item", item["id"], p["id"], reason="a duplicate", address="203.0.113.9")
        ledger.record(conn, b.user, "ITEM_DOWNLOADED", "item", item["id"], p["id"], address="203.0.113.9")
        ledger.record(conn, b.user, "CLAIM_ITEM_ADDED", "claim", uuid.uuid4(), p["id"], item=str(item["id"]))
        ledger.record(conn, b.user, "NOTE_ADDED", "profile", p["id"], p["id"])
    ask = lambda **params: chief.get("/ledger", params=params).json()      # noqa: E731
    assert {r["action"] for r in ask(object_id=str(item["id"]))["rows"]} == {"ITEM_TRASHED", "ITEM_DOWNLOADED", "CLAIM_ITEM_ADDED"}
    assert ask(address="203.0.113.9", actor=str(b.user.id))["total"] == 2
    assert ask(action=["ITEM_TRASHED", "NOTE_ADDED"], actor=str(b.user.id))["total"] == 2, "more than one action at once"
    assert [r["action"] for r in ask(view="deletions", actor=str(b.user.id))["rows"]] == ["ITEM_TRASHED"]
    assert [r["action"] for r in ask(view="exports", actor=str(b.user.id))["rows"]] == ["ITEM_DOWNLOADED"]
    assert ask(actor=b.user.email[:10])["total"] == 4, "a person is found by part of their email too"
    assert {"ITEM_TRASHED", "ITEM_RESTORED", "ITEM_PURGED"} <= set(audit.VIEWS["deletions"])
    for wrong in ({"objectid": str(item["id"])}, {"adress": "203.0.113.9"}, {"view": "everything"}, {"object_id": "not-an-id"}):
        error(chief.get("/ledger", params=wrong), 400, "invalid")      # a mistyped filter is never read as "everything"
    assert "no filter called adress" in error(chief.get("/ledger", params={"adress": "x"}), 400)["message"]
    labels = chief.get("/meta").json()["labels"]["action"]
    assert {"ACCESS_REFUSED", "ITEM_TRASHED", "LEDGER_EXPORTED", "SIGN_IN_FAILED", "ACCOUNT_CHANGED", "OWNER_TAKEN"} <= set(labels), "every action can be asked for"


# -- who exactly ----------------------------------------------------------------------------------------------

def test_no_account_is_called_what_the_product_or_a_colleague_is_called():
    admin = browser("ADMIN")
    new = lambda name: admin.post("/users", json={"name": name, "email": f"{uuid.uuid4().hex[:10]}@example.test", "role": "ANALYST",  # noqa: E731
                                                  "clearance": "GREEN", "sections": []})
    for name in ("system", " System ", "Command Line", "ＳＹＳＴＥＭ"):
        assert "signs its own work" in error(new(name), 400, "invalid")["message"], name
    name = f"Alex Marsh {uuid.uuid4().hex[:6]}"
    made = new(name).json()
    assert "already has that name" in error(new(name.upper().replace(" ", "  ")), 409, "conflict")["message"]
    assert admin.patch(f"/users/{made['id']}", json={"is_active": False}).status_code == 200
    assert new(name).status_code == 200, "a name is free again once its account is off"
    assert "already has that name" in error(admin.patch(f"/users/{made['id']}", json={"is_active": True}), 409)["message"]


def test_account_rows_say_what_it_was_and_what_it_is(tx):
    admin = browser("ADMIN")
    made = admin.post("/users", json={"name": f"Noor {uuid.uuid4().hex[:6]}", "email": f"{uuid.uuid4().hex[:10]}@example.test", "role": "ANALYST",
                                      "clearance": "AMBER", "sections": ["BEHAVIOUR"]}).json()
    assert admin.patch(f"/users/{made['id']}", json={"role": "REVIEWER", "clearance": "AMBER", "sections": ["IDENTITY"]}).status_code == 200
    assert admin.patch(f"/users/{made['id']}", json={"role": "REVIEWER"}).status_code == 200, "nothing changed, nothing recorded"
    with tx() as conn:
        rows = {r["action"]: r["detail"] for r in all_rows(conn, "SELECT action, detail FROM ledger WHERE object_id = %s ORDER BY seq", (made["id"],))}
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action = 'ACCOUNT_CHANGED'", (made["id"],)) == 1
    assert rows["ACCOUNT_CREATED"]["sections"] == ["BEHAVIOUR"] and rows["ACCOUNT_CREATED"]["role"] == "ANALYST"
    assert rows["ACCOUNT_CHANGED"]["was"] == {"role": "ANALYST", "sections": ["BEHAVIOUR"]}
    assert rows["ACCOUNT_CHANGED"]["now"] == {"role": "REVIEWER", "sections": ["IDENTITY"]}


def test_a_wrong_sign_in_for_no_account_carries_a_mark_of_what_was_typed(tx):
    typed = f"nobody-{uuid.uuid4().hex[:8]}@example.test"
    with tx() as conn:
        for address in ("192.0.2.10", "192.0.2.11"):
            assert accounts.sign_in(conn, typed, "x", "000000", address) is None
        assert accounts.sign_in(conn, "other-" + typed, "x", "000000", "192.0.2.10") is None
        rows = all_rows(conn, "SELECT detail FROM ledger WHERE action = 'SIGN_IN_FAILED' AND detail->>'address' IN ('192.0.2.10', '192.0.2.11') ORDER BY seq DESC LIMIT 3")
    marks = [r["detail"]["account"] for r in rows]
    assert marks[1] == marks[2] != marks[0] and len(marks[0]) == 16 and typed not in str(rows)


# -- a profile whose owner has left ---------------------------------------------------------------------------

def test_the_master_takes_over_a_profile_whose_owner_has_left(tx):
    ida, friend, heir = browser(), browser(), browser(clearance="RED")
    admin, chief = browser("ADMIN"), master(clearance="AMBER")
    with tx() as conn:
        p = make.profile(conn, ida.user, classification="RED", visibility="RESTRICTED")
        conn.execute("INSERT INTO profile_access (profile_id, user_id, granted_by) VALUES (%s, %s, %s)", (p["id"], friend.user.id, ida.user.id))
    body = {"reason": "Ida has left the unit and the case goes on.", "owner_id": str(heir.user.id)}
    assert "active account" in error(chief.post(f"/profiles/{p['id']}/owner", json=body), 409)["message"], "not while the owner is there"
    assert chief.patch(f"/users/{ida.user.id}", json={"is_active": False}).status_code == 200
    assert any("owns 1 profile, 1 of them restricted" in m for m in alerts_for(tx, admin.user, "OWNER_LEFT"))

    error(admin.get("/profiles/ownerless"), 403)
    error(admin.post(f"/profiles/{p['id']}/owner", json=body), 403)
    assert [r["id"] for r in chief.get("/profiles/ownerless").json() if r["id"] == str(p["id"])] == [str(p["id"])]
    error(chief.post(f"/profiles/{p['id']}/owner", json={"reason": "short"}), 400)
    assert "not cleared" in error(chief.post(f"/profiles/{p['id']}/owner", json={"reason": body["reason"]}), 409)["message"], "the master is AMBER"
    error(chief.stale().post(f"/profiles/{p['id']}/owner", json=body), 403, "confirm")
    chief = master(clearance="AMBER")
    assert chief.post(f"/profiles/{p['id']}/owner", json=body).json()["owner"]["id"] == str(heir.user.id)

    assert heir.get(f"/profiles/{p['id']}").json()["profile"]["owner"]["id"] == str(heir.user.id)
    (row,) = rows_of(tx, chief.user, "OWNER_TAKEN")
    assert row["detail"]["was"] == str(ida.user.id) and row["detail"]["now"] == str(heir.user.id) and "left the unit" in row["detail"]["reason"]
    for told in (ida, friend, heir, admin):
        assert any("left the unit" in m for m in alerts_for(tx, told.user, "OWNER_TAKEN")), told.user.role
    assert chief.get("/profiles/ownerless").json() == [] or str(p["id"]) not in str(chief.get("/profiles/ownerless").json())


# -- alerts ---------------------------------------------------------------------------------------------------

@pytest.fixture
def watched(tx):
    """Read up to now, so that what the test writes is all the watcher sees next."""
    audit.watch()
    with tx() as conn:
        conn.execute("UPDATE audit_cursor SET seq = (SELECT coalesce(max(seq), 0) FROM ledger) WHERE name = 'alerts'")


def test_the_administrators_hear_of_what_matters_without_reading_the_log(tx, watched, monkeypatch):
    monkeypatch.setattr(audit, "MANY_EXPORTS", 6)
    monkeypatch.setattr(audit, "MANY_DELETIONS", 3)
    monkeypatch.setattr(audit, "MANY_REFUSALS", 3)
    admin, robin, quiet = browser("ADMIN"), browser(), browser()
    with tx() as conn:
        p = make.profile(conn, robin.user)
        item = make.item(conn, p, robin.user, state="RULED_OUT")
        for n in range(7):
            ledger.record(conn, robin.user, ("ITEM_DOWNLOADED", "PROFILE_EXPORTED", "REPORT_DOWNLOADED")[n % 3], "item", item["id"], p["id"])
        for action in ("ITEM_TRASHED", "ITEM_TRASHED", "ITEM_PURGED", "ITEM_RULED_OUT"):
            ledger.record(conn, robin.user, action, "item", item["id"], p["id"], was="SEALED" if action == "ITEM_RULED_OUT" else "LINKED")
        for _ in range(4):
            ledger.record(conn, robin.user, "ACCESS_REFUSED", status=404, asked_kind="profile", asked_for=str(uuid.uuid4()))
        ledger.record(conn, quiet.user, "ITEM_DOWNLOADED", "item", item["id"], p["id"])
        ledger.record(conn, ledger.CLI, "LEDGER_VERIFIED", intact=False, rows=3, problems=1)
    audit.watch()
    audit.watch()
    with tx() as conn:
        told = {r["kind"]: r["message"] for r in all_rows(conn, "SELECT kind, message FROM alert WHERE user_id = %s", (admin.user.id,))}
        assert value(conn, "SELECT count(*) FROM alert WHERE user_id = %s AND kind LIKE 'MANY%%'", (admin.user.id,)) == 3, "each is said once"
    assert {"MANY_EXPORTS", "MANY_DELETIONS", "MANY_REFUSALS", "SEALED_RULED_OUT", "LEDGER_BROKEN"} <= set(told)
    assert robin.user.name in told["MANY_EXPORTS"] and "more than 6 exports and downloads" in told["MANY_EXPORTS"]
    assert robin.user.name in told["MANY_DELETIONS"] and robin.user.name in told["SEALED_RULED_OUT"]
    assert quiet.user.name not in str(told)


def test_a_lock_a_new_administrator_and_a_failed_check_alert_everybody(tx):
    admin, other = browser("ADMIN"), browser("ADMIN")
    made = admin.post("/users", json={"name": f"Kim {uuid.uuid4().hex[:6]}", "email": f"{uuid.uuid4().hex[:10]}@example.test", "role": "ADMIN",
                                      "clearance": "RED", "sections": []}).json()
    assert any("made an administrator account" in m for m in alerts_for(tx, other.user, "ADMIN_CHANGED"))
    email = value_of(tx, "SELECT email FROM app_user WHERE id = %s", (made["id"],))
    with tx() as conn:
        for _ in range(accounts.MAX_FAILURES):
            assert accounts.sign_in(conn, email, "wrong", "000000", "198.51.100.77") is None
    (lock,) = [m for m in alerts_for(tx, other.user, "SIGN_IN_LOCKED")]
    assert "198.51.100.77" in lock and "Kim" in lock and "Unlock" in lock
    row = next(r for r in admin.get("/users").json() if r["id"] == made["id"])
    assert row["locked_until"] and row["failed_day"] == accounts.MAX_FAILURES
    error(browser().post(f"/users/{made['id']}/unlock"), 403)
    assert admin.post(f"/users/{made['id']}/unlock").json()["locked_until"] is None
    assert any("ended the sign-in lock" in m for m in alerts_for(tx, other.user, "ACCOUNT_UNLOCKED"))


def value_of(tx, sql, params):
    with tx() as conn:
        return value(conn, sql, params)


def test_the_daily_digest_counts_yesterday(scratch, connect):
    app, owner = scratch
    with connect(app) as conn:
        admin, robin = make.user(conn, "ADMIN"), make.user(conn, name="Robin Vale")
        audit._digest(conn)
        assert value(conn, "SELECT count(*) FROM alert") == 0, "the first day of all has no yesterday"
        for action in ("ITEM_DOWNLOADED", "ITEM_DOWNLOADED", "PROFILE_EXPORTED", "ITEM_TRASHED", "ACCOUNT_CHANGED", "ACCESS_REFUSED"):
            ledger.record(conn, robin, action)
        ledger.record(conn, ledger.SYSTEM, "SIGN_IN_FAILED", reason="wrong password", address="192.0.2.5")
        ledger.record(conn, ledger.SYSTEM, "SIGN_IN_FAILED", reason="locked after repeated failures", address="192.0.2.5")
        ledger.record(conn, robin, "SIGNED_IN", address="192.0.2.5")
    with connect(owner) as conn:          # the ledger stamps its own time, so yesterday is made by hand
        conn.execute("SET session_replication_role = replica")
        conn.execute("UPDATE ledger SET at = at - interval '1 day'")
        conn.execute("UPDATE audit_cursor SET at = now() - interval '1 day' WHERE name = 'digest'")
    with connect(app) as conn:
        ledger.record(conn, robin, "ITEM_DOWNLOADED")          # today's, and not counted
        audit._digest(conn)
        audit._digest(conn)
        (said,) = [r["message"] for r in all_rows(conn, "SELECT message FROM alert WHERE user_id = %s AND kind = 'DAILY_DIGEST'", (admin.id,))]
    assert "2 wrong sign-ins (1 lock)" in said and "1 refused request," in said and "3 exports and downloads (3 by Robin Vale)" in said
    assert "1 item deleted or ruled out" in said and "1 change to accounts, access or rules" in said and "1 sign-in from an address not used before" in said


# -- how much is protected ------------------------------------------------------------------------------------

def test_rows_after_the_last_anchor_are_counted_and_a_row_that_matters_is_anchored_at_once(scratch, connect):
    app, owner = scratch
    sam = ledger.Actor(None, "Sam")
    with connect(app) as conn:
        for _ in range(5):
            ledger.record(conn, sam, "NOTE_ADDED")
    with connect(app) as conn:
        assert not ledger.anchor_due(conn), "five ordinary rows, a minute old at most, can wait"
        v = ledger.verify(conn)
        assert v.intact and v.unanchored == 5 and "5 rows since the last locked copy are not yet protected" in v.words()
    with connect(app) as conn:
        ledger.record(conn, sam, "ACCOUNT_CHANGED")
    with connect(app) as conn:
        assert ledger.anchor_due(conn), "a row that matters does not wait"
        assert ledger.anchor(conn) == 6
    with connect(app) as conn:
        ledger.record(conn, sam, "ACCOUNT_CHANGED")
        ledger.record(conn, sam, "NOTE_ADDED")
    with connect(app) as conn:
        assert not ledger.anchor_due(conn), "but not more often than once a minute"
    # Cut after the last locked copy: this is what the check cannot see, and now says so in numbers.
    with connect(owner) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("DELETE FROM ledger WHERE seq = 8")
    with connect(app) as conn:
        v = ledger.verify(conn)
        assert v.intact and v.rows == 7 and v.unanchored == 1 and v.public()["unanchored_since"] is not None
    # Cut at or before the locked copy: caught.
    with connect(owner) as conn:
        conn.execute("SET session_replication_role = replica")
        conn.execute("DELETE FROM ledger WHERE seq >= 6")
    with connect(app) as conn:
        assert ledger.verify(conn).problems == ["Row 6 was anchored and is no longer in the ledger."]


def test_an_administrator_can_anchor_now_and_the_state_says_what_is_open(tx):
    admin, reviewer = browser("ADMIN"), browser("REVIEWER")
    with tx() as conn:
        ledger.record(conn, admin.user, "NOTE_ADDED")
    state = reviewer.get("/ledger/state").json()
    assert state["unanchored"] >= 1 and state["rows"] >= state["unanchored"] and set(state) == {
        "rows", "unanchored", "unanchored_since", "anchor", "anchored_at", "checked_at", "intact"}
    error(reviewer.post("/ledger/anchor"), 403)
    error(browser().get("/ledger/state"), 403)
    done = admin.post("/ledger/anchor").json()
    assert done["anchored"] and done["unanchored"] == 1, "only the row that records the anchoring is newer than the copy"
    (row,) = rows_of(tx, admin.user, "LEDGER_ANCHORED")
    assert row["detail"]["row"] == done["anchored"]
    verdict = admin.post("/ledger/verify").json()
    assert verdict["intact"] and verdict["unanchored"] >= 1 and verdict["unanchored_since"]


# -- the lock, and the browser an account has used ------------------------------------------------------------

def test_a_stranger_at_the_same_address_does_not_lock_the_owner_out_of_a_browser_they_have_used(tx):
    import test_accounts as t
    who = t.new(tx)
    with tx() as conn:
        assert accounts.sign_in(conn, who["email"], who["password"], who["recovery_codes"][0], "172.27.0.1")
        device = accounts.remember_device(conn, who["id"])
        assert device and accounts.remember_device(conn, who["id"], device) is None, "the browser keeps the cookie it has"
    for _ in range(7):        # everybody comes from the one address, as behind Docker's port mapping
        with tx() as conn:
            assert accounts.sign_in(conn, who["email"], "wrong password", "000000", "172.27.0.1") is None
    with tx() as conn:
        assert accounts.sign_in(conn, who["email"], who["password"], who["recovery_codes"][1], "172.27.0.1") is None, "a new browser there is locked"
        assert accounts.before_sign_in(conn, who["email"], "172.27.0.1")[1] is False
        assert accounts.before_sign_in(conn, who["email"], "172.27.0.1", device)[1] is True
        assert accounts.sign_in(conn, who["email"], who["password"], who["recovery_codes"][2], "172.27.0.1", device=device), "the owner's own is not"
        row = one(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'SIGNED_IN' ORDER BY seq DESC LIMIT 1", (who["id"],))
        assert row["detail"]["known_browser"] is True and row["detail"]["session"]
    # The cookie opens nothing and is no second password: wrong tries with it are counted, five of its own.
    for _ in range(accounts.MAX_FAILURES):
        with tx() as conn:
            assert accounts.sign_in(conn, who["email"], "wrong password", "000000", "172.27.0.1", device=device) is None
    with tx() as conn:
        assert accounts.sign_in(conn, who["email"], who["password"], who["recovery_codes"][3], "172.27.0.1", device=device) is None


def test_health_says_when_every_sign_in_comes_from_the_servers_own_gateway(scratch, connect, monkeypatch):
    app, _ = scratch
    with connect(app) as conn:
        assert audit.health_addresses(conn) == (True, "Nobody has signed in yet.")
        for n in range(4):
            ledger.record(conn, ledger.Actor(uuid.uuid4(), f"P{n}"), "SIGNED_IN", "user", None, address="172.27.0.1")
        monkeypatch.setattr(audit, "_gateway", lambda: "172.27.0.1")
        assert audit.health_addresses(conn) == (True, "Correl8 is reached from this computer only, so every sign-in comes from this machine.")
        import dataclasses

        from correl8 import config
        elsewhere = dataclasses.replace(config.settings(), base_url="https://correl8.example.test")
        monkeypatch.setattr(config, "settings", lambda: elsewhere)
        ok, words = audit.health_addresses(conn)
        assert not ok and "cannot see where people sign in from" in words and "172.27.0.1" in words and "CORREL8_TRUSTED_PROXIES" in words
        ledger.record(conn, ledger.Actor(uuid.uuid4(), "Q"), "SIGNED_IN", "user", None, address="198.51.100.4")
        assert audit.health_addresses(conn)[0]
