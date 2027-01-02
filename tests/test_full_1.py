"""Full review of 0.5.0, area 1: who gets in, and what an account can be made to do."""
from __future__ import annotations

import json
import threading
import time
import uuid

import make
import pytest
from api import Browser, app, browser, error
from test_accounts import code, new, session, sign_in

from correl8 import accounts, config, ledger, security
from correl8.db import all_rows, value


def told(tx, user, kind=None):
    with tx() as conn:
        return [r["message"] for r in all_rows(conn, "SELECT message, kind FROM alert WHERE user_id = %s", (user.id,)) if kind in (None, r["kind"])]


def enter(made, email, new_password="a brand new phrase 77"):
    """Sign in with what an administrator was shown, and choose a password."""
    import base64
    key = made["otpauth"].split("secret=")[1].split("&")[0]
    who = {"secret": base64.b32decode(key + "=" * (-len(key) % 8))}
    b = Browser()
    r = b.post("/auth/sign-in", json={"email": email, "password": made["password"], "code": code(who)})
    assert r.status_code == 200, r.text
    assert b.post("/auth/password", json={"current": made["password"], "new": new_password}).status_code == 204
    return b


# -- raising oneself by a detour ------------------------------------------------------------------------------

def test_an_administrator_does_not_clear_themselves_through_a_second_account(tx):
    with tx() as conn:
        owner = make.user(conn)
        secret = make.profile(conn, owner, classification="RED")
    chief = browser("ADMIN", clearance="AMBER")
    make.master(chief.user)
    second = browser("ADMIN", clearance="AMBER", sections=())
    error(second.get(f"/profiles/{secret['id']}"), 404)
    error(second.patch(f"/users/{second.user.id}", json={"clearance": "RED"}), 403)
    email = f"{uuid.uuid4().hex[:10]}@example.test"
    r = second.post("/users", json={"name": f"Spare {uuid.uuid4().hex[:6]}", "email": email, "role": "REVIEWER", "clearance": "RED",
                                    "sections": ["IDENTITY", "IDEOLOGY", "BEHAVIOUR"]})
    if r.status_code == 200:
        opened = enter(r.json(), email).get(f"/profiles/{secret['id']}").status_code
        assert told(tx, chief.user), f"the same person now opens what they were refused ({opened}), and nobody was told"
    else:
        error(r, 403)


def test_an_administrator_does_not_raise_their_second_account_unseen(tx):
    chief = browser("ADMIN", clearance="AMBER")
    make.master(chief.user)
    second = browser("ADMIN", clearance="AMBER", sections=())
    made = second.post("/users", json={"name": f"Spare {uuid.uuid4().hex[:6]}", "email": f"{uuid.uuid4().hex[:10]}@example.test", "role": "ANALYST",
                                       "clearance": "GREEN", "sections": []}).json()
    r = second.patch(f"/users/{made['id']}", json={"clearance": "RED", "sections": ["IDENTITY"]})
    assert r.status_code == 403 or told(tx, chief.user), "GREEN to RED by somebody cleared for AMBER, and nobody was told"


def test_an_administrator_does_not_become_the_owner_of_a_closed_profile_by_a_reset(tx):
    with tx() as conn:
        owner = make.user(conn, name=f"Owner {uuid.uuid4().hex[:6]}")
        closed = make.profile(conn, owner, visibility="RESTRICTED")
    chief = browser("ADMIN")
    make.master(chief.user)
    second = browser("ADMIN")
    error(second.get(f"/profiles/{closed['id']}"), 404)
    r = second.post(f"/users/{owner.id}/reset")
    if r.status_code == 200:
        opened = enter(r.json(), owner.email).get(f"/profiles/{closed['id']}").status_code
        with tx() as conn:
            names = {x["actor_name"] for x in all_rows(conn, "SELECT actor_name FROM ledger WHERE action = 'PROFILE_OPENED' AND profile_id = %s", (closed["id"],))}
        assert told(tx, chief.user) and told(tx, owner), f"opened ({opened}) in the name of {names}, and neither the master nor the owner was told"
    else:
        error(r, 403)


# -- a request that began before ------------------------------------------------------------------------------

