"""Ties between profiles, and between a profile and a name nobody has profiled.

A tie is a statement like any other, so each has its own claim in the section GROUPS. One found by a machine is a
suggestion until somebody accepts it: it has an explanation instead of a claim. A tie whose other end the reader may not
open is left out everywhere, without a word: the claim does not name that profile either, and the name is put in when it is
read by somebody who may open both.
"""
from __future__ import annotations

import datetime as dt
import uuid

from correl8 import access, claims, ledger
from correl8.accounts import User
from correl8.db import Conn, all_rows, one
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.identifiers import handle
from correl8.vocab import RELATIONSHIPS

#: What a card shows: the groups a person belongs to, and for a group what it came from or works under.
_BELONGS = ("MEMBER_OF", "LEADS", "AFFILIATE_OF")
_LINEAGE = ("AFFILIATE_OF", "SPLINTER_OF", "REBRAND_OF")
EDGES = 2000


def _visible(alias: str) -> str:
    return access.under(access.VISIBLE, "p", alias)


#: Ties this reader may see. Withdrawing a tie's claim withdraws the tie.
SEEN = f"""SELECT r.*, c.confidence, c.profile_id AS claim_profile_id, s.kind AS source_kind, s.display_name AS source_display,
                  s.visibility AS source_visibility, s.classification AS source_classification,
                  t.kind AS target_kind, t.display_name AS target_display, t.visibility AS target_visibility,
                  t.classification AS target_classification
             FROM relationship r LEFT JOIN claim c ON c.id = r.claim_id
                  LEFT JOIN profile s ON s.id = r.source_id LEFT JOIN profile t ON t.id = r.target_id
            WHERE r.removed_at IS NULL AND c.withdrawn_at IS NULL AND r.classification <= %(clearance)s::tlp
              AND (c.id IS NULL OR c.classification <= %(clearance)s::tlp)
              AND (r.source_id IS NULL OR {_visible("s")}) AND (r.target_id IS NULL OR {_visible("t")})"""


def _name(row: dict, end: str) -> str:
    return row[f"{end}_display"] or row[f"{end}_name"]


def view(row: dict, profile_id) -> dict:
    """Relationship, read from `profile_id`'s side."""
    t, out = RELATIONSHIPS[row["type"]], row["source_id"] == profile_id
    other = "target" if out else "source"
    return {"id": row["id"], "type": row["type"], "label": t["label"] if out or not t["directed"] else t["inverse"],
            "direction": "BOTH" if not t["directed"] else "OUT" if out else "IN",
            "other": {"id": row[f"{other}_id"], "name": _name(row, other), "kind": row[f"{other}_kind"]},
            **{k: row[k] for k in ("role", "sign", "valid_from", "valid_to", "suggested", "explanation")},
            "claim": {"id": row["claim_id"], "confidence": row["confidence"]} if row["claim_id"] else None}


# -- reading --------------------------------------------------------------------------------------------------

def for_profile(conn: Conn, user: User, profile_id) -> list[dict]:
    rows = all_rows(conn, SEEN + " AND (r.source_id = %(id)s OR r.target_id = %(id)s) ORDER BY r.suggested, r.valid_from DESC NULLS LAST, r.created_at",
                    access.params(user, id=profile_id))
    return [view(r, _same(r, profile_id)) for r in rows if r["type"] in RELATIONSHIPS]


def _same(row: dict, profile_id):
    """The caller's id as the database gives it, so it compares whether it came as text or as a UUID."""
    return next(i for i in (row["source_id"], row["target_id"]) if str(i) == str(profile_id))


def named(conn: Conn, user: User, rows: list[dict]) -> list[dict]:
    """Rows of `claim` on their way to this reader. One that belongs to a tie says who is at the other end of it, where the
    reader may see that tie. What is stored, and frozen in a version, does not."""
    ties = {r["claim_id"]: r for r in all_rows(conn, SEEN + " AND r.claim_id = ANY(%(ids)s)", access.params(
        user, ids=[r["id"] for r in rows if r["section"] == "GROUPS"]))}
    for row in rows:
        if tie := ties.get(row["id"]):
            far = "target" if tie["source_id"] == row["profile_id"] else "source"
            if tie[f"{far}_id"] and row["value"] == _OTHER[tie[f"{far}_kind"]]:
                row["value"] = _with_role(tie[f"{far}_display"], tie["role"])
    return rows


