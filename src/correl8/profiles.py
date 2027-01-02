"""Profiles: the card and the page, making and changing them, their names and identifiers, who may open them, and
putting two together or taking one apart.

A profile the reader may not open is absent from every list here. A merge or a split never lowers a classification,
and never opens a restricted profile to anybody new.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid

from correl8 import access, alerts, claims, ledger, ownership, policy, views, when
from correl8.accounts import TLP, User
from correl8.db import Conn, Jsonb, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.identifiers import COMMON_HANDLES, TYPES, Found, handle, make, on_forum
from correl8.vocab import LABELS, MOTIVATIONS

KINDS = ("INDIVIDUAL", "GROUP")
VISIBILITY = ("TEAM", "RESTRICTED")
SORTS = ("updated", "name", "last_seen", "completeness")
TABLES = ("identifiers", "claims", "evidence", "timeline", "relationships", "payments", "indicators", "forums")
#: Completeness is worked out per profile, so sorting or filtering by it is refused above this many matches.
COMPLETENESS_CAP = 10_000
EXPORT_CAP = 5000
SIMILAR_AT = 0.5


def _claim_seen(alias: str) -> str:
    """`claims.READABLE` for a table under another name."""
    return access.under(claims.READABLE, "c", alias)


def _held(alias: str) -> str:
    """`access.ACCOUNT_SEEN` for a table under another name."""
    return access.under(access.ACCOUNT_SEEN, "a", alias)


#: The weakest graded attribution claim, which is what a card may claim for the whole of it.
_ATTRIBUTION = """(SELECT min(c.confidence) FROM claim c WHERE c.profile_id = p.id AND c.section = 'ATTRIBUTION'
                    AND c.confidence IS NOT NULL AND c.withdrawn_at IS NULL AND c.classification <= %(clearance)s::tlp)"""
#: A display name as `identifiers.handle` would fold it.
_FOLDED = r"ltrim(lower(btrim(regexp_replace(normalize(p.display_name, NFKC), '\s+', ' ', 'g'))), '@')"


# -- the list -------------------------------------------------------------------------------------------------

#: Where a search looks besides the name: (table, columns, the words for a card, condition).
_PLACES = (
    ("alias", "x.value AS what", "alias {what}", "x.norm ILIKE %(nlike)s OR similarity(x.norm, %(nq)s) >= 0.45"),
    ("account", "x.value || CASE WHEN x.held_by = 'ACTOR' THEN '' ELSE ', not their own' END AS what, x.type", "{label} {what}", f"{_held('x')} AND (x.norm ILIKE %(nlike)s OR x.value ILIKE %(like)s)"),
    ("payment", "coalesce(x.txid, x.to_value, x.from_value) AS what", "payment {what}",
     "x.removed_at IS NULL AND x.classification <= %(clearance)s::tlp AND (x.txid ILIKE %(like)s OR x.from_value ILIKE %(like)s OR x.to_value ILIKE %(like)s)"),
    ("forum_account", "'' AS what", "a forum account", """x.removed_at IS NULL AND EXISTS (SELECT 1 FROM forum_sighting s WHERE s.account_id = x.id AND s.removed_at IS NULL
        AND s.classification <= %(clearance)s::tlp AND (s.uid_norm ILIKE %(nlike)s OR s.handle_norm ILIKE %(nlike)s OR s.url ILIKE %(like)s OR x.forum ILIKE %(like)s))"""),
    ("note", "'' AS what", "a note", "x.deleted_at IS NULL AND x.body ILIKE %(like)s"),
    ("claim", "x.label AS what", "claim “{what}”",
     f"x.withdrawn_at IS NULL AND {_claim_seen('x')} AND (x.label ILIKE %(like)s OR x.value ILIKE %(like)s)"),
    ("item", "x.title AS what", "evidence “{what}”",
     "x.purged_at IS NULL AND x.classification <= %(clearance)s::tlp AND "
     "(x.search @@ plainto_tsquery('simple', %(q)s) OR x.title ILIKE %(like)s)"),
)


def like(text: str) -> str:
    """`text` found anywhere, with nothing in it read as a wildcard."""
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _terms(q: str) -> dict:
    folded = handle(q) or q
    return {"q": q, "like": like(q), "nq": folded, "nlike": like(folded)}


def _where(user: User, f: dict) -> tuple[str, dict]:
    """The filters of the contract as one condition over `profile p`, so counts and pages come from the same rows."""
    f = {k: v.strip() if isinstance(v, str) else v for k, v in f.items()}
    f = {k: v for k, v in f.items() if v not in (None, "")}
    for key, choices in (("kind", KINDS), ("status", LABELS["status"]), ("work_state", LABELS["work_state"]),
                         ("confidence", LABELS["confidence"]), ("motivation", MOTIVATIONS)):
        if key in f and f[key] not in choices:
            raise invalid(f"That {key.replace('_', ' ')} is not one Correl8 knows. Choose one from the list.")
    p = claims.readable_params(user)
    where = ["p.merged_into_id IS NULL", access.VISIBLE]

    def add(condition: str, **more) -> None:
        where.append(condition)
        p.update(more)

    for key in ("kind", "status", "work_state"):
        if key in f:
            add(f"p.{key} = %({key})s", **{key: f[key]})
    for key, column in (("role", "roles"), ("language", "languages"), ("tag", "tags")):
        if key in f:
            add(f"EXISTS (SELECT 1 FROM unnest(p.{column}) w WHERE lower(w) = lower(%({key})s))", **{key: f[key]})
    if "platform" in f:
        add(f"EXISTS (SELECT 1 FROM account a WHERE a.profile_id = p.id AND lower(a.platform) = lower(%(platform)s) AND {access.ACCOUNT_SEEN})",
            platform=f["platform"])
    if "motivation" in f:
        access.need_section(user, "IDEOLOGY")      # or the filter would say who was assessed as what
        add("""EXISTS (SELECT 1 FROM motivation m JOIN claim c ON c.id = m.claim_id WHERE m.profile_id = p.id AND m.value = %(motivation)s
                        AND m.removed_at IS NULL AND c.withdrawn_at IS NULL AND c.classification <= %(clearance)s::tlp)""",
            motivation=f["motivation"])
    if "group" in f:
        from correl8 import groups
        gid = _uuid(f["group"])
        end = "g.target_id = %(group)s" if gid else "lower(coalesce(g.target_display, g.target_name)) = lower(%(group)s)"
        add(f"""EXISTS (SELECT 1 FROM ({groups.SEEN}) g WHERE g.source_id = p.id AND NOT g.suggested AND {end}
                        AND (g.valid_to IS NULL OR g.valid_to >= current_date)
                        AND g.type IN ('MEMBER_OF', 'LEADS', 'AFFILIATE_OF', 'SPLINTER_OF', 'REBRAND_OF'))""", group=gid or f["group"])
    if "owner" in f:
        if not _uuid(f["owner"]):
            raise invalid("Choose the owner from the list of people.")
        add("p.owner_id = %(owner)s", owner=_uuid(f["owner"]))
    if "confidence" in f:
        add(f"{_ATTRIBUTION} >= %(confidence)s::confidence", confidence=f["confidence"])
    if "active_since" in f:
        try:
            since = dt.date.fromisoformat(str(f["active_since"]))
        except ValueError:
            raise invalid("Give the date as year, month and day, such as 2026-12-09.") from None
        add("p.last_seen >= %(since)s", since=since)
    if "q" in f:
        if len(f["q"]) > 200:
            raise invalid("Search for up to 200 characters. Use Paste anything for longer text.")
        places = ["p.display_name ILIKE %(like)s", "similarity(p.display_name, %(q)s) >= 0.45",
                  "p.search @@ plainto_tsquery('simple', %(q)s)", "p.case_reference ILIKE %(like)s", "p.officer_in_case ILIKE %(like)s",
                  "EXISTS (SELECT 1 FROM item x WHERE x.profile_id = p.id AND x.classification <= %(clearance)s::tlp AND x.exhibit_ref ILIKE %(like)s)"]
        places += [f"EXISTS (SELECT 1 FROM {table} x WHERE x.profile_id = p.id AND ({cond}))" for table, _, _, cond in _PLACES]
        add("(" + " OR ".join(places) + ")", **_terms(f["q"]))
    return " AND ".join(where), p


def _uuid(text) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(text))
    except ValueError:
        return None


def _order(sort: str | None) -> tuple[str, bool, str]:
    sort = (sort or "-updated").strip()
    down, key = sort.startswith("-"), sort.removeprefix("-")
    if key not in SORTS:
        raise invalid("Sort by updated, name, last seen or completeness.")
    way = "DESC" if down else "ASC"
    sql = {"updated": f"p.updated_at {way}", "name": f"lower(p.display_name) {way}", "last_seen": f"p.last_seen {way} NULLS LAST",
           "completeness": "p.updated_at DESC"}[key]
    return key, down, f"{sql}, p.id"


def _scores(conn: Conn, ids: list) -> dict:
    from correl8 import gates
    out: dict = {}
    for start in range(0, len(ids), 200):
        out |= {str(k): v for k, v in gates.completeness(conn, ids[start:start + 200]).items()}
    return out


def _ids(conn: Conn, user: User, f: dict, cap: int) -> list:
    """Every matching id in the asked order. Above `cap` it refuses, so nothing is ever quietly cut short."""
    where, p = _where(user, f)
    key, down, order = _order(f.get("sort"))
    ids = [r["id"] for r in all_rows(conn, f"SELECT p.id FROM profile p WHERE {where} ORDER BY {order} LIMIT %(most)s",
                                     p | {"most": cap + 1})]
    if len(ids) > cap:
        raise invalid(f"More than {cap} profiles match, which is too many for this. Narrow the filters and try again.")
    least = f.get("min_completeness")
    if key == "completeness" or least is not None:
        scores = _scores(conn, ids)
        if least is not None:
            ids = [i for i in ids if scores.get(str(i), 0) >= least]
        if key == "completeness":
            ids.sort(key=lambda i: scores.get(str(i), 0), reverse=down)
    return ids


def listing(conn: Conn, user: User, f: dict, limit: int = 50, offset: int = 0) -> dict:
    """Page<ProfileCard>. `f` holds the contract's query parameters."""
    if f.get("min_completeness") is not None or str(f.get("sort") or "").removeprefix("-") == "completeness":
        ids = _ids(conn, user, f, COMPLETENESS_CAP)
        total, page_ids = len(ids), ids[offset:offset + limit]
    else:
        where, p = _where(user, f)
        order = _order(f.get("sort"))[2]
        total = value(conn, f"SELECT count(*) FROM profile p WHERE {where}", p)
        page_ids = [r["id"] for r in all_rows(conn, f"SELECT p.id FROM profile p WHERE {where} ORDER BY {order} LIMIT %(n)s OFFSET %(o)s",
                                              p | {"n": limit, "o": offset})]
    rows = cards(conn, user, page_ids)
    if q := (f.get("q") or "").strip():
        _explain(conn, user, rows, q)
    return {"rows": rows, "total": total}


def best(conn: Conn, user: User, q: str, limit: int = 5) -> tuple[list[dict], dict]:
    """The closest matches to a search: up to `limit` actors and as many groups, and how many of each matched."""
    where, p = _where(user, {"q": q})
    found = all_rows(conn, f"""
        SELECT x.id, x.kind, x.n FROM (
            SELECT p.id, p.kind, count(*) OVER (PARTITION BY p.kind) AS n, row_number() OVER (PARTITION BY p.kind ORDER BY
                   lower(p.display_name) = lower(%(q)s) DESC, similarity(p.display_name, %(q)s) DESC, p.updated_at DESC, p.id) AS place
              FROM profile p WHERE {where}) x
         WHERE x.place <= %(most)s ORDER BY x.kind DESC, x.place""", p | {"most": limit})
    rows = cards(conn, user, [r["id"] for r in found])
    _explain(conn, user, rows, q.strip())
    return rows, {r["kind"]: r["n"] for r in found}


