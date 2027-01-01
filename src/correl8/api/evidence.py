"""Evidence in, judged, sealed, shown and let go."""
from __future__ import annotations

import datetime as dt
import os
from collections.abc import Iterator
from typing import Annotated, BinaryIO, Literal
from uuid import UUID

from fastapi import APIRouter, Form, Query, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import Field, StringConstraints

from correl8 import access, crypto, custody, exports, items, keys, store, views
from correl8.api.core import Body, Fresh, Paged, Signed, Who, moment, ok
from correl8.db import transaction
from correl8.errors import Refused, conflict

router = APIRouter()

Tlp = Literal["CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"]
Confidence = Literal["LOW", "MODERATE", "HIGH"]
Provenance = Literal["PARTY", "OPEN_GROUP", "SEIZED", "DISCLOSED", "LEAKED", "THIRD_PARTY", "UNKNOWN"]
State = Literal["POSSIBLE", "LINKED", "SEALED", "RULED_OUT"]
Kind = Literal["IMAGE", "LINK", "CHAT", "DUMP", "DUMP_MATCH", "FILE", "TEXT", "ANALYSIS"]
Branding = Literal["AVATAR", "LOGO", "BANNER", "THREAD", "ADVERT", "SITE", "OTHER"]


#: A space at either end of a password is part of it.
Password = Annotated[str, StringConstraints(strip_whitespace=False, max_length=500)]


class Upload(Body):
    file: UploadFile
    kind: Literal["IMAGE", "CHAT", "DUMP", "FILE"]
    title: str | None = Field(None, max_length=300)
    description: str = Field("", max_length=20_000)
    occurred_at: dt.datetime | None = None
    source_url: str | None = Field(None, max_length=2000)
    classification: Tlp | None = None
    provenance_class: Provenance | None = None
    authority: str | None = Field(None, max_length=500)
    password: Password | None = None
    branding: Branding | None = None
    occurred_offset: int | None = Field(None, ge=-840, le=840)
    exhibit_ref: str = Field("", max_length=100)
    allow_empty: bool = False


class Text(Body):
    title: str | None = Field(None, max_length=300)
    body: str = Field(min_length=1, max_length=items.MAX_TEXT)
    occurred_at: dt.datetime | None = None
    written_by_subject: bool = False
    provenance_class: Provenance | None = None
    source_url: str | None = Field(None, max_length=2000)
    occurred_offset: int | None = Field(None, ge=-840, le=840)
    exhibit_ref: str = Field("", max_length=100)


class Link(Body):
    url: str = Field(max_length=2000)
    title: str | None = Field(None, max_length=300)
    note: str = Field("", max_length=20_000)
    force: bool = False


class Edit(Body):
    title: str | None = Field(None, min_length=1, max_length=300)
    description: str | None = Field(None, max_length=20_000)
    pinned: bool | None = None
    occurred_at: dt.datetime | None = None
    classification: Tlp | None = None
    written_by_subject: bool | None = None
    branding: Branding | None = None
    kind: Literal["IMAGE", "CHAT", "DUMP", "FILE"] | None = None
    provenance_class: Provenance | None = None
    authority: str | None = Field(None, max_length=500)
    source_url: str | None = Field(None, max_length=2000)
    occurred_offset: int | None = Field(None, ge=-840, le=840)
    exhibit_ref: str | None = Field(None, max_length=100)


class Move(Body):
    profile_id: UUID
    reason: str = Field(max_length=2000)


class Judgement(Body):
    state: Literal["LINKED", "RULED_OUT", "POSSIBLE"]
    relevance: Confidence | None = None
    reason: str = Field(max_length=2000)


class Seal(Body):
    days: int | None = Field(None, ge=1, le=36500)
    relevance: Confidence | None = None
    reason: str | None = Field(None, max_length=2000)
    accept_third_party_data: bool = False


class Retention(Body):
    until: dt.datetime
    reason: str = Field(max_length=2000)


class Purge(Body):
    ids: list[UUID] = Field(min_length=1, max_length=200)
    reason: str = Field(max_length=2000)


class Restore(Body):
    ids: list[UUID] = Field(min_length=1, max_length=200)


class Repair(Body):
    file: UploadFile