def named_in(claims_: list[dict], ties: list[dict]) -> list[dict]:
    """The same for a frozen version, from the ties frozen with it. The caller has left out the ties its reader may not see."""
    ends = {str(t["claim_id"]): t for t in ties if t["claim_id"]}
    return [c | {"value": _with_role(ends[str(c["id"])]["other"]["display_name"], ends[str(c["id"])]["role"])}
            if str(c["id"]) in ends and c["value"] in _OTHER.values() else c for c in claims_]


def brief(conn: Conn, user: User, ids) -> dict:
    """{id: {"groups": [...], "member_count": n}} for cards. Accepted and current ties only, and only those the reader
    may see: a count that included the others would give them away."""
    ids = list(ids)
    if not ids:
        return {}
    kinds = {r["id"]: r["kind"] for r in all_rows(conn, "SELECT id, kind FROM profile WHERE id = ANY(%s)", (ids,))}
    out = {i: {"groups": [], "member_count": 0 if kind == "GROUP" else None} for i, kind in kinds.items()}
    members: dict = {}
    for r in all_rows(conn, SEEN + """ AND NOT r.suggested AND (r.valid_to IS NULL OR r.valid_to >= current_date)
                                       AND r.type = ANY(%(types)s) AND (r.source_id = ANY(%(ids)s) OR r.target_id = ANY(%(ids)s))
                                       ORDER BY r.created_at""",
                      access.params(user, ids=ids, types=list({*_BELONGS, *_LINEAGE}))):
        a, b = r["source_id"], r["target_id"]
        if a in out and r["type"] in (_BELONGS if kinds[a] == "INDIVIDUAL" else _LINEAGE):
            group = {"id": b, "name": _name(r, "target"), "role": r["role"]}
            if all((g["id"], g["name"]) != (b, group["name"]) for g in out[a]["groups"]):
                out[a]["groups"].append(group)
        if kinds.get(b) == "GROUP" and r["type"] in _BELONGS and r["source_kind"] != "GROUP":
            members.setdefault(b, set()).add(a or handle(r["source_name"]))
    for i, who in members.items():
        out[i]["member_count"] = len(who)
    return out


def network(conn: Conn, user: User, profile_id, depth: int = 1) -> dict:
    """The ties around a profile, `depth` steps out, and those among the profiles that turn up, with what was paid between them and
    the identifiers two of them hold. Ties are statements with a claim. The other two are worked out, and only say where to look."""
    from correl8 import payments
    centre = access.open_profile(conn, user, profile_id)
    if depth not in (1, 2):
        raise invalid("The network goes one or two steps out.")
    reached, rows = {centre["id"]}, {}
    money, others = [], {}
    for _ in range(depth):
        money, others = payments.links(conn, user, reached)
        found = all_rows(conn, SEEN + " AND (r.source_id = ANY(%(ids)s) OR r.target_id = ANY(%(ids)s)) ORDER BY r.created_at LIMIT %(most)s",
                         access.params(user, ids=list(reached), most=EDGES))
        rows |= {r["id"]: r for r in found}
        reached |= {i for r in found for i in (r["source_id"], r["target_id"]) if i} | {uuid.UUID(n["id"]) for n in others.values() if n["profiled"]}
    rows |= {r["id"]: r for r in all_rows(
        conn, SEEN + " AND r.source_id = ANY(%(ids)s) AND r.target_id = ANY(%(ids)s) ORDER BY r.created_at LIMIT %(most)s",
        access.params(user, ids=list(reached), most=EDGES))}
    nodes = {str(centre["id"]): {"id": str(centre["id"]), "name": centre["display_name"], "kind": centre["kind"], "profiled": True,
                                 "centre": True}}
    edges = []
    for r in rows.values():
        if r["type"] not in RELATIONSHIPS:
            continue
        ends = []
        for end, far in (("source", "target"), ("target", "source")):
            # A bare name stays with the profile that mentions it: two pages naming "admin" need not mean one person.
            key = str(r[f"{end}_id"]) if r[f"{end}_id"] else f"name:{r[f'{far}_id']}:{handle(r[f'{end}_name'])}"
            nodes.setdefault(key, {"id": key, "name": _name(r, end), "kind": r[f"{end}_kind"],
                                   "profiled": r[f"{end}_id"] is not None, "centre": False})
            ends.append(key)
        edges.append({"id": r["id"], "kind": "TIE", "source": ends[0], "target": ends[1], "label": RELATIONSHIPS[r["type"]]["label"],
                      "sign": r["sign"], "suggested": r["suggested"], "confidence": r["confidence"],
                      "from": r["valid_from"], "to": r["valid_to"]})
    clusters = _clusters(str(centre["id"]), edges)
    money += [e for e in payments.links(conn, user, reached)[0] if e["id"] not in {m["id"] for m in money} and {e["source"], e["target"]} <= {*nodes, *others}]
    for e in money:
        for key in (e["source"], e["target"]):
            nodes.setdefault(key, others.get(key) and others[key] | {"centre": False})
    edges += money
    ledger.record(conn, user, "NETWORK_VIEWED", "profile", centre["id"], centre["id"], depth=depth, ties=len(edges))
    return {"nodes": list(nodes.values()), "edges": edges, "clusters": clusters}