def _explain(conn: Conn, user: User, rows: list[dict], q: str) -> None:
    """Why each card matched, from the first place it did."""
    if not rows:
        return
    p = claims.readable_params(user, ids=[r["id"] for r in rows], **_terms(q))
    why = {r["id"]: "name" for r in rows if q.casefold() in r["display_name"].casefold()}
    for r in all_rows(conn, """SELECT p.id, p.case_reference ILIKE %(like)s AS is_case FROM profile p
                                WHERE p.id = ANY(%(ids)s) AND (p.case_reference ILIKE %(like)s OR p.officer_in_case ILIKE %(like)s)""", p):
        why.setdefault(r["id"], "case reference" if r["is_case"] else "officer in the case")
    for r in all_rows(conn, """SELECT DISTINCT ON (x.profile_id) x.profile_id, x.exhibit_ref FROM item x WHERE x.profile_id = ANY(%(ids)s)
                                  AND x.classification <= %(clearance)s::tlp AND x.exhibit_ref ILIKE %(like)s ORDER BY x.profile_id""", p):
        why.setdefault(r["profile_id"], f"exhibit reference {r['exhibit_ref']}")
    for table, columns, words, cond in _PLACES:
        for r in all_rows(conn, f"""SELECT DISTINCT ON (x.profile_id) x.profile_id, {columns} FROM {table} x
                                     WHERE x.profile_id = ANY(%(ids)s) AND ({cond}) ORDER BY x.profile_id""", p):
            why.setdefault(r["profile_id"], words.format(what=r["what"], label=views.type_label(r.get("type", ""))))
    for r in rows:
        r["match"] = why.get(r["id"], "similar name or summary")


def cards(conn: Conn, user: User, ids) -> list[dict]:
    """ProfileCard for each of `ids` in the order given. Those the reader may not open are left out."""
    ids = [uuid.UUID(str(i)) for i in ids]
    if not ids:
        return []
    rows = all_rows(conn, f"""
        SELECT p.id, p.kind, p.display_name, p.classification, p.status, p.work_state, p.roles, p.languages, p.tags, p.first_seen,
               p.last_seen, p.updated_at, p.owner_id, u.name AS owner_name, {_ATTRIBUTION} AS attribution,
               (SELECT count(*) FROM item i WHERE i.profile_id = p.id AND i.state = 'POSSIBLE' AND i.purged_at IS NULL
                   AND i.classification <= %(clearance)s::tlp) AS possibles,
               EXISTS (SELECT 1 FROM item i WHERE i.id = p.avatar_item_id AND i.profile_id = p.id AND i.display_blob_id IS NOT NULL
                   AND i.purged_at IS NULL AND i.state <> 'RULED_OUT' AND i.classification <= %(clearance)s::tlp) AS avatar
          FROM profile p JOIN app_user u ON u.id = p.owner_id WHERE p.id = ANY(%(ids)s) AND {access.VISIBLE}""",
                    access.params(user, ids=ids))
    by = {r["id"]: r for r in rows}
    found = [by[i] for i in ids if i in by]
    if not found:
        return []
    shown = [r["id"] for r in found]
    names = {r["profile_id"]: r for r in all_rows(conn, """SELECT profile_id, (array_agg(value ORDER BY created_at, value))[1:5] AS first,
                                                              count(*) AS n FROM alias WHERE profile_id = ANY(%s) GROUP BY profile_id""", (shown,))}
    from correl8 import groups
    ties = {str(k): v for k, v in groups.brief(conn, user, shown).items()}
    scores = _scores(conn, shown)
    out = []
    for r in found:
        tie, name = ties.get(str(r["id"]), {}), names.get(r["id"])
        out.append({
            **{k: r[k] for k in ("id", "kind", "display_name", "classification", "status", "work_state", "roles", "languages", "tags",
                                 "attribution", "possibles", "first_seen", "last_seen", "updated_at", "avatar")},
            "aliases": name["first"] if name else [], "alias_count": name["n"] if name else 0,
            "groups": tie.get("groups", []), "member_count": tie.get("member_count"),
            "owner": views.person(r["owner_id"], r["owner_name"]), "completeness": scores.get(str(r["id"]), 0)})
    return out


def export_listing(conn: Conn, user: User, f: dict):
    ids = _ids(conn, user, f, EXPORT_CAP)
    rows = []
    for start in range(0, len(ids), 200):
        chunk = ids[start:start + 200]
        names = {r["profile_id"]: r["all"] for r in all_rows(
            conn, "SELECT profile_id, string_agg(value, '; ' ORDER BY created_at, value) AS all FROM alias WHERE profile_id = ANY(%s) GROUP BY 1",
            (chunk,))}
        rows += [[c["id"], LABELS["profile_kind"][c["kind"]], c["display_name"], LABELS["status"][c["status"]],
                  LABELS["work_state"][c["work_state"]], LABELS["tlp"][c["classification"]], names.get(c["id"], ""),
                  "; ".join(c["roles"]), "; ".join(c["languages"]), "; ".join(c["tags"]), c["owner"]["name"], c["completeness"],
                  c["attribution"], c["first_seen"], c["last_seen"], c["updated_at"]] for c in cards(conn, user, chunk)]
    from correl8 import exports
    ledger.record(conn, user, "PROFILES_EXPORTED", rows=len(rows), filters={k: str(v) for k, v in f.items() if k != "q" and v not in (None, "")})
    return exports.csv_response("profiles.csv", ["id", "kind", "name", "status", "work_state", "classification", "aliases", "roles",
                                                 "languages", "tags", "owner", "completeness", "attribution", "first_seen",
                                                 "last_seen", "updated_at"], rows, conn)


# -- duplicates -----------------------------------------------------------------------------------------------

def _found(identifier) -> Found | None:
    if isinstance(identifier, Found):
        return identifier
    if isinstance(identifier, dict):
        return make(identifier["type"], identifier.get("value") or identifier.get("norm") or "")
    return make(*identifier)


def _alike(conn: Conn, user: User, names: list[str], kind: str | None, found: list[Found]) -> list[dict]:
    """Readable profiles that may be the same subject: a shared strong identifier, then a shared handle, then a close
    name. A common handle says nothing about who uses it, so it is not matched."""
    why: dict = {}
    base = f"p.merged_into_id IS NULL AND {access.VISIBLE}"
    if strong := [f for f in found if f.strong]:
        for r in all_rows(conn, f"""SELECT p.id, a.type, a.value FROM unnest(%(t)s::text[], %(n)s::text[]) AS w(type, norm)
                                      JOIN account a ON a.type = w.type AND a.norm = w.norm JOIN profile p ON p.id = a.profile_id
                                     WHERE {base} AND a.strong AND {access.ACCOUNT_SEEN}""", access.params(user, t=[f.type for f in strong], n=[f.norm for f in strong])):
            why.setdefault(r["id"], f"{views.type_label(r['type'])} {r['value']}")
    told = {handle(n): n for n in names if handle(n) and handle(n) not in COMMON_HANDLES}
    if told:
        params = access.params(user, kind=kind, h=list(told), name=list(told.values()), at=SIMILAR_AT)
        same_kind = "(%(kind)s::text IS NULL OR p.kind = %(kind)s)"
        for r in all_rows(conn, f"""SELECT p.id, a.value FROM alias a JOIN profile p ON p.id = a.profile_id
                                     WHERE a.norm = ANY(%(h)s) AND {same_kind} AND {base} ORDER BY p.updated_at DESC LIMIT 20""", params):
            why.setdefault(r["id"], f"alias {r['value']}")
        for r in all_rows(conn, f"""
                SELECT p.id, bool_or({_FOLDED} = n.h) AS exact
                  FROM unnest(%(h)s::text[], %(name)s::text[]) AS n(h, name)
                  JOIN profile p ON {_FOLDED} = n.h OR similarity(p.display_name, n.name) >= %(at)s
                 WHERE {same_kind} AND {base} GROUP BY p.id
                 ORDER BY bool_or({_FOLDED} = n.h) DESC, max(similarity(p.display_name, n.name)) DESC LIMIT 20""", params):
            why.setdefault(r["id"], "same name" if r["exact"] else "similar name")
    rows = cards(conn, user, list(why)[:10])
    for row in rows:
        row["match"] = why[row["id"]]
    return rows


def similar(conn: Conn, user: User, name: str, kind: str | None = None, identifiers=()) -> list[dict]:
    return _alike(conn, user, [name.strip()] if name and name.strip() else [], kind if kind in KINDS else None,
                  [f for f in map(_found, identifiers) if f])


# -- making ---------------------------------------------------------------------------------------------------

def _name(text: str) -> str:
    text = (text or "").strip()
    if not 1 <= len(text) <= 200:
        raise invalid("Give a name of up to 200 characters.")
    return text


def _basis(text: str) -> str:
    text = (text or "").strip()
    if len(text) < 10:
        raise invalid("Say in a sentence why this is a subject. Ten characters at least.")
    return text[:4000]


def _words(values) -> list[str]:
    """Roles, languages and tags: trimmed, each once whatever its capitals."""
    out: dict = {}
    for v in values or []:
        if v := v.strip():
            out.setdefault(v.casefold(), v)
    if len(out) > 50 or any(len(v) > 60 for v in out.values()):
        raise invalid("Use up to 50 entries of up to 60 characters each.")
    return list(out.values())


def _not_one(type_: str, text: str) -> str:
    if type_ not in TYPES:
        return f"There is no identifier type called {type_[:40]}."
    if type_ == "WALLET":
        return f"Put the chain in front of “{text[:80]}”, like Cardano: addr1..."
    name = TYPES[type_].display_name
    return f"“{text[:80]}” is not {'an' if name[0] in 'AEIO' else 'a'} {name}. Check it for a typing slip."


