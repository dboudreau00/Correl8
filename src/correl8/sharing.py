"""Threads: one subject as two firms see it, each on its own copy.

What a partner says is kept as a state (numbered, whole, signed) beside the profiles. `board` puts it next to ours. A person here takes an
entry, denies it with a reason, or keeps ours against an objection. What we say is a draft until somebody releases it with a fresh code.

`absorb` and `outbox` are the two halves of a call and run where the database refuses any change to a profile. No function here
changes a profile but `take` and `new_profile`, and both act for a signed-in person.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import io
import json
import logging
import os
import uuid
from functools import lru_cache

from correl8 import (
    access,
    alerts,
    crypto,
    items,
    jobs,
    ledger,
    partners,
    profiles,
    sandbox,
    shared_entries,
    signing,
    store,
    views,
)
from correl8.accounts import TLP, User
from correl8.db import Conn, Jsonb, all_rows, one, transaction, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.identifiers import make
from correl8.jsonutil import canonical
from correl8.shared_entries import KINDS, MOST, PICTURE, Unreadable, in_words, why_not
from correl8.vocab import LABELS

log = logging.getLogger("correl8.sharing")
#: The largest state, and the pictures that go with one or with one call.
BODY, PICTURES = 2 * 1024 * 1024, 10 * 1024 * 1024
#: New threads one partner may start in a day, states in one call, and how much of theirs is kept in a day: nothing of it is ever deleted.
NEW_A_DAY, AT_ONCE, A_DAY = 500, 200, 256 * 1024 * 1024
#: A partner we can call is called this often, and at once after a release.
EVERY = dt.timedelta(minutes=5)
_SIGNED = b"correl8-state/1|"
_SOURCES = uuid.UUID("6f0f3f4e-8a53-5f0e-9a51-2f6a5a0c8b11")      # the name space of source groups made from a firm's fingerprint
VERDICTS = {"ADEQUATE": "Adequate", "NOT_ADEQUATE": "Not adequate"}
OBJECTION, WHOLE = "objection:", "verdict"


# -- states ----------------------------------------------------------------------------------------------------

@lru_cache(maxsize=128)
def parse(body: bytes) -> dict:
    """A state in its checked form, or `Unreadable`. An entry that cannot be read is left out and counted: one strange line must not hide
    the rest. Callers share what this returns and do not change it."""
    if len(body) > BODY:
        raise Unreadable("size")
    try:
        raw = json.loads(body)
        thread, number = str(uuid.UUID(raw["thread"])), raw["number"]
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Unreadable("state") from None
    if not isinstance(number, int) or isinstance(number, bool) or not 0 < number < 2**31:
        raise Unreadable("number")
    label = raw.get("label")
    if label not in partners.SHARED:
        raise Unreadable("label")
    entries, unread = {}, 0
    said = raw.get("entries") or []
    if not isinstance(said, list) or len(said) > MOST:
        raise Unreadable("entries")
    for e in said:
        try:
            read = shared_entries.read(e, label)
            entries.setdefault(read["key"], read)
        except (Unreadable, ValueError, TypeError, OverflowError):
            unread += 1
    out = {"thread": thread, "number": number, "label": label, "to": raw.get("to"), "at": _moment(raw.get("at")), "entries": entries, "unread": unread,
           "title": shared_entries.text(raw.get("title"), 200), "kind": raw.get("kind") if raw.get("kind") in LABELS["profile_kind"] else "INDIVIDUAL",
           "note": shared_entries.text(raw.get("note"), 4000), "answers": {}, "kept": {}, "verdict": None}
    for a in _listed(raw.get("answers")):
        if a.get("decision") in ("TAKEN", "DENIED"):
            out["answers"][shared_entries.text(a.get("key"), 400, need=True)] = {
                "decision": a["decision"], "reason": shared_entries.text(a.get("reason"), 2000), "digest": shared_entries.text(a.get("digest"), 64)}
    for k in _listed(raw.get("kept")):
        out["kept"][shared_entries.text(k.get("key"), 400, need=True)] = shared_entries.text(k.get("reason"), 2000)
    v = raw.get("verdict")
    if isinstance(v, dict) and v.get("value") in VERDICTS:
        out["verdict"] = {"value": v["value"], "reason": shared_entries.text(v.get("reason"), 4000)}
    for k in ("withdrawn", "closed"):
        out[k] = shared_entries.text(raw[k], 2000) or "No reason given." if raw.get(k) is not None else None
    return out


def _listed(raw) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 2 * MOST or not all(isinstance(x, dict) for x in raw):
        raise Unreadable("list")
    return raw


def _moment(text) -> str | None:
    try:
        at = dt.datetime.fromisoformat(text)
        return at.isoformat() if at.tzinfo else None
    except (ValueError, TypeError):
        return None


def newest(conn: Conn, thread_ids: list) -> dict:
    """{thread id: {True: our newest state, False: theirs}}, each parsed, with when it was written down here and by whom."""
    out: dict = {i: {} for i in thread_ids}
    for r in all_rows(conn, """SELECT DISTINCT ON (s.thread_id, s.ours) s.*, u.name AS made_by_name FROM share_state s LEFT JOIN app_user u ON u.id = s.made_by
                                WHERE s.thread_id = ANY(%s) ORDER BY s.thread_id, s.ours, s.number DESC""", (list(thread_ids),)):
        try:
            out[r["thread_id"]][r["ours"]] = parse(bytes(r["body"])) | {"written": r["at"], "sha256": bytes(r["sha256"]).hex(), "by": views.person(r["made_by"], r["made_by_name"])}
        except Unreadable:          # of ours, from before a rule here was made stricter
            log.warning("state %s of thread %s no longer reads", r["number"], r["thread_id"])
    return out


# -- who may open a thread -------------------------------------------------------------------------------------

#: Threads `t` a person may see: cleared for what was said, and able to open the profile it was put to.
SEEN = f"""(t.classification <= %(clearance)s::tlp AND (t.profile_id IS NULL
            OR EXISTS (SELECT 1 FROM profile p WHERE p.id = t.profile_id AND {access.VISIBLE})))"""
_THREAD = """SELECT t.*, x.name AS partner_name, x.state AS partner_state, x.most, partner_may_get(x.id, t.profile_id) AS covered, x.last_problem AS partner_problem, u.name AS closed_by_name
               FROM share_thread t JOIN partner x ON x.id = t.partner_id LEFT JOIN app_user u ON u.id = t.closed_by"""


def open_thread(conn: Conn, user: User, thread_id, *, write: bool = False) -> tuple[dict, dict | None]:
    """(the thread, the profile it was put to). `write` locks the profile, then the thread."""
    row = _one(conn, user, thread_id)
    p = access.open_profile(conn, user, row["profile_id"], write=write) if row["profile_id"] else None
    if write:
        access.need_writer(user)
        conn.execute("SELECT 1 FROM share_thread WHERE id = %s FOR NO KEY UPDATE", (row["id"],))
        was, row = row, _one(conn, user, thread_id)
        if was["profile_id"] != row["profile_id"]:
            raise conflict("Somebody put this to another profile a moment ago. Open it again.")
    return row, p


def _one(conn: Conn, user: User, thread_id) -> dict:
    row = one(conn, f"{_THREAD} WHERE t.id = %(id)s AND {SEEN}", access.params(user, id=thread_id))
    if row is None:
        raise not_found("That shared profile")
    return row


def _looked(t: dict, number: int) -> None:
    """Somebody decides on what they read. `number` is the statement their page showed, and it has to be the one that is here now."""
    if number != t["their_number"]:
        raise conflict(f"{t['partner_name']} sent something new while you were reading, so nothing was changed. Look at it again.")


def _going_on(t: dict) -> None:
    if t["closed_at"]:
        raise conflict("You closed this. Open it again first.")


# -- what there is to do ---------------------------------------------------------------------------------------

def _decisions(conn: Conn, thread_ids: list) -> dict:
    out: dict = {i: {} for i in thread_ids}
    for r in all_rows(conn, """SELECT d.*, u.name AS by_name FROM share_decision d JOIN app_user u ON u.id = d.decided_by WHERE d.thread_id = ANY(%s)""",
                      (list(thread_ids),)):
        out[r["thread_id"]][r["key"]] = r
    return out


def _objection(answer: dict) -> str:
    """Of what they hold against ours, so that a new reason is a new question."""
    return hashlib.sha256(answer["reason"].encode()).hexdigest()[:32]


def _to_do(t: dict, states: dict, decided: dict, have: dict[str, str], us: set[str]) -> dict:
    """{'decide': keys of theirs nobody has answered, 'answer': keys of ours they deny, 'verdict': whether they call ours not adequate}."""
    theirs, ours = states.get(False), states.get(True)
    none = {"decide": set(), "answer": set(), "verdict": False}
    if theirs is None or t["closed_at"] or theirs["withdrawn"] is not None:
        return none
    decide = {k for k, e in theirs["entries"].items() if not set(e["origin"]) <= us and have.get(k) != e["digest"]
              and (k not in decided or decided[k]["digest"] != e["digest"])} if t["profile_id"] else set()
    sent = ours["entries"] if ours else {}
    answer = {k for k, a in theirs["answers"].items() if a["decision"] == "DENIED" and k in sent and k in t["offered"]
              and _unanswered(decided, k, a)}
    v = theirs["verdict"]
    return {"decide": decide, "answer": answer, "verdict": bool(v and v["value"] == "NOT_ADEQUATE" and sent and _unanswered(decided, WHOLE, v))}


def _unanswered(decided: dict, key: str, objection: dict) -> bool:
    said = decided.get(OBJECTION + key)
    return said is None or said["digest"] != _objection(objection)


def _count(conn: Conn, thread_id) -> int:
    """Work out again how much waits for a person here, and keep it for the badge and the list."""
    t = one(conn, "SELECT * FROM share_thread WHERE id = %s", (thread_id,))
    states = newest(conn, [t["id"]])[t["id"]]
    p = one(conn, "SELECT * FROM profile WHERE id = %s", (t["profile_id"],)) if t["profile_id"] else None
    todo = _to_do(t, states, _decisions(conn, [t["id"]])[t["id"]], shared_entries.have(conn, p) if p else {}, shared_entries.ours_everywhere(conn))
    n = len(todo["decide"]) + len(todo["answer"]) + todo["verdict"]
    theirs = states.get(False)
    if p is None and theirs and theirs["withdrawn"] is None and not t["closed_at"]:
        n += 1                      # somebody has to say which profile it is
    conn.execute("UPDATE share_thread SET attention = %s, updated_at = now() WHERE id = %s", (n, t["id"]))
    return n


# -- lists -----------------------------------------------------------------------------------------------------

def waiting(conn: Conn, user: User) -> int:
    """For the badge: threads with something to decide that this person may open."""
    return value(conn, f"SELECT count(*) FROM share_thread t WHERE t.attention > 0 AND sharing_allowed() AND {SEEN}", access.params(user)) if user.can_write else 0


def _status(t: dict, theirs: dict | None) -> str:
    if t["closed_at"]:
        return "CLOSED"
    if theirs and theirs["withdrawn"] is not None:
        return "WITHDRAWN"
    if theirs and t["profile_id"] is None:
        return "TO_PLACE"
    if t["attention"]:
        return "TO_DECIDE"
    if not theirs and not t["our_number"]:
        return "DRAFT"
    return "SENDING" if t["our_number"] > t["delivered"] else "UP_TO_DATE"


def _said(s: dict | None) -> dict | None:
    """What one side said last, without its entries."""
    return s and {"number": s["number"], "at": s["at"], "written": s["written"], "label": s["label"], "verdict": s["verdict"], "note": s["note"], "withdrawn": s["withdrawn"],
                  "closed": s["closed"], "entries": len(s["entries"]), "unread": s["unread"], "by": s["by"], "kept_whole": s["kept"].get(WHOLE)}


def _shown(conn: Conn, user: User, rows: list[dict], *, similar: bool = False) -> list[dict]:
    """ShareThread."""
    states, refs = newest(conn, [t["id"] for t in rows]), views.refs(conn, user, [t["profile_id"] for t in rows])
    out = []
    for t in rows:
        theirs, ours = states[t["id"]].get(False), states[t["id"]].get(True)
        found = matches(conn, user, theirs) if similar and theirs and t["profile_id"] is None and not t["closed_at"] else []
        out.append({**{k: t[k] for k in ("id", "title", "kind", "classification", "started_by_us", "attention", "created_at", "updated_at", "closed_at", "closed_reason")},
                    "partner": {"id": t["partner_id"], "name": t["partner_name"], "state": t["partner_state"], "most": t["most"], "problem": t["partner_problem"],
                                "covers": t["covered"] if t["profile_id"] else None},
                    "profile": refs.get(t["profile_id"]), "status": _status(t, theirs), "theirs": _said(theirs), "ours": _said(ours),
                    "delivered": t["our_number"] > 0 and t["delivered"] == t["our_number"], "similar": found})
    return out


LISTS = {"todo": "t.attention > 0 AND t.closed_at IS NULL", "all": "true"}


def listing(conn: Conn, user: User, page, *, which: str = "todo", partner_id=None) -> dict:
    if which not in LISTS:
        raise invalid("Choose what waits for a decision, or everything.")
    where = f"{SEEN} AND ({LISTS[which]})" + (" AND t.partner_id = %(partner)s" if partner_id else "")
    p = access.params(user, partner=partner_id, limit=page.limit, offset=page.offset)
    rows = all_rows(conn, f"{_THREAD} WHERE {where} ORDER BY t.updated_at DESC, t.id LIMIT %(limit)s OFFSET %(offset)s", p)
    return {"rows": _shown(conn, user, rows, similar=True), "total": value(conn, f"SELECT count(*) FROM share_thread t WHERE {where}", p),
            "allowed": partners.allowed(conn), "partners": partners.for_sharing(conn, user) if user.can_write else []}


def matches(conn: Conn, user: User, state: dict) -> list[dict]:
    """Profiles this person may open that look like what a partner describes. Nobody else is told, and the partner least of all."""
    names, found = _names(state)
    return profiles._alike(conn, user, names, state["kind"], found)


def _names(state: dict) -> tuple[list[str], list]:
    es = state["entries"].values()
    return ([n for n in dict.fromkeys([state["title"], *(e["value"] for e in es if e["type"] == "alias")]) if n][:200],
            [f for f in (make(e["kind"], e["value"]) for e in es if e["type"] == "id" and e["held_by"] == "ACTOR") if f])


# -- side by side ----------------------------------------------------------------------------------------------

def thread(conn: Conn, user: User, thread_id) -> dict:
    """SharePage: one thread, and every other open one on the same profile, so that all firms stand side by side."""
    t, p = open_thread(conn, user, thread_id)
    rows = [t]
    if p:
        rows += all_rows(conn, f"{_THREAD} WHERE t.profile_id = %(pid)s AND t.id <> %(id)s AND t.closed_at IS NULL AND {SEEN} ORDER BY lower(x.name), t.created_at",
                         access.params(user, pid=p["id"], id=t["id"]))
    page = _board(conn, user, p, rows)
    for r in rows:
        if audit_first(conn, user, r["id"]):
            ledger.record(conn, user, "SHARE_OPENED", "share_thread", r["id"], r["profile_id"], partner=r["partner_name"])
    return page


def for_profile(conn: Conn, user: User, profile_id) -> dict:
    """SharePage of everything that is shared about one profile, and every entry that could be."""
    p = access.open_profile(conn, user, profile_id)
    rows = all_rows(conn, f"{_THREAD} WHERE t.profile_id = %(pid)s AND {SEEN} ORDER BY t.closed_at IS NOT NULL, lower(x.name), t.created_at",
                    access.params(user, pid=p["id"]))
    page = _board(conn, user, p, rows)
    profiles.opened(conn, user, p["id"])
    return page


def audit_first(conn: Conn, user: User, thread_id) -> bool:
    from correl8 import audit
    return audit.first_in(conn, audit.TEN, "share", user.id, str(thread_id))


def _board(conn: Conn, user: User, p: dict | None, rows: list[dict]) -> dict:
    ids = [t["id"] for t in rows]
    states, decided, us, firms = newest(conn, ids), _decisions(conn, ids), shared_entries.ours_everywhere(conn), _firms(conn)
    mine = {e["key"]: e for e in shared_entries.of_profile(conn, user, p)} if p else {}
    have = {k: e["digest"] for k, e in mine.items()}
    pictures = {(r["thread_id"], r["sha"]): r for r in all_rows(conn, """SELECT thread_id, encode(sha256, 'hex') AS sha, shown_id IS NOT NULL AS shown, note
                                                                          FROM share_file WHERE thread_id = ANY(%s)""", (ids,))}
    todo = {t["id"]: _to_do(t, states[t["id"]], decided[t["id"]], have, us) for t in rows}
    every: dict = {}
    for source in (mine, *((states[i].get(False) or {"entries": {}})["entries"] for i in ids)):
        for k, e in source.items():
            every.setdefault(k, e)
    lines = []
    for k, e in every.items():
        cells = []
        for t in rows:
            tid, theirs, ours = t["id"], states[t["id"]].get(False), states[t["id"]].get(True)
            entry, answer, d = theirs and theirs["entries"].get(k), theirs and theirs["answers"].get(k), decided[tid].get(k)
            sent, kept = bool(ours and k in ours["entries"]), decided[tid].get(OBJECTION + k)
            cells.append({
                "thread_id": tid, "entry": entry and _entry(entry, firms, us),
                "picture": entry and entry["type"] == "picture" and pictures.get((tid, entry["sha256"]), {"shown": False, "note": "The picture did not arrive with it."}),
                "same": bool(entry and have.get(k) == entry["digest"]), "from_us": bool(entry and set(entry["origin"]) <= us),
                "decision": d and {"decision": d["decision"], "reason": d["reason"], "by": views.person(d["decided_by"], d["by_name"]), "at": d["decided_at"],
                                   "changed": bool(entry and d["digest"] != entry["digest"])},
                "offered": k in t["offered"], "sent": sent, "stays": why_not(mine[k], t["partner_id"], t["most"], t["covered"]) if k in mine else None,
                "answer": answer and {"decision": answer["decision"], "reason": answer["reason"]} if sent else None,
                "kept": kept and {"reason": kept["reason"], "by": views.person(kept["decided_by"], kept["by_name"]), "at": kept["decided_at"]},
                "they_keep": (theirs or {"kept": {}})["kept"].get(k),
                "to_do": "DECIDE" if k in todo[tid]["decide"] else "ANSWER" if k in todo[tid]["answer"] else None})
        lines.append({"key": k, "type": e["type"], "group": e["group"], "ours": _entry(mine[k], firms, us) if k in mine else None, "cells": cells})
    order = {}
    for line in lines:              # answers to one question stay together, ours first
        order.setdefault(line["group"], len(order))
    lines.sort(key=lambda r: (KINDS.index(r["type"]), order[r["group"]], r["ours"] is None))
    threads = _shown(conn, user, rows, similar=True)
    for t, shown in zip(rows, threads, strict=True):
        kept = decided[t["id"]].get(OBJECTION + WHOLE)
        shown |= {"draft": _draft(conn, user, t, p, states[t["id"]], decided[t["id"]], mine),
                  "verdict_to_answer": todo[t["id"]]["verdict"],
                  "verdict_kept": kept and {"reason": kept["reason"], "by": views.person(kept["decided_by"], kept["by_name"]), "at": kept["decided_at"]}}
    return {"profile": p and views.refs(conn, user, [p["id"]]).get(p["id"]), "can_write": _may_write(conn, user, p), "threads": threads, "rows": lines,
            "allowed": partners.allowed(conn), "partners": partners.for_sharing(conn, user, p and p["id"]) if user.can_write else []}


def _may_write(conn: Conn, user: User, p: dict | None) -> bool:
    return user.can_write if p is None else profiles._may_write(conn, user, p)


def _entry(e: dict, firms: dict, us: set[str]) -> dict:
    return {**{k: v for k, v in e.items() if k not in ("norm", "origin", "from_partner", "stays", "digest")}, "words": in_words(e),
            "origin": ["us" if o in us else firms.get(o, "a firm you are not connected to") for o in e["origin"]]}


def _firms(conn: Conn) -> dict[str, str]:
    """{fingerprint: what we call them}, for every key a partner signed with."""
    return {r["f"]: r["name"] for r in all_rows(conn, """
        SELECT encode(sha256(public_key), 'hex') AS f, name FROM partner WHERE public_key IS NOT NULL
        UNION SELECT DISTINCT encode(sha256(s.signed_by), 'hex'), x.name FROM share_state s JOIN share_thread t ON t.id = s.thread_id JOIN partner x ON x.id = t.partner_id
               WHERE NOT s.ours""")}


def picture(conn: Conn, user: User, thread_id, sha256: str) -> bytes:
    """The copy the confined reader made. What arrived is never given to a browser."""
    t, _ = open_thread(conn, user, thread_id)
    row = one(conn, "SELECT shown_id FROM share_file WHERE thread_id = %s AND sha256 = %s", (t["id"], partners._hex(sha256)))
    if row is None or row["shown_id"] is None:
        raise not_found("That picture")
    with store.handle(store.get(conn, row["shown_id"])) as f:
        return f.read()


# -- our side, before it is sent -------------------------------------------------------------------------------

def start(conn: Conn, user: User, profile_id, partner_id, keys: list[str]) -> str:
    """A draft for one partner. Nothing is sent: `release` does that. One that is open for the same two takes the entries."""
    partners.need_allowed(conn)
    p = access.open_profile(conn, user, profile_id, write=True)
    _may_share(user, p)
    firm = one(conn, "SELECT id, name, state, most FROM partner WHERE id = %s", (partner_id,))
    if firm is None or firm["state"] != "ACTIVE":
        raise conflict("That firm is not connected now. Choose another, or ask an administrator.")
    had = value(conn, "SELECT id FROM share_thread WHERE partner_id = %s AND profile_id = %s AND closed_at IS NULL ORDER BY created_at LIMIT 1", (firm["id"], p["id"]))
    if had:
        offer(conn, user, had, add=keys, drop=[])
        conn.execute("UPDATE share_thread SET withdrawn_at = NULL, withdrawn_reason = '' WHERE id = %s", (had,))
        return had
    chosen = _may_go(conn, user, p, firm["id"], firm["most"], keys)
    if not chosen:
        raise invalid("Choose at least one entry to share.")
    tid = uuid.uuid4()
    conn.execute("""INSERT INTO share_thread (id, partner_id, started_by_us, profile_id, title, kind, classification, offered) VALUES (%s, %s, true, %s, %s, %s, %s, %s)""",
                 (tid, firm["id"], p["id"], p["display_name"], p["kind"], p["classification"], chosen))
    ledger.record(conn, user, "SHARE_DRAFTED", "share_thread", tid, p["id"], partner=firm["name"], entries=len(chosen))
    return tid


def _may_share(user: User, p: dict | None) -> None:
    if p and p["visibility"] == "RESTRICTED" and p["owner_id"] != user.id:
        raise Refused(403, "Only the owner of a restricted profile can share it. Ask them.")


def _may_go(conn: Conn, user: User, p: dict, partner_id, most: str | None, keys: list[str]) -> list[str]:
    if keys and not partners.covers(conn, partner_id, p["id"]):
        raise conflict(shared_entries.NOT_CHOSEN)
    mine = {e["key"]: e for e in shared_entries.of_profile(conn, user, p)}
    wrong = [f"{in_words(mine[k])[:150]}: {said}" if k in mine else "An entry that is no longer on the profile, or that you cannot open."
             for k in keys if (said := why_not(mine[k], partner_id, most, True) if k in mine else "gone")]
    if wrong:
        raise conflict("Some of that cannot be shared, so nothing was changed.", list(dict.fromkeys(wrong))[:20])
    return list(dict.fromkeys(keys))


def offer(conn: Conn, user: User, thread_id, *, add: list[str], drop: list[str]) -> None:
    """Which entries of ours go with the next release."""
    t, p = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    if p is None:
        raise conflict("Say first which of your profiles this is.")
    _may_share(user, p)
    wanted = [k for k in t["offered"] if k not in drop]
    wanted += [k for k in _may_go(conn, user, p, t["partner_id"], t["most"], add) if k not in wanted]
    if len(wanted) > MOST:
        raise conflict(f"One share holds {MOST} entries at most.")
    conn.execute("UPDATE share_thread SET offered = %s, updated_at = now() WHERE id = %s", (wanted, t["id"]))
    if set(wanted) != set(t["offered"]):
        ledger.record(conn, user, "SHARE_CHANGED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"],
                      added=len(set(wanted) - set(t["offered"])), removed=len(set(t["offered"]) - set(wanted)))
    _count(conn, t["id"])


def say(conn: Conn, user: User, thread_id, changes: dict) -> None:
    """Our word on the whole profile, and a note to them: `verdict`, `verdict_reason`, `note`. Only what was sent is changed."""
    t, _ = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    new = {k: (v or None if k == "verdict" else (v or "").strip()) for k, v in changes.items() if k in ("verdict", "verdict_reason", "note")}
    after = t | new
    if after["verdict"] is not None and after["verdict"] not in VERDICTS:
        raise invalid("Say that it is adequate, or that it is not.")
    if after["verdict"] == "NOT_ADEQUATE" and not after["verdict_reason"]:
        raise invalid("Say why it is not adequate. They read it and decide for themselves.")
    if after["verdict"] is None:
        new["verdict_reason"] = ""
    new = {k: v for k, v in new.items() if v != t[k]}
    if new:
        conn.execute(f"UPDATE share_thread SET {', '.join(f'{k} = %({k})s' for k in new)}, updated_at = now() WHERE id = %(id)s", new | {"id": t["id"]})
        ledger.record(conn, user, "SHARE_CHANGED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], fields=sorted(new),
                      **({"verdict": new["verdict"]} if "verdict" in new else {}))


def _content(conn: Conn, t: dict, p: dict | None, states: dict, decided: dict, mine: dict) -> tuple[dict, str, list[dict]]:
    """(what the next state would say, the strictest label of what is ours in it, what was chosen and cannot go)."""
    theirs, over = states.get(False), t["withdrawn_at"] or t["closed_at"]
    go, held = [], []
    for k in [] if over else t["offered"]:
        said = why_not(mine[k], t["partner_id"], t["most"], t["covered"]) if k in mine else "It is no longer on the profile, or you cannot open it."
        if said:
            held.append({"key": k, "what": in_words(mine[k]) if k in mine else "An entry that is gone", "why": said})
        else:
            go.append(mine[k])
    own = access.strictest("CLEAR", *(e["label"] for e in go))
    out = {"v": 1, "title": p["display_name"] if go else "", "kind": t["kind"], "label": access.strictest(own, theirs["label"]) if theirs else own,
           "entries": [shared_entries.outgoing(e) for e in go],
           "answers": sorted(({"key": k, "decision": d["decision"], "reason": d["reason"], "digest": d["digest"]} for k, d in decided.items()
                              if d["decision"] != "KEPT" and theirs and k in theirs["entries"]), key=lambda a: a["key"]),
           "kept": sorted(({"key": k.removeprefix(OBJECTION), "reason": d["reason"]} for k, d in decided.items() if d["decision"] == "KEPT"), key=lambda a: a["key"]),
           "verdict": {"value": t["verdict"], "reason": t["verdict_reason"]} if t["verdict"] else None, "note": t["note"],
           "withdrawn": t["withdrawn_reason"] if t["withdrawn_at"] else None, "closed": t["closed_reason"] if t["closed_at"] else None}
    return out, own, held


def _mark(content: dict) -> str:
    return hashlib.sha256(canonical(content)).hexdigest()


def _last_mark(conn: Conn, thread_id) -> str | None:
    """Of what we said last, without what changes each time."""
    body = value(conn, "SELECT body FROM share_state WHERE thread_id = %s AND ours ORDER BY number DESC LIMIT 1", (thread_id,))
    return body and _mark({k: v for k, v in json.loads(bytes(body)).items() if k not in ("thread", "number", "at", "from", "to", "seen")})


def _draft(conn: Conn, user: User, t: dict, p: dict | None, states: dict, decided: dict, mine: dict) -> dict:
    """ShareDraft: what Send would do."""
    content, own, held = _content(conn, t, p, states, decided, mine)
    last = _last_mark(conn, t["id"])
    empty = not (content["entries"] or content["answers"] or content["kept"] or content["verdict"] or content["note"] or content["withdrawn"] is not None
                 or content["closed"] is not None)
    newest_ours = states.get(True)
    return {"offered": t["offered"], "verdict": t["verdict"], "verdict_reason": t["verdict_reason"], "note": t["note"], "withdrawn": bool(t["withdrawn_at"]),
            "label": content["label"], "entries": len(content["entries"]), "held": held, "mark": _mark(content),
            "changed": (last != _mark(content) or bool(newest_ours and newest_ours["number"] < t["our_number"])) and not (empty and last is None),
            "why_not": _why_not_now(conn, user, t, p, own)}


def _why_not_now(conn: Conn, user: User, t: dict, p: dict | None, own: str) -> str | None:
    if not partners.allowed(conn):
        return "Sharing with other firms is off."
    if t["partner_state"] != "ACTIVE":
        return f"The connection with {t['partner_name']} is {partners.STATES[t['partner_state']].lower()}."
    if t["most"] is None:
        return f"Nothing may leave for {t['partner_name']} yet. An administrator allows it under Sharing, API access."
    if TLP.index(own) > TLP.index(t["most"]):
        return f"It is {LABELS['tlp'][own]}, and {t['partner_name']} gets {LABELS['tlp'][t['most']]} at most."
    if p and p["visibility"] == "RESTRICTED" and p["owner_id"] != user.id:
        return "Only the owner of a restricted profile can share it."
    return None


def preview(conn: Conn, user: User, thread_id) -> dict:
    """SharePreview: word for word what would leave, before anybody presses Send."""
    t, p = open_thread(conn, user, thread_id)
    states, decided = newest(conn, [t["id"]])[t["id"]], _decisions(conn, [t["id"]])[t["id"]]
    mine = {e["key"]: e for e in shared_entries.of_profile(conn, user, p)} if p else {}
    content, own, held = _content(conn, t, p, states, decided, mine)
    theirs = states.get(False)
    return {"partner": t["partner_name"], "title": content["title"], "label": content["label"], "mark": _mark(content), "held": held, "why_not": _why_not_now(conn, user, t, p, own),
            "entries": [{"type": e["type"], "words": in_words(e), "label": e["label"], "confidence": e.get("confidence"), "sources": e.get("sources")}
                        for e in (mine[k] for k in t["offered"] if k in mine and k not in {h["key"] for h in held})] if content["entries"] else [],
            "answers": [{"decision": a["decision"], "reason": a["reason"], "words": in_words(theirs["entries"][a["key"]])} for a in content["answers"]],
            "kept": [{"reason": k["reason"], "words": "The profile as a whole" if k["key"] == WHOLE else in_words(mine[k["key"]]) if k["key"] in mine else "An entry that is gone"}
                     for k in content["kept"]],
            "verdict": content["verdict"], "note": content["note"], "withdrawn": content["withdrawn"], "closed": content["closed"]}


def release(conn: Conn, user: User, thread_id, mark: str) -> dict:
    """Sign what the preview showed and queue it. `mark` is the preview's: if anything moved since, nothing is sent."""
    access.need_fresh(user)
    partners.need_allowed(conn)
    t, p = open_thread(conn, user, thread_id, write=True)
    states, decided = newest(conn, [t["id"]])[t["id"]], _decisions(conn, [t["id"]])[t["id"]]
    mine = {e["key"]: e for e in shared_entries.of_profile(conn, user, p)} if p else {}
    content, own, _ = _content(conn, t, p, states, decided, mine)
    if said := _why_not_now(conn, user, t, p, own):
        raise conflict(f"Nothing was sent. {said}")
    if _mark(content) != mark:
        raise conflict("Something changed since you looked at it, so nothing was sent. Look at it again, then send it.")
    if t["our_number"] == 0 and t["started_by_us"] and not content["entries"]:
        raise invalid("Choose at least one entry to share.")
    if sum(e["size"] for e in content["entries"] if e["type"] == "picture") > PICTURES:
        raise conflict(f"The pictures come to more than {PICTURES // (1024 * 1024)} MB. Leave some out.")
    key, number = signing.current(conn), t["our_number"] + 1
    theirs_key = value(conn, "SELECT public_key FROM partner WHERE id = %s", (t["partner_id"],))
    body = canonical(content | {"thread": str(t["id"]), "number": number, "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "from": key.fingerprint,
                                "to": signing.fingerprint(bytes(theirs_key)), "seen": t["their_number"]})
    if len(body) > BODY:
        raise conflict("That is more than one share holds. Leave some entries out.")
    digest, signature = hashlib.sha256(body).digest(), signing.sign(conn, _SIGNED + body)[1]
    conn.execute("""INSERT INTO share_state (thread_id, ours, number, label, body, sha256, signature, signed_by, made_by) VALUES (%s, true, %s, %s, %s, %s, %s, %s, %s)""",
                 (t["id"], number, own, body, digest, signature, key.public, user.id))
    conn.execute("""UPDATE share_thread SET our_number = %s, updated_at = now(), title = CASE WHEN started_by_us AND %s <> '' THEN %s ELSE title END,
                           classification = greatest(classification, %s::tlp) WHERE id = %s""", (number, content["title"], content["title"], content["label"], t["id"]))
    ledger.record(conn, user, "SHARE_RELEASED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], number=number, sha256=digest.hex(), label=content["label"],
                  entries=len(content["entries"]), answers=len(content["answers"]), **({"verdict": t["verdict"]} if t["verdict"] else {}),
                  **({"withdrawn": True} if t["withdrawn_at"] else {}), **({"closed": True} if t["closed_at"] else {}))
    _count(conn, t["id"])
    jobs.enqueue(conn, "partner_sync", {"partner_id": str(t["partner_id"])}, user=user)
    return _shown(conn, user, [_one(conn, user, t["id"])])[0]


