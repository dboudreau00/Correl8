"""What one firm can tell another about a profile, entry by entry.

An entry is one thing said: a name, an identifier, a claim, an event, a tie, a picture. Its key is worked out here from what it says,
on both sides, so two firms that say the same have the same key, and a partner cannot make two things look alike by what it calls them.

`of_profile` reads ours for one person. `read` checks one that arrived. Neither changes anything.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import unicodedata

from correl8 import access, signing, views
from correl8.accounts import TLP, User
from correl8.db import Conn, all_rows
from correl8.errors import Refused
from correl8.identifiers import TYPES, handle, make
from correl8.jsonutil import canonical
from correl8.vocab import LABELS, RELATIONSHIPS

#: The sections of a profile a claim can leave from. The others name people or say what somebody believes, and are for named people here.
#: A section that is added later stays until it is put in this list.
SECTIONS = ("OVERVIEW", "ACTIVITY", "CAPABILITY", "GROUPS", "STYLE")
NOT_CHOSEN = "This profile was not chosen for this firm. An administrator chooses them under Sharing, API access."
#: In the order they are shown.
KINDS = ("alias", "id", "status", "summary", "role", "language", "claim", "event", "tie", "picture")
#: The most entries one state may hold, and the most a picture may weigh.
MOST, PICTURE = 2000, 3 * 1024 * 1024
#: What makes an entry say something else than before, beside its key: only what taking it would change on an entry that is there already. A grade, a
#: stance or a role in a group does not. Two firms that use the same words say the same, and adding theirs again would only double it.
_MEANS = {"id": ("held_by", "holder"), "status": ("value",), "summary": ("value",)}
_UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ud800-\udfff\ufeff]")


class Unreadable(ValueError):
    """An entry that does not have the shape of its kind."""


def fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _mark(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def key(e: dict) -> str:
    """What an entry is about, the same wherever it is worked out."""
    kind = e["type"]
    if kind == "alias":
        said = handle(e["value"])
    elif kind == "id":
        said = f"{e['kind']}:{e['norm']}"
    elif kind in ("role", "language"):
        said = fold(e["value"])
    elif kind in ("status", "summary"):
        return kind
    elif kind == "claim":
        return f"claim:{e['section']}:{_mark(fold(e['about']))}:{_mark(fold(e['value']))}"
    elif kind == "event":
        return f"event:{e['kind']}:{e['starts_on']}:{e.get('ends_on') or ''}:{_mark(fold(e['title']))}"
    elif kind == "tie":
        said = f"{e['relation']}:{e['direction']}:{fold(e['name'])}"
    else:
        return f"picture:{e['sha256']}"
    return f"{kind}:{said if len(said) <= 200 else _mark(said)}"


def group(e: dict) -> str:
    """Entries of one group answer one question, so that two different answers stand side by side."""
    if e["type"] == "claim":
        return f"claim:{e['section']}:{_mark(fold(e['about']))}"
    return e["type"]


def digest(e: dict) -> str:
    """Changes when the entry says something else, and so has to be decided again."""
    return hashlib.sha256(canonical([e["key"], *(e.get(k) or "" for k in _MEANS.get(e["type"], ()))])).hexdigest()[:32]


def in_words(e: dict) -> str:
    """One line for a person: in a receipt, in a refusal."""
    kind = e["type"]
    if kind == "id":
        whose = "" if e["held_by"] == "ACTOR" else f" ({LABELS['held_by'][e['held_by']]}{': ' + e['holder'] if e['holder'] else ''})"
        return f"{views.type_label(e['kind'])} {e['value']}{whose}"
    if kind == "claim":
        return f"{e['about']}: {e['value']}"
    if kind == "event":
        return f"{LABELS['event_kind'][e['kind']]}, {e['starts_on']}{' to ' + e['ends_on'] if e['ends_on'] else ''}: {e['title']}"
    if kind == "tie":
        t = RELATIONSHIPS[e["relation"]]
        return f"{t['inverse'] if e['direction'] == 'IN' else t['label']} {e['name']}{', ' + e['role'] if e['role'] else ''}"
    if kind == "picture":
        return f"Picture ({LABELS['branding'][e['branding']].lower()}): {e['title']}"
    if kind == "status":
        return f"Status: {LABELS['status'][e['value']]}"
    return f"{ {'alias': 'Also known as', 'summary': 'Summary', 'role': 'Role', 'language': 'Language'}[kind]}: {e['value']}"


def _finished(e: dict, origin: list[str], label: str) -> dict:
    e["key"] = key(e)
    return e | {"group": group(e), "digest": digest(e), "origin": origin, "label": label}


# -- what arrives ----------------------------------------------------------------------------------------------

def text(v, limit: int, *, need: bool = False) -> str:
    """Words from outside, without what cannot be seen or stored. Too long is not cut: half a sentence can say the opposite."""
    if v is None and not need:
        return ""
    if not isinstance(v, str) or len(v) > limit:
        raise Unreadable("text")
    v = _UNSEEN.sub("", v).strip()
    if need and not v:
        raise Unreadable("empty")
    return v


def _choice(v, among, *, need: bool = True):
    if v is None and not need:
        return None
    if not isinstance(v, str) or v not in among:
        raise Unreadable("choice")
    return v


def _day(v, *, need: bool = False) -> str | None:
    if v is None and not need:
        return None
    try:
        if not isinstance(v, str) or len(v) != 10:
            raise ValueError
        day = dt.date.fromisoformat(v)
    except ValueError:
        raise Unreadable("day") from None
    if not 1970 <= day.year <= 2100:
        raise Unreadable("day")
    return day.isoformat()


def _span(a: str | None, b: str | None) -> None:
    if a and b and b < a:
        raise Unreadable("days")


def _grade(raw: dict) -> dict:
    n = raw.get("sources")
    return {"confidence": _choice(raw.get("confidence"), LABELS["confidence"], need=False),
            "sources": n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 100_000 else 0}


def _read(raw: dict, kind: str) -> dict:
    if kind in ("alias", "role", "language"):
        out = {"value": text(raw.get("value"), 200, need=True)}
        if kind == "alias" and not handle(out["value"]):
            raise Unreadable("alias")
        return out
    if kind == "status":
        return {"value": _choice(raw.get("value"), LABELS["status"])}
    if kind == "summary":
        return {"value": text(raw.get("value"), 20_000, need=True)}
    if kind == "id":
        found = make(_choice(raw.get("kind"), TYPES), text(raw.get("value"), 2000, need=True))
        if found is None:
            raise Unreadable("identifier")
        out = {"kind": found.type, "value": found.value, "norm": found.norm, "platform": text(raw.get("platform"), 120),
               "held_by": _choice(raw.get("held_by") or "ACTOR", LABELS["held_by"]), "holder": text(raw.get("holder"), 200),
               "first_seen": _day(raw.get("first_seen")), "last_seen": _day(raw.get("last_seen"))}
        _span(out["first_seen"], out["last_seen"])
        if out["held_by"] == "ACTOR" and out["holder"]:
            raise Unreadable("holder")
        return out
    if kind == "claim":
        out = {"section": _choice(raw.get("section"), SECTIONS), "about": text(raw.get("about"), 200, need=True),
               "value": text(raw.get("value"), 8000, need=True), "stance": _choice(raw.get("stance"), LABELS["stance"], need=False),
               "valid_from": _day(raw.get("valid_from")), "valid_to": _day(raw.get("valid_to")), **_grade(raw)}
        _span(out["valid_from"], out["valid_to"])
        return out
    if kind == "event":
        out = {"kind": _choice(raw.get("kind"), LABELS["event_kind"]), "title": text(raw.get("title"), 300, need=True),
               "starts_on": _day(raw.get("starts_on"), need=True), "ends_on": _day(raw.get("ends_on")),
               "precision": _choice(raw.get("precision"), LABELS["precision"]), "summary": text(raw.get("summary"), 8000),
               "location": text(raw.get("location"), 300), "part": text(raw.get("part"), 80), **_grade(raw)}
        _span(out["starts_on"], out["ends_on"])
        return out
    if kind == "tie":
        out = {"relation": _choice(raw.get("relation"), RELATIONSHIPS), "direction": _choice(raw.get("direction"), ("OUT", "IN", "BOTH")),
               "name": text(raw.get("name"), 200, need=True), "role": text(raw.get("role"), 80),
               "valid_from": _day(raw.get("valid_from")), "valid_to": _day(raw.get("valid_to")), **_grade(raw)}
        if (out["direction"] == "BOTH") == bool(RELATIONSHIPS[out["relation"]]["directed"]):
            raise Unreadable("direction")
        _span(out["valid_from"], out["valid_to"])
        return out
    size = raw.get("size")
    if not isinstance(raw.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", raw["sha256"]) or not isinstance(size, int) or not 0 < size <= PICTURE:
        raise Unreadable("picture")
    return {"sha256": raw["sha256"], "size": size, "branding": _choice(raw.get("branding"), LABELS["branding"]), "title": text(raw.get("title"), 300) or "Picture"}


def read(raw, most: str) -> dict:
    """An entry from a partner, in its checked form, or `Unreadable`. `most` is the label of the state it came in."""
    if not isinstance(raw, dict):
        raise Unreadable("entry")
    kind = _choice(raw.get("type"), KINDS)
    label = _choice(raw.get("label"), TLP[:TLP.index(most) + 1])
    origin = raw.get("origin")
    if not isinstance(origin, list) or not 1 <= len(origin) <= 20 or not all(isinstance(o, str) and re.fullmatch("[0-9a-f]{64}", o) for o in origin):
        raise Unreadable("origin")
    return _finished({"type": kind} | _read(raw, kind), sorted(set(origin)), label)


#: What leaves of each kind. `key`, `group` and `digest` are worked out again by whoever reads it.
def outgoing(e: dict) -> dict:
    return {k: v for k, v in e.items() if k not in ("key", "group", "digest", "norm", "stays", "from_partner", "told") and v not in (None, "")}


# -- ours ------------------------------------------------------------------------------------------------------

def ours_everywhere(conn: Conn) -> set[str]:
    """The fingerprints of every signing key this installation has had."""
    return {k.fingerprint for k in signing.every(conn)}


#: Who stands behind a thing: one row for each text or file that supports it, with the firms and the label when that came from a partner.
_RESTS = """SELECT x.{of} AS id, i.origin_group, i.state, r.origin, r.label, t.partner_id FROM {table} x JOIN item i ON i.id = x.item_id
              LEFT JOIN share_receipt r ON r.item_id = i.id LEFT JOIN share_thread t ON t.id = r.thread_id
             WHERE x.{of} = ANY(%s) AND i.state <> 'RULED_OUT' AND i.origin <> 'CORREL8_EXPORT' {more}"""


def _rests(conn: Conn, table: str, of: str, ids: list, more: str = "") -> dict:
    out: dict = {}
    for r in all_rows(conn, _RESTS.format(table=table, of=of, more=more), (ids,)) if ids else []:
        out.setdefault(r["id"], []).append(r)
    return out


def _from(us: str, rests: list[dict]) -> tuple[list[str], list[dict]]:
    """(the firms it began with, what partners told us that it rests on). One piece of our own makes it ours to say."""
    if not rests or any(r["origin"] is None for r in rests):
        return [us], []
    return sorted({o for r in rests for o in r["origin"]}), [{"partner_id": r["partner_id"], "label": r["label"]} for r in rests]


def of_profile(conn: Conn, user: User, p: dict) -> list[dict]:
    """Every entry of a profile the caller has opened, for this reader. `from_partner` lists what others told us that an entry rests on,
    and `stays` says why it can never leave."""
    from correl8 import claims, events, groups, policy
    pid, home, us = p["id"], p["classification"], signing.current(conn).fingerprint
    told: dict = {}
    for r in all_rows(conn, """SELECT d.key, d.origin, d.label, t.partner_id FROM share_decision d JOIN share_thread t ON t.id = d.thread_id
                                WHERE t.profile_id = %s AND d.decision = 'TAKEN'""", (pid,)):
        told.setdefault(r["key"], []).append(r)
    out: dict = {}

    def add(e: dict, label: str = home, rests: list[dict] | None = None, stays: str | None = None) -> None:
        label = access.strictest(home, label)
        e = _finished(e, [us], label)
        # Without evidence of its own, an entry is theirs when it was taken from them.
        e["origin"], e["from_partner"] = _from(us, rests if rests else told.get(e["key"], []))
        e["stays"] = stays or (None if label in ("CLEAR", "GREEN", "AMBER") else f"{LABELS['tlp'][label]} never leaves this firm.")
        out.setdefault(e["key"], e)

    for name in (p["display_name"], *(a["value"] for a in all_rows(conn, "SELECT value FROM alias WHERE profile_id = %s ORDER BY created_at, value", (pid,)))):
        if handle(name):
            add({"type": "alias", "value": name})
    accounts = all_rows(conn, f"""SELECT a.*, i.classification AS item_label FROM account a LEFT JOIN item i ON i.id = a.item_id
                                   WHERE a.profile_id = %(id)s AND {access.ACCOUNT_SEEN} ORDER BY a.strong DESC, a.type, a.norm""", access.params(user, id=pid))
    rests = _rests(conn, "account", "id", [a["id"] for a in accounts])
    for a in accounts:
        add({"type": "id", "kind": a["type"], "value": a["value"], "norm": a["norm"], "platform": a["platform"], "held_by": a["held_by"], "holder": a["holder"],
             "first_seen": _iso(a["first_seen"]), "last_seen": _iso(a["last_seen"])}, a["item_label"] or home, rests.get(a["id"]))
    add({"type": "status", "value": p["status"]}) if p["status"] != "UNKNOWN" else None
    add({"type": "summary", "value": p["summary"]}) if p["summary"].strip() else None
    for kind, words in (("role", p["roles"]), ("language", p["languages"])):
        for w in words:
            add({"type": kind, "value": w})

    ties = groups.for_profile(conn, user, pid)
    of_ties = {t["claim"]["id"] for t in ties if t["claim"]} | {r["claim_id"] for r in all_rows(
        conn, "SELECT r.claim_id FROM relationship r JOIN claim c ON c.id = r.claim_id WHERE c.profile_id = %s", (pid,))}
    said = [c for c in claims.for_profile(conn, user, pid, policy.current(conn)["content"]) if c["section"] in SECTIONS and c["id"] not in of_ties]
    rests = _rests(conn, "claim_item", "claim_id", [c["id"] for c in said] + list(of_ties), "AND x.role = 'SUPPORTS'")
    for c in said:
        add({"type": "claim", "section": c["section"], "about": c["label"], "value": c["value"], "stance": c["stance"], "confidence": c["confidence"],
             "sources": _sources(rests.get(c["id"])), "valid_from": _iso(c["valid_from"]), "valid_to": _iso(c["valid_to"])}, c["classification"], rests.get(c["id"]))
    happened = events.for_profile(conn, user, pid)
    rests = rests | _rests(conn, "event_item", "event_id", [e["id"] for e in happened])
    for e in happened:
        part = next((x["part"] for x in e["participants"] if x.get("profile") and str(x["profile"]["id"]) == str(pid)), "")
        add({"type": "event", "kind": e["kind"], "title": e["title"], "starts_on": _iso(e["starts_on"]), "ends_on": _iso(e["ends_on"]), "precision": e["precision"],
             "summary": e["summary"], "location": e["location"], "part": part or "", "confidence": e["confidence"], "sources": _sources(rests.get(e["id"]))},
            e["classification"], rests.get(e["id"]))
    ends = {r["id"]: r for r in all_rows(conn, """SELECT r.id, r.classification, o.visibility, o.classification AS other_label, c.classification AS claim_label
              FROM relationship r LEFT JOIN claim c ON c.id = r.claim_id LEFT JOIN profile o ON o.id = CASE WHEN r.source_id = %(p)s THEN r.target_id ELSE r.source_id END
             WHERE r.id = ANY(%(ids)s)""", {"p": pid, "ids": [t["id"] for t in ties]})}
    for t in ties:
        if t["suggested"]:          # nobody here has said that it is so
            continue
        end, claim_id = ends[t["id"]], t["claim"] and t["claim"]["id"]
        add({"type": "tie", "relation": t["type"], "direction": t["direction"], "name": t["other"]["name"], "role": t["role"], "valid_from": _iso(t["valid_from"]),
             "valid_to": _iso(t["valid_to"]), "confidence": t["claim"] and t["claim"]["confidence"], "sources": _sources(rests.get(claim_id))},
            # The label of what a tie rests on is kept on its claim, and the tie is no less secret than that.
            access.strictest(end["classification"], end["other_label"] or "CLEAR", end["claim_label"] or "CLEAR"), rests.get(claim_id),
            "Only named people may open the profile at the other end." if end["visibility"] == "RESTRICTED" else None)
    for i in all_rows(conn, """SELECT i.id, i.title, i.branding, i.classification, encode(b.sha256, 'hex') AS sha256, b.size, encode(o.sha256, 'hex') AS original, o.size AS original_size,
                                      r.origin, r.label, t.partner_id
                                 FROM item i JOIN blob b ON b.id = i.display_blob_id JOIN blob o ON o.id = i.blob_id
                                 LEFT JOIN share_receipt r ON r.item_id = i.id LEFT JOIN share_thread t ON t.id = r.thread_id
                                WHERE i.profile_id = %(id)s AND i.kind = 'IMAGE' AND i.branding IS NOT NULL AND i.state <> 'RULED_OUT' AND i.purged_at IS NULL
                                  AND i.classification <= %(clearance)s::tlp ORDER BY i.created_at, i.id""", access.params(user, id=pid)):
        # A picture taken from a partner goes by the bytes that came, which is how the two sides know it for the same one.
        sha, size = (i["original"], i["original_size"]) if i["origin"] else (i["sha256"], i["size"])
        add({"type": "picture", "sha256": sha, "size": size, "branding": i["branding"], "title": i["title"]}, i["classification"],
            [i] if i["origin"] else None, None if size <= PICTURE else "The picture is larger than a partner accepts.")
    return sorted(out.values(), key=lambda e: KINDS.index(e["type"]))


def _iso(day) -> str | None:
    return day.isoformat()[:10] if day else None


def _sources(rests: list[dict] | None) -> int:
    """Separate sources among what was judged. What only waits as a possible does not count."""
    return len({r["origin_group"] for r in rests or [] if r["state"] in ("LINKED", "SEALED")})


def why_not(e: dict, partner_id, most: str | None, covered: bool) -> str | None:
    """Why this entry of ours does not go to this partner, in words, or None when it may."""
    if e["stays"]:
        return e["stays"]
    if not covered:
        return NOT_CHOSEN
    if most is None:
        return "Nothing may leave for this firm yet. An administrator allows it under Sharing, API access."
    if TLP.index(e["label"]) > TLP.index(most):
        return f"It is {LABELS['tlp'][e['label']]}, and this firm gets {LABELS['tlp'][most]} at most."
    for told in e["from_partner"]:
        if str(told["partner_id"]) == str(partner_id):
            return "It came from this firm."
        if told["label"] not in ("CLEAR", "GREEN"):
            return f"Another firm told us under {LABELS['tlp'][told['label']]}. It is theirs to pass on."
    return None


def have(conn: Conn, p: dict) -> dict[str, str]:
    """{key: digest} of what is on this profile, whoever may read it. For counting what is new, never for showing."""
    # Its owner opens a restricted profile, so this reads with the owner's eyes and every clearance. It can do nothing, and is no session.
    reader = User(str(p["owner_id"]), "Correl8", "", "VIEWER", "RED", frozenset(access.RESTRICTED), "", dt.datetime(2000, 1, 1, tzinfo=dt.UTC))
    return {e["key"]: e["digest"] for e in of_profile(conn, reader, p)}


def refusal(e: dict, exc: Refused) -> dict:
    return {"key": e["key"], "what": in_words(e)[:300], "why": exc.message}


__all__ = ["KINDS", "MOST", "Unreadable", "digest", "have", "in_words", "of_profile", "outgoing", "ours_everywhere", "read", "text", "why_not"]
