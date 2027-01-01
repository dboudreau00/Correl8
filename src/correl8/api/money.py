"""Payments, whose a pasted identifier is, and labels for sets of wallets."""
from __future__ import annotations

import datetime as dt
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from correl8 import paste, payments, profiles
from correl8.api.core import Body, Signed, done, ok

router = APIRouter()

Tlp = Literal["CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"]
HeldBy = Literal["ACTOR", "EXCHANGE", "MIXER", "PAYMENT_SERVICE", "PERSON", "OTHER"]
Relevance = Literal["LOW", "MODERATE", "HIGH"]


class End(Body):
    """Without a type it is read as a pasted value is. With `held_by` the page keeps whose it is."""
    type: str | None = Field(None, max_length=40)
    value: str = Field(min_length=1, max_length=2000)
    held_by: HeldBy | None = None
    holder: str | None = Field(None, max_length=200)


class Facts(Body):
    sender: End | None = None
    receiver: End | None = None
    amount: str | None = Field(None, max_length=80)
    asset: str | None = Field(None, max_length=40)
    chain: str | None = Field(None, max_length=40)
    txid: str | None = Field(None, max_length=200)
    paid_at: dt.datetime | None = None
    precision: Literal["TIME", "DAY"] | None = None
    note: str | None = Field(None, max_length=4000)
    classification: Tlp | None = None


class Payment(Facts):
    item_ids: list[UUID] = Field([], max_length=50)
    text: str | None = Field(None, max_length=200_000)
    relevance: Relevance | None = None
    reason: str = Field("", max_length=2000)


class PaymentChange(Facts):
    item_ids: list[UUID] | None = Field(None, max_length=50)


class Text(Body):
    text: str = Field(min_length=1, max_length=200_000)


class Pasted(Body):
    type: str = Field(max_length=40)
    value: str = Field(min_length=1, max_length=2000)
    held_by: HeldBy = "ACTOR"
    holder: str | None = Field(None, max_length=200)


class Paste(Body):
    text: str = Field(min_length=1, max_length=2_000_000)
    accounts: list[Pasted] = Field(min_length=1, max_length=500)
    cluster: str = Field("", max_length=80)
    relevance: Relevance | None = None
    reason: str = Field("", max_length=2000)


class Cluster(Body):
    cluster: str = Field("", max_length=80)
    account_ids: list[UUID] = Field(min_length=1, max_length=1000)


@router.post("/profiles/{id}/payments")
def add(ctx: Signed, id: UUID, body: Payment):
    return ok(payments.add(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/profiles/{id}/payments/read")
def read(ctx: Signed, id: UUID, body: Text):
    return ok(payments.read(ctx.conn, ctx.user, id, body.text))


@router.patch("/payments/{id}")
def change(ctx: Signed, id: UUID, body: PaymentChange):
    return ok(payments.change(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True)))


@router.delete("/payments/{id}")
def remove(ctx: Signed, id: UUID):
    payments.remove(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/accounts/paste")
def paste_accounts(ctx: Signed, id: UUID, body: Paste):
    return ok(paste.accounts(ctx.conn, ctx.user, id, **body.model_dump()))


@router.put("/profiles/{id}/clusters")
def label(ctx: Signed, id: UUID, body: Cluster):
    return ok(profiles.label_accounts(ctx.conn, ctx.user, id, body.cluster, body.account_ids))
