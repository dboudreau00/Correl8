"""The first steps shown on Home while an installation is new."""
from __future__ import annotations

from fastapi import APIRouter

from correl8 import first_steps
from correl8.api.core import Body, Signed, ok

router = APIRouter()


class Put(Body):
    hidden: bool


@router.get("/first-steps")
def read(ctx: Signed):
    return ok(first_steps.read(ctx.conn, ctx.user))


@router.put("/first-steps")
def hide(ctx: Signed, body: Put):
    return ok(first_steps.hide(ctx.conn, ctx.user, body.hidden))