def create(conn: Conn, user: User, *, kind: str, display_name: str, subject_basis: str, classification: str = "AMBER",
           visibility: str = "TEAM", aliases=(), roles=(), languages=(), tags=(), identifiers=(), force: bool = False,
           case_reference: str = "", legal_basis: str = "", officer_in_case: str = "",
           text: str | None = None, source_url: str | None = None, written_by_subject: bool = False) -> dict:
    """`text` is what the identifiers were read from. It is kept as a possible, and those that are in it rest on it."""
    from correl8 import items
    access.need_writer(user)
    pasted = (text or "").replace("\x00", "").strip()
    if kind not in KINDS:
        raise invalid("Say whether this is an actor or a group.")
    if visibility not in VISIBILITY:
        raise invalid("Say who may open it.")
    access.need_clearance(user, classification)
    name, basis = _name(display_name), _basis(subject_basis)
    names = {handle(a): a.strip() for a in aliases if handle(a)}
    if len(names) > 200 or any(len(a) > 200 for a in names.values()):
        raise invalid("Use up to 200 aliases of up to 200 characters each.")
    found, bad = [], []
    whose = {}              # of those that are somebody else's, which say nothing of who this is
    for i in identifiers:
        type_, text = (i.type, i.value) if isinstance(i, Found) else (i["type"], i["value"])
        f = _found(i)
        if f:
            found.append(f)
            if isinstance(i, dict) and i.get("held_by"):
                whose[f.type, f.norm] = ownership.said(i["held_by"], i.get("holder"))
        else:
            bad.append(_not_one(type_, text))
    if bad:
        raise invalid("Some identifiers could not be read, so nothing was created. Correct or remove them, then try again.", bad[:20])
    own = [f for f in found if whose.get((f.type, f.norm), (ownership.OWN,))[0] == ownership.OWN]
    if not force and (others := _alike(conn, user, [name, *names.values()], kind, own)):
        refused = Refused(409, "A profile like this may already exist. Check it first, or create this one anyway.",
                          [f"{c['display_name']}: {c['match']}." for c in others], code="duplicate")
        refused.more = {"similar": others}
        raise refused
    kept = items.ready_text(conn, user, pasted, source_url) if pasted else None         # before the first ledger row: storage is slow
    row = one(conn, """INSERT INTO profile (kind, display_name, subject_basis, classification, visibility, roles, languages, tags,
                                            owner_id, created_by, case_reference, legal_basis, officer_in_case)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              (kind, name, basis, classification, visibility, _words(roles), _words(languages), _words(tags), user.id, user.id,
               case_reference.strip(), legal_basis.strip(), officer_in_case.strip()))
    ledger.record(conn, user, "PROFILE_CREATED", "profile", row["id"], row["id"], kind=kind, classification=classification,
                  visibility=visibility, despite_similar=force)
    for norm, text in names.items():
        _insert_alias(conn, user, row["id"], text, norm, "")
    item = items.add_text(conn, user, row["id"], body=pasted, source_url=source_url, written_by_subject=written_by_subject, ready=kept) if kept else None
    said = {(x.type, x.norm) for x in kept[0].found} if kept else set()
    for f in found:         # by what the reader found, and the others word for word
        inside = item is not None and ((f.type, f.norm) in said or re.search(rf"(?i)(?<!\w){re.escape(f.value)}(?!\w)", pasted) is not None)
        held_by, holder = whose.get((f.type, f.norm), (ownership.OWN, ""))
        _insert_account(conn, user, row["id"], f, item_id=item["id"] if inside else None, held_by=held_by, holder=holder)
    return {"id": row["id"]}


# -- names and identifiers ------------------------------------------------------------------------------------

def _insert_alias(conn: Conn, user: User, profile_id, text: str, norm: str, note: str, **about) -> tuple[dict, bool]:
    """`about` names where the alias came from, where that says who may read it in the history."""
    row = one(conn, """INSERT INTO alias (profile_id, value, norm, note, created_by) VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (profile_id, norm) DO NOTHING RETURNING id, value, note""", (profile_id, text, norm, note, user.id))
    if row is None:
        return one(conn, "SELECT id, value, note FROM alias WHERE profile_id = %s AND norm = %s", (profile_id, norm)), False
    ledger.record(conn, user, "ALIAS_ADDED", "alias", row["id"], profile_id, value=text, **about)
    return row, True


def add_alias(conn: Conn, user: User, profile_id, value: str, note: str = "") -> dict:
    access.open_profile(conn, user, profile_id, write=True)
    text, norm = value.strip(), handle(value)
    if not norm or len(text) > 200:
        raise invalid("Give an alias of up to 200 characters.")
    row, added = _insert_alias(conn, user, profile_id, text, norm, note.strip())
    if added:
        access.touched(conn, profile_id)
    return row


def part(conn: Conn, user: User, table: str, id_, what: str) -> dict:
    """A row that belongs to a profile, for a change to it. Whoever may not open the profile is told it is not there."""
    seen = f"FROM {table} x JOIN profile p ON p.id = x.profile_id WHERE x.id = %(id)s AND {access.VISIBLE}" \
        + (f" AND {_held('x')}" if table == "account" else "")
    home = value(conn, f"SELECT x.profile_id {seen}", access.params(user, id=id_))
    if home is None:
        raise not_found(what)
    access.open_profile(conn, user, home, write=True)
    # Somebody else may have changed, moved or removed it while this waited for the lock.
    row = one(conn, f"SELECT x.* {seen} AND p.id = %(home)s", access.params(user, id=id_, home=home))
    if row is None:
        raise not_found(what)
    return row


def remove_alias(conn: Conn, user: User, alias_id) -> None:
    row = part(conn, user, "alias", alias_id, "That alias")
    conn.execute("DELETE FROM alias WHERE id = %s", (row["id"],))
    # The name of a profile that was merged into this one stays tied to that profile, whoever may open it later.
    merged = value(conn, "SELECT loser_id FROM profile_merge WHERE winner_id = %s AND moved->'added_alias' ? %s", (row["profile_id"], str(row["id"])))
    ledger.record(conn, user, "ALIAS_REMOVED", "alias", row["id"], row["profile_id"], value=row["value"], **({"other": merged} if merged else {}))
    access.touched(conn, row["profile_id"])


def _accounts(conn: Conn, user: User, profile_id, rows: list[dict]) -> list[dict]:
    """Account, from rows of `account` that this reader may see."""
    if not rows:
        return []
    shared = views.holders(conn, user, [(r["type"], r["norm"]) for r in rows], other_than=profile_id)
    return [{**{k: r[k] for k in ("id", "type", "platform", "value", "norm", "strong", "control", "first_seen", "last_seen", "note", "item_id",
                                  "held_by", "holder", "cluster")},
             "type_label": views.type_label(r["type"]), "belongs_to": ownership.belongs(r["held_by"], r["holder"]),
             "shared_with": shared[(r["type"], r["norm"])] if r["held_by"] == ownership.OWN else []} for r in rows]


def accounts_of(conn: Conn, user: User, profile_id) -> list[dict]:
    """The caller has opened the profile."""
    return _accounts(conn, user, profile_id, _account_rows(conn, user, profile_id))


def _account_rows(conn: Conn, user: User, profile_id) -> list[dict]:
    return all_rows(conn, f"SELECT a.* FROM account a WHERE a.profile_id = %(id)s AND {access.ACCOUNT_SEEN} ORDER BY a.strong DESC, a.type, a.norm",
                    access.params(user, id=profile_id))


def _seen_dates(first, last) -> None:
    if first and last and last < first:
        raise invalid("It cannot be last seen before it was first seen.")


def _insert_account(conn: Conn, user: User, profile_id, found: Found, *, platform: str = "", control: str = "OBSERVED",
                    first_seen=None, last_seen=None, note: str = "", item_id=None, elsewhere: bool = False, held_by: str = ownership.OWN,
                    holder: str = "", cluster: str = "") -> tuple[dict, bool]:
    if control not in LABELS["control"]:
        raise invalid("Say whether the account is claimed, observed or confirmed.")
    held_by, holder = ownership.said(held_by, holder)
    strong = found.strong and held_by == ownership.OWN          # what belongs to somebody else says nothing of who this is
    _seen_dates(first_seen, last_seen)
    source = value(conn, f"""SELECT i.classification FROM item i JOIN profile p ON p.id = i.profile_id
                              WHERE i.id = %(item)s AND (%(elsewhere)s OR p.id = %(id)s) AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}""",
                   access.params(user, item=item_id, id=profile_id, elsewhere=elsewhere)) if item_id else "CLEAR"
    if source is None:
        raise not_found("That item")
    found = on_forum(found, platform)
    given = {"platform": platform.strip(), "value": found.value, "control": control, "first_seen": first_seen, "last_seen": last_seen,
             "note": note.strip(), "item_id": item_id, "created_by": user.id, "strong": strong, "held_by": held_by, "holder": holder,
             "cluster": ownership.label(cluster)}
    from_item = {"item": str(item_id)} if item_id else {}       # whoever may not open it does not find the identifier in the history either
    row = one(conn, f"""INSERT INTO account (profile_id, type, norm, {', '.join(given)})
                       VALUES (%(profile_id)s, %(type)s, %(norm)s, {', '.join(f'%({k})s' for k in given)}) ON CONFLICT (profile_id, type, norm) DO NOTHING
                       RETURNING *""", given | {"profile_id": profile_id, "type": found.type, "norm": found.norm})
    if row is None:
        row = one(conn, f"SELECT a.*, {access.ACCOUNT_SEEN} AS seen FROM account a WHERE a.profile_id = %(id)s AND a.type = %(type)s AND a.norm = %(norm)s",
                  access.params(user, id=profile_id, type=found.type, norm=found.norm))
        if row.pop("seen"):
            return row, False
        # It is here from material this person may not open, and now they have it from somewhere they may. Refusing it would
        # say that it is there, so it takes their source and words. What it said before stays with its own source in the ledger.
        was = row
        row = one(conn, f"UPDATE account SET {', '.join(f'{k} = %({k})s' for k in given)}, created_at = now() WHERE id = %(id)s RETURNING *",
                  given | {"id": was["id"]})
        ledger.record(conn, user, "ACCOUNT_CHANGED", "account", was["id"], profile_id, item=str(was["item_id"]), was={k: was[k] for k in given},
                      now=given)
    ledger.record(conn, user, "ACCOUNT_ADDED", "account", row["id"], profile_id, type=found.type, value=found.value, **from_item,
                  **({"held_by": held_by, "holder": holder} if held_by != ownership.OWN else {}))
    if strong:
        alerts.shared_identifier(conn, profile_id, found.type, found.norm, f"{views.type_label(found.type)} {found.value}", source)
    return row, True


def add_account(conn: Conn, user: User, profile_id, *, type: str, value: str, platform: str = "", control: str = "OBSERVED",
                first_seen=None, last_seen=None, note: str = "", item_id=None, elsewhere: bool = False, held_by: str | None = None,
                holder: str = "", cluster: str = "") -> dict:
    """Account. Adding one the profile already holds changes nothing and returns it, unless it is said to be somebody else's now.
    `elsewhere` lets the item be on another profile, as the material of a group map is."""
    access.open_profile(conn, user, profile_id, write=True)
    found = make(type, value)
    if found is None:
        raise invalid(_not_one(type, value))
    row, added = _insert_account(conn, user, profile_id, found, platform=platform, control=control, first_seen=first_seen,
                                 last_seen=last_seen, note=note, item_id=item_id, elsewhere=elsewhere, held_by=held_by or ownership.OWN,
                                 holder=holder, cluster=cluster)
    if added:
        access.touched(conn, profile_id)
    elif held_by and ownership.said(held_by, holder) != (row["held_by"], row["holder"]):
        raise conflict(f"{found.value[:80]} is on this profile already, as {ownership.belongs(row['held_by'], row['holder']) or 'their own'}. "
                       "Edit it there to say whose it is.")
    return _accounts(conn, user, profile_id, [row])[0]


def keep_account(conn: Conn, user: User, profile_id, *, type: str, value: str, held_by: str, holder: str = "", item_id=None,
                 cluster: str = "") -> tuple[dict, bool]:
    """(Account, whether it is new). As `add_account`, for somebody who has just said whose it is: one that is there takes what was said."""
    access.open_profile(conn, user, profile_id, write=True)
    found = make(type, value)
    if found is None:
        raise invalid(_not_one(type, value))
    row, added = _insert_account(conn, user, profile_id, found, item_id=item_id, held_by=held_by, holder=holder, cluster=cluster)
    if added:
        access.touched(conn, profile_id)
        return _accounts(conn, user, profile_id, [row])[0], True
    return change_account(conn, user, row["id"], {"held_by": held_by, "holder": holder} | ({"cluster": cluster} if cluster else {})), False


def change_account(conn: Conn, user: User, account_id, changes: dict) -> dict:
    """`changes` holds only what was sent. Saying whose it is reaches the reports that said otherwise."""
    if {"held_by", "holder", "platform"} & set(changes):
        claims.lock_reach(conn, other_ids=[account_id])
    row = part(conn, user, "account", account_id, "That account")
    new = {k: v for k, v in changes.items() if k in ("platform", "control", "first_seen", "last_seen", "note")}
    if "cluster" in changes:
        new["cluster"] = ownership.label(changes["cluster"])
    if {"held_by", "holder"} & set(changes):
        held_by = changes.get("held_by") or row["held_by"]
        new["held_by"], new["holder"] = ownership.said(held_by, changes.get("holder", "" if held_by == ownership.OWN else row["holder"]))
        new["strong"] = new["held_by"] == ownership.OWN and row["type"] in TYPES and TYPES[row["type"]].is_strong
    for key in ("platform", "note"):
        if key in new:
            new[key] = (new[key] or "").strip()
    if "control" in new and new["control"] not in LABELS["control"]:
        raise invalid("Say whether the account is claimed, observed or confirmed.")
    new = {k: v for k, v in new.items() if v != row[k]}
    if row["type"] == "FORUM_UID" and "platform" in new:
        new["norm"] = on_forum(make(row["type"], row["value"]), new["platform"]).norm
        if value(conn, "SELECT 1 FROM account WHERE profile_id = %s AND type = 'FORUM_UID' AND norm = %s AND id <> %s", (row["profile_id"], new["norm"], row["id"])):
            raise conflict(f"User ID {row['value']} on {new['platform'] or 'a forum that is not named'} is on this profile already.")
    if new:
        _seen_dates(new.get("first_seen", row["first_seen"]), new.get("last_seen", row["last_seen"]))
        conn.execute(f"UPDATE account SET {', '.join(f'{k} = %({k})s' for k in new)} WHERE id = %(id)s", new | {"id": row["id"]})
        ledger.record(conn, user, "ACCOUNT_CHANGED", "account", row["id"], row["profile_id"], now=new, was={k: row[k] for k in new},
                      **({"item": str(row["item_id"])} if row["item_id"] else {}))
        if {"held_by", "holder"} & set(new):
            _another_holder(conn, user, row, new)
        if "norm" in new:               # a user ID is nothing without its forum
            claims.supersede(conn, user, other_ids=[row["id"]], why="a user ID was put on another forum")
        access.touched(conn, row["profile_id"])
        row |= new
    return _accounts(conn, user, row["profile_id"], [row])[0]


def _another_holder(conn: Conn, user: User, row: dict, new: dict) -> None:
    """A finished report that called it the actor's own is wrong now, and so is one that gave it to somebody else."""
    claims.supersede(conn, user, other_ids=[row["id"]], why="whose an identifier is was corrected")
    if row["strong"] and not new.get("strong", True):
        claims.recheck_profile(conn, user, row["profile_id"], "a strong identifier turned out to be somebody else's", "IDENTITY")
    elif new.get("strong"):
        source = value(conn, "SELECT classification FROM item WHERE id = %s", (row["item_id"],)) if row["item_id"] else "CLEAR"
        alerts.shared_identifier(conn, row["profile_id"], row["type"], row["norm"], f"{views.type_label(row['type'])} {row['value']}", source)


