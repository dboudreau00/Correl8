"""Vocabulary, people, alerts, accounts, the ledger and the settings page."""
from __future__ import annotations

import datetime as dt
import io
from typing import Annotated
from uuid import UUID

import segno
from fastapi import APIRouter, Query
from pydantic import ConfigDict, Field

from correl8 import (
    __version__,
    access,
    accounts,
    alerts,
    capture,
    identifiers,
    ledger,
    policy,
    profiles,
    store,
    upkeep,
    views,
    vocab,
)
from correl8.api.core import Body, Fresh, Paged, Signed, done, moment, ok
from correl8.config import settings
from correl8.db import Conn, all_rows, value
from correl8.errors import Refused, invalid

router = APIRouter()

_HIDDEN_ALERT = "Something needs attention on a profile you cannot open. Ask its owner or an administrator."


# -- vocabulary and people ------------------------------------------------------------------------------------

@router.get("/meta")
def meta(ctx: Signed):
    content = policy.current(ctx.conn)["content"]
    return ok({
        "version": __version__,
        "labels": vocab.LABELS | {"action": vocab.ACTIONS},
        "identifier_types": [{"key": k, "label": identifiers.TYPES[k].display_name, "strong": identifiers.TYPES[k].is_strong}
                             for k in identifiers.OFFERED if k in identifiers.TYPES],
        "relationship_types": [{k: r[k] for k in ("key", "label", "inverse", "sign", "from", "to")}
                               for r in vocab.RELATIONSHIPS.values()],
        "behaviour_dimensions": [{"key": k, "label": label, "examples": examples}
                                 for k, (label, examples) in vocab.DIMENSIONS.items()],
        "motivations": [{"key": k, "label": label} for k, label in vocab.MOTIVATIONS.items()],
        "policy": {"version": content["version"],
                   **{k: content["retention"][k] for k in ("possible_days", "sealed_days", "report_days", "stale_claim_days")},
                   **{k: content["style"][k] for k in ("minimum_words", "sufficient_words")}},
        "max_upload_bytes": settings().max_upload_bytes,
        "files_accepted": value(ctx.conn, """SELECT count(DISTINCT key) FROM declaration
                                             WHERE key IN ('PROHIBITED_CONTENT_POLICY', 'RESPONSIBLE_PERSON')""") == 2,
        "link_capture": capture.enabled(),
        "source_url": settings().source_url})


@router.get("/people")
def people(ctx: Signed):
    return ok(all_rows(ctx.conn, "SELECT id, name FROM app_user WHERE is_active ORDER BY lower(name), id"))


# -- alerts ---------------------------------------------------------------------------------------------------

@router.get("/alerts")
def list_alerts(ctx: Signed, page: Paged):
    p = {"uid": ctx.user.id, "limit": page.limit, "offset": page.offset}
    total = value(ctx.conn, "SELECT count(*) FROM alert WHERE user_id = %(uid)s", p)
    rows = all_rows(ctx.conn, """SELECT * FROM alert WHERE user_id = %(uid)s
                                  ORDER BY created_at DESC, id LIMIT %(limit)s OFFSET %(offset)s""", p)
    known = views.refs(ctx.conn, ctx.user, [r["profile_id"] for r in rows])
    # A message can quote a claim. These two kinds end their dedupe key with the claim's id.
    about = {r["id"]: r["dedupe"].rsplit(":", 1)[-1] for r in rows if r["kind"] in ("CLAIM_LOWERED", "SECOND_REVIEW")}
    hidden = profiles.hidden_claims(ctx.conn, ctx.user, about.values())

    seen = alerts.items_open(ctx.conn, ctx.user, [r["item_id"] for r in rows])

    def words(r: dict) -> dict:
        """message, other and item_id, as they are for this reader now."""
        if r["profile_id"] and r["profile_id"] not in known:
            return {"message": _HIDDEN_ALERT, "other": None, "item_id": None}
        if about.get(r["id"]) in hidden:
            return {"message": "A claim you cannot open on this profile needs attention.", "other": None, "item_id": None}
        if r["kind"] == "SHARED_IDENTIFIER":
            return alerts.shared_words(ctx.conn, ctx.user, r)
        if r["kind"] == "SHARED_BRANDING":
            return alerts.branding_words(ctx.conn, ctx.user, r)
        message = r["message"]
        if r["kind"] in ("REOPENED", "REPORT_SUPERSEDED") and "“" in message:      # from before they stopped quoting the claim
            message = "The profile was reopened because a claim in a finished version changed. Earlier reports are marked superseded."
        return {"message": message, "other": None, "item_id": r["item_id"] if r["item_id"] in seen else None}

    return ok({"total": total, "rows": [
        {"id": r["id"], "kind": r["kind"], **words(r), "profile": known.get(r["profile_id"]),
         "at": r["created_at"], "read": r["read_at"] is not None} for r in rows]})


