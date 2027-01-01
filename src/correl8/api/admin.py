"""Vocabulary, people, alerts, accounts, the ledger and the settings page."""
from __future__ import annotations

import datetime as dt
import io
from contextlib import suppress
from uuid import UUID

import segno
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from pydantic import ConfigDict, Field
from starlette.background import BackgroundTask

from correl8 import (
    __version__,
    access,
    accounts,
    alerts,
    audit,
    capture,
    exports,
    handover,
    identifiers,
    ledger,
    policy,
    profiles,
    signing,
    store,
    upkeep,
    views,
    vocab,
)
from correl8.api.core import Body, Fresh, FreshWho, Paged, Signed, Who, done, moment, ok
from correl8.config import settings
from correl8.db import Conn, all_rows, transaction, value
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


@router.post("/users/{id}/unlock")
def unlock_user(ctx: Fresh, id: UUID):
    """End a sign-in lock, for a colleague who was locked out by their own or somebody else's wrong tries."""
    access.need_admin(ctx.user)
    accounts.unlock(ctx.conn, ctx.user, user_id=id)
    return ok(_row(ctx.conn, id))


# -- profiles whose owner has left ----------------------------------------------------------------------------

class TakeOver(Body):
    reason: str = Field(min_length=1, max_length=2000)
    owner_id: UUID | None = None


# Named before "/profiles/{id}" is reached, in a router that comes first.
@router.get("/profiles/ownerless")
def ownerless(ctx: Signed):
    return ok(audit.ownerless(ctx.conn, ctx.user))


@router.post("/profiles/{id}/owner")
def take_over(ctx: Fresh, id: UUID, body: TakeOver):
    return ok(audit.take_over(ctx.conn, ctx.user, id, body.reason, body.owner_id))


# -- the ledger -----------------------------------------------------------------------------------------------

_FILTERS = ("action", "view", "actor", "profile_id", "object_id", "address", "session", "from", "to")


def _asked(request: Request, conn: Conn, user, *, more: tuple = ()) -> tuple[str, dict, dict]:
    """The condition, its parameters and the filters in words, from the query. A name this does not know is refused: a
    mistyped filter that quietly returned everything would be read as an answer."""
    q = request.query_params
    unknown = sorted(set(q.keys()) - set(_FILTERS) - set(more))
    if unknown:
        raise invalid(f"This list has no filter called {', '.join(unknown)[:200]}.", [f"It takes: {', '.join(_FILTERS)}."])
    if any(len(v) > 300 for v in q.values()) or len(q.getlist("action")) > 200:
        raise invalid("One of those filters is too long.")

    def uuid_of(name: str) -> UUID | None:
        try:
            return UUID(q[name]) if q.get(name) else None
        except ValueError:
            raise invalid(f"{name} must be an id.") from None

    start, end = q.get("from"), q.get("to")
    clause, p = audit.where(conn, user, actions=[a for a in q.getlist("action") if a], view=q.get("view") or None, actor=q.get("actor") or None,
                            profile_id=uuid_of("profile_id"), object_id=uuid_of("object_id"), address=q.get("address") or None,
                            session=q.get("session") or None, start=moment(start, end=False) if start else None,
                            end=moment(end, end=True) if end else None, end_whole_day=bool(end) and len(end) == 10)
    said = {k: (q.getlist(k) if k == "action" else q[k]) for k in _FILTERS if q.get(k)}
    return clause, p, said


@router.get("/ledger")
def ledger_list(ctx: Signed, request: Request, page: Paged):
    """For a master administrator every row whole. For other auditors each row as far as their clearance goes."""
    access.need_auditor(ctx.user)
    clause, p, _ = _asked(request, ctx.conn, ctx.user, more=("limit", "offset"))
    p |= {"limit": page.limit, "offset": page.offset}
    total = value(ctx.conn, f"SELECT count(*) FROM ledger WHERE {clause}", p)
    rows = all_rows(ctx.conn, f"SELECT * FROM ledger WHERE {clause} ORDER BY seq DESC LIMIT %(limit)s OFFSET %(offset)s", p)
    shown = audit.whole(ctx.conn, rows) if ctx.user.master else profiles.ledger_words(ctx.conn, ctx.user, rows)
    return ok({"total": total, "rows": shown})