def label_accounts(conn: Conn, user: User, profile_id, cluster: str, account_ids) -> list[dict]:
    """Gives a set of identifiers one label, or takes it off with an empty one. Account[], all of the profile's."""
    access.open_profile(conn, user, profile_id, write=True)
    cluster, wanted = ownership.label(cluster), list({str(i) for i in account_ids})
    rows = all_rows(conn, f"SELECT a.* FROM account a WHERE a.profile_id = %(id)s AND a.id = ANY(%(ids)s::uuid[]) AND {access.ACCOUNT_SEEN} ORDER BY a.id",
                    access.params(user, id=profile_id, ids=wanted))
    if len(rows) != len(wanted):
        raise not_found("One of those identifiers")
    for row in rows:
        change_account(conn, user, row["id"], {"cluster": cluster})
    return accounts_of(conn, user, profile_id)


def remove_account(conn: Conn, user: User, account_id) -> None:
    row = part(conn, user, "account", account_id, "That account")
    conn.execute("DELETE FROM account WHERE id = %s", (row["id"],))
    ledger.record(conn, user, "ACCOUNT_REMOVED", "account", row["id"], row["profile_id"], type=row["type"], value=row["value"],
                  **({"item": str(row["item_id"])} if row["item_id"] else {}))
    if row["strong"]:
        claims.recheck_profile(conn, user, row["profile_id"], "a strong identifier was removed", "IDENTITY")
    access.touched(conn, row["profile_id"])


def mark_reviewed(conn: Conn, user: User, profile_id) -> None:
    access.open_profile(conn, user, profile_id, write=True)
    conn.execute("UPDATE profile SET accounts_reviewed_at = now(), accounts_reviewed_by = %s WHERE id = %s", (user.id, profile_id))
    ledger.record(conn, user, "ACCOUNTS_REVIEWED", "profile", profile_id, profile_id)


# -- the page -------------------------------------------------------------------------------------------------

def _manages(user: User, p: dict) -> bool:
    """Owner, visibility, access, merging and lowering the label are for the owner or an administrator."""
    return user.can_write and (user.is_admin or p["owner_id"] == user.id)


def _need_manage(user: User, p: dict) -> None:
    if not _manages(user, p):
        raise Refused(403, f"Only the owner of {p['display_name']} or an administrator can do that. Ask one of them.")


def _may_write(conn: Conn, user: User, p: dict) -> bool:
    if not user.can_write or p["merged_into_id"]:
        return False
    return p["visibility"] == "TEAM" or p["owner_id"] == user.id or bool(value(
        conn, "SELECT can_write FROM profile_access WHERE profile_id = %s AND user_id = %s", (p["id"], user.id)))


