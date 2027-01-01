"""The search bar, and "paste anything": who already holds the identifiers in a piece of text."""
from __future__ import annotations

import re
from dataclasses import replace
from types import SimpleNamespace

from correl8 import access, forums, ledger, ownership, payments, views
from correl8 import identifiers as ids
from correl8.accounts import User
from correl8.db import Conn, all_rows
from correl8.errors import invalid

MAX_PASTE = 2_000_000
#: A line holding one word: a handle from a list, which no shape gives away.
_BARE = re.compile(r"(?m)^[ \t]*@?([\w.\-]{3,64})[ \t\r]*$")
_KEY = re.compile(r"(?m)^[ \t]*([0-9A-Fa-f]{64})[ \t\r]*$")


def _extracted(text: str) -> list[ids.Found]:
    # 64 digits that nothing names are offered as each thing they can be, and the person says which. Alone on a line that
    # includes a Tox key, which comes first, as `identifiers.guess` has it for a single value.
    found = [r for f in ids.extract(text) for r in ids.readings(f)]
    named = {f.norm for f in found if f.sure}
    keys = [replace(tox, sure=False) for m in _KEY.finditer(text) if (tox := ids.make("TOX_PK", m[1])) and not {tox.norm, tox.norm.lower()} & named]
    return list({(f.type, f.norm): f for f in [*keys, *found]}.values())


def _listed(conn: Conn, user: User, text: str, known: list[ids.Found]) -> list[ids.Found]:
    """Lines of a handle list that match an identifier somebody already holds."""
    taken = {f.value.lstrip("@").casefold() for f in known}
    words = list({ids.handle(m[1]) for m in _BARE.finditer(text) if m[1].casefold() not in taken})[:500]
    if not words:
        return []
    return [ids.Found(r["type"], r["value"], r["norm"], r["strong"]) for r in all_rows(conn, f"""
        SELECT DISTINCT ON (a.type, a.norm) a.type, a.value, a.norm, a.strong FROM account a JOIN profile p ON p.id = a.profile_id
         WHERE lower(ltrim(a.norm, '@')) = ANY(%(words)s) AND p.merged_into_id IS NULL AND {access.VISIBLE} AND {access.ACCOUNT_SEEN}
         ORDER BY a.type, a.norm LIMIT 500""", access.params(user, words=words))]


def _hits(conn: Conn, user: User, text: str) -> list[dict]:
    found = _extracted(text)
    seen = {(f.type, f.norm) for f in found}
    found += [f for f in _listed(conn, user, text, found) if (f.type, f.norm) not in seen]
    if not found:
        return []
    places = {f.value: text.find(f.value) for f in found}
    found.sort(key=lambda f: places[f.value] if places[f.value] >= 0 else len(text))        # as the reader of the text meets them
    pairs = [(f.type, f.norm) for f in found]
    holders = views.holders(conn, user, pairs)
    counts = {(r["type"], r["norm"]): r["n"] for r in all_rows(conn, f"""
        SELECT w.type, w.norm, count(DISTINCT i.id) AS n FROM unnest(%(t)s::text[], %(n)s::text[]) AS w(type, norm)
          JOIN item_identifier f ON f.type = w.type AND f.norm = w.norm JOIN item i ON i.id = f.item_id
          JOIN profile p ON p.id = i.profile_id
         WHERE i.purged_at IS NULL AND i.classification <= %(clearance)s::tlp AND p.merged_into_id IS NULL AND {access.VISIBLE}
         GROUP BY w.type, w.norm""", access.params(user, t=[p[0] for p in pairs], n=[p[1] for p in pairs]))}
    marks, paid = ownership.marked(conn, user, pairs), payments.naming(conn, user, [f.norm for f in found if f.type == "TXID"])
    out = [{"type": f.type, "type_label": views.type_label(f.type), "value": f.value, "norm": f.norm, "strong": f.strong,
            "profiles": holders[f.type, f.norm], "items": counts.get((f.type, f.norm), 0), "unsure": not f.sure, "marked": marks[f.type, f.norm],
            "payments": paid.get(f.norm, []) if f.type == "TXID" else [],
            "suggested": None if holders[f.type, f.norm] or marks[f.type, f.norm] else ownership.hint(text, f.value)} for f in found]
    # What is on record as one of the things it can be is that.
    settled = {h["norm"].lower() for h in out if h["unsure"] and (h["profiles"] or h["marked"] or h["payments"])}
    return [h | ({"unsure": False} if h["norm"].lower() in settled else {}) for h in out
            if not (h["unsure"] and h["norm"].lower() in settled and not (h["profiles"] or h["marked"] or h["payments"]))]


def identifiers(conn: Conn, user: User, text: str) -> list[dict]:
    """IdentifierHit[] for pasted text. What was pasted is not kept: it may hold secrets."""
    if len(text) > MAX_PASTE:
        raise invalid("That is more text than can be looked up at once. Paste it in smaller parts.")
    out = _hits(conn, user, text)
    ledger.record(conn, user, "IDENTIFIERS_SEARCHED", identifiers=len(out),
                  matched=sum(bool(h["profiles"] or h["items"]) for h in out))
    return out


def everything(conn: Conn, user: User, q: str) -> dict:
    """SearchHits: at most five of each. `profiles` holds actors first, then groups."""
    from correl8 import events, items, profiles
    q = (q or "").strip()
    if not q:
        return {"profiles": [], "events": [], "items": [], "identifiers": [], "forums": [],
                "totals": {"actors": 0, "groups": 0, "events": 0, "items": 0}}
    if len(q) > 200:
        raise invalid("Search for up to 200 characters. Use Paste anything for longer text.")
    five = SimpleNamespace(limit=5, offset=0)
    who, found = profiles.best(conn, user, q, 5)
    happened = events.listing(conn, user, five, q=q)
    material = items.cards(conn, user, "i.purged_at IS NULL AND (i.search @@ plainto_tsquery('simple', %(q)s) OR i.title ILIKE %(like)s)",
                           {"q": q, "like": profiles.like(q)}, five)
    hits = _hits(conn, user, q)
    if material["rows"]:
        ledger.record(conn, user, "EVIDENCE_SEARCHED", shown=len(material["rows"]))
    return {"profiles": who, "events": happened["rows"], "items": material["rows"], "identifiers": hits, "forums": forums.find(conn, user, [q]),
            "totals": {"actors": found.get("INDIVIDUAL", 0), "groups": found.get("GROUP", 0), "events": happened["total"],
                       "items": material["total"]}}
