"""The API access console, and the workspace where firms compare what they have on one subject."""
from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query
from fastapi.responses import Response
from pydantic import Field

from correl8 import access, jobs, partners, sharing
from correl8.api.core import Body, Fresh, FreshWho, Paged, Signed, Who, ok
from correl8.db import transaction
from correl8.errors import Refused, conflict

router = APIRouter()
Most = Literal["CLEAR", "GREEN", "AMBER"] | None
Key = Annotated[str, Field(min_length=1, max_length=400)]
Keys = Annotated[list[Key], Field(min_length=1, max_length=2000)]
#: The statement of theirs that was on the screen when somebody decided.
Number = Annotated[int, Field(ge=1, lt=2**53)]


# -- the console ----------------------------------------------------------------------------------------------

class Choice(Body):
    profile_id: UUID
    members: bool = False           # of a group: its members too, also later ones


Scope = Annotated[list[Choice], Field(max_length=partners.MOST_CHOSEN)]


class Ourselves(Body):
    name: str = Field(min_length=1, max_length=120)


class Switch(Body):
    on: bool


class Invite(Body):
    name: str = Field(min_length=1, max_length=120)
    most: Most = None
    everything: bool = False
    scope: Scope = []


class Join(Body):
    invitation: str = Field(min_length=1, max_length=4000)
    secret: str = Field(min_length=1, max_length=200)
    name: str = Field("", max_length=120)
    most: Most = None
    everything: bool = False
    scope: Scope = []


class PartnerChange(Body):
    name: str | None = Field(None, min_length=1, max_length=120)
    most: Most = None
    everything: bool | None = None
    scope: Scope | None = None
    mark: str | None = Field(None, max_length=64)           # of what the form showed when it was opened


class Before(Body):
    partner_id: UUID


class Seen(Body):
    fingerprint: str = Field(min_length=64, max_length=64)


class Reason(Body):
    reason: str = Field("", max_length=2000)


@router.get("/partners")
def console(ctx: Signed):
    access.need_admin(ctx.user)
    return ok({"self": partners.us(ctx.conn), "partners": partners.listing(ctx.conn, ctx.user)})


@router.patch("/partners/self")
def name_us(ctx: Fresh, body: Ourselves):
    return ok(partners.set_name(ctx.conn, ctx.user, body.name))


@router.post("/partners/self/sharing")
def allow(ctx: Fresh, body: Switch):
    return ok(partners.allow(ctx.conn, ctx.user, body.on))


@router.post("/partners")
def invite(ctx: Fresh, body: Invite):
    return ok(partners.invite(ctx.conn, ctx.user, **body.model_dump()))


@router.post("/partners/join")
def join(user: FreshWho, body: Join):
    return ok(partners.join(user, **body.model_dump()))


@router.patch("/partners/{id}")
def change(ctx: Fresh, id: UUID, body: PartnerChange):
    return ok(partners.change(ctx.conn, ctx.user, id, {k: v for k, v in body.model_dump(exclude_unset=True).items() if k == "most" or v is not None}))


@router.post("/partners/{id}/confirm")
def confirm(ctx: Fresh, id: UUID, body: Seen):
    return ok(partners.confirm(ctx.conn, ctx.user, id, body.fingerprint))


@router.post("/partners/{id}/same")
def same(ctx: Fresh, id: UUID, body: Before):
    return ok(partners.same_firm(ctx.conn, ctx.user, id, body.partner_id))


@router.post("/partners/{id}/pause")
def pause(ctx: Fresh, id: UUID):
    return ok(partners.pause(ctx.conn, ctx.user, id, True))


@router.post("/partners/{id}/resume")
def resume(ctx: Fresh, id: UUID):
    return ok(partners.pause(ctx.conn, ctx.user, id, False))


@router.post("/partners/{id}/renew")
def renew(ctx: Fresh, id: UUID):
    return ok(partners.renew(ctx.conn, ctx.user, id))


@router.post("/partners/{id}/end")
def end(ctx: Fresh, id: UUID, body: Reason):
    return ok(partners.end(ctx.conn, ctx.user, id, body.reason))


@router.post("/partners/{id}/call")
def call_now(ctx: Signed, id: UUID):
    """Have the worker call them now and not in a few minutes."""
    row = next((p for p in partners.listing(ctx.conn, ctx.user) if p["id"] == id), None)
    if row is None or not row["url"] or row["state"] not in ("ACTIVE", "WAITING"):
        raise conflict("This firm calls us. We have no address to call, or the connection is not up.")
    partners.need_allowed(ctx.conn)
    jobs.enqueue(ctx.conn, "partner_sync", {"partner_id": str(id)}, user=ctx.user)
    return ok(row)


# -- sharing --------------------------------------------------------------------------------------------------

class Start(Body):
    partner_id: UUID
    keys: Keys


class Offer(Body):
    add: list[Key] = Field([], max_length=2000)
    drop: list[Key] = Field([], max_length=2000)


class Say(Body):
    verdict: Literal["ADEQUATE", "NOT_ADEQUATE"] | None = None
    verdict_reason: str | None = Field(None, max_length=4000)
    note: str | None = Field(None, max_length=4000)


class Place(Body):
    profile_id: UUID


