"""The profile list and page, names and identifiers, access, merge and split.

`/profiles/{id}/network` is answered by `api/groups.py`.
"""
from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import Field

from correl8 import access, branding, crypto, items, profiles
from correl8.api.core import Body, Fresh, Paged, Signed, Who, done, ok
from correl8.db import transaction
from correl8.errors import conflict

router = APIRouter()

Tlp = Literal["CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"]
Control = Literal["CLAIMED", "OBSERVED", "CONFIRMED"]
HeldBy = Literal["ACTOR", "EXCHANGE", "MIXER", "PAYMENT_SERVICE", "PERSON", "OTHER"]
Status = Literal["ACTIVE", "DORMANT", "ARRESTED", "RETIRED", "UNKNOWN"]
Words = Annotated[list[str], Field(max_length=100)]
Ids = Annotated[list[UUID], Field(max_length=1000)]


class Identifier(Body):
    type: str = Field(max_length=40)
    value: str = Field(max_length=2000)
    held_by: Literal["ACTOR", "EXCHANGE", "MIXER", "PAYMENT_SERVICE", "PERSON", "OTHER"] | None = None
    holder: str | None = Field(None, max_length=200)


class NewProfile(Body):
    kind: Literal["INDIVIDUAL", "GROUP"]
    display_name: str = Field(max_length=200)
    subject_basis: str = Field(max_length=4000)
    classification: Tlp = "AMBER"
    visibility: Literal["TEAM", "RESTRICTED"] = "TEAM"
    aliases: list[str] = Field(default_factory=list, max_length=200)
    roles: Words = Field(default_factory=list)
    languages: Words = Field(default_factory=list)
    identifiers: list[Identifier] = Field(default_factory=list, max_length=200)
    force: bool = False
    case_reference: str = Field("", max_length=200)
    legal_basis: str = Field("", max_length=2000)
    officer_in_case: str = Field("", max_length=200)
    text: str | None = Field(None, max_length=items.MAX_TEXT)
    source_url: str | None = Field(None, max_length=2000)
    written_by_subject: bool = False


class Changes(Body):
    display_name: str | None = Field(None, max_length=200)
    summary: str | None = Field(None, max_length=20_000)
    subject_basis: str | None = Field(None, max_length=4000)
    status: Status | None = None
    roles: Words | None = None
    languages: Words | None = None
    tags: Words | None = None
    classification: Tlp | None = None
    visibility: Literal["TEAM", "RESTRICTED"] | None = None
    owner_id: UUID | None = None
    avatar_item_id: UUID | None = None
    first_seen: dt.date | None = None
    last_seen: dt.date | None = None
    case_reference: str | None = Field(None, max_length=200)
    legal_basis: str | None = Field(None, max_length=2000)
    officer_in_case: str | None = Field(None, max_length=200)


class Person(Body):
    user_id: UUID
    can_write: bool = False


class Access(Body):
    people: list[Person] = Field(max_length=500)


class NewAlias(Body):
    value: str = Field(min_length=1, max_length=200)
    note: str = Field("", max_length=2000)


class NewAccount(Body):
    type: str = Field(max_length=40)
    value: str = Field(min_length=1, max_length=2000)
    platform: str = Field("", max_length=100)
    control: Control = "OBSERVED"
    first_seen: dt.date | None = None
    last_seen: dt.date | None = None
    note: str = Field("", max_length=2000)
    item_id: UUID | None = None
    held_by: HeldBy | None = None
    holder: str = Field("", max_length=200)
    cluster: str = Field("", max_length=80)


class AccountChanges(Body):
    platform: str | None = Field(None, max_length=100)
    control: Control | None = None
    first_seen: dt.date | None = None
    last_seen: dt.date | None = None
    note: str | None = Field(None, max_length=2000)
    held_by: HeldBy | None = None
    holder: str | None = Field(None, max_length=200)
    cluster: str | None = Field(None, max_length=80)


class Merge(Body):
    loser_id: UUID
    reason: str = Field(max_length=2000)


class Split(Body):
    display_name: str = Field(max_length=200)
    subject_basis: str = Field(max_length=4000)
    alias_ids: Ids = Field(default_factory=list)
    account_ids: Ids = Field(default_factory=list)
    item_ids: Ids = Field(default_factory=list)
    claim_ids: Ids = Field(default_factory=list)