class Read(Body):
    ids: list[UUID] | None = Field(default=None, max_length=1000)
    all: bool = False


@router.post("/alerts/read")
def read_alerts(ctx: Signed, body: Read):
    if not body.all and body.ids is None:
        raise invalid("Say which alerts to mark as read, or ask for all of them.")
    ctx.conn.execute("""UPDATE alert SET read_at = now() WHERE user_id = %(uid)s AND read_at IS NULL
                          AND (%(all)s OR id = ANY(%(ids)s::uuid[]))""",
                     {"uid": ctx.user.id, "all": body.all, "ids": body.ids or []})
    return done()


# -- accounts -------------------------------------------------------------------------------------------------

class NewUser(Body):
    name: str = Field(max_length=200)
    email: str = Field(max_length=320)
    role: str = Field(max_length=20)
    clearance: str = Field(max_length=20)
    sections: list[str] = Field(default_factory=list, max_length=3)


class UserChange(Body):
    role: str | None = Field(default=None, max_length=20)
    clearance: str | None = Field(default=None, max_length=20)
    sections: list[str] | None = Field(default=None, max_length=3)
    is_active: bool | None = None


def qr_svg(text: str) -> str:
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="svg", scale=4, xmldecl=False, svgclass=None, lineclass=None,
                                     dark="#000", light="#fff", nl=False)
    return out.getvalue().decode()


def _credentials(made: dict) -> dict:
    return {**made, "qr_svg": qr_svg(made["otpauth"])}


def _row(conn: Conn, user_id) -> dict:
    return next(r for r in accounts.listing(conn) if r["id"] == user_id)


@router.get("/users")
def users(ctx: Signed):
    access.need_admin(ctx.user)
    return ok(accounts.listing(ctx.conn))


@router.post("/users")
def add_user(ctx: Fresh, body: NewUser):
    access.need_admin(ctx.user)
    return ok(_credentials(accounts.create(ctx.conn, ctx.user, email=body.email, name=body.name, role=body.role,
                                           clearance=body.clearance, sections=body.sections)))


@router.patch("/users/{id}")
def change_user(ctx: Fresh, id: UUID, body: UserChange):
    access.need_admin(ctx.user)
    accounts.update(ctx.conn, ctx.user, id, **body.model_dump())
    return ok(_row(ctx.conn, id))


@router.post("/users/{id}/reset")
def reset_user(ctx: Fresh, id: UUID):
    access.need_admin(ctx.user)
    return ok(_credentials(accounts.reset(ctx.conn, ctx.user, id)))


# -- the ledger -----------------------------------------------------------------------------------------------

def _need_auditor(user) -> None:
    if user.role not in ("ADMIN", "REVIEWER"):
        raise Refused(403, "Only an administrator or a reviewer can read the whole ledger.")