class NewFrom(Body):
    subject_basis: str = Field(min_length=1, max_length=2000)
    display_name: str = Field("", max_length=200)
    classification: Literal["CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"] | None = None
    visibility: Literal["TEAM", "RESTRICTED"] = "TEAM"
    keys: list[Key] = Field([], max_length=2000)
    number: Number
    force: bool = False


class Chosen(Body):
    keys: Keys


class Taken(Body):
    keys: Keys
    number: Number
    replace: bool = False           # what is chosen may write over what is ours


class Denied(Body):
    keys: Keys
    number: Number
    reason: str = Field(min_length=1, max_length=2000)


class Kept(Body):
    key: Key
    number: Number
    reason: str = Field("", max_length=2000)


class Release(Body):
    mark: str = Field(min_length=64, max_length=64)


@router.get("/sharing")
def threads(ctx: Signed, page: Paged, which: Literal["todo", "all"] = "todo", partner_id: Annotated[UUID | None, Query()] = None):
    return ok(sharing.listing(ctx.conn, ctx.user, page, which=which, partner_id=partner_id))


@router.get("/profiles/{id}/sharing")
def of_profile(ctx: Signed, id: UUID):
    return ok(sharing.for_profile(ctx.conn, ctx.user, id))


@router.post("/profiles/{id}/sharing")
def start(ctx: Signed, id: UUID, body: Start):
    return ok({"id": sharing.start(ctx.conn, ctx.user, id, body.partner_id, body.keys)})


@router.get("/sharing/{id}")
def thread(ctx: Signed, id: UUID):
    return ok(sharing.thread(ctx.conn, ctx.user, id))


@router.get("/sharing/{id}/pictures/{sha256}")
def picture(ctx: Signed, id: UUID, sha256: Annotated[str, Path(pattern="^[0-9a-f]{64}$")]):
    return Response(sharing.picture(ctx.conn, ctx.user, id, sha256), media_type="image/webp", headers={"cache-control": "private, no-store"})


def _after(ctx, id: UUID, **more):
    """The page as it now is, for whoever just changed it."""
    return ok(sharing.thread(ctx.conn, ctx.user, id) | more)


@router.patch("/sharing/{id}")
def say(ctx: Signed, id: UUID, body: Say):
    sharing.say(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True))
    return _after(ctx, id)


@router.post("/sharing/{id}/offer")
def offer(ctx: Signed, id: UUID, body: Offer):
    sharing.offer(ctx.conn, ctx.user, id, add=body.add, drop=body.drop)
    return _after(ctx, id)


@router.post("/sharing/{id}/place")
def place(ctx: Signed, id: UUID, body: Place):
    sharing.place(ctx.conn, ctx.user, id, body.profile_id)
    return _after(ctx, id)


@router.post("/sharing/{id}/profile")
def new_profile(user: Who, id: UUID, body: NewFrom):
    """The profile first, then what was chosen of theirs, each in a transaction of its own: files go to storage outside the ledger's lock."""
    with transaction() as conn:
        pid = sharing.new_profile(conn, user, id, **body.model_dump(exclude={"keys"}))
    got = {"taken": [], "refused": []}
    for i in range(0, len(body.keys), sharing.TAKE_AT_ONCE):
        try:
            with transaction() as conn:
                part = sharing.take(conn, user, id, body.keys[i:i + sharing.TAKE_AT_ONCE], number=body.number)
        except Refused as exc:
            part = {"taken": [], "refused": [{"key": "", "what": "What you chose", "why": " ".join([exc.message, *exc.reasons])[:1000]}]}
        got = {k: got[k] + part[k] for k in got}
    return ok({"profile_id": pid} | got)


@router.post("/sharing/{id}/take")
def take(ctx: Signed, id: UUID, body: Taken):
    return _after(ctx, id, **sharing.take(ctx.conn, ctx.user, id, body.keys, number=body.number, replace=body.replace))


@router.post("/sharing/{id}/deny")
def deny(ctx: Signed, id: UUID, body: Denied):
    sharing.deny(ctx.conn, ctx.user, id, body.keys, body.reason, number=body.number)
    return _after(ctx, id)


@router.post("/sharing/{id}/undecide")
def undecide(ctx: Signed, id: UUID, body: Chosen):
    sharing.undecide(ctx.conn, ctx.user, id, body.keys)
    return _after(ctx, id)


@router.post("/sharing/{id}/keep")
def keep(ctx: Signed, id: UUID, body: Kept):
    sharing.keep(ctx.conn, ctx.user, id, body.key, body.reason, number=body.number)
    return _after(ctx, id)


@router.get("/sharing/{id}/preview")
def preview(ctx: Signed, id: UUID):
    return ok(sharing.preview(ctx.conn, ctx.user, id))


@router.post("/sharing/{id}/release")
def release(ctx: Fresh, id: UUID, body: Release):
    return ok(sharing.release(ctx.conn, ctx.user, id, body.mark))


@router.post("/sharing/{id}/withdraw")
def withdraw(ctx: Signed, id: UUID, body: Reason):
    sharing.withdraw(ctx.conn, ctx.user, id, body.reason)
    return _after(ctx, id)


@router.post("/sharing/{id}/close")
def close(ctx: Signed, id: UUID, body: Reason):
    sharing.close(ctx.conn, ctx.user, id, body.reason)
    return ok({"closed": True})


@router.post("/sharing/{id}/reopen")
def reopen(ctx: Signed, id: UUID):
    sharing.reopen(ctx.conn, ctx.user, id)
    return _after(ctx, id)
