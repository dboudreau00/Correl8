"""Gates, versions, reviews, and the files made from them."""
from __future__ import annotations

import os
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import Field

from correl8 import access, crypto, custom_report, exports, gates, reports, versions
from correl8.api.core import Body, Fresh, Paged, Signed, Who, done, ok
from correl8.db import transaction
from correl8.errors import conflict
from correl8.vocab import LABELS

router = APIRouter()
Standard = Literal["WORKING", "ONE_PAGE", "ACTOR", "ATTRIBUTION", "STIX", "EVIDENCE_PACK"]
Part = Literal[tuple(custom_report.PARTS)]


class Override(Body):
    gate: str = Field(max_length=40)
    reason: str = Field(max_length=2000)


class Submission(Body):
    purpose: Literal["ACTOR", "ATTRIBUTION"]
    include_identity: bool = False
    overrides: list[Override] = Field(default=[], max_length=20)
    request_review: bool = False


class Review(Body):
    decision: Literal["APPROVED", "RETURNED"]
    note: str = Field("", max_length=5000)


class Order(Body):
    type: Standard
    include: list[Literal["BEHAVIOUR", "IDEOLOGY"]] = Field(default=[], max_length=2)
    include_reason: str | None = Field(None, max_length=2000)


class ChatRange(Body):
    from_seq: int | None = Field(None, ge=0, le=2**31 - 1)
    to_seq: int | None = Field(None, ge=0, le=2**31 - 1)
    speakers: list[Annotated[str, Field(max_length=200)]] | None = Field(None, max_length=5000)
    show_incidental: bool = False


class Appendix(Body):
    item_id: UUID
    note: str = Field("", max_length=4000)
    chat: ChatRange | None = None


class Custom(Body):
    title: str = Field(max_length=1000)
    recipient: str = Field("", max_length=200)
    introduction: str = Field("", max_length=10_000)
    parts: list[Part] = Field(default=[], max_length=40)
    reason: str | None = Field(None, max_length=2000)
    appendices: list[Appendix] = Field(default=[], max_length=500)


class NewTemplate(Body):
    name: str = Field(max_length=200)
    parts: list[Part] = Field(default=[], max_length=40)
    recipient: str = Field("", max_length=200)
    introduction: str = Field("", max_length=10_000)
    appendix_kinds: list[Literal[(*LABELS["item_kind"], "BRANDING")]] = Field(default=[], max_length=20)
    shared: bool = False
    share_words: bool = False


@router.get("/profiles/{id}/gates")
def missing(ctx: Signed, id: UUID, purpose: Literal["ACTOR", "ATTRIBUTION", "STIX", "WORKING"] = "ACTOR", include_identity: bool = False):
    p = access.open_profile(ctx.conn, ctx.user, id)
    if include_identity:
        access.need_section(ctx.user, "IDENTITY")
    return ok(gates.evaluate(ctx.conn, p["id"], purpose, user=ctx.user, include_identity=include_identity))


@router.post("/profiles/{id}/versions")
def submit(user: Who, id: UUID, body: Submission):
    with gates.remembering(user) as conn:
        made = versions.submit(conn, user, id, purpose=body.purpose, include_identity=body.include_identity,
                               overrides=[o.model_dump() for o in body.overrides], request_review=body.request_review)
    return ok(made)


@router.get("/versions/{id}")
def version(ctx: Signed, id: UUID):
    return ok(versions.detail(ctx.conn, ctx.user, id))


@router.post("/versions/{id}/review")
def review(ctx: Fresh, id: UUID, body: Review):
    return ok(versions.review(ctx.conn, ctx.user, id, decision=body.decision, note=body.note))


@router.post("/versions/{id}/reports")
def make(user: Who, id: UUID, body: Order):
    with gates.remembering(user) as conn:
        made = reports.make(conn, user, id, type_=body.type, include=body.include, include_reason=body.include_reason or "")
    return ok(made)


@router.get("/versions/{id}/report-options")
def report_options(ctx: Signed, id: UUID):
    return ok(custom_report.options(ctx.conn, ctx.user, id))


@router.post("/versions/{id}/reports/custom")
def make_custom(user: Who, id: UUID, body: Custom):
    with gates.remembering(user) as conn:
        made = custom_report.make(conn, user, id, **body.model_dump())
    return ok(made)


@router.post("/profiles/{id}/versions/working")
def working_version(ctx: Signed, id: UUID):
    return ok(versions.freeze_working(ctx.conn, ctx.user, id))


@router.get("/report-templates")
def templates(ctx: Signed):
    return ok(custom_report.templates(ctx.conn, ctx.user))


@router.post("/report-templates")
def save_template(ctx: Signed, body: NewTemplate):
    return ok(custom_report.save_template(ctx.conn, ctx.user, **body.model_dump()))


@router.delete("/report-templates/{id}")
def remove_template(ctx: Signed, id: UUID):
    custom_report.remove_template(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/reports/working")
def working(ctx: Signed, id: UUID):
    return ok(reports.make_working(ctx.conn, ctx.user, id))


@router.get("/reports")
def listing(ctx: Signed, page: Paged, profile_id: UUID | None = None, type: Standard | Literal["CUSTOM"] | None = None, superseded: bool | None = None,
            q: Annotated[str | None, Query(max_length=200)] = None):
    return ok(reports.listing(ctx.conn, ctx.user, profile_id=profile_id, type_=type, superseded=superseded, q=q,
                              limit=page.limit, offset=page.offset))


@router.get("/reports/{id}/download")
def download(user: Who, id: UUID):
    try:
        with transaction() as conn:
            path, name, media = reports.download(conn, user, id)
    except crypto.Tampered as exc:
        with transaction() as conn:
            reports.damaged(conn, user, id)
        raise conflict("The stored report no longer matches the hash taken when it was made, so it was not handed out. "
                       "Administrators were told.") from exc
    headers = exports.attachment(name) | {"content-length": str(os.path.getsize(path))}
    file = open(path, "rb")  # noqa: SIM115 - closed by _pieces
    os.unlink(path)         # before the first byte is sent, so that an answer cut short leaves nothing behind
    return StreamingResponse(_pieces(file), media_type=media, headers=headers)


def _pieces(file):
    with file:
        while piece := file.read(1024 * 1024):
            yield piece
