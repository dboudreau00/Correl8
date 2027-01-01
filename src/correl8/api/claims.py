"""Claims: said, graded, supported, reviewed, withdrawn."""
from __future__ import annotations

import datetime as dt
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from correl8 import claims, views
from correl8.api.core import Body, Signed, done, ok
from correl8.errors import invalid

router = APIRouter()

Section = Literal["OVERVIEW", "ACTIVITY", "CAPABILITY", "GROUPS", "STYLE", "BEHAVIOUR", "IDEOLOGY", "ATTRIBUTION", "IDENTITY"]
Stance = Literal["STATED", "OBSERVED", "INFERRED"]


class New(Body):
    section: Section
    label: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=20_000)
    stance: Stance | None = None
    key_judgement: bool = False
    valid_from: dt.date | None = None
    valid_to: dt.date | None = None
    item_ids: list[UUID] = Field([], max_length=200)
    techniques: list[str] = Field([], max_length=50)


class Change(Body):
    label: str | None = Field(None, min_length=1, max_length=120)
    value: str | None = Field(None, min_length=1, max_length=20_000)
    stance: Stance | None = None
    key_judgement: bool | None = None
    contradiction_note: str | None = Field(None, max_length=4000)
    techniques: list[str] | None = Field(None, max_length=50)


class Grade(Body):
    confidence: Literal["LOW", "MODERATE", "HIGH"]
    reliability: Literal["A", "B", "C", "D", "E", "F"]
    credibility: Literal["1", "2", "3", "4", "5", "6"]
    basis: Literal["DIRECT_OBSERVATION", "THIRD_PARTY_REPORT", "ANALYST_INFERENCE", "SELF_CLAIM", "LEGAL_PROCESS"]
    rationale: str = Field(max_length=4000)


class Support(Body):
    role: Literal["SUPPORTS", "CONTRADICTS"]
    note: str = Field("", max_length=2000)


class Reason(Body):
    reason: str = Field(max_length=2000)


def _claim(ctx, claim_id):
    return ok(views.claim(claims.read(ctx.conn, ctx.user, claim_id)))


@router.post("/profiles/{id}/claims")
def create(ctx: Signed, id: UUID, body: New):
    fields = body.model_dump()
    row = claims.create(ctx.conn, ctx.user, id, value_=fields.pop("value"), items=fields.pop("item_ids"), **fields)
    return _claim(ctx, row["id"])


@router.patch("/claims/{id}")
def change(ctx: Signed, id: UUID, body: Change):
    fields = body.model_dump(exclude_unset=True)
    if empty := [k for k in ("label", "value", "key_judgement") if k in fields and fields[k] is None]:
        raise invalid("Only the stance and the note on a contradiction can be emptied.", [f"{k} was sent as null" for k in empty])
    if "value" in fields:
        fields["value_"] = fields.pop("value")
    claims.edit(ctx.conn, ctx.user, id, alone=True, **fields)
    return _claim(ctx, id)


@router.post("/claims/{id}/grade")
def grade(ctx: Signed, id: UUID, body: Grade):
    claims.grade(ctx.conn, ctx.user, id, **body.model_dump())
    return _claim(ctx, id)


@router.put("/claims/{id}/items/{item_id}")
def attach(ctx: Signed, id: UUID, item_id: UUID, body: Support):
    claims.attach(ctx.conn, ctx.user, id, item_id, body.role, body.note)
    return _claim(ctx, id)


@router.delete("/claims/{id}/items/{item_id}")
def detach(ctx: Signed, id: UUID, item_id: UUID):
    claims.detach(ctx.conn, ctx.user, id, item_id)
    return _claim(ctx, id)


@router.post("/claims/{id}/review")
def review(ctx: Signed, id: UUID):
    claims.second_review(ctx.conn, ctx.user, id)
    return _claim(ctx, id)


@router.post("/claims/{id}/current")
def current(ctx: Signed, id: UUID):
    claims.confirm_current(ctx.conn, ctx.user, id)
    return _claim(ctx, id)


@router.post("/claims/{id}/withdraw")
def withdraw(ctx: Signed, id: UUID, body: Reason):
    claims.withdraw(ctx.conn, ctx.user, id, body.reason)
    return done()
