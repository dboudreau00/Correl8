"""Whose an identifier on a profile is: the actor's own, or somebody's the actor only dealt with.

An exchange's deposit address in an actor's post is not the actor's wallet. Saying whose it is keeps it on the page and out
of everything that counts or links: the database refuses a strong identifier that is not the actor's own, and all of that
asks for strong ones.
"""
from __future__ import annotations

import re

from correl8 import access, views
from correl8.accounts import User
from correl8.db import Conn, all_rows
from correl8.errors import invalid
from correl8.vocab import LABELS

OWN = "ACTOR"
#: What a holder is, as it reads after a name.
_NOUN = {"EXCHANGE": "an exchange", "MIXER": "a mixer", "PAYMENT_SERVICE": "a payment service", "PERSON": "another person", "OTHER": "somebody else"}


def belongs(held_by: str, holder: str = "") -> str:
    """"Example Exchange, an exchange", or '' for what is the actor's own."""
    if held_by == OWN:
        return ""
    if held_by == "OTHER":
        return holder or "somebody else"
    return f"{holder}, {_NOUN[held_by]}" if holder else f"{_NOUN[held_by]}, name not known"


def said(held_by: str | None, holder: str | None) -> tuple[str, str]:
    """(held_by, holder) as they are kept, or a refusal."""
    held_by, holder = held_by or OWN, " ".join((holder or "").split())
    if held_by not in LABELS["held_by"]:
        raise invalid("Say whose it is: their own, an exchange's, a mixer's, a payment service's, another person's or somebody else's.")
    if held_by == OWN and holder:
        raise invalid(f"It cannot be their own and belong to {holder}. Choose what {holder} is, or leave the name out.")
    if len(holder) > 200:
        raise invalid("Give the holder a name of up to 200 characters.")
    return held_by, holder


def label(text: str | None) -> str:
    """The name of a cluster, as it is kept."""
    text = " ".join((text or "").split())
    if len(text) > 80:
        raise invalid("Give the cluster a name of up to 80 characters.")
    return text


def marked(conn: Conn, user: User, pairs, *, first=None) -> dict:
    """{(type, norm): [{held_by, holder, belongs_to, profile}]}: readable profiles that say one of these is somebody else's,
    that of the page `first` before the others."""
    pairs = list({(t, n) for t, n in pairs})
    out: dict = {p: [] for p in pairs}
    for r in all_rows(conn, f"""SELECT a.type, a.norm, a.held_by, a.holder, p.id, p.kind, p.display_name, p.classification
                                  FROM unnest(%(t)s::text[], %(n)s::text[]) AS w(type, norm)
                                  JOIN account a ON a.type = w.type AND a.norm = w.norm JOIN profile p ON p.id = a.profile_id
                                 WHERE a.held_by <> 'ACTOR' AND p.merged_into_id IS NULL AND {access.VISIBLE} AND {access.ACCOUNT_SEEN}
                                 ORDER BY p.id IS NOT DISTINCT FROM %(first)s::uuid DESC, a.holder = '', p.display_name""",
                      access.params(user, t=[p[0] for p in pairs], n=[p[1] for p in pairs], first=first)) if pairs else []:
        out[r["type"], r["norm"]].append({"held_by": r["held_by"], "holder": r["holder"], "belongs_to": belongs(r["held_by"], r["holder"]),
                                          "profile": views.profile_ref(r)})
    return out


_KINDS = (("MIXER", r"mixers?|mixing service|tumblers?"), ("PAYMENT_SERVICE", r"payment (?:service|processor|gateway|provider)s?"),
          ("EXCHANGE", r"exchanges?|(?:deposit|hot)[ -](?:address|wallet)"))
_WORD = re.compile("|".join(rf"(?P<{k}>\b(?:{p})\b)" for k, p in _KINDS), re.I)
#: A name just before such a word: one to three words with a capital.
_NAMED = re.compile(r"((?:[A-Z][\w&.'-]*\s+){1,3})$")
_NOT_A_NAME = {"The", "A", "An", "This", "That", "To", "From", "His", "Her", "Their", "My", "Our", "And", "Via", "Through", "Deposit"}


def hint(text: str, value: str) -> dict | None:
    """What the words around a pasted value say about whose it is: {held_by, holder}. Offered to the person who pasted it, who
    decides. It reads back to the last full stop or identifier, and on for a few words."""
    at = text.find(value)
    if at < 0 or not value:
        return None
    before = re.split(r"[.;!?]\s|\n|\S{24,}", text[max(0, at - 160):at])[-1]
    after = re.split(r"[.,;!?]\s|\n|\S{24,}", text[at + len(value):at + len(value) + 60])[0]
    found = [*_WORD.finditer(before)][-1:] or [*_WORD.finditer(after)][:1]
    if not found:
        return None
    m = found[0]
    words = before[:m.start()] if m.string is before else after[:m.start()]
    name = (_NAMED.search(re.sub(r"(?i)\bexchange\s+$", "Exchange ", words)) or [None, ""])[1].split()
    while name and name[0] in _NOT_A_NAME:
        name.pop(0)
    return {"held_by": m.lastgroup, "holder": " ".join(name).rstrip(".,'")}