def withdraw(conn: Conn, user: User, thread_id, reason: str) -> None:
    """Say that we no longer stand by what we shared. They are told when it is released. Nobody can make them delete it."""
    t, p = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    _may_share(user, p)
    if t["our_number"] == 0:
        raise conflict("Nothing was sent yet. Remove the draft instead.")
    if t["withdrawn_at"]:
        raise conflict("This was withdrawn already.")
    if not reason.strip():
        raise invalid("Say why you withdraw it. They are told.")
    conn.execute("UPDATE share_thread SET withdrawn_at = now(), withdrawn_reason = %s, offered = '{}', updated_at = now() WHERE id = %s", (reason.strip()[:2000], t["id"]))
    ledger.record(conn, user, "SHARE_WITHDRAWN", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], reason=reason.strip()[:2000])
    _count(conn, t["id"])


def close(conn: Conn, user: User, thread_id, reason: str) -> None:
    """Decline it, or go on with it no more. What was taken stays."""
    t, _ = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    if t["our_number"] == 0 and t["their_number"] == 0:
        conn.execute("DELETE FROM share_thread WHERE id = %s", (t["id"],))      # a draft nobody saw
        ledger.record(conn, user, "SHARE_CLOSED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], draft=True)
        return
    if not reason.strip():
        raise invalid("Say why you close it.")
    conn.execute("UPDATE share_thread SET closed_at = now(), closed_by = %s, closed_reason = %s, attention = 0, updated_at = now() WHERE id = %s",
                 (user.id, reason.strip()[:2000], t["id"]))
    # What is declined before it was put to a profile leaves no pictures behind. The signed words stay, as the record of what was sent here.
    gone = all_rows(conn, "DELETE FROM share_file WHERE thread_id = %s RETURNING blob_id, shown_id", (t["id"],)) if t["profile_id"] is None else []
    for blob_id in (i for r in gone for i in (r["blob_id"], r["shown_id"]) if i):
        store.delete(conn, {"id": blob_id})
    ledger.record(conn, user, "SHARE_CLOSED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], reason=reason.strip()[:2000],
                  **({"pictures_deleted": len(gone)} if gone else {}))


def reopen(conn: Conn, user: User, thread_id) -> None:
    t, _ = open_thread(conn, user, thread_id, write=True)
    if not t["closed_at"]:
        raise conflict("This is open already.")
    conn.execute("UPDATE share_thread SET closed_at = NULL, closed_by = NULL, closed_reason = '', updated_at = now() WHERE id = %s", (t["id"],))
    ledger.record(conn, user, "SHARE_REOPENED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"])
    _count(conn, t["id"])


