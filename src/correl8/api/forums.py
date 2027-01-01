"""Accounts on forums, and whether saved links are still there."""
from __future__ import annotations

import datetime as dt
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from correl8 import forums, links
from correl8.api.core import Body, Signed, done, ok

router = APIRouter()

Tlp = Literal["CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"]
Basis = Literal["SIGNED_KEY", "WALLET", "CONTACT", "PROVIDER", "SEIZED", "CAPTURES", "JOINED", "POSTS", "KEY_SHOWN", "STYLE", "STAFF"]


class Sighting(Body):
    seen_at: dt.datetime
    precision: Literal["TIME", "DAY"] = "DAY"
    uid: str = Field("", max_length=200)
    handle: str = Field("", max_length=200)
    url: str = Field("", max_length=2000)
    status: Literal["ACTIVE", "BANNED", "DELETED", "GONE", "UNKNOWN"] = "UNKNOWN"
    rank: str = Field("", max_length=200)
    posts: int | None = Field(None, ge=0, le=2_000_000_000)
    joined_on: dt.date | None = None
    key_fpr: str = Field("", max_length=200)
    note: str = Field("", max_length=4000)
    classification: Tlp | None = None
    item_id: UUID | None = None
    text: str | None = Field(None, max_length=200_000)
    relevance: Literal["LOW", "MODERATE", "HIGH"] | None = None
    reason: str = Field("", max_length=2000)


class Account(Sighting):
    forum: str = Field(max_length=100)
    account_note: str = Field("", max_length=2000)


class Link(Body):
    before: UUID
    after: UUID
    basis: list[Basis] = Field(min_length=1, max_length=11)
    confidence: Literal["LOW", "MODERATE", "HIGH"]
    reason: str = Field(min_length=1, max_length=4000)
    item_id: UUID | None = None
    what: list[Literal["user ID", "name", "PGP key", "join date"]] | None = Field(None, min_length=1, max_length=4)


class Reason(Body):
    reason: str = Field(max_length=2000)


class Remark(Body):
    reason: str = Field(max_length=4000)
    classification: Tlp | None = None


class Looked(Body):
    result: Literal["THERE", "CHANGED", "GONE"]
    note: str = Field("", max_length=2000)


@router.get("/forums")
def names(ctx: Signed):
    return ok(forums.names(ctx.conn, ctx.user))


@router.post("/profiles/{id}/forums")
def add(ctx: Signed, id: UUID, body: Account):
    return ok(forums.add(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/forums/{id}/sightings")
def see(ctx: Signed, id: UUID, body: Sighting):
    return ok(forums.see(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/forums/sightings/{id}/take-back")
def take_back(ctx: Signed, id: UUID, body: Reason):
    return ok(forums.take_back(ctx.conn, ctx.user, id, body.reason))


@router.post("/forums/{id}/links")
def link(ctx: Signed, id: UUID, body: Link):
    return ok(forums.link(ctx.conn, ctx.user, id, **body.model_dump()))


@router.delete("/forums/links/{id}")
def unlink(ctx: Signed, id: UUID):
    return ok(forums.unlink(ctx.conn, ctx.user, id))


@router.post("/forums/{id}/remarks")
def remark(ctx: Signed, id: UUID, body: Remark):
    return ok(forums.remark(ctx.conn, ctx.user, id, body.reason, body.classification))


@router.delete("/forums/remarks/{id}")
def unremark(ctx: Signed, id: UUID):
    forums.unremark(ctx.conn, ctx.user, id)
    return done()


@router.post("/items/{id}/checks")
def looked(ctx: Signed, id: UUID, body: Looked):
    return ok(links.say(ctx.conn, ctx.user, id, body.result, body.note))


@router.post("/items/{id}/checks/ask")
def ask(ctx: Signed, id: UUID):
    return ok(links.ask(ctx.conn, ctx.user, id))
