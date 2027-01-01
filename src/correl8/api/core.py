"""What every route shares: who is asking, one transaction per request, one shape for every failure.

    @router.post("/things/{id}")
    def change(ctx: Signed, id: UUID, body: Thing):
        return ok(things.change(ctx.conn, ctx.user, id, body.name))

`ctx.conn` commits after the function returns and before the answer is sent, so a rule the database checks at commit
still turns into a proper refusal. Routes parse and call a service; the service authorises.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import parse_qs

import psycopg
from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from correl8 import access, accounts, audit, ledger, outside, partners, store
from correl8.accounts import User
from correl8.db import Conn, transaction
from correl8.errors import Refused, invalid
from correl8.jsonutil import dumps

log = logging.getLogger("correl8.api")
SESSION, CSRF = "__Host-c8", "__Host-c8-csrf"
SAFE = ("GET", "HEAD", "OPTIONS")
#: What an account that must choose a password may still do.
_BEFORE_PASSWORD = {"/api/v1/auth/me", "/api/v1/auth/password", "/api/v1/auth/sign-out"}
#: The one change a stranger may ask for.
_SIGN_IN = "/api/v1/auth/sign-in"


#: A NUL, and half of a surrogate pair, which JSON can carry and UTF-8 cannot.
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def _unstorable(data) -> bool:
    if isinstance(data, str):
        return _UNSTORABLE.search(data) is not None
    if isinstance(data, dict):
        return any(_unstorable(k) or _unstorable(v) for k, v in data.items())
    return isinstance(data, list) and any(map(_unstorable, data))


class Body(BaseModel):
    """Base for request bodies: unknown fields are refused, and surrounding space is trimmed."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def _storable(cls, data):
        """Postgres text cannot hold these, so they are refused here in words."""
        try:
            odd = _unstorable(data)
        except RecursionError:
            raise ValueError("The form holds lists in lists, too deep to be read.") from None
        if odd:
            raise ValueError("The text holds a character that cannot be stored (a NUL, or half of an emoji). Remove it and try again.")
        return data


class Json(Response):
    media_type = "application/json"

    def render(self, content) -> bytes:
        return dumps(content).encode()


def ok(content, status: int = 200) -> Json:
    return Json(content, status_code=status)


def done() -> Response:
    return Response(status_code=204)


@dataclass
class Ctx:
    conn: Conn
    user: User
    request: Request


def csrf_for(token: str) -> str:
    return hashlib.sha256(b"correl8/csrf/v1" + token.encode()).hexdigest()


def _who(request: Request) -> User:
    """The session is read and touched in its own short transaction: held for the whole request, it would make one
    person's requests wait for each other. For a change `Guard` has asked before it read the body, and it is asked again here: a body can
    take hours to arrive, and the account may be off by then."""
    token = request.cookies.get(SESSION, "")
    user = None
    if token:
        with transaction() as conn:
            user = accounts.session_user(conn, token)
    if user is None:
        raise Refused(401, "Sign in to continue.", code="unauthenticated")
    came = ledger.origin()
    if came is not None:        # every row of this request says which session wrote it, and a refusal says whose request it was
        came.user = user
        came.stamp["session"] = str(user.session_id)
    if request.method not in SAFE and not hmac.compare_digest(
            request.headers.get("x-csrf-token", "").encode(), csrf_for(token).encode()):
        raise Refused(403, "This page is out of date. Reload it and try again.")
    if user.must_change_password and request.url.path not in _BEFORE_PASSWORD:
        raise Refused(403, "Choose a new password before you go on.", code="password_change")
    return user


def _signed(request: Request) -> Iterator[Ctx]:
    user = _who(request)
    with transaction() as conn:
        yield Ctx(conn, user, request)
        audit.after(conn, user, request)       # only when the route answered: a read that wrote no row gets its row here


def _fresh(request: Request) -> Iterator[Ctx]:
    user = _who(request)
    access.need_fresh(user)
    with transaction() as conn:
        yield Ctx(conn, user, request)
        audit.after(conn, user, request)


def _who_fresh(request: Request) -> User:
    user = _who(request)
    access.need_fresh(user)
    return user


#: A signed-in person and an open transaction.
Signed = Annotated[Ctx, Depends(_signed, scope="function")]
#: The same, for the routes the contract marks with the "confirm" sign: a code was entered in the last 15 minutes.
Fresh = Annotated[Ctx, Depends(_fresh, scope="function")]
#: Who is asking, without a transaction: for routes that must commit something before they refuse.
Who = Annotated[User, Depends(_who)]
#: The same with a fresh code, for routes that commit in steps of their own.
FreshWho = Annotated[User, Depends(_who_fresh)]


@dataclass
class Window:
    limit: int
    offset: int


def _window(limit: Annotated[int, Query(ge=1, le=200)] = 50, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0) -> Window:
    return Window(limit, offset)