# -- what they say, decided here -------------------------------------------------------------------------------

def place(conn: Conn, user: User, thread_id, profile_id) -> None:
    """Say which of our profiles this is about. It changes nothing on it."""
    t, _ = open_thread(conn, user, thread_id)
    _going_on(t)
    if t["started_by_us"]:
        raise conflict("You started this from a profile of yours, so it stays with that one.")
    p = access.open_profile(conn, user, profile_id, write=True)
    conn.execute("SELECT 1 FROM share_thread WHERE id = %s FOR NO KEY UPDATE", (t["id"],))
    if value(conn, "SELECT 1 FROM share_decision WHERE thread_id = %s AND decision = 'TAKEN'", (t["id"],)) and str(t["profile_id"]) != str(p["id"]):
        raise conflict("Entries were added to the profile it is with now, so it stays there.")
    conn.execute("UPDATE share_thread SET profile_id = %s, offered = '{}' WHERE id = %s", (p["id"], t["id"]))
    ledger.record(conn, user, "SHARE_PLACED", "share_thread", t["id"], p["id"], partner=t["partner_name"])
    _count(conn, t["id"])


def new_profile(conn: Conn, user: User, thread_id, *, subject_basis: str, keys: list[str], number: int, display_name: str = "", classification: str | None = None,
                visibility: str = "TEAM", force: bool = False) -> dict:
    """{profile_id, taken, refused}: a profile of our own, begun with what we choose of theirs."""
    t, _ = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    if t["profile_id"]:
        raise conflict("This is with one of your profiles already.")
    _looked(t, number)
    made = profiles.create(conn, user, kind=t["kind"], display_name=display_name.strip() or t["title"], subject_basis=subject_basis,
                           classification=access.strictest(classification or "CLEAR", t["classification"]), visibility=visibility, force=force)
    pid = made["id"]
    conn.execute("UPDATE share_thread SET profile_id = %s WHERE id = %s", (pid, t["id"]))
    ledger.record(conn, user, "SHARE_PLACED", "share_thread", t["id"], pid, partner=t["partner_name"], new=True)
    _count(conn, t["id"])
    return {"profile_id": pid} | (take(conn, user, thread_id, keys, number=number) if keys else {"taken": [], "refused": []})


