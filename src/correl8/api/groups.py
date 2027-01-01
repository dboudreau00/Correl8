"""Relationships and group-map imports."""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import Field

from correl8 import groups, imports
from correl8.api.core import Body, Signed, done, ok

router = APIRouter()


class NewRelationship(Body):
    type: str = Field(max_length=40)
    direction: Literal["OUT", "IN", "BOTH"]
    other_id: UUID | None = None
    other_name: str | None = Field(None, max_length=200)
    role: str | None = Field(None, max_length=80)
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None
    item_ids: list[UUID] | None = Field(None, max_length=50)


class RelationshipChange(Body):
    role: str | None = Field(None, max_length=80)
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None
    suggested: bool | None = None
    other_id: UUID | None = None


class NewImport(Body):
    source: Literal["ROSTER", "STAFF_LIST", "CHAT", "CONTACT_BLOCK", "STIX"]
    item_id: UUID | None = None
    text: str | None = Field(None, max_length=5_000_000)
    person: str | None = Field(None, max_length=200)
    group: str | None = Field(None, max_length=200)


class Line(Body):
    line: str = Field(min_length=1, max_length=300)
    name: str | None = Field(None, max_length=200)
    role: str = Field("", max_length=80)


class PartyDecision(Body):
    id: UUID
    decision: Literal["NEW", "MATCH", "NAME_ONLY", "IGNORE"] | None
    profile_id: UUID | None = None


class TieDecision(Body):
    id: UUID
    decision: Literal["ACCEPT", "IGNORE"] | None


class Decisions(Body):
    parties: list[PartyDecision] | None = Field(None, max_length=5000)
    ties: list[TieDecision] | None = Field(None, max_length=5000)


@router.get("/profiles/{id}/network")
def network(ctx: Signed, id: UUID, depth: Annotated[int, Query(ge=1, le=2)] = 1):
    return ok(groups.network(ctx.conn, ctx.user, id, depth))


@router.post("/profiles/{id}/relationships")
def add(ctx: Signed, id: UUID, body: NewRelationship):
    return ok(groups.add(ctx.conn, ctx.user, id, **body.model_dump(exclude={"role", "item_ids"}), role=body.role or "",
                         item_ids=body.item_ids or []))


@router.patch("/relationships/{id}")
def change(ctx: Signed, id: UUID, body: RelationshipChange):
    return ok(groups.change(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True)))


@router.delete("/relationships/{id}")
def remove(ctx: Signed, id: UUID):
    groups.remove(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/imports")
def start_import(ctx: Signed, id: UUID, body: NewImport):
    return ok(imports.start(ctx.conn, ctx.user, id, **body.model_dump()))


@router.get("/imports/{id}")
def read_import(ctx: Signed, id: UUID):
    return ok(imports.read(ctx.conn, ctx.user, id))


@router.put("/imports/{id}/decisions")
def decide(ctx: Signed, id: UUID, body: Decisions):
    return ok(imports.decide(ctx.conn, ctx.user, id, [p.model_dump() for p in body.parties or []], [t.model_dump() for t in body.ties or []]))


@router.post("/imports/{id}/lines")
def settle_line(ctx: Signed, id: UUID, body: Line):
    return ok(imports.settle_line(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/imports/{id}/apply")
def apply(ctx: Signed, id: UUID):
    return ok(imports.apply(ctx.conn, ctx.user, id))


@router.post("/imports/{id}/discard")
def discard(ctx: Signed, id: UUID):
    return ok(imports.discard(ctx.conn, ctx.user, id))