def opened(conn: Conn, user: User, profile_id) -> None:
    """The record that somebody looked, once per person per profile in ten minutes."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 7))", (f"{user.id}:{profile_id}",))
    if value(conn, """SELECT 1 FROM ledger WHERE profile_id = %s AND actor_id = %s AND action = 'PROFILE_OPENED'
                       AND at BETWEEN clock_timestamp() - interval '10 minutes' AND clock_timestamp() LIMIT 1""", (profile_id, user.id)) is None:
        ledger.record(conn, user, "PROFILE_OPENED", "profile", profile_id, profile_id)


def merges(conn: Conn, user: User, where: str, params: tuple) -> list[dict]:
    """Merge, for rows of `profile_merge m`. One whose other profile the reader may not open is left out."""
    rows = all_rows(conn, f"""SELECT m.*, u.name AS by_name FROM profile_merge m JOIN app_user u ON u.id = m.merged_by
                               WHERE {where} ORDER BY m.merged_at DESC""", params)
    known = views.refs(conn, user, [r["loser_id"] for r in rows])
    return [{"id": r["id"], "loser": known[r["loser_id"]], "reason": r["reason"], "by": views.person(r["merged_by"], r["by_name"]),
             "at": r["merged_at"], "reversed": r["reversed_at"] is not None} for r in rows if r["loser_id"] in known]


def _quotable(conn: Conn, user: User, profile_id):
    """Says whether a recorded reason may be shown. A reason for reopening quotes a claim by name, so it is held back
    from somebody who cannot read every claim here, or who could not read the one it names."""
    rows = all_rows(conn, f"SELECT x.label, ({_claim_seen('x')}) AS seen FROM claim x WHERE x.profile_id = %(id)s",
                    claims.readable_params(user, id=profile_id))
    hidden, labels = not all(r["seen"] for r in rows), {r["label"] for r in rows if r["seen"]}

    def may(reason: str) -> bool:
        return not hidden and (not reason.startswith("“") or reason[1:].split("”")[0] in labels)

    return may


def _reopened(conn: Conn, user: User, p: dict) -> str | None:
    if p["work_state"] != "REOPENED":
        return None
    why = value(conn, "SELECT detail->>'reason' FROM ledger WHERE profile_id = %s AND action = 'PROFILE_REOPENED' ORDER BY seq DESC LIMIT 1",
                (p["id"],))
    if why and ("“" not in why or _quotable(conn, user, p["id"])(why)):
        return f"{why[0].upper()}{why[1:].rstrip('.')}."
    return "A claim in a finished version changed after it was submitted."


def _item_rows(conn: Conn, user: User, profile_id) -> list[dict]:
    return all_rows(conn, views.ITEM + """ WHERE i.profile_id = %s AND i.classification <= %s::tlp
                                           ORDER BY i.pinned DESC, i.created_at DESC, i.id""", (profile_id, user.clearance))


def page(conn: Conn, user: User, profile_id) -> dict:
    """ProfilePage."""
    p = access.open_profile(conn, user, profile_id)
    from correl8 import (
        attribution,
        behaviour,
        forums,
        gates,
        groups,
        payments,
        reports,
        sharing,
        versions,
        workspace,
    )
    pid = p["id"]
    creator = value(conn, "SELECT name FROM app_user WHERE id = %s", (p["created_by"],))
    profile = cards(conn, user, [pid])[0] | {
        **{k: p[k] for k in ("summary", "subject_basis", "visibility", "created_at", "accounts_reviewed_at",
                             "case_reference", "legal_basis", "officer_in_case")},
        "created_by": views.person(p["created_by"], creator), "reopened_reason": _reopened(conn, user, p),
        "merged_into": views.refs(conn, user, [p["merged_into_id"]]).get(p["merged_into_id"]),
        "merges": merges(conn, user, "m.winner_id = %s", (pid,)),
        "can_write": _may_write(conn, user, p), "can_manage": _manages(user, p) and not p["merged_into_id"]}
    content = policy.current(conn)["content"]
    out = {
        "profile": profile,
        "aliases": all_rows(conn, "SELECT id, value, note FROM alias WHERE profile_id = %s ORDER BY created_at, value", (pid,)),
        "accounts": accounts_of(conn, user, pid),
        "items": views.item_cards(conn, _item_rows(conn, user, pid), user),
        "claims": [views.claim(c) for c in groups.named(conn, user, claims.for_profile(conn, user, pid, content))],
        "relationships": groups.for_profile(conn, user, pid),
        "payments": payments.for_profile(conn, user, pid),
        "forums": forums.for_profile(conn, user, pid),
        "notes": workspace.notes(conn, pid),
        "tasks": workspace.tasks_of(conn, user, pid),
        "assessments": behaviour.assessments(conn, pid, user),
        "gates": gates.evaluate(conn, pid, "ACTOR", user=user),
        "versions": versions.for_profile(conn, user, pid),
        "reports": reports.for_profile(conn, user, pid),
        "imports": all_rows(conn, f"""SELECT b.id, b.source, b.created_at FROM import_batch b JOIN item i ON i.id = b.item_id JOIN profile p ON p.id = i.profile_id
                                       WHERE b.profile_id = %(id)s AND b.state = 'REVIEW' AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}
                                       ORDER BY b.created_at DESC""", access.params(user, id=pid)),
        "behaviour": behaviour.indicators(conn, user, pid),
        "ideology": None if (motives := behaviour.motivations(conn, user, pid)) is None else {"motivations": motives},
        "attribution": {"hypotheses": attribution.hypotheses(conn, user, pid), "identity_locked": "IDENTITY" not in user.sections},
        "sharing": sharing.waiting_on(conn, user, pid)}
    opened(conn, user, pid)     # last, because everybody's ledger rows wait for this one until the page is sent
    return out


def avatar_item(conn: Conn, user: User, profile_id):
    """The evidence item that is the picture. `items.image` opens it, so clearance and the record are as for any item."""
    p = access.open_profile(conn, user, profile_id)
    found = value(conn, "SELECT id FROM item WHERE id = %s AND profile_id = %s AND state <> 'RULED_OUT' AND classification <= %s::tlp", (p["avatar_item_id"], p["id"], user.clearance))
    if found is None:
        raise not_found("That picture")
    return found


def timeline(conn: Conn, user: User, profile_id) -> list[dict]:
    """TimelineEntry, newest first."""
    p = access.open_profile(conn, user, profile_id)
    out = _timeline(conn, user, p["id"])
    opened(conn, user, p["id"])
    return out


def _timeline(conn: Conn, user: User, pid) -> list[dict]:
    from correl8 import events, forums, groups, payments, workspace
    out: list[tuple] = []

    def add(at, kind, title, detail, type_, id_, confidence=None, suggested=False) -> None:
        if not at:
            return
        timed = isinstance(at, dt.datetime) or (isinstance(at, str) and "T" in at)
        out.append((str(at).replace(" ", "T"), {
            "at": at, "precision": "time" if timed else "day", "kind": kind, "title": title, "detail": detail,
            "confidence": confidence, "suggested": suggested, "ref": {"type": type_, "id": id_}}))

    for e in events.for_profile(conn, user, pid):
        # With a time of day it is placed by its instant, and says the time as it was entered as well.
        add(when.instant(e) or e["starts_on"], "EVENT", e["title"], f"{e['when']}. {e['summary']}".strip() if e["when"] else e["summary"],
            "event", e["id"], e["confidence"])
    for i in _item_rows(conn, user, pid):
        if i["state"] != "RULED_OUT" and not i["purged_at"]:
            # Material with a date and no time of day is placed on its day: no hour is made up for it.
            dated = i["occurred_at"].date() if i["occurred_at"] and i.get("occurred_offset") is None else i["occurred_at"]
            add(dated or i["captured_at"], "EVIDENCE", i["title"],
                f"{LABELS['branding'][i['branding']] if i['branding'] else LABELS['item_kind'][i['kind']]}, {LABELS['item_state'][i['state']].lower()}", "item", i["id"],
                suggested=i["state"] == "POSSIBLE")
    rows = _account_rows(conn, user, pid)
    for a, seen in zip(rows, _accounts(conn, user, pid, rows), strict=True):
        also = f". Also held by {', '.join(o['display_name'] for o in seen['shared_with'])}" if seen["shared_with"] else \
            f". Belongs to {seen['belongs_to']}" if seen["belongs_to"] else ""
        add(a["first_seen"] or a["created_at"], "ACCOUNT", f"{seen['type_label']} {a['value']}",
            ("First seen" if a["first_seen"] else "Added to the profile") + also, "account", a["id"])
    for at, title, detail, id_, counts, made in payments.timeline(conn, user, pid):
        add(at or made, "PAYMENT", title, detail if at else f"When it was paid is not known. {detail}".strip(), "payment", id_, suggested=not counts)
    for at, title, detail, id_, counts in forums.timeline(conn, user, pid):
        add(at, "FORUM", title, detail, "forum_account", id_, suggested=not counts)
    for r in groups.for_profile(conn, user, pid):
        confidence = r["claim"]["confidence"] if r["claim"] else None
        title = f"{r['label'][:1].upper()}{r['label'][1:]} {r['other']['name']}"
        for at, what in ((r["valid_from"], "Began"), (r["valid_to"], "Ended")):
            add(at, "RELATIONSHIP", title, f"{what}. {r['role']}".strip(), "relationship", r["id"], confidence, r["suggested"])
    for c in groups.named(conn, user, claims.for_profile(conn, user, pid, policy.current(conn)["content"])):
        add(c["observed_at"] or c["valid_from"] or c["created_at"], "CLAIM", c["label"], c["value"], "claim", c["id"], c["confidence"])
    for n in workspace.notes(conn, pid):
        add(n["at"], "NOTE", f"Note by {n['by']['name']}", n["body"][:500], "note", n["id"])

    def placed(pair) -> str:
        return pair[0]

    return [entry for _, entry in sorted(out, key=placed, reverse=True)]


def _shown(table: str, alias: str, *conditions: str, join: str = "", of: str = "") -> str:
    """Those of `ids` in a table whose rows belong to a profile, where that profile may be opened and the rest holds."""
    return f"""SELECT {alias}.id FROM {table} {alias} {join} JOIN profile p ON p.id = {of or alias}.profile_id
                WHERE {alias}.id = ANY(%(ids)s::uuid[]) AND {" AND ".join((access.VISIBLE, *conditions))}"""


_CLEARED, _NOT_SHUT = "x.classification <= %(clearance)s::tlp", "NOT x.sections && %(shut)s::text[]"
_WITH_CLAIM = f"EXISTS (SELECT 1 FROM claim c WHERE c.id = x.claim_id AND {claims.READABLE})"
_ONLY_OPEN_ENDS = f"NOT EXISTS (SELECT 1 FROM profile p WHERE p.id IN ({{}}) AND NOT {access.VISIBLE})"
_PARTS_CLEARED = "NOT EXISTS (SELECT 1 FROM {0}_holds h JOIN labelled l ON l.id = h.object_id WHERE h.{0}_id = x.id AND l.classification > %(clearance)s::tlp)"
_CLAIM = _shown("claim", "x", _claim_seen("x"))
#: What a ledger row can be about, and which of `ids` this reader may open. An alias or an identifier that is gone is not
#: hidden by this; where it was read from, which its rows name, can still hide it.
_MAY_OPEN = {
    # Rows about the claim of a tie hold the name that was at its other end, before that was joined to a profile.
    "claim": f"""{_CLAIM} AND NOT EXISTS (SELECT 1 FROM relationship r WHERE r.claim_id = x.id AND NOT {_ONLY_OPEN_ENDS.format("r.source_id, r.target_id")})""",
    "item": _shown("item", "x", _CLEARED),
    "event": f"""SELECT x.id FROM event x WHERE x.id = ANY(%(ids)s::uuid[]) AND {_CLEARED} AND (
                    NOT EXISTS (SELECT 1 FROM event_participant ep WHERE ep.event_id = x.id AND ep.profile_id IS NOT NULL)
                    OR EXISTS (SELECT 1 FROM event_participant ep JOIN profile p ON p.id = ep.profile_id
                                WHERE ep.event_id = x.id AND {access.VISIBLE}))""",
    "report": _shown("report", "x", _CLEARED, _NOT_SHUT, _PARTS_CLEARED.format("report")),
    "version": _shown("profile_version", "x", _CLEARED, _NOT_SHUT, _PARTS_CLEARED.format("version")),
    "style_comparison": f"""SELECT x.id FROM style_comparison x WHERE x.id = ANY(%(ids)s::uuid[]) AND {_ONLY_OPEN_ENDS.format("x.profile_id, x.other_id")}
                               AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text(x.inputs) t JOIN item i ON i.id = t.value::uuid
                                                WHERE i.classification > %(clearance)s::tlp)""",
    "payment": _shown("payment", "x", _CLEARED),
    "forum_account": _shown("forum_account", "x", "EXISTS (SELECT 1 FROM forum_sighting s WHERE s.account_id = x.id AND s.classification <= %(clearance)s::tlp)"),
    "forum_sighting": _shown("forum_sighting", "x", _CLEARED, join="JOIN forum_account fa ON fa.id = x.account_id", of="fa"),
    "forum_link": _shown("forum_link", "x", """NOT EXISTS (SELECT 1 FROM forum_sighting s WHERE s.id IN (x.before_id, x.after_id) AND s.classification > %(clearance)s::tlp)""",
                         join="JOIN forum_account fa ON fa.id = x.account_id", of="fa"),
    "forum_remark": "SELECT x.id FROM forum_remark x WHERE x.id = ANY(%(ids)s::uuid[]) AND x.classification <= %(clearance)s::tlp",
    "indicator": _shown("indicator", "x", _WITH_CLAIM),
    "motivation": _shown("motivation", "x", _WITH_CLAIM),
    "hypothesis": _shown("hypothesis", "x", "(NOT x.names_person OR 'IDENTITY' = ANY(%(sections)s))"),
    "relationship": f"""SELECT x.id FROM relationship x WHERE x.id = ANY(%(ids)s::uuid[]) AND {_CLEARED}
                           AND (x.claim_id IS NULL OR {_WITH_CLAIM}) AND {_ONLY_OPEN_ENDS.format("x.source_id, x.target_id")}""",
    "import": _shown("import_batch", "x", "i.classification <= %(clearance)s::tlp", _ONLY_OPEN_ENDS.format("i.profile_id"),
                     join="JOIN item i ON i.id = x.item_id"),
    "account": f"""SELECT unnest(%(ids)s::uuid[]) AS id EXCEPT SELECT a.id FROM account a JOIN profile p ON p.id = a.profile_id
                    WHERE a.id = ANY(%(ids)s::uuid[]) AND NOT ({access.VISIBLE} AND {access.ACCOUNT_SEEN})""",
    # A share holds what two firms said of a subject, and is closed where its profile or its label is. A draft that was removed has no row.
    "share_thread": f"""SELECT unnest(%(ids)s::uuid[]) AS id EXCEPT SELECT t.id FROM share_thread t WHERE t.id = ANY(%(ids)s::uuid[]) AND NOT (
                          t.classification <= %(clearance)s::tlp AND (t.profile_id IS NULL OR EXISTS (SELECT 1 FROM profile p WHERE p.id = t.profile_id AND {access.VISIBLE})))""",
    "alias": f"""SELECT unnest(%(ids)s::uuid[]) AS id EXCEPT SELECT x.id FROM alias x JOIN profile p ON p.id = x.profile_id
                  WHERE x.id = ANY(%(ids)s::uuid[]) AND NOT {access.VISIBLE}""",
}
#: Keys of a row's detail that name another profile, and keys that hold ids of items.
_NAMES_PROFILE = ("other", "other_id", "loser", "winner", "new_profile", "source_profile", "is_profile", "was_profile")
_NAMES_ITEMS = ("items", "exhibits", "same_as", "from_item")
#: What a changed profile said, which a later reader may not have been meant to read.
_SAID = ("display_name", "summary", "subject_basis", "roles", "languages", "tags", "avatar_item_id", "case_reference", "legal_basis", "officer_in_case",
         "title", "location", "source_url", "authority", "exhibit_ref", "note", "amount", "txid", "from_value", "to_value")
#: What a payment's row says of it beside that.
_SAID_OF_A_PAYMENT = ("amount", "txid", "sender", "receiver")


def _shut(user: User) -> list[str]:
    return sorted(set(access.RESTRICTED) - user.sections)


def _closed(conn: Conn, user: User, pairs) -> set[str]:
    """Ids of the things, given as (object type, id), that this reader may not open."""
    by: dict = {}
    for type_, id_ in pairs:
        if type_ in _MAY_OPEN and id_:
            by.setdefault(type_, set()).add(str(id_))
    from correl8 import items as items_mod
    out: set = set()
    with items_mod._trash_seen(conn):      # what is in the trash is still in the record, for whoever could open it before
        for type_, ids in by.items():
            real = [i for i in ids if _uuid(i)]
            out |= ids - {str(r["id"]) for r in all_rows(conn, _MAY_OPEN[type_], claims.readable_params(user, ids=real, shut=_shut(user)))}
    return out


def hidden_claims(conn: Conn, user: User, ids) -> set[str]:
    """Which of these claims this reader may not open. One of a tie with a closed end is on the page without its name, so it is not."""
    ids = {str(i) for i in ids if i}
    return ids - {str(r["id"]) for r in all_rows(conn, _CLAIM, claims.readable_params(user, ids=[i for i in ids if _uuid(i)]))}


def history(conn: Conn, user: User, profile_id, limit: int = 50, offset: int = 0) -> dict:
    """Page<LedgerRow> for one profile. A row about something this reader may not open is absent, like the thing itself."""
    p = access.open_profile(conn, user, profile_id)
    about = all_rows(conn, """SELECT DISTINCT object_type AS type, object_id::text AS id FROM ledger WHERE profile_id = %(id)s AND object_type = ANY(%(t)s)
                              UNION SELECT DISTINCT 'item', detail->>'item' FROM ledger WHERE profile_id = %(id)s AND detail ? 'item'""",
                     {"id": p["id"], "t": list(_MAY_OPEN)})
    closed = _closed(conn, user, [(r["type"], r["id"]) for r in about])
    # Worked out once for the profile and not for every row, so a long history stays quick to count.
    where = """l.profile_id = %(id)s AND (l.object_id IS NULL OR l.object_id <> ALL(%(closed)s::uuid[]))
               AND (l.detail->>'item' IS NULL OR l.detail->>'item' <> ALL(%(names)s::text[])) AND coalesce(l.detail->>'section', '') <> ALL(%(shut)s::text[])"""
    params = {"id": p["id"], "closed": [i for i in closed if _uuid(i)], "names": list(closed), "shut": _shut(user), "n": limit, "o": offset}
    total = value(conn, f"SELECT count(*) FROM ledger l WHERE {where}", params)
    rows = all_rows(conn, f"SELECT l.* FROM ledger l WHERE {where} ORDER BY l.seq DESC LIMIT %(n)s OFFSET %(o)s", params)
    _redact(conn, user, rows)
    return {"rows": views.ledger_rows(conn, user, rows), "total": total}


def ledger_words(conn: Conn, user: User, rows: list[dict]) -> list[dict]:
    """LedgerRow for rows from anywhere in the ledger. Whoever may not open what a row is about gets the row without its words."""
    rows = [dict(r) for r in rows]
    closed = _closed(conn, user, [(r["object_type"], r["object_id"]) for r in rows] + [("item", r["detail"].get("item")) for r in rows])
    known, shut = views.refs(conn, user, [r["profile_id"] for r in rows]), _shut(user)
    for r in rows:
        if (r["profile_id"] and r["profile_id"] not in known) or str(r["object_id"]) in closed or str(r["detail"].get("item")) in closed \
                or r["detail"].get("section") in shut:
            r["detail"] = {}
    _redact(conn, user, rows)
    return views.ledger_rows(conn, user, rows)


def _redact(conn: Conn, user: User, rows: list[dict]) -> None:
    """Takes out of each row's detail whatever names something this reader may not open."""
    def listed(v) -> list:
        return v if isinstance(v, list) else [v]

    def both(detail: dict) -> list[dict]:
        return [detail[k] for k in ("was", "now") if isinstance(detail.get(k), dict)]

    named = [u for r in rows for k in _NAMES_PROFILE if (u := _uuid(r["detail"].get(k)))]
    profiles_seen = {str(k) for k in views.refs(conn, user, named)}
    items = [x for r in rows for k in _NAMES_ITEMS if k in r["detail"] for x in listed(r["detail"][k])]
    items += [d["avatar_item_id"] for r in rows for d in both(r["detail"]) if d.get("avatar_item_id")]
    unseen = _closed(conn, user, [("item", i) for i in items])
    close = {r["id"]: r for r in all_rows(conn, """SELECT p.id, p.owner_id = %(uid)s AS owns, p.owner_id = %(uid)s OR EXISTS (
            SELECT 1 FROM profile_access a WHERE a.profile_id = p.id AND a.user_id = %(uid)s) AS listed FROM profile p WHERE p.id = ANY(%(ids)s)""",
            {"uid": user.id, "ids": list({r["profile_id"] for r in rows if r["action"] in ("ACCESS_CHANGED", "PROFILE_CHANGED")})})}
    may_quote: dict = {}
    for r in rows:
        detail, mine = dict(r["detail"]), close.get(r["profile_id"])
        detail.pop("ties", None)        # counts those this reader cannot see
        for key in _NAMES_PROFILE:
            if detail.get(key) and str(detail[key]) not in profiles_seen:
                for k in (key, "reason", "value"):      # they may describe the one left out, or be its name
                    detail.pop(k, None)
        for key in _NAMES_ITEMS:
            if detail.get(key):
                kept = [x for x in listed(detail[key]) if str(x) not in unseen]
                if r["action"] == "STYLE_FINGERPRINTED" and len(kept) < len(detail[key]):
                    detail.pop("words", None)
                detail[key] = kept if isinstance(detail[key], list) else next(iter(kept), None)
        for d in both(detail):
            if str(d.get("avatar_item_id")) in unseen:
                detail |= {k: {n: v for n, v in detail[k].items() if n != "avatar_item_id"} for k in ("was", "now")}
        if (then := detail.pop("then", None)) and not (TLP.index(then["classification"]) <= TLP.index(user.clearance)
                                                       and (not then["closed"] or mine and mine["listed"])):
            detail |= {k: {n: v for n, v in detail[k].items() if n not in _SAID} for k in ("was", "now") if k in detail}
            for k in _SAID_OF_A_PAYMENT:
                detail.pop(k, None)
        if r["action"] == "ACCESS_CHANGED" and not (user.can_write and (user.is_admin or mine and mine["owns"])):
            for k in ("people", "added", "removed"):
                detail.pop(k, None)
        if r["action"] in ("PROFILE_REOPENED", "REPORT_SUPERSEDED") and "“" in (detail.get("reason") or ""):
            if r["profile_id"] not in may_quote:
                may_quote[r["profile_id"]] = _quotable(conn, user, r["profile_id"])
            if not may_quote[r["profile_id"]](detail["reason"]):
                del detail["reason"]
        r["detail"] = detail