class Speaker(Body):
    key: str = Field(max_length=200)
    profile_id: UUID | None
    incidental: bool


class Again(Body):
    password: Password | None = None


class Source(Body):
    item_id: UUID | None


def _card(ctx, row: dict):
    return ok(views.item_cards(ctx.conn, [row], ctx.user)[0])


def _stored(user, item_id, work):
    """For what reads a stored file back. When the bytes no longer match, the request is refused and rolled back, and the
    mark is made in a transaction of its own."""
    try:
        with transaction() as conn:
            return work(conn)
    except crypto.Tampered as exc:
        with transaction() as conn:
            damaged = items.broken(conn, user, item_id)
        if not damaged:                 # deleted while it was being read
            raise Refused(410, store.DELETED) from exc
        raise conflict("The stored file no longer matches the hash taken when it arrived, so it was not opened. The profile's owner "
                       "and the administrators were told.") from exc


def _handed_out(file: BinaryIO, name: str) -> StreamingResponse:
    """An open file as a download. It has no name on disk any more, so no answer, cut short or refused, leaves it behind. Always
    the whole of it: part of a file has no hash anybody could check."""
    def parts() -> Iterator[bytes]:
        with file:
            while part := file.read(256 * 1024):
                yield part
    return StreamingResponse(parts(), media_type="application/octet-stream", headers=exports.attachment(name) | {
        "content-length": str(os.fstat(file.fileno()).st_size), "accept-ranges": "none"})


@router.get("/items")
def listing(ctx: Signed, page: Paged, state: State | None = None, kind: Kind | None = None, profile_id: UUID | None = None,
            q: Annotated[str | None, Query(max_length=500)] = None, mine: bool = False, expiring: bool = False,
            branding: Branding | Literal["any"] | None = None, added_from: Annotated[str | None, Query(max_length=40)] = None,
            added_to: Annotated[str | None, Query(max_length=40)] = None):
    return ok(items.listing(ctx.conn, ctx.user, page, state=state, kind=kind, profile_id=profile_id, q=q, mine=mine, expiring=expiring,
                            branding=branding, added_from=moment(added_from, end=False) if added_from else None,
                            added_to=moment(added_to, end=True) if added_to else None))


@router.post("/profiles/{id}/items/upload")
def upload(ctx: Signed, id: UUID, body: Annotated[Upload, Form()]):
    items.may_add(ctx.conn, ctx.user, id)
    received = store.receive(body.file.file, empty=body.allow_empty)
    try:
        row = items.add_file(ctx.conn, ctx.user, id, received, media_type=body.file.content_type or "", filename=body.file.filename,
                             **body.model_dump(exclude={"file", "allow_empty"}))
    finally:
        os.unlink(received.path)
    return _card(ctx, row)


