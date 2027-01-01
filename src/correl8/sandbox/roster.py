"""Group maps: rosters, staff lists, contact blocks and STIX bundles into parties and ties."""
from __future__ import annotations

import csv
import io
import json
import re

from correl8.sandbox.common import Unreadable, clean_name, decode, parse_time

#: What people write, and the relationship it states. Longest match first.
ROLE_TIES = {"former": "MEMBER_OF", "affiliate": "AFFILIATE_OF", "partner": "AFFILIATE_OF", "leader": "LEADS",
             "owner": "LEADS", "founder": "LEADS", "head": "LEADS", "boss": "LEADS"}
_ROLE_WORDS = ("owner", "founder", "admin", "administrator", "leader", "head", "boss", "moderator", "mod", "support",
               "developer", "dev", "coder", "affiliate", "partner", "negotiator", "escrow", "guarantor", "recruiter",
               "pentester", "operator", "member", "trial", "former", "seller", "manager", "designer", "crypter", "money", "cashier",
               "cash-out", "cashout", "launderer", "accountant", "drops", "hosting", "spammer", "caller", "tester", "translator")
#: How many lines nobody could be read from are handed back, and how much of each.
UNREAD, LINE = 500, 300
_STIX_TIES = {"part-of": "MEMBER_OF", "member-of": "MEMBER_OF", "attributed-to": "MEMBER_OF", "affiliated-with": "AFFILIATE_OF",
              "employed-by": "MEMBER_OF", "cooperates-with": "COMMUNICATES_WITH", "impersonates": "IMPERSONATES",
              "related-to": "COMMUNICATES_WITH"}


def _json(text: str):
    try:
        return json.loads(text)
    except ValueError as exc:
        raise Unreadable("That starts like JSON and is not valid JSON. Check that all of it was copied.") from exc


def read(path: str, params: dict) -> dict:
    with open(path, "rb") as f:
        text = decode(f.read(50_000_000))
    group = clean_name(params.get("group", ""))
    source = params["source"]
    if source == "STIX":
        return _stix(text)
    if source == "CONTACT_BLOCK":
        return _contact_block(text, params.get("person", ""))
    parsed = _table(text, group) if source == "ROSTER" else _staff_list(text, group)
    if not parsed["ties"] and not parsed["parties"]:
        raise Unreadable("No names were found. A roster needs a first line that names its columns, one of them \"name\". A staff list "
                         "needs one person on each line, such as \"umber__lark - owner\".")
    return parsed


class Map:
    def __init__(self):
        self.parties: dict[str, dict] = {}
        self.ties: list[dict] = []

    def party(self, name: str, kind: str = "INDIVIDUAL", identifiers=None, key: str | None = None) -> str:
        name = clean_name(name.strip(), 200)
        key = key or f"{kind}:{name.lower()}"
        p = self.parties.setdefault(key, {"key": key, "name": name, "kind": kind, "identifiers": []})
        p["identifiers"] += [i for i in identifiers or [] if i and i not in p["identifiers"]]
        return key

    def tie(self, a: str, b: str, kind: str, role="", start=None, end=None, evidence="") -> None:
        day = lambda v: (t := parse_time(v)) and t.date().isoformat() if v else None  # noqa: E731
        self.ties.append({"source": a, "target": b, "type": kind, "role": role[:80], "from": day(start), "to": day(end),
                          "evidence": evidence[:300]})

    def out(self, notes=(), unread=()) -> dict:
        """`unread` are the lines no person was read from, as written. Somebody has to see them, or a person goes missing."""
        lines = [line[:LINE].strip() for line in unread]
        more = [f"Only the first {UNREAD} lines that did not read are listed, of {len(lines):,}."] if len(lines) > UNREAD else []
        return {"parties": list(self.parties.values()), "ties": self.ties, "notes": [*notes, *more], "unread": lines[:UNREAD]}


def tie_for(role: str) -> str:
    low = role.lower()
    return next((tie for word, tie in ROLE_TIES.items() if re.search(rf"\b{word}\b", low)), "MEMBER_OF")