def _theirs(conn: Conn, t: dict) -> dict:
    said = newest(conn, [t["id"]])[t["id"]].get(False)
    if said is None:
        raise conflict(f"{t['partner_name']} has not said anything on this yet.")
    return said


def _wanted(said: dict, keys: list[str]) -> list[dict]:
    gone = [k for k in keys if k not in said["entries"]]
    if gone or not keys:
        raise conflict("They changed what they say a moment ago. Look at it again." if gone else "Choose at least one entry.")
    return [said["entries"][k] for k in dict.fromkeys(keys)]


def _decide(conn: Conn, user: User, t: dict, e: dict, decision: str, reason: str = "", *, key: str | None = None, digest: str | None = None, us: set[str] = frozenset()) -> None:
    conn.execute("""INSERT INTO share_decision (thread_id, key, decision, entry, digest, reason, origin, label, decided_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (thread_id, key) DO UPDATE SET decision = EXCLUDED.decision, entry = EXCLUDED.entry, digest = EXCLUDED.digest, reason = EXCLUDED.reason,
                                origin = EXCLUDED.origin, label = EXCLUDED.label, decided_by = EXCLUDED.decided_by, decided_at = now()""",
                 (t["id"], key or e["key"], decision, Jsonb(e), digest or e["digest"], reason, sorted(set(e.get("origin", ())) - us), e.get("label", "AMBER"), user.id))