@router.post("/profiles/{id}/items/text")
def text(ctx: Signed, id: UUID, body: Text):
    return _card(ctx, items.add_text(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/profiles/{id}/items/link")
def link(ctx: Signed, id: UUID, body: Link):
    return _card(ctx, items.add_link(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/items/trash")
def trash(ctx: Signed, body: Purge):
    """Deleting: out of sight at once, restorable until it is purged."""
    return ok(items.trash(ctx.conn, ctx.user, body.ids, body.reason))


@router.get("/items/trash")
def trash_list(ctx: Signed, page: Paged, profile_id: UUID | None = None):
    return ok(items.trash_list(ctx.conn, ctx.user, page, profile_id=profile_id))


@router.post("/items/restore")
def restore(ctx: Signed, body: Restore):
    return ok(items.restore(ctx.conn, ctx.user, body.ids))


@router.post("/items/purge")
def purge(ctx: Fresh, body: Purge):
    """Purge now, from the trash. Who may is decided in `items.may_purge_now`."""
    return ok(items.purge(ctx.conn, ctx.user, body.ids, body.reason))


@router.get("/evidence/check")
def last_check(ctx: Signed):
    return ok(items.last_check(ctx.conn, ctx.user))


@router.post("/evidence/check")
def check_everything(ctx: Fresh):
    return ok(items.ask_verify_all(ctx.conn, ctx.user), 202)


@router.get("/evidence/keys")
def key_list(ctx: Signed):
    access.need_admin(ctx.user)
    return ok(keys.listing(ctx.conn))


@router.get("/profiles/{id}/disclosure.{fmt}")
def disclosure(ctx: Signed, id: UUID, fmt: Literal["csv", "pdf"]):
    body, name, media = custody.schedule(ctx.conn, ctx.user, id, fmt)
    return Response(body, media_type=media, headers=exports.attachment(name))


@router.post("/versions/{id}/seal-cited")
def seal_cited(user: Who, id: UUID):
    return ok(items.seal_cited(user, id))


@router.get("/items/{id}")
def detail(ctx: Signed, id: UUID):
    return ok(items.detail(ctx.conn, ctx.user, id))


@router.patch("/items/{id}")
def edit(ctx: Signed, id: UUID, body: Edit):
    return ok(items.edit(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True)))


@router.get("/items/{id}/custody")
def custody_page(ctx: Signed, page: Paged, id: UUID):
    return ok(custody.page(ctx.conn, ctx.user, items.open_item(ctx.conn, ctx.user, id), limit=page.limit, offset=page.offset))


@router.get("/items/{id}/custody.{fmt}")
def custody_record(ctx: Signed, id: UUID, fmt: Literal["csv", "pdf"]):
    body, name, media = custody.record(ctx.conn, ctx.user, items.open_item(ctx.conn, ctx.user, id), fmt)
    return Response(body, media_type=media, headers=exports.attachment(name))


@router.post("/items/{id}/repair")
def repair(ctx: Fresh, id: UUID, body: Annotated[Repair, Form()]):
    received = store.receive(body.file.file, empty=True)
    try:
        return ok(items.repair(ctx.conn, ctx.user, id, received))
    finally:
        os.unlink(received.path)


@router.get("/items/{id}/processing")
def processing(ctx: Signed, id: UUID):
    return ok(items.processing(ctx.conn, ctx.user, id))


@router.post("/items/{id}/move")
def move(ctx: Signed, id: UUID, body: Move):
    return ok(items.move(ctx.conn, ctx.user, id, body.profile_id, body.reason))


@router.post("/items/{id}/state")
def state(ctx: Signed, id: UUID, body: Judgement):
    return ok(items.set_state(ctx.conn, ctx.user, id, body.state, reason=body.reason, relevance=body.relevance))


@router.post("/items/{id}/seal")
def seal(user: Who, id: UUID, body: Seal):
    return ok(_stored(user, id, lambda conn: items.seal(conn, user, id, **body.model_dump())))


@router.post("/items/{id}/retention")
def retention(ctx: Signed, id: UUID, body: Retention):
    return ok(items.set_retention(ctx.conn, ctx.user, id, body.until, body.reason))


@router.post("/items/{id}/verify")
def verify(ctx: Signed, id: UUID):
    return ok({"matches": items.verify(ctx.conn, ctx.user, items.open_item(ctx.conn, ctx.user, id))})


@router.get("/items/{id}/image")
def image(user: Who, id: UUID):
    return Response(_stored(user, id, lambda conn: items.image(conn, user, id)), media_type="image/webp")


@router.get("/items/{id}/download")
def download(user: Who, id: UUID):
    return _handed_out(*_stored(user, id, lambda conn: items.original(conn, user, id)))


@router.get("/items/{id}/messages")
def messages(ctx: Signed, page: Paged, id: UUID, speaker: Annotated[str | None, Query(max_length=200)] = None,
             q: Annotated[str | None, Query(max_length=500)] = None):
    return ok(items.messages(ctx.conn, ctx.user, id, page, speaker=speaker, q=q))


@router.put("/items/{id}/speakers")
def speaker(ctx: Signed, id: UUID, body: Speaker):
    return ok(items.set_speaker(ctx.conn, ctx.user, id, **body.model_dump()))


@router.post("/items/{id}/search-again")
def search_again(ctx: Signed, id: UUID, body: Again | None = None):
    return ok(items.search_again(ctx.conn, ctx.user, id, body.password if body else None), 202)


@router.post("/items/{id}/same-source-as")
def same_source_as(ctx: Signed, id: UUID, body: Source):
    return ok(items.same_source_as(ctx.conn, ctx.user, id, body.item_id))