def _clusters(centre: str, edges: list[dict]) -> list[dict]:
    """Knots of ties among the others. Everybody is tied to the centre, so it says nothing and is left out."""
    import networkx as nx
    g = nx.Graph()
    for e in edges:
        if e["sign"] >= 0 and centre not in (e["source"], e["target"]):
            g.add_edge(e["source"], e["target"])
    if g.number_of_nodes() < 3:
        return []
    found = nx.community.louvain_communities(g, seed=7) if g.number_of_edges() < EDGES else []
    out = []
    for group in sorted(found, key=lambda c: (-len(c), min(c))):
        inside = g.subgraph(group).number_of_edges()
        outside = sum(1 for a, b in g.edges if (a in group) != (b in group))
        if len(group) >= 3 and inside > outside:
            out.append({"ids": sorted(group), "explanation":
                        f"These {len(group)} have {inside} ties among themselves and {outside} to the others shown. An algorithm "
                        "found this. It suggests where to look, and does not show that they are a group."})
    return out


# -- writing --------------------------------------------------------------------------------------------------

def _permit(type_: str, source_kind: str | None, target_kind: str | None) -> None:
    t = RELATIONSHIPS.get(type_)
    if t is None:
        raise invalid("That is not a kind of relationship Correl8 knows.")
    for kind, allowed, side in ((source_kind, t["from"], "starts"), (target_kind, t["to"], "ends")):
        if kind and kind not in allowed:
            only = " or ".join({"INDIVIDUAL": "an actor", "GROUP": "a group"}[k] for k in allowed)
            raise invalid(f"That relationship {side} at {only}. “{t['label'].capitalize()}” cannot be used here.")


def existing(conn: Conn, user: User, type_: str, source, target) -> dict | None:
    """A live tie of this type between the same two ends, each (profile id or None, name). One this person may not see is not
    found: saying that it is there would give it away, so they record their own beside it."""
    swap = not RELATIONSHIPS[type_]["directed"]
    for (a, a_name), (b, b_name) in ((source, target), (target, source))[:2 if swap else 1]:
        row = one(conn, SEEN + """ AND r.type = %(type)s AND (r.valid_to IS NULL OR r.valid_to >= current_date)
                              AND r.source_id IS NOT DISTINCT FROM %(a)s::uuid AND r.target_id IS NOT DISTINCT FROM %(b)s::uuid
                              AND (r.source_id IS NOT NULL OR lower(r.source_name) = lower(%(a_name)s))
                              AND (r.target_id IS NOT NULL OR lower(r.target_name) = lower(%(b_name)s)) LIMIT 1""",
                  access.params(user, type=type_, a=a, b=b, a_name=a_name, b_name=b_name))
        if row:
            return row
    return None


#: What a claim says of a profile at the other end. Migration 0012 knows these words too.
_OTHER = {"INDIVIDUAL": "An actor with a profile of their own", "GROUP": "A group with a profile of its own"}


def _with_role(name: str, role: str) -> str:
    return f"{name} ({role})" if role else name


def _words(type_: str, out: bool, kind: str | None, name: str, role: str) -> tuple[str, str]:
    """What the claim says. `kind` is that of the profile at the other end, if it has one. Who may open that can change any
    day, and the readers of this page are others, so neither its name nor the role is copied here. See `named`."""
    t = RELATIONSHIPS[type_]
    label = t["label"] if out or not t["directed"] else t["inverse"]
    return label[:1].upper() + label[1:], _OTHER[kind] if kind else _with_role(name, role)