def export(conn: Conn, user: User, profile_id, table: str):
    """One table of a profile as CSV."""
    p = access.open_profile(conn, user, profile_id)
    if table not in TABLES:
        raise invalid("Choose identifiers, claims, evidence, timeline, relationships, payments, indicators or forums.")
    from correl8 import exports, gates
    gates.need_intact(conn, p["id"])
    header, rows = _table(conn, user, p["id"], table)
    ledger.record(conn, user, "PROFILE_EXPORTED", "profile", p["id"], p["id"], table=table)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", p["display_name"]).strip("-")[:60] or "profile"
    return exports.csv_response(f"{slug}-{table}.csv", header, rows, conn)


def _table(conn: Conn, user: User, pid, table: str) -> tuple[list[str], list[list]]:
    if table == "identifiers":
        header = ["kind", "type", "platform", "value", "compared_as", "strong", "control", "first_seen", "last_seen", "note", "belongs_to", "cluster"]
        rows = [["Alias", "", "", a["value"], a["norm"], "", "", "", "", a["note"], "", ""] for a in all_rows(
            conn, "SELECT value, norm, note FROM alias WHERE profile_id = %s ORDER BY created_at, value", (pid,))]
        rows += [["Identifier", a["type_label"], a["platform"], a["value"], a["norm"], "yes" if a["strong"] else "no",
                  LABELS["control"][a["control"]], a["first_seen"], a["last_seen"], a["note"], a["belongs_to"] or "Their own", a["cluster"]]
                 for a in accounts_of(conn, user, pid)]
    elif table == "payments":
        from correl8 import payments
        header, rows = payments.HEADER, payments.table(conn, user, pid)
    elif table == "forums":
        from correl8 import forums
        header, rows = forums.HEADER, forums.table(conn, user, pid)
    elif table == "indicators":
        from correl8 import indicators
        header, rows = indicators.HEADER, indicators.table(conn, user, pid, accounts_of(conn, user, pid))
    elif table == "claims":
        from correl8 import groups
        header = ["section", "label", "value", "stance", "confidence", "reliability", "credibility", "basis", "rationale",
                  "key_judgement", "classification", "graded_by", "graded_at", "items", "items_not_shown"]
        rows = [[LABELS["claim_section"][c["section"]], c["label"], c["value"], c["stance"], c["confidence"], c["reliability"],
                 c["credibility"], LABELS["basis"].get(c["basis"]), c["rationale"], "yes" if c["key_judgement"] else "no",
                 LABELS["tlp"][c["classification"]], c["graded_by_name"], c["graded_at"], "; ".join(i["title"] for i in c["items"]),
                 c["hidden_items"]] for c in groups.named(conn, user, claims.for_profile(conn, user, pid, policy.current(conn)["content"]))]
    elif table == "evidence":
        header = ["title", "kind", "state", "relevance", "relevance_reason", "classification", "sha256", "source_url",
                  "captured_at", "occurred_at", "sealed_at"]
        rows = [[i["title"], LABELS["item_kind"][i["kind"]], LABELS["item_state"][i["state"]], i["relevance"], i["relevance_reason"],
                 LABELS["tlp"][i["classification"]], bytes(i["sha256"]).hex(), i["source_url"], i["captured_at"], i["occurred_at"],
                 i["sealed_at"]] for i in all_rows(
                     conn, """SELECT i.*, b.sha256 FROM item i JOIN blob b ON b.id = i.blob_id
                               WHERE i.profile_id = %s AND i.classification <= %s::tlp ORDER BY i.captured_at, i.id""", (pid, user.clearance))]
    elif table == "timeline":
        header = ["at", "precision", "kind", "title", "detail", "confidence", "suggested"]
        rows = [[e[k] for k in header[:-1]] + ["yes" if e["suggested"] else "no"] for e in _timeline(conn, user, pid)]
    else:
        from correl8 import groups
        header = ["relationship", "other", "role", "confidence", "suggested", "valid_from", "valid_to"]
        rows = [[r["label"], r["other"]["name"], r["role"], r["claim"]["confidence"] if r["claim"] else None,
                 "yes" if r["suggested"] else "no", r["valid_from"], r["valid_to"]] for r in groups.for_profile(conn, user, pid)]
    return header, rows


# -- changing -------------------------------------------------------------------------------------------------

_MANAGED = {"classification", "visibility", "owner_id"}
#: What ties a profile to the case file it belongs to: the force's reference, the authority it is held under, and who answers for it.
CASE_FILE = ("case_reference", "legal_basis", "officer_in_case")


def _kept(v):
    """A value for the ledger, which is never emptied: a very long text by its start and its length."""
    return f"{v[:4000]}… ({len(v):,} characters in all)" if isinstance(v, str) and len(v) > 4000 else v


def _owner_may_open(conn: Conn, owner_id, classification: str) -> None:
    row = one(conn, "SELECT name, role, clearance, is_active FROM app_user WHERE id = %s", (owner_id,))
    if row is None or not row["is_active"] or row["role"] == "VIEWER":
        raise invalid("Choose an owner who is active and can make changes.")
    if TLP.index(row["clearance"]) < TLP.index(classification):
        raise conflict(f"{row['name']} is not cleared for {LABELS['tlp'][classification]}. Choose another owner, or ask an "
                       "administrator to change their clearance.")


#: Payments `x` with an end that this profile holds.
_PAID = """EXISTS (SELECT 1 FROM account a WHERE a.profile_id = %(p)s AND a.held_by = 'ACTOR'
                      AND (a.type, a.norm) IN ((x.from_type, x.from_norm), (x.to_type, x.to_norm)))"""


def _it_is_in(conn: Conn, profile_id) -> tuple[list, list]:
    """(events it takes part in, payments of its)."""
    p = {"p": profile_id}
    return [r["event_id"] for r in all_rows(conn, "SELECT DISTINCT event_id FROM event_participant WHERE profile_id = %(p)s", p)], \
        [r["id"] for r in all_rows(conn, f"SELECT x.id FROM payment x WHERE x.removed_at IS NULL AND {_PAID}", p)]


def _raise_what_it_is_in(conn: Conn, user: User, profile_id, label: str) -> None:
    """An event or a payment is never under a looser label than a profile it is about, whichever came first."""
    p = {"l": label, "p": profile_id}
    events = _returned(conn, """UPDATE event SET classification = %(l)s::tlp, updated_at = now() WHERE classification < %(l)s::tlp AND removed_at IS NULL
                                 AND id IN (SELECT event_id FROM event_participant WHERE profile_id = %(p)s) RETURNING id""", p)
    paid = _returned(conn, f"""UPDATE payment x SET classification = %(l)s::tlp, updated_at = now() WHERE x.classification < %(l)s::tlp AND x.removed_at IS NULL AND {_PAID}
                                RETURNING id""", p)
    claims.supersede(conn, user, event_ids=events, other_ids=paid, why="a profile it is about was given a stricter label")


def change(conn: Conn, user: User, profile_id, changes: dict) -> None:
    """PATCH. `changes` holds only what was sent."""
    access.open_profile(conn, user, profile_id)
    if "classification" in changes:             # every page whose reports hold what may have to be raised with it
        events, paid = _it_is_in(conn, profile_id)
        claims.lock_reach(conn, event_ids=events, other_ids=paid, profile_ids=[profile_id])
    p = access.open_profile(conn, user, profile_id, hold=True)
    if set(changes) - _MANAGED or not _manages(user, p):
        access.open_profile(conn, user, profile_id, write=True)
    if p["merged_into_id"]:
        raise conflict("This profile was merged into another one. Work on that one, or undo the merge.")
    new = {}
    for key, v in changes.items():
        if key == "display_name":
            v = _name(v)
        elif key == "subject_basis":
            v = _basis(v)
        elif key == "summary":
            v = (v or "").strip()[:20000]
        elif key in CASE_FILE:              # the case file's own names: they say nothing about the subject, and no version goes out of date by them
            v = (v or "").strip()
        elif key in ("roles", "languages", "tags"):
            v = _words(v)
        elif key == "status" and v not in LABELS["status"]:
            raise invalid("That status is not one Correl8 knows.")
        elif key == "visibility" and v not in VISIBILITY:
            raise invalid("Say who may open it.")
        elif key == "classification":
            access.need_clearance(user, v)
        elif key == "owner_id" and not v:
            raise invalid("A profile always has an owner.")
        elif key == "avatar_item_id" and v and value(
                conn, """SELECT 1 FROM item WHERE id = %s AND profile_id = %s AND display_blob_id IS NOT NULL AND purged_at IS NULL
                          AND state <> 'RULED_OUT' AND classification <= %s::tlp""", (v, p["id"], user.clearance)) is None:
            raise invalid("Choose a picture from this profile's evidence.")
        if v != p[key]:
            new[key] = v
    if not new:
        return
    lowers = "classification" in new and TLP.index(new["classification"]) < TLP.index(p["classification"])
    if lowers or "visibility" in new or "owner_id" in new:
        _need_manage(user, p)
    if lowers or "owner_id" in new or new.get("visibility") == "TEAM":
        access.need_fresh(user)             # more people may open it afterwards, so it is not done by whoever passes an open screen
    if new.get("visibility") == "RESTRICTED" and new.get("owner_id", p["owner_id"]) != user.id and value(
            conn, "SELECT 1 FROM profile_access WHERE profile_id = %s AND user_id = %s", (p["id"], user.id)) is None:
        raise conflict("You would lock yourself out: only its owner and the people on its access list can open a restricted profile.",
                       ["Add yourself to the access list first, or ask its owner to restrict it."])
    if "classification" in new or "owner_id" in new:
        _owner_may_open(conn, new.get("owner_id", p["owner_id"]), new.get("classification", p["classification"]))
    _seen_dates(new.get("first_seen", p["first_seen"]), new.get("last_seen", p["last_seen"]))
    conn.execute(f"UPDATE profile SET {', '.join(f'{k} = %({k})s' for k in new)} WHERE id = %(id)s", new | {"id": p["id"]})
    after = p | new
    if "classification" in new and not lowers:
        _raise_what_it_is_in(conn, user, p["id"], new["classification"])
    # The label and the audience it was written for stay with the words: the profile can be opened to more people later.
    ledger.record(conn, user, "PROFILE_CHANGED", "profile", p["id"], p["id"], fields=sorted(new),
                  was={k: _kept(p[k]) for k in new}, now={k: _kept(new[k]) for k in new},
                  then={"classification": access.strictest(p["classification"], after["classification"]),
                        "closed": "RESTRICTED" in (p["visibility"], after["visibility"])})
    access.touched(conn, p["id"])


def access_list(conn: Conn, user: User, profile_id) -> dict:
    p = access.open_profile(conn, user, profile_id)
    _need_manage(user, p)
    rows = all_rows(conn, """SELECT u.id, u.name, a.can_write FROM profile_access a JOIN app_user u ON u.id = a.user_id
                              WHERE a.profile_id = %s ORDER BY lower(u.name), u.id""", (p["id"],))
    return {"people": rows}


def set_access(conn: Conn, user: User, profile_id, people: list[dict]) -> dict:
    """The list as it should now be. It matters while the profile is restricted."""
    _need_manage(user, access.open_profile(conn, user, profile_id))
    p = access.open_profile(conn, user, profile_id, hold=True)
    _need_manage(user, p)
    if p["merged_into_id"]:
        raise conflict("This profile was merged into another one. Change access there.")
    wanted = {x["user_id"]: bool(x["can_write"]) for x in people}
    found = all_rows(conn, "SELECT id, name, clearance FROM app_user WHERE id = ANY(%s) AND is_active", (list(wanted),))
    if len(found) != len(wanted):
        raise invalid("One of those people does not have an active account. Choose from the list.")
    short = [f"{u['name']} is not cleared for {LABELS['tlp'][p['classification']]}." for u in found
             if TLP.index(u["clearance"]) < TLP.index(p["classification"])]
    if short:
        raise conflict("Access would not let them open it. Take them off the list, or ask an administrator about their clearance.", short)
    had = {r["user_id"]: r["can_write"] for r in all_rows(conn, "SELECT user_id, can_write FROM profile_access WHERE profile_id = %s", (p["id"],))}
    conn.execute("DELETE FROM profile_access WHERE profile_id = %s", (p["id"],))
    for uid, can_write in wanted.items():
        conn.execute("INSERT INTO profile_access (profile_id, user_id, can_write, granted_by) VALUES (%s, %s, %s, %s)",
                     (p["id"], uid, can_write, user.id))
    # Who came on, who went and whose rights changed, beside the list as it now is: the row stands alone.
    ledger.record(conn, user, "ACCESS_CHANGED", "profile", p["id"], p["id"],
                  people=[{"user": str(u), "can_write": w} for u, w in wanted.items()],
                  added=[{"user": str(u), "can_write": w} for u, w in wanted.items() if had.get(u) != w],
                  removed=sorted(str(u) for u in had if u not in wanted))
    return access_list(conn, user, p["id"])