def deny(conn: Conn, user: User, thread_id, keys: list[str], reason: str, *, number: int) -> None:
    """Not ours to say. They are told, with the reason, when it is released."""
    t, p = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    _looked(t, number)
    if not reason.strip():
        raise invalid("Say why. They read it, and can answer.")
    es, have, decided = _wanted(_theirs(conn, t), keys), shared_entries.have(conn, p) if p else {}, _decisions(conn, [t["id"]])[t["id"]]
    still = [in_words(e)[:150] for e in es if have.get(e["key"]) == e["digest"] and decided.get(e["key"], {}).get("decision") == "TAKEN"]
    if still:
        raise conflict("You added this to your profile, and it is still there. Remove it there first.", still[:20])
    for e in es:
        _decide(conn, user, t, e, "DENIED", reason.strip()[:2000])
    ledger.record(conn, user, "SHARE_DENIED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], entries=[e["key"] for e in es][:200], reason=reason.strip()[:2000])
    _count(conn, t["id"])


def undecide(conn: Conn, user: User, thread_id, keys: list[str]) -> None:
    """Take a denial, or a kept entry, back to open."""
    t, _ = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    gone = all_rows(conn, "DELETE FROM share_decision WHERE thread_id = %s AND key = ANY(%s) AND decision <> 'TAKEN' RETURNING key", (t["id"], keys))
    if not gone:
        raise conflict("There is no denial to take back. What you added is removed on the profile itself.")
    ledger.record(conn, user, "SHARE_UNDECIDED", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], entries=[r["key"] for r in gone][:200])
    _count(conn, t["id"])


def keep(conn: Conn, user: User, thread_id, key: str, reason: str = "", *, number: int) -> None:
    """Keep ours against what they say of it. `key` is one of our entries, or `verdict` for the profile as a whole. Nothing on the profile changes."""
    t, _ = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    _looked(t, number)
    said = _theirs(conn, t)
    against = said["verdict"] if key == WHOLE else said["answers"].get(key)
    if against is None or key == WHOLE and against["value"] != "NOT_ADEQUATE" or key != WHOLE and against["decision"] != "DENIED":
        raise conflict("They do not object to that now.")
    _decide(conn, user, t, {"key": key, "objection": against}, "KEPT", reason.strip()[:2000], key=OBJECTION + key, digest=_objection(against))
    ledger.record(conn, user, "SHARE_KEPT", "share_thread", t["id"], t["profile_id"], partner=t["partner_name"], entry=key, **({"reason": reason.strip()[:2000]} if reason.strip() else {}))
    _count(conn, t["id"])


# -- taking ----------------------------------------------------------------------------------------------------

#: Kinds that go onto the page as they are, with no label of their own.
_BARE = ("alias", "role", "language", "status", "summary")


