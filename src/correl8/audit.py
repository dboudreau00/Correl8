"""The audit log as people use it: what is recorded beyond what each module writes itself, what a reader of the log is
shown, what the administrators are told without reading it, and the master administrator's own steps.

`ledger.py` is the chain. This is what sits around it: refusals, reads that no module records, the limits that keep the
log from being flooded, the rows as the Activity page shows them, and the alerts drawn from new rows.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import json
import logging
import re
import uuid
from functools import lru_cache
from urllib.parse import urlsplit

from correl8 import access, accounts, alerts, ledger, partners, security, views
from correl8.accounts import User
from correl8.db import Conn, all_rows, one, transaction, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.vocab import ACTIONS

log = logging.getLogger("correl8.audit")
TEN, MINUTE = dt.timedelta(minutes=10), dt.timedelta(minutes=1)
#: Refusal rows one signed-in person, and one address without a session, can cause in a minute. Past it one row says so.
MOST_REFUSALS, MOST_ANONYMOUS = 60, 30
#: In ten minutes by one person: what makes an alert.
MANY_EXPORTS, MANY_DELETIONS, MANY_REFUSALS = 30, 10, 10
#: Rows with no actor of ours: somebody who is not signed in.
ANONYMOUS = ledger.Actor(None, "not signed in")

#: Ready-made views of the Activity page: each is a set of actions. The portal sends the key.
VIEWS: dict[str, tuple[str, ...]] = {
    "signins": ("SIGNED_IN", "SIGNED_OUT", "SIGN_IN_FAILED", "CONFIRM_FAILED", "CONFIRMED_AGAIN", "SESSION_ENDED", "PASSWORD_CHANGED",
                "RECOVERY_CODES_ISSUED", "ACCOUNT_UNLOCKED"),
    "exports": ("ITEM_DOWNLOADED", "REPORT_DOWNLOADED", "REPORT_MADE", "PROFILE_EXPORTED", "PROFILES_EXPORTED", "LEDGER_EXPORTED",
                "CUSTODY_EXPORTED", "DISCLOSURE_SCHEDULE_EXPORTED", "SHARE_RELEASED"),
    "deletions": ("ITEM_TRASHED", "ITEM_RESTORED", "ITEM_PURGED", "ITEM_RULED_OUT", "DUMP_ORIGINAL_DELETED", "EVENT_REMOVED",
                  "CLAIM_WITHDRAWN", "NOTE_REMOVED", "ALIAS_REMOVED", "ACCOUNT_REMOVED", "RELATIONSHIP_REMOVED"),
    "accounts": ("ACCOUNT_CREATED", "ACCOUNT_CHANGED", "ACCOUNT_RESET", "ACCOUNT_UNLOCKED", "MASTER_GRANTED", "MASTER_REMOVED",
                 "ACCESS_CHANGED", "OWNER_TAKEN", "POLICY_LOADED", "DECLARATION_MADE", "KEYS_ROTATED", "SIGNING_KEY_MADE", "SHARING_ALLOWED", "SHARING_STOPPED"),
    "partners": ("SHARING_ALLOWED", "SHARING_STOPPED", "INSTALLATION_NAMED", "PARTNER_INVITED", "PARTNER_JOINED", "PARTNER_CONFIRMED", "PARTNER_SAME_FIRM", "PARTNER_CHANGED", "PARTNER_SCOPE",
                 "PARTNER_PAUSED", "PARTNER_RESUMED", "PARTNER_RENEWED", "PARTNER_ENDED", "PARTNER_KEY_OFFERED", "SHARE_DRAFTED", "SHARE_CHANGED",
                 "SHARE_RELEASED", "SHARE_DELIVERED", "SHARE_NUMBER_MOVED", "SHARE_RECEIVED", "SHARE_OPENED", "SHARE_PLACED", "SHARE_TAKEN", "SHARE_DENIED", "SHARE_KEPT",
                 "SHARE_UNDECIDED", "SHARE_WITHDRAWN", "SHARE_CLOSED", "SHARE_REOPENED"),
    "refusals": ("ITEM_DELETE_REFUSED", "ACCESS_REFUSED", "SIGN_IN_FAILED", "CONFIRM_FAILED", "LINK_CAPTURE_REFUSED"),
    "integrity": ("LEDGER_VERIFIED", "LEDGER_ANCHORED", "LEDGER_EXPORTED", "LEDGER_READ", "ITEM_VERIFIED", "ITEM_INTEGRITY_FAILED",
                  "REPORT_VERIFIED", "REPORT_DAMAGED"),
}
_TAKEN_OUT = ("ITEM_DOWNLOADED", "REPORT_DOWNLOADED", "PROFILE_EXPORTED", "PROFILES_EXPORTED", "LEDGER_EXPORTED", "CUSTODY_EXPORTED",
              "DISCLOSURE_SCHEDULE_EXPORTED", "SHARE_RELEASED")
_DESTROYED = ("ITEM_TRASHED", "ITEM_PURGED", "ITEM_RULED_OUT")


# -- limits ---------------------------------------------------------------------------------------------------

def _key(*parts) -> bytes:
    return hashlib.sha256("\x1f".join("" if p is None else str(p) for p in parts).encode("utf-8", "replace")).digest()


def first_in(conn: Conn, window: dt.timedelta, *parts) -> bool:
    """True once in `window` for these parts. Ask before the first ledger row of a transaction: it holds a row of its own."""
    return value(conn, """INSERT INTO audit_mark AS m (key) VALUES (%s) ON CONFLICT (key) DO UPDATE SET at = now(), n = 1
                           WHERE m.at NOT BETWEEN now() - %s AND clock_timestamp() RETURNING 1""", (_key(*parts), window)) is not None


def count_in(conn: Conn, window: dt.timedelta, *parts) -> int:
    """How many times these parts came up in the window that is running, this time included."""
    return value(conn, """INSERT INTO audit_mark AS m (key) VALUES (%(k)s) ON CONFLICT (key) DO UPDATE
                             SET n = CASE WHEN m.at NOT BETWEEN now() - %(w)s AND clock_timestamp() THEN 1 ELSE m.n + 1 END,
                                 at = CASE WHEN m.at NOT BETWEEN now() - %(w)s AND clock_timestamp() THEN now() ELSE m.at END
                          RETURNING n""", {"k": _key(*parts), "w": window})


# -- refusals -------------------------------------------------------------------------------------------------

#: Answers that are a refusal worth a row. A form to correct (400), a busy moment (429) and storage being away (503) are not.
_REFUSALS = (401, 403, 404, 409)
#: Steps of an ordinary visit, and what is already recorded under a name of its own.
_ROUTINE = ("confirm", "password_change", "bad_code", "too_many")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_SINGULAR = {"profiles": "profile", "items": "item", "users": "user", "reports": "report", "claims": "claim", "versions": "version",
             "events": "event", "relationships": "relationship", "hypotheses": "hypothesis", "imports": "import", "accounts": "account",
             "aliases": "alias", "merges": "merge", "notes": "note", "tasks": "task", "views": "view", "indicators": "indicator",
             "motivations": "motivation", "sessions": "session", "alerts": "alert", "partners": "partner", "sharing": "share_thread"}
PREFIX = "/api/v1"


def route_of(path: str, template: str | None = None) -> str:
    """The route as the contract names it, never the path as it was typed: a path can be typed by anybody, and what is
    typed does not belong in the log."""
    return template.removeprefix(PREFIX) if template else "(no such route)"


@lru_cache
def _templates() -> list[tuple[re.Pattern, frozenset, str]]:
    import importlib

    from correl8.api import ROUTERS
    out = []
    for name in ROUTERS:
        for route in importlib.import_module(f"correl8.api.{name}").router.routes:
            path = getattr(route, "path", None)
            if path:
                shape = "".join("[^/]+" if part.startswith("{") else re.escape(part) for part in re.split(r"(\{[^}]*\})", path))
                out.append((re.compile(f"^{shape}$"), frozenset(getattr(route, "methods", None) or ()), path))
    return out


def template_for(method: str, path: str) -> str | None:
    """The route a request would reach, as the contract names it, for a request that was refused before it was routed."""
    path = path.removeprefix(PREFIX)
    return next((PREFIX + name for shape, methods, name in _templates() if method in methods and shape.match(path)), None)


def _about(path: str) -> tuple[str | None, str | None]:
    """The first id in a path and what kind of thing the route says it is."""
    parts = [p for p in path.removeprefix(PREFIX).split("/") if p]
    for n, part in enumerate(parts):
        if _UUID.match(part) and n:
            return _SINGULAR.get(parts[n - 1]), part.lower()
    return None, None


def refused(method: str, path: str, template: str | None, status: int, code: str, cookie: str = "") -> None:
    """Record that a request was refused, in a transaction of its own: the request's own was rolled back. Who, what they
    asked for by route, which object, the answer. Never the body, the query or the words of the refusal."""
    from_partner = path.startswith(partners.PREFIX + "/")           # no session there: a call that was turned away is a stranger's
    if status not in _REFUSALS or code in _ROUTINE or not (from_partner or path.startswith(PREFIX + "/")):
        return
    if status == 409 and method in ("GET", "HEAD"):       # "not ready yet" on a read is no refusal; a change a rule stopped is one
        return
    came = ledger.origin()
    user = came.user if came else None
    route, (kind, about) = ("(a partner's call)", (None, None)) if from_partner else (route_of(path, template), _about(path))
    # What was asked for is kept as words and not as the row's object: a refusal is no part of an exhibit's custody.
    said = {"method": method, "route": route, "status": status, "code": code} | ({"asked_kind": kind, "asked_for": about} if about else {})
    address = (came.stamp.get("address") if came else "") or "unknown"
    try:
        with transaction() as conn:
            if user is not None:
                _refused_person(conn, user, said)
            else:
                _refused_stranger(conn, said, route, address, cookie)
    except Exception:  # noqa: BLE001 - the answer to the person must not depend on this
        log.exception("a refusal could not be recorded")


def _refused_person(conn: Conn, user: User, said: dict) -> None:
    if not first_in(conn, MINUTE, "refused", user.id, said["method"], said["route"], said.get("asked_for"), said["status"]):
        return
    count = count_in(conn, MINUTE, "refusals", user.id)
    if count > MOST_REFUSALS + 1:
        return
    if count == MOST_REFUSALS + 1:
        alerts.tell_admins(conn, "REFUSALS", f"{user.name} was refused more than {MOST_REFUSALS} times in one minute. Activity lists the "
                           "first of them, under Refusals. The rest of that minute is not listed.")
        said = {"not_listed": "more refusals in this minute than are listed"}
    ledger.record(conn, user, "ACCESS_REFUSED", **said)


def _refused_stranger(conn: Conn, said: dict, route: str, address: str, cookie: str) -> None:
    """Nobody is signed in. A session that ended names its account in the row, and never as the actor: holding an old
    cookie does not show who is holding it."""
    held = one(conn, "SELECT id, user_id FROM session WHERE token_hash = %s", (security.token_hash(cookie),)) if cookie else None
    if route == "/auth/me" and (held or not cookie):        # the portal asks this on every visit, signed in or not
        return
    said = said | {"reason": "session ended" if held else "unknown session cookie" if cookie else "no session"}
    if held:
        said |= {"session": str(held["id"]), "of_account": str(held["user_id"])}
    if not first_in(conn, MINUTE, "refused", address, said["method"], route, said.get("asked_for"), said.get("of_account"), said["status"], said["reason"]):
        return
    count = count_in(conn, MINUTE, "refusals", address)
    if count > MOST_ANONYMOUS + 1:
        return
    if count == MOST_ANONYMOUS + 1:
        said = {"not_listed": "more refusals from this address in this minute than are listed"}
    ledger.record(conn, ANONYMOUS, "ACCESS_REFUSED", **said)


# -- reads that no module records -----------------------------------------------------------------------------

#: GET routes that show case material, the accounts or the log and write no row themselves. A profile's parts count as
#: opening the profile, under that rule of once in ten minutes.
_READS = {"/profiles": "PROFILES_LISTED", "/profiles/similar": "PROFILES_LISTED", "/events": "EVENTS_LISTED", "/reports": "REPORTS_LISTED",
          "/users": "USERS_LISTED", "/partners": "PARTNERS_LISTED", "/sharing": "SHARES_LISTED", "/ledger": "LEDGER_READ", "/ledger/exports": "LEDGER_READ", "/profiles/ownerless": "USERS_LISTED",
          **{f"/profiles/{{id}}/{part}": "PROFILE_OPENED" for part in ("timeline", "branding", "history", "access", "gates")}}
#: Routes that share an action with the main list, and so say which they were.
_ASIDE = ("/profiles/similar", "/ledger/exports", "/profiles/ownerless")
_NOT_FILTERS = ("limit", "offset", "q", "name")


def after(conn: Conn, user: User, request) -> None:
    """Called when a route has answered and before its transaction commits. Writes the row for a read that wrote none, and
    keeps the words of a search that no row took."""
    came = ledger.origin()
    if request.method != "GET" or came is None:
        return
    template = route_of(request.url.path, getattr(request.scope.get("route"), "path", None))
    action = _READS.get(template)
    if action == "PROFILE_OPENED":
        if came.rows == 0:
            from correl8 import profiles
            profiles.opened(conn, user, request.path_params["id"])
        return
    if action and came.rows == 0:
        filters = {k[:40]: v[:100] for k, v in list(request.query_params.items())[:20] if k not in _NOT_FILTERS and v}
        if first_in(conn, TEN, action, user.id, template, json.dumps(filters, sort_keys=True), came.q):
            ledger.record(conn, user, action, **({"filters": filters} if filters else {}),
                          **({"whole": True} if action == "LEDGER_READ" and user.master else {}),
                          **({"route": template} if template in _ASIDE else {}))
    elif came.q and not came.q_used:
        # A search that found nothing is still a search. After another row the mark is not taken: the ledger is held by then.
        if came.rows or first_in(conn, TEN, "SEARCHED", user.id, template, came.q):
            ledger.record(conn, user, "SEARCHED", route=template)


# -- the rows, as a reader of the log is shown them -----------------------------------------------------------

def _email(conn: Conn, ids) -> dict:
    wanted = list({i for i in ids if i})
    return {r["id"]: r for r in all_rows(conn, "SELECT id, name, email FROM app_user WHERE id = ANY(%s)", (wanted,))} if wanted else {}


#: What a row's object is called, by its kind. Each takes `ids` and gives id and label.
_LABELS = {
    "profile": "SELECT id, display_name AS label FROM profile WHERE id = ANY(%(ids)s)",
    "item": "SELECT id, title AS label FROM item WHERE id = ANY(%(ids)s)",        # read with the trash in sight: see _labels
    "claim": "SELECT id, label FROM claim WHERE id = ANY(%(ids)s)",
    "event": "SELECT id, title AS label FROM event WHERE id = ANY(%(ids)s)",
    "report": "SELECT r.id, b.filename AS label FROM report r JOIN blob b ON b.id = r.blob_id WHERE r.id = ANY(%(ids)s)",
    "version": """SELECT v.id, p.display_name || ', version ' || v.number AS label FROM profile_version v JOIN profile p ON p.id = v.profile_id
                   WHERE v.id = ANY(%(ids)s)""",
    "partner": "SELECT id, name AS label FROM partner WHERE id = ANY(%(ids)s)",
    "share_thread": """SELECT t.id, t.title || ', with ' || x.name AS label FROM share_thread t JOIN partner x ON x.id = t.partner_id WHERE t.id = ANY(%(ids)s)""",
    "user": "SELECT id, name || ' (' || email || ')' AS label FROM app_user WHERE id = ANY(%(ids)s)",
}


def _labels(conn: Conn, pairs) -> dict:
    """{(type, id): label} for what exists. The caller has decided that the reader may know."""
    by: dict = {}
    for type_, id_ in pairs:
        if type_ in _LABELS and id_:
            by.setdefault(type_, set()).add(id_)
    from correl8 import items
    with items._trash_seen(conn):          # the log names what was deleted, also while it waits in the trash
        return {(type_, r["id"]): r["label"] for type_, ids in by.items() for r in all_rows(conn, _LABELS[type_], {"ids": list(ids)})}


def _subject(r: dict) -> tuple:
    """What a row is about, as (kind, id). A refusal keeps that in its words: what was asked for, or whose old session it was."""
    if r["action"] != "ACCESS_REFUSED":
        return r["object_type"], r["object_id"]
    said = r["detail"]
    kind, id_ = ("user", said.get("of_account")) if said.get("of_account") else (said.get("asked_kind"), said.get("asked_for"))
    try:
        return kind, uuid.UUID(id_) if id_ else None
    except (ValueError, TypeError, AttributeError):
        return None, None


def whole(conn: Conn, rows: list[dict]) -> list[dict]:
    """LedgerRow for the master administrator: nothing is held back. This is the one place in Correl8 that shows a name or
    a label without asking whether the reader may open the thing. It is for the log, and the caller records each use."""
    people = _email(conn, [r["actor_id"] for r in rows])
    labels = _labels(conn, [_subject(r) for r in rows])
    named = {r["id"]: views.profile_ref(r) for r in all_rows(
        conn, "SELECT id, kind, display_name, classification FROM profile WHERE id = ANY(%s)", (list({r["profile_id"] for r in rows if r["profile_id"]}),))}
    out = []
    for r in rows:
        who, (kind, id_) = people.get(r["actor_id"]), _subject(r)
        out.append({"seq": r["seq"], "at": r["at"], "actor": r["actor_name"], "actor_id": r["actor_id"], "actor_email": who and who["email"],
                    "action": r["action"], "label": ACTIONS.get(r["action"], r["action"].replace("_", " ").capitalize()),
                    "object_type": kind, "object_id": id_, "object": {"type": kind, "id": id_, "label": labels.get((kind, id_))} if kind or id_ else None,
                    "profile": named.get(r["profile_id"]), "address": r["detail"].get("address"), "session": r["detail"].get("session"),
                    "detail": {k: v for k, v in r["detail"].items() if k not in _IN_THE_ROW}})
    return out


#: Parts of a row's detail that the row itself gives in fields of their own.
_IN_THE_ROW = ("session", "asked_for", "asked_kind", "of_account")


def dressed(conn: Conn, user: User, shaped: list[dict], rows: list[dict]) -> list[dict]:
    """What `views.ledger_rows` adds to each row for a reader who is held to their clearance: who exactly, what the object
    is called where they may open it, and for auditors where from. `rows` are the ledger rows as the caller redacted them."""
    from correl8 import profiles
    auditor = user.is_auditor
    people = _email(conn, [r["actor_id"] for r in rows]) if auditor else {}
    stamps = {r["seq"]: r for r in all_rows(conn, "SELECT seq, detail->>'address' AS address, detail->>'session' AS session FROM ledger WHERE seq = ANY(%s)",
                                            ([r["seq"] for r in rows],))} if auditor and rows else {}
    pairs = [_subject(r) for r in rows]
    shut = profiles._closed(conn, user, pairs)
    seen = views.refs(conn, user, [i for t, i in pairs if t == "profile"])
    may = [(t, i) for t, i in pairs if i and (t in profiles._MAY_OPEN and str(i) not in shut or t == "profile" and i in seen or t == "user" and auditor)]
    labels = _labels(conn, may)
    out = []
    for r, row, pair in zip(rows, shaped, pairs, strict=True):
        stamp = stamps.get(r["seq"], {})
        # A refusal names what was asked for. Somebody who could not open it either is not told which one it was.
        refusal = r["action"] == "ACCESS_REFUSED"
        hide = refusal and pair not in may
        detail = {k: v for k, v in row["detail"].items() if k not in ("q", *_IN_THE_ROW) and (auditor or k not in ("address", "account", "known_browser"))}
        if "filters" in detail:             # what somebody filtered by can name what this reader may not know of
            detail["filters"] = sorted(detail["filters"])
        if "failed_files" in detail:
            detail["failed_files"] = len(detail["failed_files"])
        hide = hide or bool(pair[1]) and pair[0] != "user" and (str(pair[1]) in shut or pair[0] == "profile" and pair[1] not in seen)
        who = people.get(r["actor_id"])
        out.append(row | {"actor_id": r["actor_id"], "actor_email": who and who["email"],
                          "object_type": None if hide else pair[0], "object_id": None if hide else pair[1] if refusal else row["object_id"],
                          "object": None if hide or not (pair[0] or pair[1]) else {"type": pair[0], "id": pair[1], "label": labels.get(pair)},
                          "address": stamp.get("address"), "session": stamp.get("session"), "detail": detail})
    return out


# -- filters --------------------------------------------------------------------------------------------------

def where(conn: Conn, user: User, *, actions=(), view: str | None = None, actor: str | None = None, profile_id=None, object_id=None,
          address: str | None = None, session: str | None = None, start: dt.datetime | None = None, end: dt.datetime | None = None,
          end_whole_day: bool = False, first: int | None = None, last: int | None = None) -> tuple[str, dict]:
    """The condition on `ledger` for these filters, and its parameters. A master may ask for any profile."""
    clause, p = ["true"], {}
    wanted = list(actions)
    if view:
        if view not in VIEWS:
            raise invalid("That is not one of the ready-made views.")
        wanted += VIEWS[view]
    if wanted:
        clause.append("action = ANY(%(actions)s)")
        p["actions"] = wanted
    if profile_id:
        if not user.master:
            access.open_profile(conn, user, profile_id)
        clause.append("profile_id = %(profile)s")
        p["profile"] = profile_id
    if actor:                                     # an id from /people, or part of a name or an email address
        try:
            p["actor"] = uuid.UUID(actor)
            clause.append("actor_id = %(actor)s")
        except ValueError:
            p["actor"] = actor
            clause.append("""(strpos(lower(actor_name), lower(%(actor)s)) > 0 OR actor_id IN (
                                SELECT id FROM app_user WHERE strpos(lower(email), lower(%(actor)s)) > 0))""")
    if object_id:
        # What was done to it, what names it as its item, and who asked for it and was refused.
        # Whoever may not open it gets what they would get for one that never was: that there are rows says that there is something.
        clause.append("(object_id = %(object)s OR detail->>'item' = %(object)s::text OR detail->>'asked_for' = %(object)s::text)" if _known(conn, user, object_id) else "false")
        p["object"] = object_id
    if address:
        clause.append("detail->>'address' = %(address)s")
        p["address"] = accounts._network(address.strip())
    if session:
        clause.append("detail->>'session' = %(session)s")
        p["session"] = session.strip()
    if start:
        clause.append("at >= %(start)s")
        p["start"] = start
    if end:
        clause.append("at < %(end)s" if end_whole_day else "at <= %(end)s")
        p["end"] = end
    if first:
        clause.append("seq >= %(first)s")
        p["first"] = first
    if last:
        clause.append("seq <= %(last)s")
        p["last"] = last
    return " AND ".join(clause), p


def _known(conn: Conn, user: User, object_id) -> bool:
    """Whether this reader of the log may be told what was done to this. A kind that has no rule of its own, such as a job, hides nothing."""
    if user.master:
        return True
    from correl8 import profiles
    kinds = {r["object_type"] for r in all_rows(conn, "SELECT DISTINCT object_type FROM ledger WHERE object_id = %s", (object_id,))}
    if not kinds:
        return False
    return not profiles._closed(conn, user, [(k, object_id) for k in kinds]) and ("profile" not in kinds or bool(views.refs(conn, user, [object_id])))


def state(conn: Conn) -> dict:
    """LedgerState: how much is protected, and what the last check said."""
    open_ = ledger.unprotected(conn)
    check = one(conn, "SELECT at, detail FROM ledger WHERE action = 'LEDGER_VERIFIED' ORDER BY seq DESC LIMIT 1")
    return {"rows": value(conn, "SELECT coalesce(max(seq), 0) FROM ledger"), "unanchored": open_["rows"], "unanchored_since": open_["since"],
            "anchor": open_["anchor"], "anchored_at": open_["anchored_at"],
            "checked_at": check and check["at"], "intact": check and bool(check["detail"].get("intact"))}


def notices(conn: Conn, user: User) -> dict:
    """What an auditor is told on every page until it is dealt with: the last check of the ledger found changes."""
    if not user.is_auditor:
        return {}
    last = value(conn, "SELECT detail->'intact' FROM ledger WHERE action = 'LEDGER_VERIFIED' ORDER BY seq DESC LIMIT 1")
    return {"ledger_broken": last is False}


def failed_check(conn: Conn, verdict) -> None:
    """Whoever ran the check, every administrator hears of a failure."""
    if not verdict.intact:
        alerts.tell_admins(conn, "LEDGER_BROKEN", "The ledger failed its check. Keep the database as it is, run "
                           "`correl8 ledger verify` and find out what changed it.")


# -- alerts from the rows themselves --------------------------------------------------------------------------

def _recent(conn: Conn, row: dict, actions) -> int:
    """How many rows of these kinds this actor wrote in the ten minutes up to `row`, among their last 500."""
    return value(conn, """SELECT count(*) FROM (SELECT at, action FROM ledger WHERE actor_id = %s AND seq <= %s ORDER BY seq DESC LIMIT 500) t
                           WHERE action = ANY(%s) AND at > %s - interval '10 minutes'""", (row["actor_id"], row["seq"], list(actions), row["at"]))


def _judge(conn: Conn, row: dict, told: set) -> None:
    action, who = row["action"], row["actor_name"]
    if action == "ITEM_RULED_OUT" and row["detail"].get("was") == "SEALED":
        alerts.tell_admins(conn, "SEALED_RULED_OUT", f"{who} ruled out an item that was sealed evidence. The sealed file stays locked "
                           "until its date. Activity has the row and the reason given.", row["profile_id"])
    elif action == "LEDGER_VERIFIED" and row["detail"].get("intact") is False:
        alerts.tell_admins(conn, "LEDGER_BROKEN", "The ledger failed its check. Keep the database as it is, run "
                           "`correl8 ledger verify` and find out what changed it.")
    if row["actor_id"] is None:
        return
    for kind, actions, most, message in (
            ("MANY_EXPORTS", _TAKEN_OUT, MANY_EXPORTS, "made more than {n} exports and downloads in ten minutes. Activity, under Exports "
             "and downloads, lists what was taken."),
            ("MANY_DELETIONS", _DESTROYED, MANY_DELETIONS, "deleted, binned or ruled out more than {n} items in ten minutes. Activity, "
             "under Deletions, lists them."),
            ("MANY_REFUSALS", ("ACCESS_REFUSED",), MANY_REFUSALS, "was refused more than {n} times in ten minutes, which is what walking "
             "through things one may not open looks like. Activity, under Refusals, lists the routes.")):
        if action in actions and (kind, row["actor_id"]) not in told and _recent(conn, row, actions) > most:
            told.add((kind, row["actor_id"]))
            alerts.tell_admins(conn, kind, f"{who} {message.format(n=most)}")


def _digest(conn: Conn) -> None:
    """Once a day, yesterday in numbers, when there is anything to say."""
    today = value(conn, "SELECT (now() AT TIME ZONE 'UTC')::date")
    if value(conn, """INSERT INTO audit_cursor AS c (name, seq) VALUES ('digest', 0) ON CONFLICT (name) DO UPDATE SET at = now()
                       WHERE (c.at AT TIME ZONE 'UTC')::date < %s RETURNING (xmax::text <> '0')""", (today,)) is not True:
        return              # made today already, or this is the first day of all
    day = today - dt.timedelta(days=1)
    span = {"from": dt.datetime.combine(day, dt.time(), dt.UTC), "to": dt.datetime.combine(today, dt.time(), dt.UTC)}
    n = one(conn, """SELECT count(*) FILTER (WHERE action = 'SIGN_IN_FAILED') AS failed,
                            count(*) FILTER (WHERE action = 'SIGN_IN_FAILED' AND detail->>'reason' LIKE 'locked%%') AS locks,
                            count(*) FILTER (WHERE action = 'ACCESS_REFUSED') AS refused,
                            count(*) FILTER (WHERE action = ANY(%(accounts)s)) AS accounts,
                            count(*) FILTER (WHERE action = ANY(%(taken)s)) AS taken,
                            count(*) FILTER (WHERE action = ANY(%(destroyed)s)) AS destroyed
                       FROM ledger WHERE at >= %(from)s AND at < %(to)s""",
            span | {"accounts": list(VIEWS["accounts"]), "taken": list(_TAKEN_OUT), "destroyed": list(_DESTROYED) + ["DUMP_ORIGINAL_DELETED"]})
    most = one(conn, """SELECT actor_name, count(*) AS n FROM ledger WHERE at >= %(from)s AND at < %(to)s AND action = ANY(%(taken)s)
                         GROUP BY actor_id, actor_name ORDER BY n DESC LIMIT 1""", span | {"taken": list(_TAKEN_OUT)})
    fresh = value(conn, """SELECT count(DISTINCT (l.actor_id, l.detail->>'address')) FROM ledger l
                            WHERE l.at >= %(from)s AND l.at < %(to)s AND l.action = 'SIGNED_IN' AND NOT EXISTS (
                              SELECT 1 FROM ledger e WHERE e.actor_id = l.actor_id AND e.action = 'SIGNED_IN' AND e.at < %(from)s
                                 AND e.detail->>'address' = l.detail->>'address')""", span)

    def some(count: int, one_: str, many: str) -> str:
        return f"{count} {one_ if count == 1 else many}"

    parts = [n["failed"] and some(n["failed"], "wrong sign-in", "wrong sign-ins") + (f" ({some(n['locks'], 'lock', 'locks')})" if n["locks"] else ""),
             n["refused"] and some(n["refused"], "refused request", "refused requests"),
             n["accounts"] and some(n["accounts"], "change to accounts, access or rules", "changes to accounts, access or rules"),
             n["taken"] and some(n["taken"], "export or download", "exports and downloads") + (f" ({most['n']} by {most['actor_name']})" if most else ""),
             n["destroyed"] and some(n["destroyed"], "item deleted or ruled out", "items deleted or ruled out"),
             fresh and some(fresh, "sign-in from an address not used before", "sign-ins from addresses not used before")]
    if any(parts):
        alerts.tell_admins(conn, "DAILY_DIGEST", f"Yesterday, {day:%Y-%m-%d} (UTC): {', '.join(p for p in parts if p)}. Activity has each row.")


def watch() -> None:
    """The worker's turn: read the rows written since the last turn and tell the administrators what they should not have
    to find by reading. Every rule looks at rows, whoever wrote them, so a new module needs no call to this one."""
    with transaction() as conn:
        if not value(conn, "SELECT pg_try_advisory_xact_lock(824006)"):
            return
        at = value(conn, "SELECT seq FROM audit_cursor WHERE name = 'alerts'")
        if at is None:      # a first turn starts at the present: what was done before there was a watcher is history
            at = value(conn, "SELECT coalesce(max(seq), 0) FROM ledger")
            conn.execute("INSERT INTO audit_cursor (name, seq) VALUES ('alerts', %s) ON CONFLICT DO NOTHING", (at,))
        rows = all_rows(conn, "SELECT seq, at, actor_id, actor_name, action, object_id, profile_id, detail FROM ledger WHERE seq > %s ORDER BY seq LIMIT 2000", (at,))
        told: set = set()
        for row in rows:
            _judge(conn, row, told)
        if rows:
            conn.execute("UPDATE audit_cursor SET seq = %s, at = now() WHERE name = 'alerts'", (rows[-1]["seq"],))
        _digest(conn)
        conn.execute("DELETE FROM audit_mark WHERE at < now() - interval '1 day'")


def watch_quietly() -> None:
    try:
        watch()
    except Exception:  # noqa: BLE001 - tried again at the next turn
        log.warning("the new ledger rows could not be read for alerts just now", exc_info=True)


# -- a profile whose owner has left ---------------------------------------------------------------------------

def ownerless(conn: Conn, user: User) -> list[dict]:
    """Profiles whose owner's account is switched off, for the master. Names are given: the log gives them too."""
    access.need_master(user)
    return all_rows(conn, """SELECT p.id, p.kind, p.display_name, p.classification, p.visibility, u.id AS owner_id, u.name AS owner_name,
                                    (SELECT count(*) FROM profile_access a JOIN app_user w ON w.id = a.user_id AND w.is_active
                                      WHERE a.profile_id = p.id) AS listed
                               FROM profile p JOIN app_user u ON u.id = p.owner_id
                              WHERE NOT u.is_active AND p.merged_into_id IS NULL ORDER BY lower(p.display_name), p.id""")