# -- merging and splitting ------------------------------------------------------------------------------------

#: Tables whose rows go from one profile to another as they are.
_WHOLE = ("item", "payment", "forum_account", "claim", "note", "task", "indicator", "motivation", "hypothesis", "import_batch", "external_ref", "share_thread")


def _returned(conn: Conn, sql: str, params: dict, column: str = "id") -> list:
    return [r[column] for r in all_rows(conn, sql, params)]


def _keep_together(conn: Conn, user: User, profiles: list, claim_ids: list, item_ids: list) -> None:
    """A claim and the material it rests on stay on one profile. Called after the move, so refusing undoes it."""
    p = claims.readable_params(user, p=profiles, c=claim_ids, i=item_ids)
    seen = f"i.classification <= %(clearance)s::tlp AND {_claim_seen('c')}"
    rows = all_rows(conn, f"""
        SELECT c.label AS claim, i.title AS item, {seen} AS seen
          FROM claim_item ci JOIN claim c ON c.id = ci.claim_id JOIN item i ON i.id = ci.item_id
         WHERE c.withdrawn_at IS NULL AND c.profile_id = ANY(%(p)s) AND i.profile_id <> c.profile_id
           AND (c.id = ANY(%(c)s::uuid[]) OR i.id = ANY(%(i)s::uuid[]))
        UNION
        SELECT c.label, i.title, {seen}
          FROM indicator d JOIN claim c ON c.id = d.claim_id JOIN indicator_excerpt x ON x.indicator_id = d.id JOIN item i ON i.id = x.item_id
         WHERE d.removed_at IS NULL AND d.profile_id = ANY(%(p)s) AND i.profile_id <> d.profile_id
           AND (c.id = ANY(%(c)s::uuid[]) OR i.id = ANY(%(i)s::uuid[]))""", p)
    if not rows:
        return
    reasons = [f"“{r['claim']}” rests on “{r['item']}”." for r in rows if r["seen"]][:20]
    if not all(r["seen"] for r in rows):
        reasons.append("Something you cannot open also ties them together. Ask somebody cleared for it to do this.")
    raise conflict("Nothing was moved, because a claim would be parted from the material it rests on. Move them together, or "
                   "remove that link first.", reasons)


def _drop_stances(conn: Conn, user: User, profiles: list) -> None:
    """A hypothesis weighs the material of its own profile. Material that left is no longer part of the weighing. Each answer
    that goes with it is recorded, because what speaks against an explanation is what ranks it."""
    for r in all_rows(conn, """DELETE FROM hypothesis_item x USING hypothesis h, item i WHERE h.id = x.hypothesis_id AND i.id = x.item_id
                                  AND h.profile_id = ANY(%(p)s) AND i.profile_id <> h.profile_id
                               RETURNING x.hypothesis_id, x.item_id, x.stance, h.profile_id""", {"p": profiles}):
        ledger.record(conn, user, "HYPOTHESIS_WEIGHED", "hypothesis", r["hypothesis_id"], r["profile_id"], item=str(r["item_id"]), stance=None,
                      was=r["stance"], why="The item moved to another profile.")


def _hold(conn: Conn, *ids) -> None:
    """Lock these profiles and every other one that a move between them can reach, before anything is changed or recorded."""
    rows = all_rows(conn, """SELECT id, 'claim' AS what FROM claim WHERE profile_id = ANY(%(p)s::uuid[])
                             UNION ALL SELECT id, 'item' FROM item WHERE profile_id = ANY(%(p)s::uuid[])
                             UNION ALL SELECT s.item_id, 'item' FROM style_saved s JOIN style_comparison c ON c.id = s.comparison_id
                                        WHERE c.profile_id = ANY(%(p)s::uuid[]) OR c.other_id = ANY(%(p)s::uuid[])""",
                    {"p": [str(i) for i in ids]})
    within = [_it_is_in(conn, i) for i in ids]
    claims.lock_reach(conn, claim_ids=[r["id"] for r in rows if r["what"] == "claim"], item_ids=[r["id"] for r in rows if r["what"] == "item"],
                      event_ids=[e for events, _ in within for e in events], other_ids=[x for _, paid in within for x in paid], profile_ids=ids)


def opens_wider(conn: Conn, winner: dict, loser: dict) -> bool:
    """Whether somebody may open the first profile who may not open the second, labels apart."""
    if loser["visibility"] != "RESTRICTED":
        return False
    return winner["visibility"] != "RESTRICTED" or value(conn, """
        SELECT 1 FROM (SELECT %(owner)s::uuid AS id UNION SELECT user_id FROM profile_access WHERE profile_id = %(w)s) a
         WHERE a.id <> %(other)s AND NOT EXISTS (SELECT 1 FROM profile_access WHERE profile_id = %(l)s AND user_id = a.id) LIMIT 1""",
                                                    {"owner": winner["owner_id"], "w": winner["id"], "other": loser["owner_id"],
                                                     "l": loser["id"]}) is not None


def _stays_closed(conn: Conn, winner: dict, loser: dict) -> None:
    """Merging into a profile moves material under its rules, so they must be at least as narrow."""
    if opens_wider(conn, winner, loser):
        raise conflict(f"{loser['display_name']} is restricted, and {winner['display_name']} is open to more people. Restrict "
                       f"{winner['display_name']} to the same people first, then merge.")


def merge(conn: Conn, user: User, winner_id, loser_id, reason: str) -> None:
    """Everything on the loser moves to the winner, and the loser becomes a pointer. Every moved row is recorded."""
    access.need_writer(user)
    access.need_fresh(user)
    if str(winner_id) == str(loser_id):
        raise invalid("Choose two different profiles.")
    if not reason.strip():
        raise invalid("Say why these are the same subject.")
    for i in (winner_id, loser_id):
        access.open_profile(conn, user, i)
    _hold(conn, winner_id, loser_id)
    winner, loser = (access.open_profile(conn, user, i) for i in (winner_id, loser_id))
    for p in (winner, loser):
        _need_manage(user, p)
        if p["merged_into_id"]:
            raise conflict(f"{p['display_name']} was already merged into another profile. Work on that one.")
    if winner["kind"] != loser["kind"]:
        raise conflict("An actor and a group cannot be merged. Record a relationship between them instead.")
    _stays_closed(conn, winner, loser)
    label = access.strictest(winner["classification"], loser["classification"])
    _owner_may_open(conn, winner["owner_id"], label)
    p = {"w": winner["id"], "l": loser["id"], "name": winner["display_name"]}
    moved: dict = {}
    # One primary motivation, one leading hypothesis and one of each motivation per profile: the loser's give way.
    moved["demoted_motivation"] = _returned(conn, """UPDATE motivation SET rank = 'SECONDARY' WHERE profile_id = %(l)s AND rank = 'PRIMARY'
        AND removed_at IS NULL AND EXISTS (SELECT 1 FROM motivation WHERE profile_id = %(w)s AND rank = 'PRIMARY' AND removed_at IS NULL)
        RETURNING id""", p)
    moved["dropped_motivation"] = _returned(conn, """UPDATE motivation SET removed_at = now() WHERE profile_id = %(l)s AND removed_at IS NULL
        AND value IN (SELECT value FROM motivation WHERE profile_id = %(w)s AND removed_at IS NULL) RETURNING id""", p)
    moved["demoted_hypothesis"] = _returned(conn, """UPDATE hypothesis SET status = 'OPEN' WHERE profile_id = %(l)s AND status = 'LEADING'
        AND removed_at IS NULL AND EXISTS (SELECT 1 FROM hypothesis WHERE profile_id = %(w)s AND status = 'LEADING' AND removed_at IS NULL)
        RETURNING id""", p)
    # A name or identifier the winner already has stays where it is.
    moved["alias"] = _returned(conn, """UPDATE alias a SET profile_id = %(w)s WHERE profile_id = %(l)s
        AND NOT EXISTS (SELECT 1 FROM alias b WHERE b.profile_id = %(w)s AND b.norm = a.norm) RETURNING id""", p)
    moved["account"] = _returned(conn, """UPDATE account a SET profile_id = %(w)s WHERE profile_id = %(l)s
        AND NOT EXISTS (SELECT 1 FROM account b WHERE b.profile_id = %(w)s AND b.type = a.type AND b.norm = a.norm) RETURNING id""", p)
    from correl8 import items as items_mod
    with items_mod._trash_seen(conn):      # what is in the trash goes too: it can still be restored, and then to where the rest is
        for table in _WHOLE:
            moved[table] = _returned(conn, f"UPDATE {table} SET profile_id = %(w)s WHERE profile_id = %(l)s RETURNING id", p)
    moved["section_assessment"] = _returned(conn, """UPDATE section_assessment a SET profile_id = %(w)s WHERE profile_id = %(l)s
        AND NOT EXISTS (SELECT 1 FROM section_assessment b WHERE b.profile_id = %(w)s AND b.section = a.section) RETURNING section""",
                                            p, "section")
    # A tie between the two would now tie a profile to itself.
    moved["relationship_removed"] = _returned(conn, """UPDATE relationship SET removed_at = now() WHERE removed_at IS NULL
        AND ((source_id = %(l)s AND target_id = %(w)s) OR (source_id = %(w)s AND target_id = %(l)s)) RETURNING id""", p)
    for end, far in (("source", "target"), ("target", "source")):
        old = all_rows(conn, f"""SELECT id, {end}_name AS name FROM relationship WHERE {end}_id = %(l)s
                                  AND {far}_id IS DISTINCT FROM %(w)s::uuid FOR UPDATE""", p)
        moved[f"relationship_{end}"] = [[r["id"], r["name"]] for r in old]
        conn.execute(f"UPDATE relationship SET {end}_id = %(w)s, {end}_name = %(name)s WHERE id = ANY(%(ids)s)",
                     p | {"ids": [r["id"] for r in old]})
    old = all_rows(conn, """SELECT e.id, e.name FROM event_participant e WHERE e.profile_id = %(l)s AND NOT EXISTS (
        SELECT 1 FROM event_participant o WHERE o.event_id = e.event_id AND o.profile_id = %(w)s AND o.part = e.part)""", p)
    moved["participant"] = [[r["id"], r["name"]] for r in old]
    conn.execute("UPDATE event_participant SET profile_id = %(w)s, name = %(name)s WHERE id = ANY(%(ids)s)",
                 p | {"ids": [r["id"] for r in old]})
    moved["speaker"] = [[r["item_id"], r["speaker_key"]] for r in all_rows(
        conn, "UPDATE chat_speaker SET profile_id = %(w)s WHERE profile_id = %(l)s RETURNING item_id, speaker_key", p)]
    for column in ("match_id", "decided_id"):
        moved[f"import_{column}"] = _returned(conn, f"UPDATE import_row SET {column} = %(w)s WHERE {column} = %(l)s RETURNING id", p)
    moved["added_alias"] = []
    if (other := handle(loser["display_name"])) != handle(winner["display_name"]):
        row, added = _insert_alias(conn, user, winner["id"], loser["display_name"], other, "Name of a profile merged into this one.",
                                   other=loser["id"])
        if added:
            moved["added_alias"] = [row["id"]]
    moved["winner"] = {"classification": winner["classification"], "reviewed_at": winner["accounts_reviewed_at"],
                       "reviewed_by": winner["accounts_reviewed_by"],
                       "version": value(conn, "SELECT max(number) FROM profile_version WHERE profile_id = %s", (winner["id"],)) or 0}
    # What a finished report said of the one profile is now part of the other.
    claims.supersede(conn, user, claim_ids=moved["claim"], item_ids=moved["item"], profile_id=loser["id"], why="the profile was merged into another one")
    conn.execute("UPDATE profile SET classification = %s WHERE id = %s", (label, winner["id"]))
    # What came over is older than the review, so the gate would not notice that nobody has looked at it here.
    if moved["alias"] or moved["account"] or moved["added_alias"]:
        conn.execute("UPDATE profile SET accounts_reviewed_at = NULL, accounts_reviewed_by = NULL WHERE id = %s", (winner["id"],))
    conn.execute("UPDATE profile SET merged_into_id = %(w)s, updated_at = now() WHERE id = %(l)s", p)
    access.touched(conn, winner["id"])
    merge_id = value(conn, """INSERT INTO profile_merge (winner_id, loser_id, reason, moved, merged_by)
                              VALUES (%s, %s, %s, %s, %s) RETURNING id""", (winner["id"], loser["id"], reason.strip(), Jsonb(moved), user.id))
    ledger.record(conn, user, "PROFILE_MERGED", "profile", winner["id"], winner["id"], loser=loser["id"], merge=merge_id,
                  reason=reason.strip())
    ledger.record(conn, user, "PROFILE_MERGED", "profile", loser["id"], loser["id"], winner=winner["id"], merge=merge_id)
    _raise_what_it_is_in(conn, user, winner["id"], label)
    claims.review_again(conn, moved["claim"])
    claims.recheck_profile(conn, user, winner["id"], "two profiles were merged")
    # Undoing it asks what was written after this row, which is the last one the merge itself wrote.
    conn.execute("UPDATE profile_merge SET moved = moved || jsonb_build_object('seq', (SELECT max(seq) FROM ledger)) WHERE id = %s", (merge_id,))


