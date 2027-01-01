"""Events: what happened, who took part, and what shows it."""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import Field

from correl8 import events
from correl8.api.core import Body, Paged, Signed, done, ok

router = APIRouter()

Kind = Literal["ATTACK", "LEAK", "SALE", "DISPUTE", "BAN", "ARREST", "TAKEDOWN", "REBRAND", "SPLIT", "RECRUITMENT", "MEETING", "OTHER"]
Tlp = Literal["CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"]
Precision = Literal["DAY", "MONTH", "YEAR"]


class Participant(Body):
    profile_id: UUID | None = None
    name: str | None = Field(None, max_length=200)
    part: str = Field("", max_length=100)


class New(Body):
    title: str = Field(min_length=1, max_length=300)
    kind: Kind
    starts_on: dt.date
    ends_on: dt.date | None = None
    precision: Precision
    summary: str = Field("", max_length=20_000)
    location: str = Field("", max_length=300)
    classification: Tlp
    participants: list[Participant] = Field(max_length=200)
    item_ids: list[UUID] = Field([], max_length=200)
    starts_time: dt.time | None = None
    ends_time: dt.time | None = None
    utc_offset: int | None = Field(None, ge=-840, le=840)       # minutes east of UTC, where the times were read


class Change(Body):
    title: str | None = Field(None, min_length=1, max_length=300)
    kind: Kind | None = None
    starts_on: dt.date | None = None
    ends_on: dt.date | None = None
    precision: Precision | None = None
    summary: str | None = Field(None, max_length=20_000)
    location: str | None = Field(None, max_length=300)
    classification: Tlp | None = None
    participants: list[Participant] | None = Field(None, max_length=200)
    item_ids: list[UUID] | None = Field(None, max_length=200)
    starts_time: dt.time | None = None
    ends_time: dt.time | None = None
    utc_offset: int | None = Field(None, ge=-840, le=840)


class Grade(Body):
    confidence: Literal["LOW", "MODERATE", "HIGH"]
    reliability: Literal["A", "B", "C", "D", "E", "F"]
    credibility: Literal["1", "2", "3", "4", "5", "6"]
    rationale: str = Field(max_length=4000)


@router.get("/events")
def listing(ctx: Signed, page: Paged, since: Annotated[dt.date | None, Query(alias="from")] = None,
            until: Annotated[dt.date | None, Query(alias="to")] = None, kind: Kind | None = None, profile_id: UUID | None = None,
            q: Annotated[str | None, Query(max_length=500)] = None, sort: str = "-starts_on"):
    return ok(events.listing(ctx.conn, ctx.user, page, since=since, until=until, kind=kind, profile_id=profile_id, q=q, sort=sort))


@router.post("/events")
def create(ctx: Signed, body: New):
    return ok(events.create(ctx.conn, ctx.user, **body.model_dump()))


@router.get("/events/{id}")
def detail(ctx: Signed, id: UUID):
    return ok(events.detail(ctx.conn, ctx.user, id))


@router.patch("/events/{id}")
def change(ctx: Signed, id: UUID, body: Change):
    return ok(events.change(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True)))


@router.delete("/events/{id}")
def remove(ctx: Signed, id: UUID):
    events.remove(ctx.conn, ctx.user, id)
    return done()


@router.post("/events/{id}/grade")
def grade(ctx: Signed, id: UUID, body: Grade):
    return ok(events.grade(ctx.conn, ctx.user, id, **body.model_dump()))