def take_over(conn: Conn, user: User, profile_id, reason: str, to=None) -> dict:
    """Give a profile whose owner has left to the master or to somebody they name. The new owner must be able to open it."""
    access.need_master(user)
    access.need_fresh(user)
    if len(reason.strip()) < 10:
        raise invalid("Say why, in a sentence: it is recorded and sent to everybody concerned.")
    access.lock(conn, profile_id)
    p = one(conn, """SELECT p.*, u.name AS owner_name, u.is_active AS owner_active FROM profile p JOIN app_user u ON u.id = p.owner_id
                      WHERE p.id = %s""", (profile_id,))
    if p is None or p["merged_into_id"]:
        raise not_found("That profile")
    if p["owner_active"]:
        raise conflict(f"{p['owner_name']} owns this profile and has an active account. Ask them to hand it over or to give access.")
    new = one(conn, "SELECT id, name, role, clearance, is_active FROM app_user WHERE id = %s", (to or user.id,))
    if new is None or not new["is_active"] or new["role"] == "VIEWER":
        raise invalid("Choose a new owner who is active and can make changes.")
    if accounts.TLP.index(new["clearance"]) < accounts.TLP.index(p["classification"]):
        raise conflict(f"{new['name']} is not cleared for this profile's label, so could not open it. Choose somebody who is.")
    conn.execute("UPDATE profile SET owner_id = %s WHERE id = %s", (new["id"], p["id"]))
    listed = [r["user_id"] for r in all_rows(conn, "SELECT user_id FROM profile_access WHERE profile_id = %s", (p["id"],))]
    ledger.record(conn, user, "OWNER_TAKEN", "profile", p["id"], p["id"], was=str(p["owner_id"]), now=str(new["id"]), reason=reason.strip()[:2000])
    # The profile is not named in the words. Those it concerns get it with the profile, which the portal names for whoever
    # may open it. The administrators get the words alone: not every one of them may know that the profile exists.
    message = (f"{user.name}, a master administrator, gave a profile to {new['name']} because the account of its owner, "
               f"{p['owner_name']}, is switched off. The reason given: {reason.strip()[:300]}")
    for reader in {p["owner_id"], new["id"], *listed}:
        conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe) VALUES (%s, %s, 'OWNER_TAKEN', %s, %s)
                        ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""",
                     (reader, p["id"], message, f"OWNER_TAKEN:{p['id']}:{new['id']}"))
    alerts.tell_admins(conn, "OWNER_TAKEN", message)
    return {"id": p["id"], "owner": views.person(new["id"], new["name"])}


# -- health ---------------------------------------------------------------------------------------------------

def _gateway() -> str | None:
    """This machine's default gateway, which in a container is the address every request seems to come from."""
    try:
        with open("/proc/net/route", encoding="ascii") as table:
            for line in table.readlines()[1:]:
                fields = line.split()
                if len(fields) > 2 and fields[1] == "00000000":
                    return str(ipaddress.ip_address(bytes.fromhex(fields[2])[::-1]))
    except (OSError, ValueError):
        pass
    return None