#: Ledger rows of somebody reading. Anything else may have put words on the page.
_READING = ("PROFILE_OPENED", "PROFILE_EXPORTED", "PROFILES_COMPARED", "NETWORK_VIEWED", "STYLE_VIEWED", "ITEM_OPENED", "ITEM_IMAGE_SHOWN",
            "ITEM_DOWNLOADED", "ITEM_VERIFIED", "CHAT_READ", "IMPORT_VIEWED", "EVENT_OPENED", "VERSION_OPENED", "REPORT_DOWNLOADED", "REPORT_VERIFIED",
            "EVIDENCE_SEARCHED")


def _untouched(conn: Conn, m: dict) -> bool:
    """Nothing but reading happened on the winner since the merge."""
    return "seq" in m["moved"] and value(conn, "SELECT 1 FROM ledger WHERE profile_id = %s AND seq > %s AND action <> ALL(%s) LIMIT 1",
                                         (m["winner_id"], m["moved"]["seq"], list(_READING))) is None


def undo_merge(conn: Conn, user: User, merge_id) -> None:
    """Moves back exactly the rows the merge recorded, where they are still on the winner."""
    from correl8 import forums, payments
    from correl8 import items as items_mod
    access.need_writer(user)
    access.need_fresh(user)
    m = one(conn, "SELECT * FROM profile_merge WHERE id = %s", (merge_id,))
    if m is None or len(views.refs(conn, user, [m["winner_id"], m["loser_id"]])) != 2:
        raise not_found("That merge")
    _hold(conn, m["winner_id"], m["loser_id"])
    m = one(conn, "SELECT * FROM profile_merge WHERE id = %s", (merge_id,))      # again, now that nobody else can undo it
    winner, loser = (access.open_profile(conn, user, m[k]) for k in ("winner_id", "loser_id"))
    _need_manage(user, winner)
    _need_manage(user, loser)
    if m["reversed_at"]:
        raise conflict("That merge was already undone.")
    if winner["merged_into_id"]:
        raise conflict(f"{winner['display_name']} has itself been merged since. Undo that merge first.")
    moved, untouched = m["moved"], _untouched(conn, m)
    p = {"w": winner["id"], "l": loser["id"]}

    def back(table: str, key: str, extra: str = "") -> None:
        conn.execute(f"UPDATE {table} SET profile_id = %(l)s{extra} WHERE profile_id = %(w)s AND id = ANY(%(ids)s::uuid[])",
                     p | {"ids": moved.get(key, [])})

    conn.execute("DELETE FROM alias WHERE profile_id = %(w)s AND id = ANY(%(ids)s::uuid[])", p | {"ids": moved["added_alias"]})
    with items_mod._trash_seen(conn):      # the trash came along with the merge, and goes back with it
        for table in ("alias", "account", *_WHOLE):
            back(table, table)
        # A dump's matches go where the dump goes, those found since the merge included.
        items = moved["item"] + [str(i) for i in _returned(
            conn, "UPDATE item SET profile_id = %(l)s WHERE profile_id = %(w)s AND parent_id = ANY(%(ids)s::uuid[]) RETURNING id",
            p | {"ids": moved["item"]})]
    for sql, key in (("UPDATE motivation SET rank = 'PRIMARY'", "demoted_motivation"),
                     ("UPDATE motivation SET removed_at = NULL", "dropped_motivation"),
                     ("UPDATE hypothesis SET status = 'LEADING'", "demoted_hypothesis")):
        conn.execute(f"{sql} WHERE profile_id = %(l)s AND id = ANY(%(ids)s::uuid[])", p | {"ids": moved[key]})
    conn.execute("""UPDATE section_assessment a SET profile_id = %(l)s WHERE profile_id = %(w)s AND section = ANY(%(s)s)
                     AND NOT EXISTS (SELECT 1 FROM section_assessment b WHERE b.profile_id = %(l)s AND b.section = a.section)""",
                 p | {"s": moved["section_assessment"]})
    conn.execute("UPDATE relationship SET removed_at = NULL WHERE id = ANY(%(ids)s::uuid[])", {"ids": moved["relationship_removed"]})
    for end in ("source", "target"):
        for id_, name in moved[f"relationship_{end}"]:
            conn.execute(f"UPDATE relationship SET {end}_id = %(l)s, {end}_name = %(n)s WHERE id = %(id)s AND {end}_id = %(w)s",
                         p | {"id": id_, "n": name})
    for id_, name in moved["participant"]:
        conn.execute("UPDATE event_participant SET profile_id = %(l)s, name = %(n)s WHERE id = %(id)s AND profile_id = %(w)s",
                     p | {"id": id_, "n": name})
    for item_id, key in moved["speaker"]:
        conn.execute("UPDATE chat_speaker SET profile_id = %(l)s WHERE item_id = %(i)s AND speaker_key = %(k)s AND profile_id = %(w)s",
                     p | {"i": item_id, "k": key})
    for column in ("match_id", "decided_id"):
        conn.execute(f"UPDATE import_row SET {column} = %(l)s WHERE {column} = %(w)s AND id = ANY(%(ids)s::uuid[])",
                     p | {"ids": moved[f"import_{column}"]})
    _keep_together(conn, user, [winner["id"], loser["id"]], moved["claim"], items)
    # A version made while they were one profile says things about both. Those from before the merge hold none of it.
    both = value(conn, "SELECT 1 FROM profile_version WHERE profile_id = %s AND number > %s LIMIT 1", (winner["id"], moved["winner"].get("version", 0)))
    claims.supersede(conn, user, claim_ids=moved["claim"], item_ids=items, profile_id=winner["id"] if both else None, why="a merge was undone")
    _drop_stances(conn, user, [winner["id"], loser["id"]])
    payments.follow(conn, user, winner["id"], loser["id"], items, "a merge was undone")
    forums.follow(conn, user, winner["id"], loser["id"], items, "a merge was undone")
    items_mod.end_parted(conn, user, [*items, *(i for i, _ in moved["speaker"])], "a merge was undone")
    # The label goes back down only if nothing was written under the higher one since.
    if untouched:
        before = moved["winner"]
        conn.execute("UPDATE profile SET classification = %s, accounts_reviewed_at = %s, accounts_reviewed_by = %s WHERE id = %s",
                     (before["classification"], before["reviewed_at"], before["reviewed_by"], winner["id"]))
    conn.execute("UPDATE profile SET merged_into_id = NULL, updated_at = now() WHERE id = %(l)s", p)
    conn.execute("UPDATE profile_merge SET reversed_by = %s, reversed_at = now() WHERE id = %s", (user.id, m["id"]))
    access.touched(conn, winner["id"])
    ledger.record(conn, user, "MERGE_UNDONE", "profile", winner["id"], winner["id"], loser=loser["id"], merge=m["id"])
    ledger.record(conn, user, "MERGE_UNDONE", "profile", loser["id"], loser["id"], winner=winner["id"], merge=m["id"])
    claims.review_again(conn, moved["claim"])
    for p_id in (winner["id"], loser["id"]):
        claims.recheck_profile(conn, user, p_id, "a merge was undone")


def split(conn: Conn, user: User, profile_id, *, display_name: str, subject_basis: str, alias_ids=(), account_ids=(), item_ids=(),
          claim_ids=()) -> dict:
    """The chosen rows move to a new profile with the same label, visibility, owner and access as the one they left."""
    from correl8 import forums, payments
    from correl8 import items as items_mod
    access.need_writer(user)
    access.need_fresh(user)
    access.open_profile(conn, user, profile_id)
    _hold(conn, profile_id)
    source = access.open_profile(conn, user, profile_id, write=True)
    name, basis = _name(display_name), _basis(subject_basis)
    chosen = {"alias": set(alias_ids), "account": set(account_ids), "item": set(item_ids), "claim": set(claim_ids)}
    if not any(chosen.values()):
        raise invalid("Choose what moves to the new profile.")
    p = claims.readable_params(user, s=source["id"])
    for table, what, allowed in (("alias", "aliases", "TRUE"), ("account", "identifiers", _held("x")),
                                 ("item", "items", "x.classification <= %(clearance)s::tlp"), ("claim", "claims", _claim_seen("x"))):
        n = value(conn, f"SELECT count(*) FROM {table} x WHERE x.profile_id = %(s)s AND x.id = ANY(%(ids)s::uuid[]) AND {allowed}",
                  p | {"ids": list(chosen[table])})
        if n != len(chosen[table]):
            raise not_found(f"One of those {what}")
    items = list(chosen["item"])
    if value(conn, "SELECT 1 FROM item WHERE id = ANY(%(i)s::uuid[]) AND parent_id IS NOT NULL AND parent_id <> ALL(%(i)s::uuid[]) LIMIT 1",
             {"i": items}):
        raise conflict("A dump match moves with its dump. Choose the dump too.")
    new = value(conn, """INSERT INTO profile (kind, display_name, subject_basis, status, work_state, classification, visibility,
                                              owner_id, created_by)
                         VALUES (%s, %s, %s, 'UNKNOWN', 'WORKING', %s, %s, %s, %s) RETURNING id""",
                (source["kind"], name, basis, source["classification"], source["visibility"], source["owner_id"], user.id))
    conn.execute("""INSERT INTO profile_access (profile_id, user_id, can_write, granted_by)
                    SELECT %s, user_id, can_write, %s FROM profile_access WHERE profile_id = %s""", (new, user.id, source["id"]))
    move = {"s": source["id"], "new": new, "name": name, "claims": list(chosen["claim"]), "items": items}
    for table in ("alias", "account", "claim"):
        conn.execute(f"UPDATE {table} SET profile_id = %(new)s WHERE profile_id = %(s)s AND id = ANY(%(ids)s::uuid[])",
                     move | {"ids": list(chosen[table])})
    items = _returned(conn, """UPDATE item SET profile_id = %(new)s WHERE profile_id = %(s)s
                                 AND (id = ANY(%(items)s::uuid[]) OR parent_id = ANY(%(items)s::uuid[])) RETURNING id""", move)
    move["items"] = items
    for table in ("indicator", "motivation"):
        conn.execute(f"UPDATE {table} SET profile_id = %(new)s WHERE profile_id = %(s)s AND claim_id = ANY(%(claims)s::uuid[])", move)
    for end in ("source", "target"):
        conn.execute(f"""UPDATE relationship SET {end}_id = %(new)s, {end}_name = %(name)s
                          WHERE {end}_id = %(s)s AND claim_id = ANY(%(claims)s::uuid[])""", move)
    for table in ("chat_speaker", "import_batch"):
        conn.execute(f"UPDATE {table} SET profile_id = %(new)s WHERE profile_id = %(s)s AND item_id = ANY(%(items)s::uuid[])", move)
    conn.execute("UPDATE profile SET avatar_item_id = NULL WHERE id = %(s)s AND avatar_item_id = ANY(%(items)s::uuid[])", move)
    _keep_together(conn, user, [source["id"], new], list(chosen["claim"]), items)
    # A finished report said all of this about the old profile, names and identifiers included.
    claims.supersede(conn, user, claim_ids=move["claims"], item_ids=items, profile_id=source["id"], why="part of the profile was split off")
    _drop_stances(conn, user, [source["id"], new])
    payments.follow(conn, user, source["id"], new, items, "part of the profile was split off")
    forums.follow(conn, user, source["id"], new, items, "part of the profile was split off")
    items_mod.end_parted(conn, user, items, "a text it read was split off")
    ledger.record(conn, user, "PROFILE_SPLIT", "profile", source["id"], source["id"], new_profile=new)
    ledger.record(conn, user, "PROFILE_CREATED", "profile", new, new, source_profile=source["id"], kind=source["kind"],
                  classification=source["classification"], visibility=source["visibility"])
    claims.review_again(conn, move["claims"])
    for pid in (source["id"], new):
        claims.recheck_profile(conn, user, pid, "part of a profile was split off")
    access.touched(conn, source["id"])
    return {"id": new}