def take(conn: Conn, user: User, thread_id, keys: list[str], *, number: int) -> dict:
    """{taken: [key], refused: [{key, what, why}]}. Each entry becomes ours and rests on a text that says who told us. What cannot be added is
    named and the rest goes on."""
    t, p = open_thread(conn, user, thread_id, write=True)
    _going_on(t)
    _looked(t, number)
    if p is None:
        raise conflict("Say first which of your profiles this is, or make a new one from it.")
    said, us = _theirs(conn, t), shared_entries.ours_everywhere(conn)
    if said["withdrawn"] is not None:
        raise conflict(f"{t['partner_name']} withdrew this, so nothing can be added from it. They said: {said['withdrawn']}")
    es, refused, go = _wanted(said, keys), [], []
    for e in es:
        if set(e["origin"]) <= us:
            refused.append({"key": e["key"], "what": in_words(e)[:300], "why": "It began with you, so it is no new support."})
        elif e["type"] in _BARE and TLP.index(e["label"]) > TLP.index(p["classification"]):
            refused.append({"key": e["key"], "what": in_words(e)[:300],
                            "why": f"It is {LABELS['tlp'][e['label']]} and this profile is {LABELS['tlp'][p['classification']]}. Raise the profile's label first."})
        else:
            go.append(e)
    batches: dict = {}
    for e in go:
        batches.setdefault((tuple(o for o in e["origin"] if o not in us), e["label"]), []).append(e)
    # Files go to storage before the first ledger row, which everybody else's rows wait for.
    texts = {b: _receipt(conn, t, said, b, es_) for b, es_ in batches.items()}
    ready = {b: items.ready_text(conn, user, text) for b, text in texts.items()}
    pictures = _pictures(conn, user, t, [e for e in go if e["type"] == "picture"])
    taken = []
    try:
        for (origin, label), es_ in batches.items():
            group, receipt = _source(conn, origin), None
            if any(e["type"] != "picture" for e in es_):
                receipt = items.add_text(conn, user, p["id"], title=f"Shared by {t['partner_name']}", body=texts[origin, label], provenance_class="THIRD_PARTY",
                                         authority=t["partner_name"], classification=label, ready=ready[origin, label])
                _came_from(conn, user, receipt["id"], t, said, origin, label, group)
            for e in es_:
                try:
                    with conn.transaction():
                        _apply(conn, user, t, p["id"], e, receipt, group, pictures)
                        _decide(conn, user, t, e, "TAKEN", us=us)
                    taken.append(e)
                except Refused as exc:
                    refused.append(shared_entries.refusal(e, exc))
    finally:
        for received, _ in pictures.values():
            if os.path.exists(received.path):
                os.unlink(received.path)
    if not taken:
        raise conflict("Nothing was added.", [f"{r['what'][:150]}: {r['why']}" for r in refused][:20])
    ledger.record(conn, user, "SHARE_TAKEN", "share_thread", t["id"], p["id"], partner=t["partner_name"], number=said["number"], entries=[e["key"] for e in taken][:200],
                  refused=len(refused))
    _count(conn, t["id"])
    return {"taken": [e["key"] for e in taken], "refused": refused}


def _receipt(conn: Conn, t: dict, said: dict, batch: tuple, es: list[dict]) -> str:
    """The text that says who told us what. Two are never the same: each names its state and the moment."""
    firms, (origin, label) = _firms(conn), batch
    began = ", ".join(sorted({firms.get(o, f"a firm you are not connected to (key {o[:16]})") for o in origin}))
    lines = [f"{t['partner_name']} told us this through a Correl8 connection, about {t['title']}.",
             f"Their statement {said['number']}{' of ' + said['at'] if said['at'] else ''}, SHA-256 {said['sha256']}.",
             f"Label: {LABELS['tlp'][label]}. It began with: {began}.", f"Added here {dt.datetime.now(dt.UTC).isoformat()}.", ""]
    for e in es:
        graded = f" Their grade: {LABELS['confidence'][e['confidence']].lower()}, from {e['sources']} {'source' if e['sources'] == 1 else 'sources'}." if e.get("confidence") else \
            " They have not graded it." if "sources" in e else ""
        lines.append(f"- {in_words(e)}.{graded}")
    return "\n".join(lines)


def _source(conn: Conn, origin: tuple) -> uuid.UUID:
    """Everything that began with one firm is one source here, whoever passed it on and whatever key it signed with since."""
    keys = {r["f"] for r in all_rows(conn, """
        WITH k AS (SELECT t.partner_id, encode(sha256(s.signed_by), 'hex') AS f FROM share_state s JOIN share_thread t ON t.id = s.thread_id WHERE NOT s.ours
                   UNION SELECT id, encode(sha256(public_key), 'hex') FROM partner WHERE public_key IS NOT NULL)
        SELECT DISTINCT b.f FROM k a JOIN k b USING (partner_id) WHERE a.f = ANY(%s)""", (list(origin),))} | set(origin)
    had = value(conn, "SELECT i.origin_group FROM share_receipt r JOIN item i ON i.id = r.item_id WHERE r.origin && %s ORDER BY i.created_at, i.id LIMIT 1", (sorted(keys),))
    return had or uuid.uuid5(_SOURCES, min(origin))


def _came_from(conn: Conn, user: User, item_id, t: dict, said: dict, origin: tuple, label: str, group: uuid.UUID) -> None:
    items.regroup(conn, user, [item_id], group)
    conn.execute("INSERT INTO share_receipt (item_id, thread_id, number, origin, label) VALUES (%s, %s, %s, %s, %s)", (item_id, t["id"], said["number"], list(origin), label))


def _pictures(conn: Conn, user: User, t: dict, es: list[dict]) -> dict:
    """{sha256: (the file on local disk, its own stored copy)}. The caller removes the local files."""
    out: dict = {}
    for e in es:
        blob_id = value(conn, "SELECT blob_id FROM share_file WHERE thread_id = %s AND sha256 = %s", (t["id"], bytes.fromhex(e["sha256"])))
        if blob_id is None:
            continue
        with store.handle(store.get(conn, blob_id)) as f:
            received = store.receive(f, PICTURE)
        out[e["sha256"]] = received, store.put(conn, received, where=store.POSSIBLES, media_type="image/webp", filename=None, created_by=user.id)
    return out


def _apply(conn: Conn, user: User, t: dict, pid, e: dict, receipt: dict | None, group: uuid.UUID, pictures: dict) -> None:
    """One entry onto the profile, through the same functions a person's own work goes through."""
    from correl8 import claims, events, groups
    kind, rests = e["type"], [receipt["id"]] if receipt else []
    if kind == "alias":
        profiles.add_alias(conn, user, pid, e["value"], f"From {t['partner_name']}.")
    elif kind == "id":
        had = value(conn, "SELECT id FROM account WHERE profile_id = %s AND type = %s AND norm = %s", (pid, e["kind"], e["norm"]))
        if had:
            profiles.change_account(conn, user, had, {"held_by": e["held_by"], "holder": e["holder"]})
        else:
            profiles.add_account(conn, user, pid, type=e["kind"], value=e["value"], platform=e["platform"], held_by=e["held_by"], holder=e["holder"],
                                 first_seen=_day(e["first_seen"]), last_seen=_day(e["last_seen"]), item_id=rests[0])
    elif kind in ("role", "language"):
        column = {"role": "roles", "language": "languages"}[kind]
        profiles.change(conn, user, pid, {column: [*value(conn, f"SELECT {column} FROM profile WHERE id = %s", (pid,)), e["value"]]})
    elif kind in ("status", "summary"):
        profiles.change(conn, user, pid, {kind: e["value"]})
    elif kind == "claim":
        # Without their grade: what we think of it has to be earned here. Theirs is in the text it rests on.
        claims.create(conn, user, pid, section=e["section"], label=e["about"], value_=e["value"], stance=e["stance"], valid_from=_day(e["valid_from"]),
                      valid_to=_day(e["valid_to"]), classification=receipt["classification"], items=rests)
    elif kind == "event":
        events.create(conn, user, title=e["title"], kind=e["kind"], starts_on=_day(e["starts_on"]), ends_on=_day(e["ends_on"]), precision=e["precision"], summary=e["summary"],
                      location=e["location"], classification=receipt["classification"], participants=[{"profile_id": pid, "name": "", "part": e["part"]}], item_ids=rests)
    elif kind == "tie":
        groups.add(conn, user, pid, type=e["relation"], direction=e["direction"], other_name=e["name"], role=e["role"], valid_from=_day(e["valid_from"]),
                   valid_to=_day(e["valid_to"]), item_ids=rests)
    else:
        if e["sha256"] not in pictures:
            raise conflict("The picture did not arrive with it. Ask them to send it again.")
        received, blob = pictures[e["sha256"]]
        row = items.add_file(conn, user, pid, received, kind="IMAGE", media_type="image/webp", filename=None, title=e["title"], classification=e["label"],
                             provenance_class="THIRD_PARTY", authority=t["partner_name"], branding=e["branding"], origin_group=group, blob=blob)
        _came_from(conn, user, row["id"], t, {"number": t["their_number"]}, tuple(e["origin"]), e["label"], group)


def _day(text: str | None) -> dt.date | None:
    return dt.date.fromisoformat(text) if text else None


# -- the two halves of a call ----------------------------------------------------------------------------------

def outbox(conn: Conn, firm: dict) -> dict:
    """What we have for this partner: the newest of each thread they do not have, its pictures, and which of theirs we hold. Only what may leave
    now: a limit that was lowered, or a profile that is no longer chosen for them, holds back what was released before."""
    states, files, size, more = [], {}, 0, False
    rows = all_rows(conn, """SELECT s.*, t.delivered FROM share_thread t JOIN share_state s ON s.thread_id = t.id AND s.ours AND s.number = t.our_number
                              WHERE t.partner_id = %s AND t.our_number > t.delivered AND s.label <= %s::tlp
                                AND (NOT s.holds OR partner_may_get(t.partner_id, t.profile_id)) ORDER BY s.at, t.id LIMIT %s""",
                    (firm["id"], firm["most"], AT_ONCE + 1)) if firm["state"] == "ACTIVE" and firm["most"] else []
    for r in rows:
        wanted = _new_pictures(conn, r)
        weight = len(bytes(r["body"])) + sum(len(b) for b in wanted.values())
        if len(states) == AT_ONCE or states and size + weight > PICTURES + BODY:
            more = True
            break
        size += weight
        files |= {sha: base64.b64encode(b).decode() for sha, b in wanted.items()}
        states.append({"body": base64.b64encode(bytes(r["body"])).decode(), "signature": bytes(r["signature"]).hex(), "key": bytes(r["signed_by"]).hex()})
    return {"v": 1, "name": partners.our_name(conn), "states": states, "files": files, "more": more,
            "got": {str(r["id"]): r["their_number"] for r in all_rows(conn, "SELECT id, their_number FROM share_thread WHERE partner_id = %s", (firm["id"],))}}