def health_addresses(conn: Conn) -> tuple[bool, str]:
    """Whether the address in the log is the person's own. Behind Docker's port mapping or a proxy that is not counted,
    every sign-in carries the same private address, and that is said here, not left for an auditor to notice."""
    from correl8.config import settings
    rows = all_rows(conn, "SELECT detail->>'address' AS address, actor_id FROM ledger WHERE action = 'SIGNED_IN' ORDER BY seq DESC LIMIT 50")
    seen, hops = {r["address"] for r in rows if r["address"]}, settings().trusted_proxies
    if not rows:
        return True, "Nobody has signed in yet."
    if len(seen) == 1:
        only = next(iter(seen))
        if not hops and urlsplit(settings().base_url).hostname in ("localhost", "127.0.0.1", "::1"):
            return True, "Correl8 is reached from this computer only, so every sign-in comes from this machine."
        try:
            private = ipaddress.ip_address(only.split("/")[0]).is_private
        except ValueError:
            private = False
        if only == _gateway() or (private and len({r["actor_id"] for r in rows}) >= 3):
            fix = ("The proxy in front does not pass on X-Forwarded-For, or CORREL8_TRUSTED_PROXIES counts too many." if hops else
                   "Put the HTTPS proxy in front, have it send X-Forwarded-For, set CORREL8_TRUSTED_PROXIES=1 in .env and start again.")
            return False, (f"Correl8 cannot see where people sign in from: every recent sign-in came from {only}, which is this "
                           f"server's own network. The activity log records that address for everybody. {fix}")
    return True, (f"Sign-ins are recorded with the address they came from: {len(seen)} "
                  f"{'address' if len(seen) == 1 else 'addresses'} in the last {len(rows)}.")


def health_signing(conn: Conn) -> tuple[bool, str]:
    from correl8 import signing
    try:
        key = signing.current(conn)
    except signing.Locked as exc:
        return False, str(exc)
    return True, (f"Packs and ledger exports are signed with the key whose fingerprint is {key.fingerprint}, made on "
                  f"{key.created_at:%Y-%m-%d}. Note it somewhere outside Correl8, so that a recipient can be told it.")


def seal(conn: Conn) -> dict:
    """What a report or a pack carries to pin it down: the signing key's fingerprint and the head of the ledger when it was
    made. Call it before the first ledger row of the transaction."""
    from correl8 import signing
    head = one(conn, "SELECT seq, hash FROM ledger ORDER BY seq DESC LIMIT 1")
    return {"fingerprint": signing.current(conn).fingerprint,
            "ledger_head": {"seq": head["seq"], "hash": bytes(head["hash"]).hex()} if head else None}


__all__ = ["ANONYMOUS", "VIEWS", "Refused", "after", "count_in", "dressed", "first_in", "refused", "route_of", "state", "watch", "where", "whole"]