_FIELDS = {"name": ("name", "handle", "nick", "nickname", "alias", "member", "user", "username", "actor"),
           "group": ("group", "crew", "team", "organisation", "organization"), "role": ("role", "position", "title", "function"),
           "from": ("from", "since", "joined", "start", "valid_from", "first_seen"),
           "to": ("to", "until", "left", "end", "valid_to", "last_seen")}
_KNOWN = {n for names in _FIELDS.values() for n in names}


def _table(text: str, group: str) -> dict:
    if text.lstrip()[:1] in ("[", "{"):
        data = _json(text)
        if isinstance(data, dict):
            group = str(data.get("group") or group)
            data = data.get("members") or data.get("roster") or []
        rows = [{str(k).lower(): v for k, v in r.items()} for r in data if isinstance(r, dict)]
    else:
        text = text.lstrip("\ufeff").strip()
        delimiter = max(",;\t", key=text.split("\n", 1)[0].count)
        rows = [{(k or "").strip().lower(): v for k, v in r.items() if k} for r in csv.DictReader(io.StringIO(text), delimiter=delimiter)]
    m, unread = Map(), []
    for r in rows[:20000]:
        get = lambda f, row=r: next((str(row[n]).strip() for n in _FIELDS[f] if row.get(n)), "")  # noqa: E731
        if not get("name"):
            unread += [", ".join(f"{k}: {v}" for k, v in r.items() if isinstance(v, str) and v.strip())]
            continue
        # Any other column is a possible identifier: "telegram", "jabber", "wallet", "tox_id".
        ids = [f"{k.replace('_', ' ')}: {v}" for k, v in r.items() if k not in _KNOWN and isinstance(v, str) and v.strip()]
        person, crew = m.party(get("name"), identifiers=ids), get("group") or group
        if crew:
            m.tie(person, m.party(crew, "GROUP"), tie_for(get("role")), get("role"), get("from"), get("to"),
                  ", ".join(f"{k}: {v}" for k, v in r.items() if v))
    return m.out(unread=filter(None, unread))


#: "quartz__vole - money, cash-out": one word, a dash or a bar standing free, and a few words. Neither side has to be known.
_DASHED = re.compile(r"(\S{2,60})\s+[-–—|]\s+(\S.{0,58}\S|\S)")


def _role_first(lines: list[str], roles: str) -> bool:
    """Whether this list writes "role - name", going by the lines where one side is a role everybody knows."""
    sides = [(re.fullmatch(rf"(?i)(?:{roles})s?", d[1]) is not None, re.search(rf"(?i)\b(?:{roles})\b", d[2]) is not None)
             for line in lines if (d := _DASHED.fullmatch(line))]
    return sum(first for first, _ in sides) > sum(last for _, last in sides)


