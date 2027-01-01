"""The top bar and "paste anything"."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from correl8 import search
from correl8.api.core import Body, Signed, ok

router = APIRouter()


class Paste(Body):
    text: str


@router.get("/search")
def everything(ctx: Signed, q: Annotated[str, Query(max_length=500)] = ""):
    return ok(search.everything(ctx.conn, ctx.user, q))


@router.post("/search/identifiers")
def identifiers(ctx: Signed, body: Paste):
    return ok(search.identifiers(ctx.conn, ctx.user, body.text))