Paged = Annotated[Window, Depends(_window)]


def moment(text: str, *, end: bool) -> dt.datetime:
    """A day or a time. A day given as the end includes all of it."""
    try:
        if len(text) == 10:
            day = dt.date.fromisoformat(text) + dt.timedelta(days=1 if end else 0)
            return dt.datetime.combine(day, dt.time(), dt.UTC)
        at = dt.datetime.fromisoformat(text)
    except (ValueError, OverflowError):
        raise invalid("Give dates as 2026-12-09, or as a full time.") from None
    return at if at.tzinfo else at.replace(tzinfo=dt.UTC)


def client_ip(request: Request) -> str:
    from correl8.config import settings
    hops = settings().trusted_proxies
    chain = [p.strip() for p in ",".join(request.headers.getlist("x-forwarded-for")).split(",") if p.strip()]
    if hops and len(chain) >= hops:
        try:
            return str(ipaddress.ip_address(chain[-hops]))
        except ValueError:
            pass
    return request.client.host if request.client else ""


# -- failures -------------------------------------------------------------------------------------------------

def problem(status: int, code: str, message: str, reasons=(), **more) -> Json:
    return Json({"error": {"code": code, "message": message, "reasons": list(reasons), **more}}, status_code=status)


def install_errors(app: FastAPI) -> None:
    @app.exception_handler(Refused)
    def _refused(request: Request, exc: Refused):
        # The transaction of the request is over and rolled back. That somebody was refused is kept in one of its own.
        audit.refused(request.method, request.url.path, getattr(request.scope.get("route"), "path", None), exc.status, exc.code,
                      request.cookies.get(SESSION, ""))
        return problem(exc.status, exc.code, exc.message, exc.reasons, **getattr(exc, "more", {}))

    @app.exception_handler(RequestValidationError)
    def _invalid(_, exc: RequestValidationError):
        if any(e["loc"][0] == "path" for e in exc.errors()):      # a cut-off link, not a form to correct
            return problem(404, "not_found", "That record does not exist, or you cannot open it.")
        reasons = [f"{'.'.join(str(p) for p in e['loc'][1:]) or 'request'}: {e['msg']}" for e in exc.errors()[:20]]
        return problem(400, "invalid", "Some of that was missing or not in the right form.", reasons)

    @app.exception_handler(HTTPException)
    def _http(_, exc: HTTPException):
        if exc.status_code == 404:
            return problem(404, "not_found", "There is nothing at that address.")
        return problem(exc.status_code, "invalid" if exc.status_code < 500 else "server", "That request could not be handled.")

    @app.exception_handler(store.Away)
    def _away(_, exc: store.Away):
        log.warning("storage did not answer: %s", exc.__cause__ or exc)
        return problem(503, "server", str(exc))

    @app.exception_handler(psycopg.DataError)
    @app.exception_handler(OverflowError)
    @app.exception_handler(UnicodeEncodeError)
    def _unfit(_, exc: Exception):
        """A date out of the calendar, a number too large, a character with no place in text. The log gets the kind alone: the
        words of the error quote what was sent."""
        log.warning("refused what was sent: %s %s", type(exc).__name__, getattr(exc, "sqlstate", None) or "")
        return problem(400, "invalid", "Something in that could not be stored, so nothing was changed. Check the dates and the numbers, and "
                       "look for odd characters in the text.")

    @app.exception_handler(psycopg.errors.IntegrityError)
    @app.exception_handler(psycopg.errors.InsufficientPrivilege)
    def _rule(_, exc: psycopg.Error):
        """The database said no. Words raised by our own rules can be shown. A bare constraint name cannot."""
        said = exc.diag.message_primary or ""
        ours = exc.diag.constraint_name is None and exc.diag.context and "RAISE" in exc.diag.context
        log.warning("refused by the database: %s", said)
        return problem(409, "conflict", f"{said[0].upper()}{said[1:]}." if ours and said else
                       "That would break a rule the database keeps, so nothing was changed.")


# -- headers and limits ---------------------------------------------------------------------------------------

_HEADERS = {
    "content-security-policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; "
                               "font-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff", "referrer-policy": "no-referrer", "x-frame-options": "DENY",
    "cross-origin-opener-policy": "same-origin", "cross-origin-resource-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), browsing-topics=()"}
SMALL = 12 * 1024 * 1024
_NUL = re.compile(rb"%00|\x00")


#: The database gave up one of two requests that waited for each other. Nothing is wrong with either.
_CROSSED = (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure)


