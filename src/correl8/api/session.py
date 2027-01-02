"""Signing in and out, and a person's own account."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field

from correl8 import accounts, keys, ledger, security
from correl8.api.core import CSRF, SESSION, Body, Fresh, Signed, Who, client_ip, csrf_for, done, ok
from correl8.db import transaction, value
from correl8.errors import Refused, not_found

router = APIRouter()
#: Marks a browser an account has signed in from. It opens nothing: it only keeps a stranger's wrong tries apart from its owner's.
KNOWN = "__Host-c8-known"


class SignIn(Body):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1000)
    code: str = Field(max_length=40)


class Code(Body):
    code: str = Field(max_length=40)


class NewPassword(Body):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


def me(conn, user) -> dict:
    p = {"uid": user.id, "clearance": user.clearance}
    from correl8 import access
    seen = f"JOIN profile p ON p.id = x.profile_id AND p.merged_into_id IS NULL AND {access.VISIBLE}"
    count = lambda sql: value(conn, sql, p)  # noqa: E731
    from correl8 import audit, partners, sharing
    return {"user": user.public(), "notices": audit.notices(conn, user), "sharing": partners.allowed(conn), "counts": {
        "alerts": count("SELECT count(*) FROM alert WHERE user_id = %(uid)s AND read_at IS NULL"),
        "possibles": count(f"SELECT count(*) FROM item x {seen} WHERE x.state = 'POSSIBLE' AND x.purged_at IS NULL "
                           "AND x.classification <= %(clearance)s::tlp"),
        "reviews": _reviews(conn, user), "sharing": sharing.waiting(conn, user),
        "tasks": count(f"SELECT count(*) FROM task x {seen} WHERE x.assignee_id = %(uid)s AND x.done_at IS NULL")}}


def _reviews(conn, user) -> int:
    from correl8 import versions
    return len(versions.waiting_for(conn, user))


@router.post("/auth/sign-in")
def sign_in(request: Request, body: SignIn):
    address, device = client_ip(request), request.cookies.get(KNOWN, "")[:100]
    with transaction() as conn:
        stopped = keys.sign_in_stopped(conn)
    if stopped:                            # said to everybody alike, so it gives nothing away about an account
        raise Refused(503, stopped, code="wrong_key")
    with transaction() as conn:
        stored, worth_it = accounts.before_sign_in(conn, body.email, address, device)
    with security.share_of(accounts._network(address)):
        checked = (stored, security.check_password(stored, body.password)) if worth_it else None
    with transaction() as conn:            # commits either way: failures have to be counted
        opened = accounts.sign_in(conn, body.email, body.password, body.code, address, checked, device)
    if opened is None:
        raise Refused(401, "That did not match an account. Check the email, the password and the code. After five wrong "
                      "tries nothing more is accepted from you for 15 minutes.", code="unauthenticated")
    token = opened[0]
    with transaction() as conn:
        answer = ok(me(conn, accounts.session_user(conn, token)))
        known = accounts.remember_device(conn, opened[1]["id"], device)
    if known:
        answer.set_cookie(KNOWN, known, secure=True, httponly=True, samesite="strict", path="/", max_age=int(accounts.DEVICE.total_seconds()))
    for name, content, hidden in ((SESSION, token, True), (CSRF, csrf_for(token), False)):
        answer.set_cookie(name, content, secure=True, httponly=hidden, samesite="strict", path="/",
                          max_age=int(accounts.ABSOLUTE.total_seconds()))
    return answer


@router.post("/auth/sign-out")
def sign_out(ctx: Signed):
    accounts.sign_out(ctx.conn, ctx.user)
    answer = done()
    for name in (SESSION, CSRF):
        answer.delete_cookie(name, path="/", secure=True, samesite="strict")
    return answer


@router.get("/auth/me")
def who_am_i(ctx: Signed):
    return ok(me(ctx.conn, ctx.user))


def _counted(user, attempt) -> None:
    """A wrong answer is counted in a transaction of its own, because the refusal rolls the first one back."""
    wrong = None
    with transaction() as conn:
        try:
            attempt(conn)
        except Refused as exc:
            if exc.code != "bad_code":
                raise
            accounts.count_bad_code(conn, user.id)
            ledger.record(conn, user, "CONFIRM_FAILED", "user", user.id)
            wrong = exc
    if wrong:
        raise wrong


@router.post("/auth/confirm")
def confirm(user: Who, body: Code):
    _counted(user, lambda conn: accounts.confirm_again(conn, user, body.code))
    return done()


@router.post("/auth/password")
def password(user: Who, body: NewPassword):
    _counted(user, lambda conn: accounts.change_password(conn, user, body.current, body.new))
    return done()


@router.post("/auth/recovery-codes")
def recovery_codes(ctx: Fresh):
    codes = accounts.issue_recovery_codes(ctx.conn, ctx.user.id)
    ledger.record(ctx.conn, ctx.user, "RECOVERY_CODES_ISSUED", "user", ctx.user.id)
    return ok({"codes": codes})


@router.delete("/auth/sessions/{id}")
def end_session(ctx: Signed, id: UUID):
    if value(ctx.conn, "UPDATE session SET revoked_at = now() WHERE id = %s AND user_id = %s AND revoked_at IS NULL RETURNING 1",
             (id, ctx.user.id)) is None:
        raise not_found("That session")
    ledger.record(ctx.conn, ctx.user, "SESSION_ENDED", "user", ctx.user.id)
    return done()