@router.get("/ledger")
def ledger_list(ctx: Signed, page: Paged, action: Annotated[str | None, Query(max_length=60)] = None,
                actor: Annotated[str | None, Query(max_length=200)] = None, profile_id: UUID | None = None,
                start: Annotated[str | None, Query(alias="from", max_length=40)] = None,
                end: Annotated[str | None, Query(alias="to", max_length=40)] = None):
    _need_auditor(ctx.user)
    where, p = ["true"], {"limit": page.limit, "offset": page.offset}
    if profile_id:
        access.open_profile(ctx.conn, ctx.user, profile_id)
        where.append("profile_id = %(profile)s")
        p["profile"] = profile_id
    if action:
        where.append("action = %(action)s")
        p["action"] = action
    if actor:                                     # an id from /people, or part of a name
        try:
            p["actor"] = UUID(actor)
            where.append("actor_id = %(actor)s")
        except ValueError:
            p["actor"] = actor
            where.append("strpos(lower(actor_name), lower(%(actor)s)) > 0")
    if start:
        where.append("at >= %(start)s")
        p["start"] = moment(start, end=False)
    if end:
        where.append("at < %(end)s" if len(end) == 10 else "at <= %(end)s")
        p["end"] = moment(end, end=True)
    clause = " AND ".join(where)
    total = value(ctx.conn, f"SELECT count(*) FROM ledger WHERE {clause}", p)
    rows = all_rows(ctx.conn, f"SELECT * FROM ledger WHERE {clause} ORDER BY seq DESC LIMIT %(limit)s OFFSET %(offset)s", p)
    return ok({"total": total, "rows": profiles.ledger_words(ctx.conn, ctx.user, rows)})


@router.post("/ledger/verify")
def verify_ledger(ctx: Signed):
    _need_auditor(ctx.user)
    try:
        v = ledger.verify(ctx.conn)
    except store.Away:
        raise Refused(503, "The storage server did not answer, so the ledger could not be compared with its anchors. "
                           "Check that it is running, then try again.") from None
    ledger.record(ctx.conn, ctx.user, "LEDGER_VERIFIED", intact=v.intact, rows=v.rows, anchors=v.anchors,
                  problems=len(v.problems))
    return ok({"rows": v.rows, "anchors": v.anchors, "intact": v.intact, "problems": v.problems,
               "checked_at": dt.datetime.now(dt.UTC)})


# -- settings -------------------------------------------------------------------------------------------------

def _declarations(conn: Conn) -> list[dict]:
    latest = {r["key"]: r for r in all_rows(conn, """SELECT DISTINCT ON (d.key) d.*, u.name FROM declaration d
                                                       JOIN app_user u ON u.id = d.declared_by
                                                      ORDER BY d.key, d.declared_at DESC""")}
    out = []
    for key, help_ in upkeep.DECLARATIONS.items():
        r = latest.get(key)
        out.append({"key": key, "label": vocab.LABELS["declaration"][key], "help": help_, "value": r and r["value"],
                    "by": views.person(r["declared_by"], r["name"]) if r else None, "at": r and r["declared_at"]})
    return out


def _settings(conn: Conn, user) -> dict:
    from correl8 import style
    row = policy.current(conn)
    sessions = all_rows(conn, """SELECT id, created_at, last_seen_at, id = %s AS current FROM session
                                  WHERE user_id = %s AND revoked_at IS NULL AND expires_at > now() AND last_seen_at > now() - %s
                                  ORDER BY last_seen_at DESC""", (user.session_id, user.id, accounts.IDLE))
    return {"policy": {"version": row["version"], "activated_at": row["activated_at"], "text": upkeep.policy_text(conn, row)},
            "declarations": _declarations(conn),
            "health": upkeep.health(conn) if user.is_admin else [],    # how the system is put together is the admin's
            "calibrations": style.calibrations(conn),
            "sessions": sessions}


@router.get("/settings")
def get_settings(ctx: Signed):
    return ok(_settings(ctx.conn, ctx.user))


class PolicyText(Body):
    # Kept byte for byte: the edition is identified by the hash of its words.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    text: str = Field(min_length=1, max_length=100_000)


class Declaration(Body):
    key: str = Field(max_length=40)
    value: str = Field(max_length=2000)
    replaces: dt.datetime | None = None


@router.post("/settings/policy")
def set_policy(ctx: Fresh, body: PolicyText):
    access.need_admin(ctx.user)
    upkeep.load_policy(ctx.conn, body.text, ctx.user)
    return ok(_settings(ctx.conn, ctx.user))


@router.post("/settings/declarations")
def declare(ctx: Fresh, body: Declaration):
    upkeep.declare(ctx.conn, ctx.user, body.key, body.value, replaces=body.replaces)
    return ok(_settings(ctx.conn, ctx.user))