@pytest.mark.parametrize("change", ["is_active", "role", "session"])
def test_a_request_held_open_does_not_outlive_the_right_to_make_it(tx, change):
    b = browser()
    body = json.dumps({"kind": "INDIVIDUAL", "display_name": f"late_{uuid.uuid4().hex[:8]}", "subject_basis": "Sells access, in this story."}).encode()

    def slowly():
        yield body[:10]
        with tx() as conn:                       # minutes or hours later, while the body is still on its way
            if change == "session":
                conn.execute("UPDATE session SET revoked_at = now() WHERE id = %s", (b.user.session_id,))
            else:
                accounts.update(conn, ledger.CLI, b.user.id, **({"is_active": False} if change == "is_active" else {"role": "VIEWER"}))
        yield body[10:]
    r = b.post("/profiles", content=slowly(), headers={"content-type": "application/json"})
    with tx() as conn:
        made = value(conn, "SELECT count(*) FROM profile WHERE created_by = %s", (b.user.id,))
    assert r.status_code in (401, 403) and not made, f"{r.status_code}, {made} profile made"


# -- who is counted -------------------------------------------------------------------------------------------

def test_another_spelling_of_the_address_is_the_same_account(tx):
    who = new(tx)
    tag = uuid.uuid4().hex[:8]
    with tx() as conn:
        conn.execute("UPDATE app_user SET email = %s WHERE id = %s", (f"iii.{tag}@example.test", who["id"]))
    place, reasons = "192.0.2.44", []
    for spelt in ("iii", "\u0130ii", "i\u0130i", "ii\u0130"):
        for _ in range(5):
            with tx() as conn:
                accounts.sign_in(conn, f"{spelt}.{tag}@example.test", "wrong password", "000000", place)
    with tx() as conn:
        reasons = [r["detail"]["reason"] for r in all_rows(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'SIGN_IN_FAILED'", (who["id"],))]
    assert reasons.count("wrong password") <= 5, f"{reasons.count('wrong password')} passwords were tried on one account from one address"


def test_an_address_a_caller_wrote_is_not_taken_for_the_one_the_proxy_saw(tx, monkeypatch):
    """A proxy that adds a header line of its own, as HAProxy's `option forwardfor` does, leaves the caller's line first."""
    import dataclasses
    who, s = new(tx), dataclasses.replace(config.settings(), trusted_proxies=1)
    monkeypatch.setattr(config, "settings", lambda: s)
    for n in range(7):
        _forwarded(who, [f"203.0.113.{n}", "198.51.100.9"])
    with tx() as conn:
        seen = {r["detail"]["address"] for r in all_rows(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'SIGN_IN_FAILED'", (who["id"],))}
    assert seen == {"198.51.100.9"}, f"the ledger says {sorted(seen)}"


def _forwarded(who, lines):
    from fastapi.testclient import TestClient
    c = TestClient(app(), base_url="https://testserver", raise_server_exceptions=False)
    return c.post("/api/v1/auth/sign-in", json={"email": who["email"], "password": "wrong", "code": "000000"},
                  headers=[("x-forwarded-for", x) for x in lines])


def test_one_address_does_not_take_every_place_at_the_door(tx, monkeypatch):
    import dataclasses
    s, gate, answers = dataclasses.replace(config.settings(), trusted_proxies=1), threading.Event(), []
    monkeypatch.setattr(config, "settings", lambda: s)

    class Slow:
        def verify(self, *_):
            gate.wait(20)
            return False
    monkeypatch.setattr(security, "_hasher", Slow())

    def knock(address):
        return Browser().post("/auth/sign-in", json={"email": f"{uuid.uuid4().hex}@example.test", "password": "x", "code": "000000"},
                              headers={"x-forwarded-for": address}).status_code
    flood = [threading.Thread(target=lambda: answers.append(knock("203.0.113.5"))) for _ in range(20)]
    for t in flood:
        t.start()
    for _ in range(200):
        if len(answers) >= 20 - security.AT_ONCE - security.WAITING:
            break
        time.sleep(0.05)
    threading.Timer(1.5, gate.set).start()
    other = knock("198.51.100.77")
    gate.set()
    for t in flood:
        t.join()
    assert other == 401, f"somebody at another address was answered {other}"


def test_one_address_does_not_write_sign_in_rows_without_end(tx, monkeypatch):
    class Quick:
        def verify(self, *_):
            return False
    monkeypatch.setattr(security, "_hasher", Quick())
    with tx() as conn:
        before = value(conn, "SELECT count(*) FROM ledger")
    for n in range(150):
        with tx() as conn:
            accounts.sign_in(conn, f"{n}.{uuid.uuid4().hex}@example.test", "x", "000000", "203.0.113.200")
    with tx() as conn:
        rows = value(conn, "SELECT count(*) FROM ledger") - before
    assert rows <= 2 * 31, f"{rows} permanent rows from one address in a few seconds; refusals stop at 30 a minute"


def test_codes_sent_at_the_same_moment_are_counted_one_by_one(tx):
    who = new(tx)
    token = sign_in(tx, who)[0]
    user, looked, real = session(tx, token), [], accounts._second_factor
    start = threading.Barrier(24)

    def watched(conn, row, given):
        looked.append(given)
        return real(conn, row, given)
    accounts._second_factor = watched
    from correl8.api.core import CSRF, SESSION, csrf_for
    with tx() as conn:
        conn.execute("UPDATE app_user SET must_change_password = false WHERE id = %s", (user.id,))

    def guess(n):
        b = Browser()
        b.cookies.set(SESSION, token)
        b.cookies.set(CSRF, csrf_for(token))
        start.wait()
        b.post("/auth/confirm", json={"code": f"{n:06d}"})
    try:
        crowd = [threading.Thread(target=guess, args=(n,)) for n in range(24)]
        for t in crowd:
            t.start()
        for t in crowd:
            t.join()
    finally:
        accounts._second_factor = real
    assert len(looked) <= accounts.MAX_FAILURES, f"{len(looked)} codes were compared before the lock"


# -- names in the log -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("hidden", ["\u200b", "\u2060", "\u202e", "\u00ad"])
def test_a_name_that_reads_the_same_is_the_same(tx, hidden):
    boss, name = browser("ADMIN"), f"Pat {uuid.uuid4().hex[:6]}"
    with tx() as conn:
        make.user(conn, name=name)
    for taken in (name, "system"):
        r = boss.post("/users", json={"name": taken[:3] + hidden + taken[3:], "email": f"{uuid.uuid4().hex[:10]}@example.test", "role": "ANALYST", "clearance": "GREEN"})
        assert r.status_code in (400, 409), f"an account is called {taken!r} to the eye"


# -- what one request may cost --------------------------------------------------------------------------------

def test_an_upload_by_somebody_who_may_add_nothing_is_not_read():
    b, read = browser("VIEWER"), []

    def body():
        yield b'--b\r\ncontent-disposition: form-data; name="kind"\r\n\r\nFILE\r\n'
        yield b'--b\r\ncontent-disposition: form-data; name="file"; filename="a.bin"\r\n\r\n'
        for _ in range(50):
            read.append(1)
            yield b"A" * 100_000
        yield b"\r\n--b--\r\n"
    r = b.post(f"/profiles/{uuid.uuid4()}/items/upload", content=body(), headers={"content-type": "multipart/form-data; boundary=b"})
    assert r.status_code in (403, 404)
    assert len(read) < 5, f"{len(read) * 100_000} bytes of a viewer's file were taken in and written to disk first"


def test_a_stranger_cannot_send_a_header_without_end(monkeypatch):
    """The server as `correl8 serve` starts it. What is not limited here is kept whole in memory, and copied again with every piece."""
    import socket

    import uvicorn

    from correl8 import cli, keys
    asked = {}
    monkeypatch.setattr(uvicorn, "run", lambda *_, **how: asked.update(how))
    monkeypatch.setattr(keys, "at_start", lambda: [])
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    assert cli.main(["serve", "--port", str(port)]) == 0
    asked.pop("factory")
    server = uvicorn.Server(uvicorn.Config(app(), **asked, lifespan="off", log_level="critical"))
    runs = threading.Thread(target=server.run, daemon=True)
    runs.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    sent = 0
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(b"GET /api/v1/auth/me HTTP/1.1\r\nHost: a\r\nX-Long: ")
            for _ in range(160):
                s.sendall(b"a" * 65536)
                sent += 65536
                time.sleep(0.002)
    except OSError:
        pass
    finally:
        server.should_exit = True
        runs.join(10)
    assert sent < 2_000_000, f"{sent} bytes of one header were taken from somebody who is not signed in"


def test_brackets_in_brackets_are_a_form_to_correct():
    deep = b'{"email": ' + b"[" * 1500 + b"]" * 1500 + b', "password": "x", "code": "1"}'
    error(Browser().post("/auth/sign-in", content=deep, headers={"content-type": "application/json"}), 400)


# -- the fresh code -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("what", ["access", "owner", "label"])
def test_opening_a_closed_profile_to_somebody_asks_for_a_code(tx, what):
    b = browser()
    with tx() as conn:
        friend = make.user(conn)
        p = make.profile(conn, b.user, visibility="RESTRICTED", classification="RED")
    b.stale()
    r = b.put(f"/profiles/{p['id']}/access", json={"people": [{"user_id": str(friend.id), "can_write": True}]}) if what == "access" else \
        b.patch(f"/profiles/{p['id']}", json={"owner_id": str(friend.id)} if what == "owner" else {"classification": "GREEN", "visibility": "TEAM"})
    error(r, 403, "confirm")