class Guard:
    """Security headers on every answer. Who is asking, and how much they send, is settled before a body is read. A request
    that crossed with another one is run once more."""

    def __init__(self, app, max_upload: int, secure: bool):
        self.app, self.max_upload = app, max_upload
        self.reading: set[str] = set()
        self.headers = [(k.encode(), v.encode()) for k, v in _HEADERS.items()]
        if secure:
            self.headers.append((b"strict-transport-security", b"max-age=31536000"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path, started, seen, over, came = scope["path"], False, 0, False, None
        uploading = path.endswith("/items/upload")
        from_partner = path.startswith(partners.PREFIX + "/")
        limit = self.max_upload + 1024 * 1024 if uploading else min(SMALL, 64 * 1024) if path == _SIGN_IN else partners.LIMIT if from_partner else SMALL
        #: What was read of the body, to read it again on a second run. An upload is not kept, and not run twice.
        kept, again, held = [], [], None

        async def sending(message):
            nonlocal started
            if over and not answering:      # the framework turned our stop into an answer of its own
                return
            if message["type"] == "http.response.start":
                started = True
                have = {k.lower() for k, _ in message["headers"]}
                message["headers"] = [*message["headers"], *(h for h in self.headers if h[0] not in have)]
                if path.startswith("/api/") and b"cache-control" not in have:
                    message["headers"].append((b"cache-control", b"no-store"))
            await send(message)

        async def receiving():
            nonlocal seen, over
            if again:
                return again.pop(0)
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                over = True
                raise _TooLarge
            if not uploading and message["type"] == "http.request":
                kept.append(message)
            return message

        answering = False
        length = dict(scope["headers"]).get(b"content-length", b"0")
        try:
            if length.isdigit() and int(length) > limit:
                over = True
            elif _NUL.search(scope.get("query_string", b"")) or "\x00" in path:
                answer = problem(400, "invalid", "The address holds a NUL character. Remove it and try again.")
                await answer(scope, receive, sending)
            else:
                if path.startswith("/api/"):
                    came = _begin(scope)
                if from_partner:                # the token decides before the body is read, as the session does for a person
                    from correl8.api import partner_gate
                    limit = await run_in_threadpool(partner_gate.first, Request(scope))
                    # One call of a connection is read at a time, and a few in all, so that a partner cannot fill the memory.
                    held = partner_gate.token(Request(scope))
                    if held in self.reading or len(self.reading) >= 4:
                        held = None
                        raise Refused(429, "This connection is being served already. Call again in a moment.", code="too_many")
                    self.reading.add(held)
                    if length.isdigit() and int(length) > limit:
                        over = True
                        raise _TooLarge
                elif path.startswith("/api/") and scope["method"] not in SAFE and path != _SIGN_IN:
                    who = await run_in_threadpool(_who, Request(scope))
                    if uploading and not who.can_write:
                        access.need_writer(who)
                with outside.watching() as done_outside:
                    try:
                        await self.app(dict(scope), receiving, sending)
                    except _CROSSED:
                        if started or uploading or done_outside:
                            raise
                        log.warning("%s %s crossed with another request and is run again", scope["method"], path)
                        again[:] = kept
                        await self.app(dict(scope), receiving, sending)
        except _TooLarge:
            pass
        except Refused as exc:                # only from _who: every other one was answered further in
            await run_in_threadpool(audit.refused, scope["method"], path, audit.template_for(scope["method"], path), exc.status, exc.code,
                                    Request(scope).cookies.get(SESSION, ""))
            answer = problem(exc.status, exc.code, exc.message, exc.reasons)
            await answer(scope, receive, sending)
        except _CROSSED:
            log.warning("%s %s crossed with another request", scope["method"], path)
            if started:
                raise
            answer = problem(409, "conflict", "Somebody else was changing the same thing at the same moment, so nothing was changed. Try again.")
            await answer(scope, receive, sending)
        except Exception:  # noqa: BLE001 - caught here, not by the framework, so that this answer has the headers too
            log.exception("unhandled")
            if started:
                raise
            answer = problem(500, "server", "Something went wrong on the server, and nothing was changed. Try again, and tell an "
                             "administrator if it keeps happening.")
            await answer(scope, receive, sending)
        finally:
            if held:
                self.reading.discard(held)
        if over:
            answering = True
            if not started:
                answer = problem(413, "invalid", f"That is larger than the {limit // (1024 * 1024) or 1} MB this accepts.")
                await answer(scope, receive, sending)
        if came is not None and came.matters:
            # The answer is out. A row that matters does not wait for the worker's next turn to be under a locked copy.
            await run_in_threadpool(ledger.protect_quietly)


def _begin(scope) -> ledger.Origin:
    """Where this request's ledger rows will say they came from, and what it searched for. The session is added by `_who`."""
    try:
        asked = parse_qs(scope.get("query_string", b"").decode("utf-8", "replace"), max_num_fields=60)
    except ValueError:
        asked = {}
    came = ledger.begin(address=accounts._network(client_ip(Request(scope))))
    if scope["method"] == "GET":
        words = asked.get("name") if scope["path"].endswith("/profiles/similar") else asked.get("q")
        came.q = " ".join((words or [""])[0].split())[:300]
    return came


class _TooLarge(Exception):
    pass