def _new_pictures(conn: Conn, r: dict) -> dict[str, bytes]:
    """The pictures of a state that were not in the last one they have."""
    def named(body) -> dict:
        return {e["sha256"]: e for e in parse(bytes(body))["entries"].values() if e["type"] == "picture"} if body else {}
    wanted = named(r["body"])
    for sha in named(value(conn, "SELECT body FROM share_state WHERE thread_id = %s AND ours AND number = %s", (r["thread_id"], r["delivered"]))) if wanted else ():
        wanted.pop(sha, None)
    out = {}
    for sha in wanted:
        # Ours goes as the clean copy, and one that came from another firm as it came.
        row = one(conn, """SELECT b.* FROM item i JOIN share_thread t ON t.profile_id = i.profile_id JOIN blob b ON b.id IN (i.display_blob_id, i.blob_id)
                            WHERE t.id = %s AND b.sha256 = %s AND b.deleted_at IS NULL AND i.state <> 'RULED_OUT' AND i.purged_at IS NULL
                              AND (b.id = i.display_blob_id OR EXISTS (SELECT 1 FROM share_receipt r WHERE r.item_id = i.id)) LIMIT 1""", (r["thread_id"], bytes.fromhex(sha)))
        if row:
            try:
                with store.handle(row) as f:
                    out[sha] = f.read()
            except (crypto.Tampered, store.Away):
                log.warning("a picture of thread %s could not be read and goes without", r["thread_id"])
    return out


def absorb(conn: Conn, firm: dict, said: dict) -> dict:
    """Keep what a partner sent. Runs inside `partners.guarded`: nothing here can reach a profile. {problems: [words]} is what they are told."""
    if not conn.execute("SELECT current_setting('correl8.partner', true) AS on").fetchone()["on"]:
        raise RuntimeError("a partner's words are only taken in where they cannot change a profile")
    raw, files, got, problems = said.get("states") or [], said.get("files") or {}, said.get("got") or {}, []
    if not isinstance(raw, list) or len(raw) > AT_ONCE or not isinstance(files, dict) or not isinstance(got, dict) or len(got) > 50_000:
        raise invalid("That message does not have the right form.")
    _delivered(conn, firm, got)
    name = " ".join(str(said.get("name") or "").split())[:120]
    if name and name != firm["their_name"]:
        conn.execute("UPDATE partner SET their_name = %s WHERE id = %s", (name, firm["id"]))
    kept, mine = [], shared_entries.ours_everywhere(conn)
    weight = value(conn, """SELECT coalesce((SELECT sum(octet_length(s.body)) FROM share_state s JOIN share_thread t ON t.id = s.thread_id
                                               WHERE t.partner_id = %(p)s AND NOT s.ours AND s.at > now() - interval '1 day'), 0)
                                 + coalesce((SELECT sum(b.size) FROM share_file f JOIN share_thread t ON t.id = f.thread_id JOIN blob b ON b.id = f.blob_id
                                              WHERE t.partner_id = %(p)s AND b.created_at > now() - interval '1 day'), 0)""", {"p": firm["id"]})
    room = NEW_A_DAY - value(conn, "SELECT count(*) FROM share_thread WHERE partner_id = %s AND NOT started_by_us AND created_at > now() - interval '1 day'", (firm["id"],))
    for r in raw:
        try:
            if (found := _checked(conn, firm, r, mine)) is None:
                continue
            if found[4] is None and (room := room - 1) < 0:
                raise Unreadable(f"No more than {NEW_A_DAY} new shares are taken in a day.")
            if found[0]["thread"] in {k[0]["thread"] for k in kept}:
                raise Unreadable("Two states of one share came in one call.")
            weight += len(found[1]) + sum(e["size"] for e in found[0]["entries"].values() if e["type"] == "picture" and e["sha256"] in files)
            if weight > A_DAY:
                raise Unreadable(f"No more than {A_DAY // (1024 * 1024)} MB are taken in a day. Send it again tomorrow.")
            kept.append(found)
        except Unreadable as exc:
            problems.append(str(exc))
    _keep_files(conn, kept, files)
    for s, body, signature, signer, t in kept:
        _keep_state(conn, firm, s, body, signature, signer, t)
    return {"problems": sorted(set(problems))}


def _checked(conn: Conn, firm: dict, r, mine: set[str]) -> tuple | None:
    """(the state, its bytes, signature and key, the thread as it is here) for one that is new and theirs, None for one we have, or `Unreadable`."""
    try:
        body, signature, signer = base64.b64decode(r["body"], validate=True), bytes.fromhex(r["signature"]), bytes.fromhex(r["key"])
    except (KeyError, TypeError, ValueError, binascii.Error):
        raise Unreadable("A state could not be read.") from None
    if signer != bytes(firm["public_key"]):
        if len(signer) == 32 and signing.verifies(signer, signature, _SIGNED + body):
            partners.offered(conn, firm, signer)
        raise Unreadable("Your signing key is not the one that was compared here. It waits for an administrator.")
    if not signing.verifies(signer, signature, _SIGNED + body):
        raise Unreadable("A signature does not fit.")
    try:
        s = dict(parse(body))
    except Unreadable:
        raise Unreadable("A state does not have the right form, or a label that is not shared between firms.") from None
    if s["to"] not in mine:
        raise Unreadable("A state was written for another firm.")
    t = one(conn, "SELECT * FROM share_thread WHERE id = %s FOR NO KEY UPDATE", (s["thread"],))
    if t and t["partner_id"] != firm["id"]:
        raise Unreadable("A state could not be read.")          # and not whose thread it is
    if t and s["number"] <= t["their_number"]:
        return None
    if t is None:
        if not s["title"]:
            raise Unreadable("A new share has no name.")
    return s, body, signature, signer, t


def _keep_files(conn: Conn, kept: list[tuple], files: dict) -> None:
    """Store the pictures that came, before the first ledger row. Each has to be one that its state names."""
    for s, *_ in kept:
        for e in s["entries"].values():
            if e["type"] != "picture" or e["sha256"] not in files:
                continue
            try:
                data = base64.b64decode(files[e["sha256"]], validate=True)
            except (TypeError, ValueError, binascii.Error):
                continue
            if len(data) > PICTURE or hashlib.sha256(data).hexdigest() != e["sha256"]:
                continue
            received = store.receive(io.BytesIO(data), PICTURE)
            try:
                blob = store.put(conn, received, where=store.POSSIBLES, media_type="application/octet-stream", filename=None, created_by=None)
            finally:
                os.unlink(received.path)
            s.setdefault("stored", {})[e["sha256"]] = blob["id"]


