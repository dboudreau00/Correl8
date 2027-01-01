"""What a partner's Correl8 calls. Nobody is signed in here: the token in the header says which connection it is, and everything else is
sealed with a secret that was never sent. `core.Guard` asks for the token before it reads the body."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from correl8 import partners, sharing
from correl8.db import transaction
from correl8.errors import Refused, conflict
from correl8.jsonutil import dumps

router = APIRouter()


def token(request: Request) -> str:
    kind, _, given = request.headers.get("authorization", "").partition(" ")
    return given.strip() if kind.lower() == "bearer" else ""


def first(request: Request) -> int:
    """Before the body is read: whether this firm shares at all, and whether anybody it is connected to is calling. Gives how much may be read:
    a whole call only from a connection that is up."""
    row = partners.known(token(request))
    if row is None:
        raise partners.stranger()
    return partners.LIMIT if row["state"] == "ACTIVE" else SMALL


#: What a joiner says, and a call on a connection that is paused or not confirmed.
SMALL = 64 * 1024


@router.post("/{what}")
async def call(request: Request, what: Literal["join", "sync"]):
    return Response(await run_in_threadpool(_serve, token(request), what, await request.body()), media_type="application/octet-stream")


def _serve(given: str, what: str, sealed: bytes) -> bytes:
    number = None
    try:
        with transaction() as conn, partners.guarded(conn):
            firm, line, said, nonce = partners.opened(conn, given, what, sealed)
            number = (firm["id"], nonce)
            if what == "join":
                out = partners.joined(conn, firm, line, said)
            elif firm["state"] != "ACTIVE":
                raise conflict("This connection is paused, or nobody has confirmed it yet.")
            else:
                out = sharing.answer(conn, firm, said)
        if what == "sync":              # what we have for them is read after theirs is committed: storage is not used under the ledger's lock
            with transaction() as conn, partners.guarded(conn):
                firm = partners.again(conn, firm["id"])
                out = sharing.outbox(conn, firm) | out
        return line.seal(what, dumps(out).encode(), answers=nonce)
    except Refused:
        if number:                  # a call that was turned away is used up too, and is not served when it comes again
            with transaction() as conn:
                partners.used(conn, *number)
        raise