@router.get("/ledger/state")
def ledger_state(ctx: Signed):
    access.need_auditor(ctx.user)
    return ok(audit.state(ctx.conn))


@router.post("/ledger/verify")
def verify_ledger(ctx: Signed):
    access.need_auditor(ctx.user)
    try:
        v = ledger.verify(ctx.conn)
    except store.Away:
        raise Refused(503, "The storage server did not answer, so the ledger could not be compared with its anchors. "
                           "Check that it is running, then try again.") from None
    audit.failed_check(ctx.conn, v)
    ledger.record(ctx.conn, ctx.user, "LEDGER_VERIFIED", **v.summary())
    return ok(v.public() | {"checked_at": dt.datetime.now(dt.UTC)})


@router.post("/ledger/anchor")
def anchor_ledger(user: Who):
    """Copy the head of the chain to locked storage now. In transactions of its own: what is anchored must be committed."""
    access.need_admin(user)
    try:
        seq = ledger.protect(force=True)
    except store.Away:
        raise Refused(503, "The storage server did not answer, so nothing was anchored. Check that it is running, then try again.") from None
    with transaction() as conn:
        if seq:
            ledger.record(conn, user, "LEDGER_ANCHORED", row=seq)
        return ok(audit.state(conn) | {"anchored": seq})


@router.get("/ledger/export")
def export_ledger(user: FreshWho, request: Request):
    """The rows these filters choose, or all of them, as a signed ZIP. The master administrator's, with a fresh code."""
    access.need_master(user)
    with transaction() as conn:
        clause, p, said = _asked(request, conn, user)
        made = handover.export(conn, user, clause, p, said)
    try:
        ledger.protect(force=True)     # the row that says what left is under a locked copy before the file is
    except Exception:  # noqa: BLE001 - the worker anchors it at its next turn
        pass
    return FileResponse(made["path"], media_type="application/zip", background=BackgroundTask(handover.discard, made["path"]),
                        headers=exports.attachment(made["filename"]) | {"x-correl8-sha256": made["sha256"]})


@router.get("/ledger/exports")
def ledger_exports(ctx: Signed, page: Paged):
    access.need_master(ctx.user)
    return ok(handover.listing(ctx.conn, page.limit, page.offset))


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
    if user.is_admin:
        with suppress(signing.Locked):      # Health says so on the same page
            signing.current(conn)           # made on first use, and an administrator opening Settings is one
    row = policy.current(conn)
    sessions = all_rows(conn, """SELECT s.id, s.created_at, s.last_seen_at, s.id = %s AS current,
                                        (SELECT l.detail->>'address' FROM ledger l WHERE l.actor_id = s.user_id AND l.action = 'SIGNED_IN'
                                            AND l.detail->>'session' = s.id::text ORDER BY l.seq DESC LIMIT 1) AS address
                                   FROM session s
                                  WHERE s.user_id = %s AND s.revoked_at IS NULL AND s.expires_at > now() AND s.last_seen_at > now() - %s
                                  ORDER BY s.last_seen_at DESC""", (user.session_id, user.id, accounts.IDLE))
    return {"policy": {"version": row["version"], "activated_at": row["activated_at"], "text": upkeep.policy_text(conn, row)},
            "declarations": _declarations(conn),
            "health": upkeep.health(conn) if user.is_admin else [],    # how the system is put together is the admin's
            "calibrations": style.calibrations(conn),
            # Every key that ever signed a pack or an export, the one in use first. Anybody may check a file they were given.
            "signing_keys": [k.shown() for k in signing.every(conn)],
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