def create(conn: Conn, user: User, home: dict, *, type: str, source: tuple, target: tuple, role: str = "", valid_from=None,
           valid_to=None, item_ids=(), suggested: bool = False, explanation: str = "", import_id=None, classification="CLEAR"):
    """A tie, with its claim on `home`, which is one of its ends. An end is (profile row or None, name). The caller has opened both."""
    (a, a_name), (b, b_name) = source, target
    _permit(type, a and a["kind"], b and b["kind"])
    if a and b and a["id"] == b["id"]:
        raise invalid("A profile cannot have a relationship with itself.")
    if valid_from and valid_to and valid_to < valid_from:
        raise invalid("It cannot end before it starts.")
    out = a is not None and a["id"] == home["id"]
    other = b if out else a
    label = access.strictest(classification, *(p["classification"] for p in (a, b) if p))
    claim_id = None
    if not suggested:
        said, what = _words(type, out, other and other["kind"], b_name if out else a_name, role)
        claim_id = claims.create(conn, user, home["id"], section="GROUPS", label=said, value_=what, valid_from=valid_from,
                                 valid_to=valid_to, classification=label, items=list(item_ids))["id"]
    row = one(conn, """INSERT INTO relationship (source_id, source_name, target_id, target_name, type, role, sign, valid_from, valid_to,
                                                 suggested, explanation, claim_id, import_id, classification, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
              (a and a["id"], a_name, b and b["id"], b_name, type, role, RELATIONSHIPS[type]["sign"], valid_from, valid_to,
               suggested, explanation, claim_id, import_id, label, user.id))
    ledger.record(conn, user, "RELATIONSHIP_SUGGESTED" if suggested else "RELATIONSHIP_ADDED", "relationship", row["id"], home["id"],
                  type=type, role=role)
    access.touched(conn, home["id"])
    return row


def add(conn: Conn, user: User, profile_id, *, type: str, direction: str, other_id=None, other_name: str | None = None, role: str = "",
        valid_from=None, valid_to=None, item_ids=()) -> dict:
    for i in (profile_id, other_id):
        if i:
            access.open_profile(conn, user, i)
    access.lock(conn, profile_id, other_id)      # both ends, so that neither is merged away meanwhile
    home = access.open_profile(conn, user, profile_id, write=True)
    if type not in RELATIONSHIPS:
        raise invalid("That is not a kind of relationship Correl8 knows.")
    if direction not in ("OUT", "IN", "BOTH") or direction == "BOTH" and RELATIONSHIPS[type]["directed"]:
        raise invalid("Say which way it goes: that kind of relationship is not the same from both sides.")
    other, name = None, (other_name or "").strip()
    if other_id:
        other = access.open_profile(conn, user, other_id)
        if other["merged_into_id"]:
            raise conflict("That profile was merged into another one. Choose the one it became.")
        name = other["display_name"]
    if not name:
        raise invalid("Choose the other profile, or give a name nobody has profiled yet.")
    me, them = (home, home["display_name"]), (other, name[:200])
    source, target = (them, me) if direction == "IN" else (me, them)
    _permit(type, source[0] and source[0]["kind"], target[0] and target[0]["kind"])
    if existing(conn, user, type, *((p and p["id"], n) for p, n in (source, target))):
        raise conflict("That relationship is already there. Change it, or give the earlier one an end date first.")
    row = create(conn, user, home, type=type, source=source, target=target, role=role.strip(), valid_from=valid_from, valid_to=valid_to,
                 item_ids=item_ids)
    return _one(conn, user, row["id"], home["id"])


def _open(conn: Conn, user: User, relationship_id, *, write: bool = False, also=()) -> tuple[dict, dict]:
    """The tie and the profile its claim is on. A suggestion has no claim: it belongs to whichever end the reader may change.
    `also` are profiles to lock with them."""
    row = one(conn, SEEN + " AND r.id = %(id)s", access.params(user, id=relationship_id))
    if row is None:
        raise not_found("That relationship")
    if write:
        claims.lock_reach(conn, claim_ids=[row["claim_id"]] if row["claim_id"] else (), profile_ids=[i for i in (row["source_id"], row["target_id"], *also) if i])
        row = one(conn, SEEN + " AND r.id = %(id)s", access.params(user, id=relationship_id))     # again, now that it is ours
        if row is None:
            raise not_found("That relationship")
    ends = [i for i in (row["source_id"], row["target_id"]) if i]
    if row["claim_profile_id"] in ends:
        return row, access.open_profile(conn, user, row["claim_profile_id"], write=write)
    for n, i in enumerate(ends):
        try:
            return row, access.open_profile(conn, user, i, write=write)
        except Refused:
            if n == len(ends) - 1:
                raise
    raise not_found("That relationship")


def _one(conn: Conn, user: User, relationship_id, profile_id) -> dict:
    return view(one(conn, SEEN + " AND r.id = %(id)s", access.params(user, id=relationship_id)), profile_id)


def change(conn: Conn, user: User, relationship_id, changes: dict) -> dict:
    """`changes` holds only what was sent: role, valid_from, valid_to, suggested=False, which accepts a suggestion, and other_id,
    which joins an end that is only a name to its profile. The claim and its evidence stay. Its grade was given to a name."""
    joined = changes.get("other_id")
    if joined:
        access.open_profile(conn, user, joined)
    row, home = _open(conn, user, relationship_id, write=True, also=[joined])
    if changes.get("suggested"):
        raise invalid("A relationship cannot be turned back into a suggestion. Remove it instead.")
    now = {k: changes.get(k, row[k]) for k in ("role", "valid_from", "valid_to")}
    now["role"] = (now["role"] or "").strip()
    if now["valid_from"] and now["valid_to"] and now["valid_to"] < now["valid_from"]:
        raise invalid("It cannot end before it starts.")
    accepted = row["suggested"] and changes.get("suggested") is False
    out = row["source_id"] == home["id"]
    far = "target" if out else "source"
    label, name = row["classification"], row[f"{far}_name"]
    if joined:
        other = _joining(conn, user, row, home, far, joined, now["valid_to"])
        label, name = access.strictest(label, other["classification"]), other["display_name"]
        row = row | {f"{far}_id": other["id"], f"{far}_kind": other["kind"], f"{far}_display": name}
    said, what = _words(row["type"], out, row[f"{far}_kind"], _name(row, far), now["role"])
    was = {k: row[k] for k, v in now.items() if v != row[k]}
    claim_id = row["claim_id"]
    if accepted:
        claim_id = claims.create(conn, user, home["id"], section="GROUPS", label=said, value_=what, valid_from=now["valid_from"],
                                 valid_to=now["valid_to"], classification=label)["id"]
    elif claim_id:
        if was or joined:             # the grade was given to the role, the dates and the name as they stood
            claims._clear_grade(conn, claim_id)
            # One reason for every change, and no words of the claim: with the name it had, they would tell those who may not open
            # the profile it was joined to that there is one.
            claims.supersede(conn, user, claim_ids=[claim_id], why="a relationship changed")
            claims.edit(conn, user, claim_id, value_=what, quoted=not joined)
        conn.execute("UPDATE claim SET valid_from = %s, valid_to = %s, classification = greatest(classification, %s::tlp) WHERE id = %s",
                     (now["valid_from"], now["valid_to"], label, claim_id))
    conn.execute(f"""UPDATE relationship SET role = %s, valid_from = %s, valid_to = %s, suggested = suggested AND NOT %s, claim_id = %s,
                            {far}_id = %s, {far}_name = %s, classification = %s WHERE id = %s""",
                 (now["role"], now["valid_from"], now["valid_to"], accepted, claim_id, row[f"{far}_id"], name, label, row["id"]))
    ledger.record(conn, user, "RELATIONSHIP_ACCEPTED" if accepted else "RELATIONSHIP_CHANGED", "relationship", row["id"], home["id"],
                  **{k: now[k] for k in was}, was=was, **({"grade_removed": row["confidence"]} if (was or joined) and row["confidence"] else {}),
                  **({"other": str(joined), "value": row[f"{far}_name"]} if joined else {}))       # `value` is the name it had
    access.touched(conn, home["id"])
    return _one(conn, user, row["id"], home["id"])


def _joining(conn: Conn, user: User, row: dict, home: dict, far: str, other_id, ends) -> dict:
    """The profile that the name at the far end turns out to be, if the tie can have it there."""
    if row[f"{far}_id"]:
        raise conflict(f"The other end is {row[f'{far}_display']} already. Remove the relationship and add the right one.")
    other = access.open_profile(conn, user, other_id)
    if other["merged_into_id"]:
        raise conflict("That profile was merged into another one. Choose the one it became.")
    if other["id"] == home["id"]:
        raise invalid("A profile cannot have a relationship with itself.")
    kinds = {far: other["kind"], "source" if far == "target" else "target": home["kind"]}
    _permit(row["type"], kinds["source"], kinds["target"])
    ids = {far: other["id"], "source" if far == "target" else "target": home["id"]}
    if (ends is None or ends >= dt.date.today()) and existing(conn, user, row["type"], (ids["source"], ""), (ids["target"], "")):
        raise conflict(f"{home['display_name']} and {other['display_name']} have that relationship already. Remove this one, or give one of the "
                       "two an end date first.")
    return other


def remove(conn: Conn, user: User, relationship_id) -> None:
    row, home = _open(conn, user, relationship_id, write=True)
    conn.execute("UPDATE relationship SET removed_at = now() WHERE id = %s", (row["id"],))
    if row["claim_id"]:
        claims.withdraw(conn, user, row["claim_id"], "The relationship was removed.")
    ledger.record(conn, user, "RELATIONSHIP_REMOVED", "relationship", row["id"], home["id"], type=row["type"], suggested=row["suggested"])
    access.touched(conn, home["id"])
