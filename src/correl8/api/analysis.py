"""Typing signature, behaviour, motivation, hypotheses, and "not assessed, because..."."""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import AfterValidator, Field

from correl8 import attribution, behaviour, ledger, style
from correl8.api.core import Body, Signed, done, ok

router = APIRouter()
#: No zone means UTC, as everywhere in the contract.
Moment = Annotated[dt.datetime, AfterValidator(lambda v: v if v.tzinfo else v.replace(tzinfo=dt.UTC))]


class Assessment(Body):
    assessed: bool
    reason: str | None = Field(None, max_length=2000)


class Other(Body):
    other_id: UUID


class Language(Body):
    language: str = Field(max_length=20)


class Excerpt(Body):
    item_id: UUID
    quote: str = Field(min_length=1, max_length=5000)
    said_at: Moment


class NewIndicator(Body):
    dimension: str = Field(max_length=40)
    statement: str = Field(max_length=2000)
    mode: Literal["OBSERVED", "INFERRED"]
    counter_evidence: str = Field(max_length=4000)
    excerpts: list[Excerpt] = Field(max_length=50)


class NewMotivation(Body):
    value: str = Field(max_length=40)
    rank: Literal["PRIMARY", "SECONDARY", "PERSONAL"]
    stance: Literal["STATED", "OBSERVED", "INFERRED"]
    quote: str | None = Field(None, max_length=5000)
    item_ids: list[UUID] | None = Field(None, max_length=50)


class NewHypothesis(Body):
    statement: str = Field(max_length=4000)
    names_person: bool | None = None


class HypothesisChange(Body):
    statement: str | None = Field(None, max_length=4000)
    status: Literal["OPEN", "LEADING", "REJECTED"] | None = None
    reason: str | None = Field(None, max_length=4000)


class Stance(Body):
    stance: Literal["CONSISTENT", "INCONSISTENT", "NOT_APPLICABLE"] | None


@router.put("/profiles/{id}/assessments/{section}")
def assess(ctx: Signed, id: UUID, section: str, body: Assessment):
    return ok(behaviour.assess(ctx.conn, ctx.user, id, section, body.assessed, body.reason or ""))


@router.get("/profiles/{id}/style")
def style_report(ctx: Signed, id: UUID):
    found = style.report(ctx.conn, ctx.user, id)
    ledger.record(ctx.conn, ctx.user, "STYLE_VIEWED", "profile", id, id)
    return ok(found)


@router.post("/profiles/{id}/style/fingerprint")
def fingerprint(ctx: Signed, id: UUID):
    return ok(style.fingerprint(ctx.conn, ctx.user, id))


@router.post("/profiles/{id}/style/compare")
def compare(ctx: Signed, id: UUID, body: Other):
    return ok(style.compare(ctx.conn, ctx.user, id, body.other_id))


@router.post("/style/comparisons/{id}/save")
def save_comparison(ctx: Signed, id: UUID):
    return ok(style.save(ctx.conn, ctx.user, id))


@router.post("/style/calibrations")
def calibrate(ctx: Signed, body: Language):
    return ok(style.calibrate(ctx.conn, ctx.user, body.language))


@router.post("/profiles/{id}/indicators")
def add_indicator(ctx: Signed, id: UUID, body: NewIndicator):
    return ok(behaviour.add_indicator(ctx.conn, ctx.user, id, **body.model_dump()))


@router.delete("/indicators/{id}")
def remove_indicator(ctx: Signed, id: UUID):
    behaviour.remove_indicator(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/motivations")
def add_motivation(ctx: Signed, id: UUID, body: NewMotivation):
    return ok(behaviour.add_motivation(ctx.conn, ctx.user, id, **body.model_dump()))


@router.delete("/motivations/{id}")
def remove_motivation(ctx: Signed, id: UUID):
    behaviour.remove_motivation(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/hypotheses")
def add_hypothesis(ctx: Signed, id: UUID, body: NewHypothesis):
    return ok(attribution.add(ctx.conn, ctx.user, id, body.statement, bool(body.names_person)))


@router.patch("/hypotheses/{id}")
def change_hypothesis(ctx: Signed, id: UUID, body: HypothesisChange):
    return ok(attribution.change(ctx.conn, ctx.user, id, **body.model_dump()))


@router.delete("/hypotheses/{id}")
def remove_hypothesis(ctx: Signed, id: UUID):
    attribution.remove(ctx.conn, ctx.user, id)
    return done()


@router.put("/hypotheses/{id}/items/{item_id}")
def weigh(ctx: Signed, id: UUID, item_id: UUID, body: Stance):
    return ok(attribution.weigh(ctx.conn, ctx.user, id, item_id, body.stance))