def _filters(kind: str | None = None, q: str | None = None, status: str | None = None, work_state: str | None = None,
             role: str | None = None, language: str | None = None, tag: str | None = None, platform: str | None = None,
             motivation: str | None = None, group: str | None = None, owner: str | None = None, confidence: str | None = None,
             min_completeness: Annotated[int | None, Query(ge=0, le=100)] = None, active_since: str | None = None,
             sort: str | None = None) -> dict:
    return dict(locals())


Filters = Annotated[dict, Depends(_filters)]


@router.get("/profiles")
def listing(ctx: Signed, page: Paged, filters: Filters):
    return ok(profiles.listing(ctx.conn, ctx.user, filters, page.limit, page.offset))


@router.get("/profiles.csv")
def export_listing(ctx: Signed, filters: Filters):
    return profiles.export_listing(ctx.conn, ctx.user, filters)


# Before "/profiles/{id}", or "similar" would be read as an id.
@router.get("/profiles/similar")
def similar(ctx: Signed, name: Annotated[str, Query(max_length=200)] = "", kind: str | None = None):
    return ok(profiles.similar(ctx.conn, ctx.user, name, kind))


@router.post("/profiles")
def create(ctx: Signed, body: NewProfile):
    return ok(profiles.create(ctx.conn, ctx.user, **body.model_dump()))


@router.get("/profiles/{id}")
def page(ctx: Signed, id: UUID):
    return ok(profiles.page(ctx.conn, ctx.user, id))


@router.patch("/profiles/{id}")
def change(ctx: Signed, id: UUID, body: Changes):
    profiles.change(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True))
    return done()


@router.get("/profiles/{id}/avatar")
def avatar(user: Who, id: UUID):
    item_id = None
    try:
        with transaction() as conn:
            item_id = profiles.avatar_item(conn, user, id)
            data = items.image(conn, user, item_id)
    except crypto.Tampered as exc:
        with transaction() as conn:       # the refusal rolled the first one back, and the mark has to stay
            items.broken(conn, user, item_id)
        raise conflict("The stored picture no longer matches its hash, so it was not shown. The profile's owner and the "
                       "administrators were told.") from exc
    return Response(data, media_type="image/webp")


@router.get("/profiles/{id}/branding")
def branding_of(ctx: Signed, id: UUID):
    return ok(branding.of_profile(ctx.conn, ctx.user, id))


@router.get("/profiles/{id}/timeline")
def timeline(ctx: Signed, id: UUID):
    return ok(profiles.timeline(ctx.conn, ctx.user, id))


@router.get("/profiles/{id}/history")
def history(ctx: Signed, id: UUID, window: Paged):
    return ok(profiles.history(ctx.conn, ctx.user, id, window.limit, window.offset))


@router.get("/profiles/{id}/export.csv")
def export(ctx: Signed, id: UUID, table: str):
    return profiles.export(ctx.conn, ctx.user, id, table)


@router.get("/profiles/{id}/access")
def access_list(ctx: Signed, id: UUID):
    return ok(profiles.access_list(ctx.conn, ctx.user, id))


@router.put("/profiles/{id}/access")
def set_access(ctx: Signed, id: UUID, body: Access):
    access.need_fresh(ctx.user)
    return ok(profiles.set_access(ctx.conn, ctx.user, id, [p.model_dump() for p in body.people]))


@router.post("/profiles/{id}/aliases")
def add_alias(ctx: Signed, id: UUID, body: NewAlias):
    return ok(profiles.add_alias(ctx.conn, ctx.user, id, body.value, body.note))


@router.delete("/aliases/{id}")
def remove_alias(ctx: Signed, id: UUID):
    profiles.remove_alias(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/accounts")
def add_account(ctx: Signed, id: UUID, body: NewAccount):
    return ok(profiles.add_account(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/profiles/{id}/accounts/reviewed")
def reviewed(ctx: Signed, id: UUID):
    profiles.mark_reviewed(ctx.conn, ctx.user, id)
    return done()


@router.patch("/accounts/{id}")
def change_account(ctx: Signed, id: UUID, body: AccountChanges):
    return ok(profiles.change_account(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True)))


@router.delete("/accounts/{id}")
def remove_account(ctx: Signed, id: UUID):
    profiles.remove_account(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/merge")
def merge(ctx: Fresh, id: UUID, body: Merge):
    profiles.merge(ctx.conn, ctx.user, id, body.loser_id, body.reason)
    return done()


@router.post("/merges/{id}/undo")
def undo_merge(ctx: Fresh, id: UUID):
    profiles.undo_merge(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/split")
def split(ctx: Fresh, id: UUID, body: Split):
    return ok(profiles.split(ctx.conn, ctx.user, id, **body.model_dump()))
