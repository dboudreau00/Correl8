"""Sessions, CSRF, one shape of failure, headers, limits."""
from __future__ import annotations

import time

import make
import pytest
from api import Browser, app, browser, error
from fastapi import APIRouter

from correl8 import accounts, ledger, security
from correl8.api import core
from correl8.db import value


@pytest.fixture(scope="module", autouse=True)
def _odd_routes():
    """Routes that misbehave, added in front of the page that answers everything else."""
    r = APIRouter(prefix="/api/v1/odd")

    @r.post("/commit")
    def breaks_at_commit(ctx: core.Signed):
        p = make.profile(ctx.conn, ctx.user)
        c = make.claim(ctx.conn, p, ctx.user)
        ctx.conn.execute("""UPDATE claim SET confidence = 'LOW', reliability = 'B', credibility = '2', basis = 'DIRECT_OBSERVATION',
                            graded_by = %s, graded_at = now(), rationale = 'x' WHERE id = %s""", (ctx.user.id, c["id"]))
        return core.ok({"saved": True})

    @r.get("/crash")
    def crash(ctx: core.Signed):
        ledger.record(ctx.conn, ctx.user, "ODD_CRASH")
        raise RuntimeError("secret detail")

    @r.post("/fresh")
    def fresh(ctx: core.Fresh):
        return core.done()

    app().include_router(r)
    app().router.routes.insert(0, app().router.routes.pop())


def person(tx, password="a good long password"):
    import base64
    with tx() as conn:
        made = accounts.create(conn, ledger.SYSTEM, email=f"{make.uuid.uuid4().hex[:8]}@example.test", name=f"Dana {make.uuid.uuid4().hex[:8]}", role="ANALYST", password=password)
        email = value(conn, "SELECT email FROM app_user WHERE id = %s", (made["id"],))
    key = made["otpauth"].split("secret=")[1].split("&")[0]
    return {"email": email, "password": password, "id": made["id"]}, base64.b32decode(key + "=" * (-len(key) % 8))


def code(secret, ahead=0):
    return security.totp_code(secret, int(time.time()) // 30 + ahead)


def test_signing_in_and_out(tx):
    who, secret = person(tx)
    b = Browser()
    e = error(b.post("/auth/sign-in", json={"email": who["email"], "password": "wrong", "code": code(secret)}), 401, "unauthenticated")
    other = error(b.post("/auth/sign-in", json={"email": "nobody@example.test", "password": "wrong", "code": "000000"}), 401)
    assert e == other, "the answer never says which part was wrong"
    r = b.post("/auth/sign-in", json={"email": who["email"], "password": who["password"], "code": code(secret)})
    assert r.status_code == 200 and r.json()["user"]["name"].startswith("Dana ") and set(r.json()["counts"]) == {"alerts", "possibles", "reviews", "tasks", "sharing"}
    assert r.json()["sharing"] is False             # with other firms: off until the master administrator allows it
    known, session, csrf = r.headers.get_list("set-cookie")
    assert known.startswith("__Host-c8-known=") and "HttpOnly" in known and "Secure" in known, "the browser is remembered, by a cookie that opens nothing"
    assert session.startswith("__Host-c8=") and "HttpOnly" in session and "Secure" in session and "SameSite=strict" in session
    assert "HttpOnly" not in csrf
    assert b.get("/auth/me").status_code == 200
    assert b.post("/auth/sign-out").status_code == 204
    error(b.get("/auth/me"), 401, "unauthenticated")


def test_a_change_needs_the_csrf_header():
    b = browser()
    for bad in ("", "x", core.csrf_for("another session")):
        error(b.post("/auth/sign-out", headers={"X-CSRF-Token": bad}), 403, "refused")
    assert b.get("/auth/me").status_code == 200


def test_a_new_password_comes_first(tx):
    with tx() as conn:
        u = make.user(conn)
        conn.execute("UPDATE app_user SET must_change_password = true WHERE id = %s", (u.id,))
    b = Browser(u)
    assert b.get("/auth/me").json()["user"]["must_change_password"]
    error(b.delete(f"/auth/sessions/{u.session_id}"), 403, "password_change")


def test_a_wrong_code_is_counted_though_the_request_is_refused(tx):
    who, secret = person(tx)
    b = Browser()
    b.post("/auth/sign-in", json={"email": who["email"], "password": who["password"], "code": code(secret)})
    error(b.post("/auth/confirm", json={"code": "000000"}), 403, "bad_code")
    with tx() as conn:
        assert value(conn, "SELECT failed_logins FROM app_user WHERE id = %s", (who["id"],)) == 1
    assert b.post("/auth/confirm", json={"code": code(secret, 1)}).status_code == 204


def test_guessing_the_password_from_inside_is_counted(tx):
    who, secret = person(tx)
    b = Browser()
    b.post("/auth/sign-in", json={"email": who["email"], "password": who["password"], "code": code(secret)})
    for _ in range(5):
        error(b.post("/auth/password", json={"current": "wrong", "new": "another long password"}), 403)
    error(b.post("/auth/password", json={"current": who["password"], "new": "another long password"}), 429)


def test_the_confirm_sign():
    b = browser()
    assert b.post("/odd/fresh").status_code == 204
    error(b.stale().post("/odd/fresh"), 403, "confirm")
    error(b.post("/auth/recovery-codes"), 403, "confirm")


def test_a_rule_broken_at_commit_is_a_refusal_not_a_success():
    e = error(browser().post("/odd/commit"), 409, "conflict")
    assert e["message"] == "A graded claim needs at least one supporting item."


def test_a_crash_says_nothing_and_saves_nothing(tx):
    r = browser().get("/odd/crash")
    error(r, 500, "server")
    assert "secret detail" not in r.text
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'ODD_CRASH'") == 0


def test_malformed_requests():
    b = browser()
    assert error(b.post("/auth/confirm", json={"kode": "1"}), 400, "invalid")["reasons"]
    error(b.post("/auth/confirm", content=b"{not json"), 400, "invalid")
    error(b.delete("/auth/sessions/not-a-uuid"), 404, "not_found")
    error(b.get("/no/such/thing"), 404, "not_found")
    error(b.delete("/auth/me"), 405)


def test_a_session_of_somebody_else_is_not_found(tx):
    with tx() as conn:
        other = make.user(conn)
    error(browser().delete(f"/auth/sessions/{other.session_id}"), 404, "not_found")


def test_headers_on_every_answer():
    for r in (browser().get("/auth/me"), Browser().get("/auth/me"), Browser().get("/nope"), browser().get("/odd/crash")):
        assert "default-src 'none'" in r.headers["content-security-policy"] and "unsafe" not in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"


def test_a_body_over_the_limit_is_refused_early(monkeypatch):
    monkeypatch.setattr(core, "SMALL", 1000)
    b = browser()
    error(b.post("/auth/confirm", content=b"x" * 2000), 413)
    error(b.post("/auth/confirm", content=iter([b"x" * 600] * 4)), 413)          # no length given