def _keep_state(conn: Conn, firm: dict, s: dict, body: bytes, signature: bytes, signer: bytes, t: dict | None) -> None:
    if t is None:
        conn.execute("""INSERT INTO share_thread (id, partner_id, started_by_us, title, kind, classification) VALUES (%s, %s, false, %s, %s, %s)""",
                     (s["thread"], firm["id"], s["title"], s["kind"], s["label"]))
    else:
        conn.execute("""UPDATE share_thread SET title = CASE WHEN started_by_us OR %(t)s = '' THEN title ELSE %(t)s END, classification = greatest(classification, %(l)s::tlp),
                               closed_at = NULL, closed_by = NULL, closed_reason = '' WHERE id = %(id)s""", {"t": s["title"], "l": s["label"], "id": s["thread"]})
    digest = hashlib.sha256(body).digest()
    conn.execute("INSERT INTO share_state (thread_id, ours, number, label, body, sha256, signature, signed_by) VALUES (%s, false, %s, %s, %s, %s, %s, %s)",
                 (s["thread"], s["number"], s["label"], body, digest, signature, signer))
    conn.execute("UPDATE share_thread SET their_number = %s WHERE id = %s", (s["number"], s["thread"]))
    for sha, blob_id in s.pop("stored", {}).items():
        conn.execute("INSERT INTO share_file (thread_id, sha256, blob_id) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (s["thread"], bytes.fromhex(sha), blob_id))
    if value(conn, "SELECT 1 FROM share_file WHERE thread_id = %s AND shown_id IS NULL AND note = '' LIMIT 1", (s["thread"],)):
        jobs.enqueue(conn, "share_pictures", {"thread_id": s["thread"]})
    waits = _count(conn, s["thread"])
    home = t and t["profile_id"]
    ledger.record(conn, partners.actor(firm), "SHARE_RECEIVED", "share_thread", s["thread"], home, number=s["number"], sha256=digest.hex(), label=s["label"],
                  entries=len(s["entries"]), **({"unread": s["unread"]} if s["unread"] else {}), **({"withdrawn": True} if s["withdrawn"] is not None else {}))
    _tell(conn, firm, s, home, waits)


def _tell(conn: Conn, firm: dict, s: dict, home, waits: int) -> None:
    """The owner of the profile it is with, or of each one that has something in common with it. An owner who is not cleared for it hears nothing."""
    if home:
        said = "withdrew what it shared" if s["withdrawn"] is not None else "says that ours is not adequate" if s["verdict"] and s["verdict"]["value"] == "NOT_ADEQUATE" \
            else f"answered. {waits} {'entry waits' if waits == 1 else 'entries wait'} for you" if waits else "answered"
        targets, message = [home], f"{firm['name']} {said}. See it under Sharing."
    else:
        names, found = _names(s)
        from correl8.identifiers import COMMON_HANDLES, handle
        strong, told = [f for f in found if f.strong], [h for h in map(handle, names) if h and h not in COMMON_HANDLES]
        targets = [r["id"] for r in all_rows(conn, """
            SELECT p.id FROM profile p WHERE p.merged_into_id IS NULL AND (
                   EXISTS (SELECT 1 FROM account a JOIN unnest(%(t)s::text[], %(n)s::text[]) AS w(type, norm) ON a.type = w.type AND a.norm = w.norm WHERE a.profile_id = p.id AND a.strong)
                   OR EXISTS (SELECT 1 FROM alias a WHERE a.profile_id = p.id AND a.norm = ANY(%(h)s)) OR lower(btrim(p.display_name)) = ANY(%(h)s))
             ORDER BY p.id LIMIT 50""", {"t": [f.type for f in strong], "n": [f.norm for f in strong], "h": told})]
        message = f"{firm['name']} shared a profile that has something in common with this one. Compare them under Sharing."
    for pid in targets:
        if value(conn, "SELECT 1 FROM profile p JOIN app_user u ON u.id = p.owner_id WHERE p.id = %s AND u.clearance >= %s::tlp", (pid, s["label"])):
            alerts.tell_owner(conn, pid, "SHARE", message, f"{s['thread']}:{s['number']}")


def _delivered(conn: Conn, firm: dict, got: dict) -> None:
    """Which of ours they hold. One newer than any we know means that this installation was put back from an older backup: ours goes on after it."""
    for r in all_rows(conn, "SELECT id, profile_id, our_number, delivered FROM share_thread WHERE partner_id = %s FOR NO KEY UPDATE", (firm["id"],)):
        n = got.get(str(r["id"]))
        if not isinstance(n, int) or isinstance(n, bool) or n <= r["delivered"]:
            continue
        if n <= r["our_number"]:
            conn.execute("UPDATE share_thread SET delivered = %s WHERE id = %s", (n, r["id"]))
            ledger.record(conn, partners.actor(firm), "SHARE_DELIVERED", "share_thread", r["id"], r["profile_id"], number=n)
        elif n <= r["our_number"] + 10_000:
            conn.execute("UPDATE share_thread SET our_number = %s, delivered = %s WHERE id = %s", (n, n, r["id"]))


# -- calling a partner -----------------------------------------------------------------------------------------

def sync(partner_id) -> None:
    """Exchange with one partner until neither has more. Nothing is held open while they answer, and a failure is words on the connection."""
    for _ in range(10):
        with transaction() as conn:
            firm = one(conn, "SELECT * FROM partner WHERE id = %s AND url <> '' AND state IN ('ACTIVE', 'WAITING') AND sharing_allowed()", (partner_id,))
            if firm is None or firm["state"] == "WAITING" and firm["we_invited"]:
                return
            conn.execute("UPDATE partner SET last_tried_at = now() WHERE id = %s", (firm["id"],))
            try:
                line = partners.channel(firm)
            except partners.Unfit as exc:
                return _problem(conn, firm, f"{str(exc)[0].upper()}{str(exc)[1:]}.")
            ours = outbox(conn, firm)
        try:
            answer = partners.ask(firm["url"], line, "sync", ours)
        except Refused as exc:
            with transaction() as conn:
                _problem(conn, firm, "" if exc.code == "waiting" and firm["state"] == "WAITING" else " ".join([exc.message, *exc.reasons]))
            return
        with transaction() as conn:
            now = one(conn, "SELECT * FROM partner WHERE id = %s AND token_hash = %s AND sharing_allowed() FOR NO KEY UPDATE", (firm["id"], firm["token_hash"]))
            if now is None or now["state"] not in ("ACTIVE", "WAITING"):
                return                   # paused, renewed or ended while they answered
            if now["state"] == "WAITING":       # they answer, so they have confirmed us
                conn.execute("UPDATE partner SET state = 'ACTIVE' WHERE id = %s", (now["id"],))
                ledger.record(conn, partners.actor(now), "PARTNER_CONFIRMED", "partner", now["id"], name=now["name"], by_them=True)
                alerts.tell_admins(conn, "PARTNER_UP", f"{now['name']} confirmed the connection. It is up.")
                now["state"] = "ACTIVE"
            told = answer.get("problems") or []
            conn.execute("UPDATE partner SET last_ok_at = now(), last_problem = %s WHERE id = %s AND offered_key IS NULL",
                         (" ".join(str(x)[:200] for x in told[:5]) if isinstance(told, list) else "", now["id"]))
            with partners.guarded(conn):
                absorb(conn, now, answer)
        if not (ours["more"] or answer.get("more") or answer.get("states")):
            return


def _problem(conn: Conn, firm: dict, words: str) -> None:
    if firm["offered_key"] is None and words[:1000] != firm["last_problem"]:
        conn.execute("UPDATE partner SET last_problem = %s WHERE id = %s", (words[:1000], firm["id"]))


def answer(conn: Conn, firm: dict, said: dict) -> dict:
    """Serve one call of a partner's `sync`. The caller has opened it, and the connection is up."""
    told = absorb(conn, firm, said)
    conn.execute("UPDATE partner SET last_ok_at = now() WHERE id = %s", (firm["id"],))
    return outbox(conn, firm) | told


def watch() -> None:
    """Called often by the worker: queue a call to each partner it is time for, and take away the calls of yesterday."""
    with transaction() as conn:
        conn.execute("DELETE FROM job WHERE kind = 'partner_sync' AND state IN ('DONE', 'FAILED') AND finished_at < now() - interval '1 day'")
        for r in all_rows(conn, """SELECT id FROM partner p WHERE url <> '' AND (state = 'ACTIVE' OR state = 'WAITING' AND NOT we_invited) AND sharing_allowed()
                                      AND (last_tried_at IS NULL OR last_tried_at < now() - %s)
                                      AND NOT EXISTS (SELECT 1 FROM job WHERE kind = 'partner_sync' AND state IN ('QUEUED', 'RUNNING') AND payload->>'partner_id' = p.id::text)
                                    ORDER BY last_tried_at NULLS FIRST LIMIT 50""", (EVERY,)):
            jobs.enqueue(conn, "partner_sync", {"partner_id": str(r["id"])})


@jobs.handler("partner_sync")
def _sync_job(payload: dict) -> None:
    sync(payload["partner_id"])


@jobs.handler("share_pictures")
def _pictures_job(payload: dict) -> None:
    """Make the copy that is shown, in the confined reader, of each picture a partner sent."""
    with transaction() as conn:
        rows = all_rows(conn, "SELECT f.sha256, b.* FROM share_file f JOIN blob b ON b.id = f.blob_id WHERE f.thread_id = %s AND f.shown_id IS NULL AND f.note = ''",
                        (payload["thread_id"],))
    for blob in rows:
        shown, note = None, ""
        try:
            path = store.fetch(blob)
        except crypto.Tampered:
            path, note = None, "The stored file no longer matches its hash."
        if path:
            try:
                with sandbox.run("image", path, {}) as (_, folder):
                    shown = sandbox.read_output(folder, "display.webp", items.MAX_DISPLAY)
            except sandbox.Unavailable:
                raise
            except sandbox.SandboxError as exc:
                note = str(exc)
            finally:
                os.unlink(path)
        with transaction() as conn:
            kept = None
            if shown:
                received = store.receive(io.BytesIO(shown))
                try:
                    kept = store.put(conn, received, where=store.POSSIBLES, media_type="image/webp", filename=None, created_by=None)
                finally:
                    os.unlink(received.path)
            conn.execute("UPDATE share_file SET shown_id = %s, note = %s WHERE thread_id = %s AND sha256 = %s",
                         (kept and kept["id"], note or ("" if kept else "No picture could be made of it."), payload["thread_id"], blob["sha256"]))


__all__ = ["absorb", "answer", "close", "deny", "for_profile", "keep", "listing", "new_profile", "offer", "outbox", "parse", "picture", "place", "preview", "release", "reopen",
           "say", "start", "sync", "take", "thread", "undecide", "waiting", "watch", "withdraw"]