def _staff_list(text: str, group: str) -> dict:
    """One person per line, in either order: "bit_lathe - support" or "Support: bit_lathe, forge2"."""
    if not group:
        raise Unreadable("Say which group this list belongs to.")
    m, roles, unread, heading = Map(), "|".join(_ROLE_WORDS), [], ""
    target = m.party(group, "GROUP")
    # No person's line is longer, and patterns are slow on one.
    lines = [re.sub(r"^[\s\-*•·>#\d.)]+", "", raw[:1000]).strip() for raw in text.splitlines()]
    flipped = _role_first(lines, roles)
    for line in lines:
        if not line:
            heading = ""
            continue
        contacts = re.findall(r"(?<!\w)@\w{4,32}|\b[\w.+-]+@[\w-]+\.[\w.-]+", line)
        head = re.fullmatch(rf"(?i)((?:\w+ )?(?:{roles})s?)\s*:?", line)
        first = re.match(rf"(?i)((?:\w+ )?(?:{roles})s?)\s*[:–—-]\s*(.+)$", line)
        last = re.match(rf"(?i)(\S.{{0,60}}?)\s*[:–—,(\[|-]\s*((?:[\w/ ]+ )?(?:{roles})\b[\w/ ]*)[)\]]?", line)
        dashed = _DASHED.fullmatch(line)
        if head:
            heading = head[1]
        elif first:
            for name in re.split(r"\s*[,;/]\s*|\s+and\s+", first[2]):
                if name.strip():
                    m.tie(m.party(name.lstrip("@"), identifiers=[c for c in contacts if c in name]), target,
                          tie_for(first[1]), first[1], evidence=line)
        elif dashed and not flipped and len(dashed[2].split()) <= 6:
            m.tie(m.party(dashed[1].lstrip("@"), identifiers=contacts), target, tie_for(dashed[2]), dashed[2], evidence=line)
        elif last:
            m.tie(m.party(last[1].lstrip("@"), identifiers=contacts), target, tie_for(last[2]), last[2].strip(), evidence=line)
        elif dashed and flipped and len(dashed[2].split()) == 1:
            m.tie(m.party(dashed[2].lstrip("@"), identifiers=contacts), target, tie_for(dashed[1]), dashed[1], evidence=line)
        elif re.fullmatch(r"\w[\w /&-]{1,40}:", line):           # a heading of their own: "Money:"
            heading = line[:-1].strip()
        elif heading and len(line.split()) <= 4:
            m.tie(m.party(line.split()[0].lstrip("@"), identifiers=contacts), target, tie_for(heading), heading, evidence=line)
        elif line.casefold() == group.casefold():
            continue
        elif re.fullmatch(r"@?[\w.\-]{3,40}", line):              # a name alone is a member nobody gave a role
            m.tie(m.party(line.lstrip("@"), identifiers=contacts), target, "MEMBER_OF", evidence=line)
        else:
            unread.append(line)
    return m.out(unread=unread)


_OTHER = re.compile(r"(?i)\b(escrow|garant|guarantor|гарант|middleman|support|partner|admin)\b")


def _contact_block(text: str, person: str) -> dict:
    """An actor's published contacts. Lines naming an escrow, guarantor or anyone else belong to that person: giving
    them to the publisher is an easy and serious mistake."""
    if not person:
        raise Unreadable("Say whose contact block this is.")
    m = Map()
    owner = m.party(person)
    for line in (raw.strip() for raw in text.splitlines()):
        if not line:
            continue
        other = _OTHER.search(line.split(":", 1)[0]) or re.match(r"(?i)\s*(escrow|garant|guarantor|гарант)\b", line)
        if other:
            word = other[1].lower()
            m.party(f"{word} named by {person}", identifiers=[line], key=f"other:{word}")
            if word in ("escrow", "garant", "guarantor", "гарант", "middleman"):
                m.tie(f"other:{word}", owner, "ESCROW_FOR" if word in ("escrow", "middleman") else "GUARANTOR_FOR",
                      evidence=line)
        else:
            m.party(person, identifiers=[line])
    return m.out()


def _stix(text: str) -> dict:
    data = _json(text)
    found = data.get("objects") if isinstance(data, dict) else None
    objects = [o for o in found if isinstance(o, dict)] if isinstance(found, list) else []
    m, keys, skipped = Map(), {}, 0
    for o in objects:
        if o.get("type") not in ("threat-actor", "intrusion-set") or not o.get("name") or not o.get("id"):
            continue
        kind = str(o.get("x_opencti_type", "")).lower()
        alone = kind == "threat-actor-individual" or (not kind and o.get("resource_level") == "individual")
        keys[o["id"]] = m.party(str(o["name"]), "INDIVIDUAL" if alone else "GROUP", [f"alias: {a}" for a in o.get("aliases") or []],
                                key=o["id"])
    for o in objects:
        if o.get("type") != "relationship":
            continue
        a, b = keys.get(o.get("source_ref")), keys.get(o.get("target_ref"))
        if a and b and o.get("relationship_type") in _STIX_TIES:
            m.tie(a, b, _STIX_TIES[o["relationship_type"]], start=o.get("start_time"), end=o.get("stop_time"),
                  evidence=o.get("description") or f"STIX {o['relationship_type']}")
        else:
            skipped += 1
    if not m.parties:
        raise Unreadable("That bundle holds no threat actors or intrusion sets.")
    return m.out(["1 other relationship was not about actors and was left out." if skipped == 1 else
                  f"{skipped} other relationships were not about actors and were left out."] if skipped else [])
