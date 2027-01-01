"""Numbered versions of a profile, frozen when they are submitted, and the reviews they pass.

A version's content is a copy, not a set of links: reports are built from it and never from the live page. Nothing in
it changes afterwards. What is decided about it (reviews, overrides, whether its evidence still stands) sits beside it.
"""
from __future__ import annotations

import datetime as dt
from uuid import UUID

from correl8 import access, alerts, claims, gates, groups, ledger, policy, views
from correl8.accounts import TLP, User
from correl8.db import Conn, Jsonb, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.jsonutil import digest, plain
from correl8.vocab import LABELS, RELATIONSHIPS

_ACCEPTED = ("LINKED", "SEALED")


# -- freezing -------------------------------------------------------------------------------------------------

def strictest_in(content) -> str:
    """The strictest label on anything inside, however deep."""
    found = ["CLEAR"]
    if isinstance(content, dict):
        if content.get("classification") in TLP:
            found.append(content["classification"])
        found += [strictest_in(v) for v in content.values() if isinstance(v, dict | list)]
    elif isinstance(content, list):
        found += [strictest_in(v) for v in content]
    return access.strictest(*found)


def sections_in(content: dict) -> list[str]:
    has = {c["section"] for c in content["claims"]}
    has |= {s for s, key in (("GROUPS", "relationships"), ("STYLE", "fingerprints"), ("BEHAVIOUR", "indicators"),
                             ("IDEOLOGY", "motivations"), ("ATTRIBUTION", "hypotheses")) if content[key]}
    if content["include_identity"]:
        has.add("IDENTITY")
    return [s for s in claims.SECTIONS if s in has]


def labels_in(content) -> dict[str, str | None]:
    """{id: the strictest label it has here} for everything inside that has an id, however deep."""
    out: dict = {}

    def walk(x) -> None:
        if isinstance(x, dict):
            if isinstance(x.get("id"), str):
                known, said = out.get(x["id"]), x.get("classification")
                out[x["id"]] = access.strictest(known, said) if known and said else known or said
            # A tie graded on the other page carries that claim's label in its own.
            if x.get("claim_elsewhere") and x.get("claim_id"):
                out[x["claim_id"]] = x["classification"]
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(content)
    return out


def labels_now(conn: Conn, ids) -> dict[str, str]:
    """{id: label} of the live rows with these ids, whatever they are."""
    return {str(r["id"]): r["label"] for r in all_rows(
        conn, "SELECT id, max(classification)::text AS label FROM labelled WHERE id = ANY(%s::uuid[]) GROUP BY id", (list(ids),))}


def snapshot(conn: Conn, user: User, p: dict, purpose: str, *, include_identity: bool = False) -> dict:
    """Everything a report may draw on. A version for review holds the whole profile, whoever submits it, and the
    caller then checks that they may. A working export holds only what its author may open, and no restricted section."""
    pid, edition = p["id"], policy.current(conn)
    working = purpose == "WORKING"
    top = user.clearance if working else "RED"
    without = list(access.RESTRICTED) if working else gates.left_out(purpose, include_identity)
    settled = {r["id"] for r in all_rows(conn, f"SELECT c.id FROM claim c WHERE c.profile_id = %s AND c.section <> ALL(%s) AND {gates.SETTLED}",
                                         (pid, without))}
    # An indicator that lost its excerpts, or whose claim was reworded, is no finding any more, and nor is the claim made from it.
    weak = {r["claim_id"] for r in all_rows(conn, f"SELECT x.claim_id FROM indicator x WHERE x.profile_id = %s AND x.removed_at IS NULL AND NOT {gates.HOLDS}",
                                            (pid,))}
    rows = [c for c in claims.for_profile(conn, user if working else None, pid, edition["content"]) if c["id"] in settled - weak]
    wanted: set = set()
    frozen = []
    for c in rows:
        items = [i for i in c["items"] if i["state"] in _ACCEPTED]
        wanted |= {i["id"] for i in items}
        frozen.append(views.claim(c | {"items": items}) | {"items": [
            {k: i[k] for k in ("id", "title", "kind", "state", "role", "note", "classification")} for i in items]})
    content = {
        "format": 1, "purpose": purpose, "include_identity": include_identity and not working,
        "policy": {"version": edition["version"], "sha256": edition["sha256"]},
        "profile": {**{k: p[k] for k in ("id", "kind", "display_name", "classification", "status", "summary", "subject_basis", "roles",
                                         "languages", "tags", "first_seen", "last_seen", "created_at", "accounts_reviewed_at")},
                    "owner": value(conn, "SELECT name FROM app_user WHERE id = %s", (p["owner_id"],)),
                    "name_shared": value(conn, f"SELECT {_SHARED} FROM profile p WHERE p.id = %(id)s", access.params(user, id=pid))},
        "aliases": [r["value"] for r in all_rows(conn, "SELECT value FROM alias WHERE profile_id = %s ORDER BY created_at, value", (pid,))],
        "claims": frozen, "key_judgements": [c["id"] for c in frozen if c["key_judgement"]],
        "accounts": _accounts(conn, p, top, wanted),
        "relationships": _relationships(conn, user, p, {c["id"] for c in frozen}, top),
        "events": _events(conn, user, pid, top, wanted),
        **_style(conn, user, pid),
        "indicators": [] if "BEHAVIOUR" in without else _indicators(conn, pid, wanted),
        "motivations": [] if "IDEOLOGY" in without else all_rows(
            conn, f"SELECT id, value, rank, claim_id FROM motivation x WHERE profile_id = %s AND {gates.CLAIMED} ORDER BY rank, value", (pid,)),
        "hypotheses": _hypotheses(conn, pid, include_identity and not working, wanted),
        "assessments": all_rows(conn, """SELECT a.section, a.assessed, a.reason, u.name AS by, a.recorded_at AS at FROM section_assessment a
                                           JOIN app_user u ON u.id = a.recorded_by WHERE a.profile_id = %s ORDER BY a.section""", (pid,)),
        "rejected": _rejected(conn, pid, top),
        "possibles": value(conn, """SELECT count(*) FROM item WHERE profile_id = %s AND state = 'POSSIBLE' AND purged_at IS NULL
                                       AND classification <= %s::tlp""", (pid, top)),
    }
    content["exhibits"] = _exhibits(conn, pid, wanted, top)
    content = plain(content)
    content["sections"] = sections_in(content)
    content["classification"] = strictest_in(content)
    return content


#: Whether another profile carries the name of `p`. Only pages its readers may know of count. One kept to a chosen few is the
#: one that gets something added to its name when it is exported itself, so the two still stay apart.
_SHARED = f"""EXISTS (SELECT 1 FROM profile o WHERE lower(btrim(o.display_name)) = lower(btrim(p.display_name)) AND o.kind = p.kind AND o.id <> p.id
                       AND o.merged_into_id IS NULL AND (o.visibility = 'TEAM' OR p.visibility = 'RESTRICTED')
                       AND {access.under(access.VISIBLE, "p", "o")})"""


def _nameable(conn: Conn, user: User, ids) -> dict:
    """Other profiles a version may name: open to this author and not kept to a chosen few, because its next reader may
    not be one of those few. Ties to the rest are left out, and the report says so whether or not there are any."""
    return {r["id"]: {k: r[k] for k in ("id", "kind", "display_name", "classification", "name_shared")} for r in all_rows(
        conn, f"SELECT p.*, {_SHARED} AS name_shared FROM profile p WHERE p.id = ANY(%(ids)s) AND p.visibility = 'TEAM' AND {access.VISIBLE}",
        access.params(user, ids=list({i for i in ids if i})))}


def _accounts(conn: Conn, p: dict, top: str, wanted: set) -> list[dict]:
    # One read from an item on a page kept to a chosen few is as closed as that item.
    rows = all_rows(conn, """SELECT a.*, greatest(%(c)s::tlp, i.classification, q.classification) AS classification, i.state AS item_state
                               FROM account a LEFT JOIN item i ON i.id = a.item_id LEFT JOIN profile q ON q.id = i.profile_id
                              WHERE a.profile_id = %(id)s AND coalesce(greatest(i.classification, q.classification), 'CLEAR') <= %(top)s::tlp
                                AND (i.id IS NULL OR i.profile_id = a.profile_id OR q.visibility = 'TEAM') ORDER BY a.strong DESC, a.type, a.norm""",
                    {"id": p["id"], "c": p["classification"], "top": top})
    wanted |= {r["item_id"] for r in rows if r["item_state"] in _ACCEPTED}
    return [{**{k: r[k] for k in ("id", "type", "platform", "value", "norm", "strong", "control", "first_seen", "last_seen", "note",
                                  "classification")},
             "type_label": views.type_label(r["type"]), "item_id": r["item_id"] if r["item_state"] in _ACCEPTED else None} for r in rows]


def _relationships(conn: Conn, user: User, p: dict, held: set, top: str) -> list[dict]:
    rows = all_rows(conn, """SELECT r.*, c.profile_id AS claim_on, c.confidence, c.reliability, c.credibility,
                                    greatest(r.classification, coalesce(c.classification, 'CLEAR')) AS label
                               FROM relationship r LEFT JOIN claim c ON c.id = r.claim_id
                              WHERE %(id)s IN (r.source_id, r.target_id) AND r.removed_at IS NULL AND NOT r.suggested AND c.withdrawn_at IS NULL
                                AND greatest(r.classification, coalesce(c.classification, 'CLEAR')) <= %(top)s::tlp
                              ORDER BY r.valid_from NULLS LAST, r.created_at""",
                    {"id": p["id"], "top": top})
    known = _nameable(conn, user, [r[k] for r in rows for k in ("source_id", "target_id") if r[k] != p["id"]])
    out = []
    for r in rows:
        elsewhere = r["claim_id"] is not None and r["claim_on"] != p["id"]      # recorded from the other side, and graded there
        if r["claim_id"] and not elsewhere and r["claim_id"] not in held:
            continue
        ours = r["source_id"] == p["id"]
        kind = RELATIONSHIPS.get(r["type"], {"label": r["type"].replace("_", " ").lower(), "directed": True})
        other_id, name = (r["target_id"], r["target_name"]) if ours else (r["source_id"], r["source_name"])
        if other_id and other_id not in known:
            continue
        out.append({**{k: r[k] for k in ("id", "type", "role", "sign", "valid_from", "valid_to", "claim_id", "created_at", "confidence", "reliability", "credibility")},
                    "classification": r["label"], "claim_elsewhere": elsewhere,
                    "label": kind["label"] if ours or not kind["directed"] else kind.get("inverse") or kind["label"],
                    "direction": "BOTH" if not kind["directed"] else "OUT" if ours else "IN",
                    "other": known.get(other_id) or {"id": None, "kind": None, "display_name": name}})
    return out


def _events(conn: Conn, user: User, pid, top: str, wanted: set) -> list[dict]:
    rows = all_rows(conn, """SELECT e.* FROM event e WHERE e.removed_at IS NULL AND e.classification <= %s::tlp
                                AND EXISTS (SELECT 1 FROM event_participant x WHERE x.event_id = e.id AND x.profile_id = %s)
                              ORDER BY e.starts_on, e.created_at""", (top, pid))
    ids = [r["id"] for r in rows]
    people = all_rows(conn, "SELECT * FROM event_participant WHERE event_id = ANY(%s) ORDER BY name", (ids,))
    known = _nameable(conn, user, [x["profile_id"] for x in people if x["profile_id"] != pid])
    items: dict = {}
    for r in all_rows(conn, """SELECT ei.event_id, i.id FROM event_item ei JOIN item i ON i.id = ei.item_id
                                WHERE ei.event_id = ANY(%s) AND i.profile_id = %s AND i.state = ANY(%s) AND i.classification <= %s::tlp""",
                      (ids, pid, list(_ACCEPTED), top)):
        items.setdefault(r["event_id"], []).append(r["id"])
    wanted |= {i for found in items.values() for i in found}
    return [{**{k: e[k] for k in ("id", "title", "kind", "starts_on", "ends_on", "precision", "summary", "location", "classification",
                                  "confidence", "reliability", "credibility", "rationale")},
             "items": items.get(e["id"], []),
             "others": [{"id": None, "name": x["name"], "part": x["part"]} if x["profile_id"] is None else
                        {"id": x["profile_id"], "name": known[x["profile_id"]]["display_name"], "part": x["part"],
                         "classification": known[x["profile_id"]]["classification"]}
                        for x in people if x["event_id"] == e["id"] and (x["profile_id"] is None or x["profile_id"] in known)],
             "part": next((x["part"] for x in people if x["event_id"] == e["id"] and x["profile_id"] == pid), "")} for e in rows]


def _style(conn: Conn, user: User, pid) -> dict:
    from correl8 import style
    found = style.frozen(conn, user, pid)
    known = _nameable(conn, user, [c["other"]["id"] for c in found["comparisons"]])
    return found | {"comparisons": [c | {"other": known[c["other"]["id"]]} for c in found["comparisons"] if c["other"]["id"] in known]}


def _indicators(conn: Conn, pid, wanted: set) -> list[dict]:
    rows = all_rows(conn, f"""SELECT id, dimension, statement, mode, counter_evidence, claim_id FROM indicator x
                               WHERE profile_id = %s AND {gates.HOLDS} ORDER BY dimension, created_at""", (pid,))
    quotes: dict = {}
    for q in all_rows(conn, """SELECT x.indicator_id, x.item_id, x.quote, x.said_at FROM indicator_excerpt x JOIN item i ON i.id = x.item_id
                                WHERE x.indicator_id = ANY(%s) AND i.state = ANY(%s) ORDER BY x.said_at""",
                      ([r["id"] for r in rows], list(_ACCEPTED))):
        quotes.setdefault(q.pop("indicator_id"), []).append(q)
        wanted.add(q["item_id"])
    return [r | {"excerpts": quotes.get(r["id"], [])} for r in rows]


def _hypotheses(conn: Conn, pid, identity: bool, wanted: set) -> list[dict]:
    rows = all_rows(conn, """SELECT id, statement, names_person, status, reason FROM hypothesis
                              WHERE profile_id = %s AND removed_at IS NULL AND (%s OR NOT names_person) ORDER BY created_at""", (pid, identity))
    marks: dict = {}
    for m in all_rows(conn, """SELECT h.hypothesis_id, h.item_id, h.stance FROM hypothesis_item h JOIN item i ON i.id = h.item_id
                                WHERE h.hypothesis_id = ANY(%s) AND i.state = ANY(%s)""", ([r["id"] for r in rows], list(_ACCEPTED))):
        marks.setdefault(m["hypothesis_id"], {})[str(m["item_id"])] = m["stance"]
        wanted.add(m["item_id"])
    return [r | {"stances": marks.get(r["id"], {})} for r in rows]


def _exhibits(conn: Conn, pid, ids: set, top: str) -> list[dict]:
    rows = all_rows(conn, """SELECT i.id, i.title, i.kind, i.state, i.source_url, i.acquisition, i.provenance_class, i.authority, i.captured_at,
                                    i.occurred_at, i.sealed_at, i.relevance, i.relevance_reason, i.origin, i.classification, u.name AS sealed_by,
                                    s.locked_until, b.sha256, b.blake3, b.size, b.media_type, b.filename,
                                    coalesce(s.deleted_at, b.deleted_at) IS NOT NULL AS deleted
                               FROM item i JOIN blob b ON b.id = i.blob_id LEFT JOIN blob s ON s.id = i.sealed_blob_id
                               LEFT JOIN app_user u ON u.id = i.sealed_by
                              WHERE i.id = ANY(%s) AND i.profile_id = %s AND i.state = ANY(%s) AND i.classification <= %s::tlp
                              ORDER BY i.captured_at, i.id""", ([i for i in ids if i], pid, list(_ACCEPTED), top))
    return [r | {"number": f"E{n}"} for n, r in enumerate(rows, 1)]


def _rejected(conn: Conn, pid, top: str) -> list[dict]:
    return all_rows(conn, """SELECT i.id, i.title, i.kind, i.relevance_reason AS reason, i.classification, b.sha256 FROM item i
                               JOIN blob b ON b.id = i.blob_id WHERE i.profile_id = %s AND i.state = 'RULED_OUT' AND i.classification <= %s::tlp
                              ORDER BY i.captured_at, i.id""", (pid, top))


def _insert(conn: Conn, user: User, p: dict, content: dict, *, names_person: bool, needs_review: bool) -> dict:
    edition = policy.current(conn)
    made = one(conn, """INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id, names_person, author_id,
                                                     classification, sections, needs_review)
                        SELECT %s, coalesce(max(number), 0) + 1, %s, %s, %s, %s, %s, %s, %s, %s, %s FROM profile_version WHERE profile_id = %s
                        RETURNING *""",
               (p["id"], content["purpose"], Jsonb(content), digest(content), edition["id"], names_person, user.id, content["classification"],
                content["sections"], needs_review, p["id"]))
    holds(conn, "version", made["id"], content)
    return made


def holds(conn: Conn, what: str, id_, content: dict) -> None:
    """Keep which live rows this version or report was made from, so that a label raised later reaches it."""
    conn.execute(f"INSERT INTO {what}_holds SELECT DISTINCT %s::uuid, id FROM labelled WHERE id = ANY(%s::uuid[])", (id_, list(labels_in(content))))


def submit(conn: Conn, user: User, profile_id, *, purpose: str, include_identity: bool = False, overrides=()) -> dict:
    """Freeze the profile as a numbered version. Refused with what is missing. Call it inside `gates.remembering`, so a
    file that stopped matching stays marked. `overrides` are {gate, reason}."""
    if purpose not in ("ACTOR", "ATTRIBUTION"):
        raise invalid("Submit a version as an actor profile or as an attribution report.")
    p = access.open_profile(conn, user, profile_id, write=True)
    if include_identity:
        access.need_section(user, "IDENTITY")
    found = gates.evaluate(conn, p["id"], purpose, user=user, include_identity=include_identity)
    given = _overrides(found, overrides)
    missing = [f"{g['label']}: {g['detail']}" for g in found if not g["ok"] and g["key"] not in given and g["key"] != "reviewed"]
    if missing:
        raise conflict("This profile is not ready to submit.", missing)
    content = snapshot(conn, user, p, purpose, include_identity=include_identity)
    if not cleared(user, content["classification"], content["sections"]):
        raise Refused(403, "This profile holds material you are not cleared for, and a version has to hold all of it. Ask somebody who is "
                      "cleared for all of it to submit it.")
    # Frozen without naming anything a later reader may not open.
    content["gates"] = gates.evaluate(conn, p["id"], purpose, include_identity=include_identity)
    content["stix_gates"] = gates.evaluate(conn, p["id"], "STIX")
    checked = gates.rehash(conn, [e["id"] for e in content["exhibits"]])
    content["files_checked"] = len(checked)
    needs_review = any(g["key"] == "reviewed" for g in found) and "reviewed" not in given
    v = _insert(conn, user, p, content, names_person=include_identity, needs_review=needs_review)
    for gate, reason in given.items():
        conn.execute("INSERT INTO gate_override (version_id, gate, reason, created_by) VALUES (%s, %s, %s, %s)", (v["id"], gate, reason, user.id))
    conn.execute("UPDATE profile SET work_state = %s, updated_at = now() WHERE id = %s", ("IN_REVIEW" if needs_review else "COMPLETE", p["id"]))
    gates.rehashed(conn, user, checked)
    ledger.record(conn, user, "VERSION_SUBMITTED", "version", v["id"], p["id"], number=v["number"], purpose=purpose,
                  sha256=bytes(v["content_sha256"]).hex(), names_person=include_identity, overrides=given, files_checked=content["files_checked"])
    return shaped(conn, user, [load(conn, v["id"])])[0]


def _overrides(found: list[dict], given) -> dict[str, str]:
    """{gate: reason} for the unmet gates somebody signs past. One that is met needs no signature, so it is dropped."""
    by_key = {g["key"]: g for g in found}
    out = {}
    for o in given:
        g, reason = by_key.get(o["gate"]), (o["reason"] or "").strip()
        if g is None:
            raise invalid("That gate is not asked for this kind of version.")
        if g["ok"] and g["key"] != "reviewed":
            continue
        if not g["can_override"]:
            raise conflict(f"Nobody can sign past “{g['label']}”.", [g["detail"]] if g["detail"] else [])
        if len(reason) < 10:
            raise invalid(f"Say in a sentence why “{g['label']}” is being signed past. The report prints it.")
        out[g["key"]] = reason
    return out


def working(conn: Conn, user: User, profile_id) -> dict:
    """A version for a working export. It does not move the profile along."""
    p = access.open_profile(conn, user, profile_id, write=True)
    missing = [f"{g['label']}: {g['detail']}" for g in gates.evaluate(conn, p["id"], "WORKING", user=user) if not g["ok"]]
    if missing:
        raise conflict("A working export still needs this.", missing)
    content = snapshot(conn, user, p, "WORKING")
    content["gates"] = content["stix_gates"] = []
    return load(conn, _insert(conn, user, p, content, names_person=False, needs_review=False)["id"])


# -- reading --------------------------------------------------------------------------------------------------

#: A version without its content, which can be large. `latest` counts submitted versions only. Its label is the stricter of
#: what it was frozen with and what its parts have now. `named_by` graded a claim in it that names a person.
_ROW = """SELECT v.id, v.profile_id, v.number, v.purpose, v.content_sha256, v.names_person, v.author_id, v.created_at,
                 greatest(v.classification, (SELECT max(l.classification) FROM version_holds h JOIN labelled l ON l.id = h.object_id
                                              WHERE h.version_id = v.id)) AS classification,
                 CASE WHEN v.names_person THEN ARRAY(SELECT c->'graded_by'->>'id' FROM jsonb_array_elements(v.content->'claims') c
                                                      WHERE c->>'section' = 'IDENTITY') ELSE '{}' END AS named_by,
                 v.sections, v.needs_review, a.name AS author_name, pv.version AS policy_version,
                 (pv.content->'review'->>'self_review_after_hours')::int AS self_hours, p.work_state,
                 p.kind, p.display_name, p.classification AS profile_classification,
                 (SELECT max(n.number) FROM profile_version n WHERE n.profile_id = v.profile_id AND n.purpose <> 'WORKING') AS latest,
                 CASE WHEN v.purpose = 'WORKING' THEN 'WORKING'
                      ELSE coalesce((SELECT CASE r.decision WHEN 'APPROVED' THEN 'COMPLETE' ELSE 'RETURNED' END FROM review r
                                      WHERE r.version_id = v.id ORDER BY r.created_at DESC, r.id LIMIT 1),
                                    CASE WHEN v.needs_review THEN 'IN_REVIEW' ELSE 'COMPLETE' END) END AS state
            FROM profile_version v JOIN profile p ON p.id = v.profile_id JOIN app_user a ON a.id = v.author_id
            JOIN policy_version pv ON pv.id = v.policy_id """


def load(conn: Conn, version_id) -> dict | None:
    return one(conn, _ROW + "WHERE v.id = %s", (version_id,))


def content_of(conn: Conn, version: dict) -> dict:
    """The frozen content, if it is still what was frozen."""
    content = value(conn, "SELECT content FROM profile_version WHERE id = %s", (version["id"],))
    if digest(content) != bytes(version["content_sha256"]):
        raise conflict("This version no longer matches the hash taken when it was submitted, so nothing can be made from it.",
                       ["Tell an administrator, and verify the ledger."])
    return content


def cleared(user: User, classification: str, sections) -> bool:
    return TLP.index(classification) <= TLP.index(user.clearance) and set(sections) & set(access.RESTRICTED) <= user.sections


def may_review(user: User, v: dict) -> dict:
    """What this reader may do with a version, or what stands in the way."""
    mine = v["author_id"] == user.id
    opens = v["created_at"] + dt.timedelta(hours=v["self_hours"])
    why = None
    if v["state"] == "WORKING":
        why = "Working exports are not reviewed."
    elif v["state"] == "COMPLETE":
        why = "It was approved." if v["needs_review"] else "No review was required."
    elif v["state"] == "RETURNED":
        why = "It was returned. Make the changes, then submit a new version."
    elif v["number"] != v["latest"]:
        why = f"Version {v['latest']} replaced it."
    elif v["work_state"] == "REOPENED":
        why = "Support under one of its claims was lost after it was submitted. Submit a new version."
    elif not user.can_write:
        why = "Your account can read but not change anything."
    elif not cleared(user, v["classification"], v["sections"]):
        why = "It holds material you are not cleared for. Somebody cleared for all of it has to review it."
    elif mine and v["names_person"]:
        why = "It names a person, so somebody else has to review it."
    elif mine and dt.datetime.now(dt.UTC) < opens:
        why = f"You can self-review after {opens:%H:%M} UTC on {opens.day} {opens:%B}. Somebody else can review it now."
    elif str(user.id) in v["named_by"]:
        why = "You graded the claim that names this person, so somebody else has to review the version."
    elif not mine and user.role not in ("REVIEWER", "ADMIN"):
        why = "Reviewing needs the reviewer role."
    if why:
        return {"allowed": None, "why": why}
    return {"allowed": "SELF", "why": "You wrote it, so the report will say it was not independently reviewed."} if mine else \
        {"allowed": "INDEPENDENT", "why": ""}


def shaped(conn: Conn, user: User, rows: list[dict], *, printing: bool = False) -> list[dict]:
    """Version, for rows of `_ROW` whose profile the reader may open. What a reviewer or a signer wrote may quote anything in
    the version, so somebody who is not cleared for all of it gets the decision without the words. `printing` is for a
    report, which prints every reason: whoever signs is told so."""
    ids = [r["id"] for r in rows]
    overrides: dict = {}
    reviews: dict = {}
    if ids:
        for o in all_rows(conn, """SELECT o.version_id, o.gate, o.reason, o.created_by, u.name FROM gate_override o JOIN app_user u ON u.id = o.created_by
                                    WHERE o.version_id = ANY(%s) ORDER BY o.created_at, o.gate""", (ids,)):
            overrides.setdefault(o["version_id"], []).append(
                {"gate": o["gate"], "label": LABELS["gate"].get(o["gate"], o["gate"]), "reason": o["reason"], "by": views.person(o["created_by"], o["name"])})
        for r in all_rows(conn, """SELECT r.*, u.name FROM review r JOIN app_user u ON u.id = r.reviewer_id WHERE r.version_id = ANY(%s)
                                    ORDER BY r.created_at""", (ids,)):
            reviews.setdefault(r["version_id"], []).append(
                {"kind": r["kind"], "decision": r["decision"], "note": r["note"], "by": views.person(r["reviewer_id"], r["name"]), "at": r["created_at"]})
    return [{"id": v["id"], "profile": {"id": v["profile_id"], "kind": v["kind"], "display_name": v["display_name"],
                                        "classification": v["profile_classification"]},
             **{k: v[k] for k in ("number", "purpose", "state", "names_person", "created_at", "policy_version", "classification")},
             "author": views.person(v["author_id"], v["author_name"]), "content_sha256": bytes(v["content_sha256"]).hex(),
             "overrides": [o | {"reason": o["reason"] if open_ else ""} for o in overrides.get(v["id"], [])],
             "reviews": [x | {"note": x["note"] if open_ else ""} for x in reviews.get(v["id"], [])], "review": may_review(user, v)}
            for v in rows for open_ in (printing or cleared(user, v["classification"], v["sections"]),)]


def for_profile(conn: Conn, user: User, profile_id) -> list[dict]:
    """Version[], newest first. The caller has opened the profile."""
    return shaped(conn, user, all_rows(conn, _ROW + "WHERE v.profile_id = %s ORDER BY v.number DESC", (profile_id,)))


def waiting_for(conn: Conn, user: User) -> list[dict]:
    """Version[] this person could review now, oldest first."""
    if not user.can_write:
        return []
    rows = all_rows(conn, _ROW + f"""WHERE p.work_state = 'IN_REVIEW' AND p.merged_into_id IS NULL AND v.needs_review AND {access.VISIBLE}
                                      AND (v.author_id = %(uid)s OR %(role)s IN ('REVIEWER', 'ADMIN'))
                                      AND v.number = (SELECT max(n.number) FROM profile_version n
                                                       WHERE n.profile_id = v.profile_id AND n.purpose <> 'WORKING')
                                    ORDER BY v.created_at""", access.params(user, role=user.role))
    return shaped(conn, user, [v for v in rows if may_review(user, v)["allowed"]])


def open_version(conn: Conn, user: User, version_id) -> dict:
    v = load(conn, version_id)
    if v is None:
        raise not_found("That version")
    try:
        access.open_profile(conn, user, v["profile_id"])
    except Refused as exc:
        raise not_found("That version") from exc
    return v


_EVENT = ("title", "kind", "starts_on", "ends_on", "precision", "summary", "location")
_TIE = ("type", "role", "sign", "valid_from", "valid_to")


def _lower(live: dict, then: dict) -> bool:
    return claims.ORDER.get(live["confidence"], 0) < claims.ORDER.get(then["confidence"], 0)


def _claims_moved(conn: Conn, pid: str, frozen: list[dict]) -> int:
    """How many of a version's claims no longer say, as surely and about the same subject, what they said in it."""
    ids = [c["id"] for c in frozen]
    now = {str(r["id"]): r for r in all_rows(conn, "SELECT * FROM claim WHERE id = ANY(%s::uuid[])", (ids,))}
    support: dict = {i: {"SUPPORTS": set(), "CONTRADICTS": set()} for i in ids}
    for r in all_rows(conn, """SELECT ci.claim_id, ci.item_id, ci.role FROM claim_item ci JOIN item i ON i.id = ci.item_id
                                WHERE ci.claim_id = ANY(%s::uuid[]) AND i.state = ANY(%s)""", (ids, list(_ACCEPTED))):
        support[str(r["claim_id"])][r["role"]].add(str(r["item_id"]))

    def moved(c: dict) -> bool:
        live = now.get(c["id"])
        if live is None or live["withdrawn_at"] or str(live["profile_id"]) != pid or _lower(live, c) \
                or any(live[k] != c[k] for k in ("label", "value", "stance")):
            return True
        then = {role: {i["id"] for i in c["items"] if i["role"] == role} for role in ("SUPPORTS", "CONTRADICTS")}
        against = support[c["id"]]["CONTRADICTS"]
        unanswered = against and not (live["contradiction_note"] or "").strip()
        return bool(not then["SUPPORTS"] <= support[c["id"]]["SUPPORTS"]
                    or unanswered and (not c["has_open_contradiction"] or against - then["CONTRADICTS"]))
    return sum(map(moved, frozen))


def _ties_moved(conn: Conn, pid: str, frozen: list[dict]) -> int:
    now = {str(r["id"]): r for r in all_rows(conn, """
        SELECT r.*, c.confidence, c.withdrawn_at FROM relationship r LEFT JOIN claim c ON c.id = r.claim_id WHERE r.id = ANY(%s::uuid[])""",
        ([t["id"] for t in frozen],))}

    def moved(t: dict) -> bool:
        live = now.get(t["id"])
        if live is None or live["removed_at"] or live["suggested"] or live["withdrawn_at"] or _lower(live, t):
            return True
        ends = [str(live["source_id"]), str(live["target_id"])]
        return pid not in ends or bool(t["other"]["id"]) and t["other"]["id"] not in ends or any(plain(live[k]) != t[k] for k in _TIE if k in t)
    return sum(map(moved, frozen))


def _events_moved(conn: Conn, pid: str, frozen: list[dict]) -> int:
    ids = [e["id"] for e in frozen]
    now = {str(r["id"]): r for r in all_rows(conn, "SELECT * FROM event WHERE id = ANY(%s::uuid[])", (ids,))}
    people: dict = {i: [] for i in ids}
    for r in all_rows(conn, "SELECT event_id, profile_id, name, part FROM event_participant WHERE event_id = ANY(%s::uuid[])", (ids,)):
        people[str(r["event_id"])].append((str(r["profile_id"]) if r["profile_id"] else None, r["name"], r["part"]))

    def moved(e: dict) -> bool:
        live = now.get(e["id"])
        if live is None or live["removed_at"] or _lower(live, e) or any(plain(live[k]) != e[k] for k in _EVENT):
            return True
        there = {(i, None if i else name, part) for i, name, part in people[e["id"]]}
        return not {(pid, None, e["part"])} | {(x["id"], None if x["id"] else x["name"], x["part"]) for x in e["others"] if "id" in x} <= there
    return sum(map(moved, frozen))


def outdated(conn: Conn, v: dict, content: dict) -> list[str]:
    """Why a version may no longer be approved or made into anything, in words without naming what changed. Empty when what it
    says is still what the live rows say: the same claims about the same subject, as sure, on evidence that is still
    accepted, and under no stricter label."""
    pid = str(v["profile_id"])
    exhibits, drawn = [e["id"] for e in content["exhibits"]], [d["id"] for k in ("fingerprints", "comparisons") for x in content[k] for d in x.get("drawn_from", [])]
    standing = {str(r["id"]) for r in all_rows(conn, "SELECT id FROM item WHERE id = ANY(%s::uuid[]) AND profile_id = %s AND state = ANY(%s)",
                                               (exhibits, pid, list(_ACCEPTED)))}
    gone = len(set(exhibits) - standing) + value(conn, "SELECT count(*) FROM item WHERE id = ANY(%s::uuid[]) AND id <> ALL(%s::uuid[]) AND state <> ALL(%s)",
                                                 (drawn, exhibits, list(_ACCEPTED)))
    held = {str(r["id"]) for r in all_rows(conn, "SELECT id FROM account WHERE id = ANY(%s::uuid[]) AND profile_id = %s",
                                           ([a["id"] for a in content["accounts"]], pid))}
    names = {r["value"] for r in all_rows(conn, "SELECT value FROM alias WHERE profile_id = %s", (pid,))}
    lost = sum(a["id"] not in held for a in content["accounts"]) + len(set(content["aliases"]) - names)
    then = labels_in(content)
    raised = sum(then[i] is not None and TLP.index(now) > TLP.index(then[i]) for i, now in labels_now(conn, then).items())
    named = {x["id"] for x in [r["other"] for r in content["relationships"]] + [c["other"] for c in content["comparisons"]] +
             [o for e in content["events"] for o in e["others"] if "id" in o] if x["id"]}
    closed = value(conn, "SELECT count(*) FROM profile WHERE id = ANY(%s::uuid[]) AND visibility <> 'TEAM'", (list(named),))
    return [f"{n} of its {what} since." for n, what in (
        (_claims_moved(conn, pid, content["claims"]), "claims were withdrawn, reworded, lowered, contradicted or moved, or lost support"),
        (gone, "exhibits stopped being accepted or moved to another profile"),
        (_ties_moved(conn, pid, content["relationships"]), "ties were changed, lowered or removed"),
        (_events_moved(conn, pid, content["events"]), "events were changed, lowered or removed"),
        (lost, "accounts or aliases were removed or moved to another profile"),
        (raised, "parts were given a stricter label"),
        (closed, "related profiles were closed to most people")) if n]


def detail(conn: Conn, user: User, version_id) -> dict:
    """VersionDetail. What the reader may not open is named by section or counted, and nothing more."""
    from correl8 import reports
    v = open_version(conn, user, version_id)
    content = content_of(conn, v)
    level, now = TLP.index(user.clearance), labels_now(conn, labels_in(content["claims"]))
    above_me = lambda x: TLP.index(access.strictest(x["classification"], now.get(x["id"], "CLEAR"))) > level  # noqa: E731
    shut = [s for s in v["sections"] if s in access.RESTRICTED and s not in user.sections]
    seen, above = [], 0
    for c in content["claims"]:
        if c["section"] in shut:
            continue
        if above_me(c):
            above += 1
            continue
        items = [{k: v for k, v in i.items() if k != "classification"} for i in c["items"] if not above_me(i)]
        seen.append(c | {"items": items, "hidden_items": c["hidden_items"] + len(c["items"]) - len(items)})
    ends = views.refs(conn, user, [UUID(r["other"]["id"]) for r in content["relationships"] if r["other"]["id"]])
    seen = groups.named_in(seen, [r for r in content["relationships"] if r["other"]["id"] is None or UUID(r["other"]["id"]) in ends])
    withheld = [f"The {LABELS['claim_section'][s].lower()} section" for s in shut]
    if above:
        withheld.append(f"{above} claim{'' if above == 1 else 's'} above your clearance")
    done = v["state"] == "COMPLETE" and v["needs_review"]
    ledger.record(conn, user, "VERSION_OPENED", "version", v["id"], v["profile_id"], number=v["number"])
    return shaped(conn, user, [v])[0] | {
        "claims": seen, "gates": [g | ({"ok": True, "detail": ""} if g["key"] == "reviewed" and done else {}) for g in content["gates"]],
        "sections": [s for s in v["sections"] if s not in shut], "withheld": withheld,
        "can_report": reports.possible(conn, user, v, content)}


# -- reviewing ------------------------------------------------------------------------------------------------

def review(conn: Conn, user: User, version_id, *, decision: str, note: str = "") -> dict:
    v = open_version(conn, user, version_id)
    access.need_writer(user)
    one(conn, "SELECT 1 FROM profile WHERE id = %s FOR NO KEY UPDATE", (v["profile_id"],))
    v, note = load(conn, version_id), note.strip()
    if decision not in ("APPROVED", "RETURNED"):
        raise invalid("Approve the version, or return it.")
    may = may_review(user, v)
    if not may["allowed"]:
        raise conflict(may["why"]) if v["state"] != "IN_REVIEW" else Refused(403, may["why"])
    if decision == "RETURNED" and not note:
        raise invalid("Say what has to change, so its author knows what to do.")
    if decision == "APPROVED":
        why = outdated(conn, v, content_of(conn, v))
        if why:
            raise conflict("The profile moved on after this was submitted, so it cannot be approved. Return it, and ask for a new version.", why)
        gates.need_intact(conn, v["profile_id"])
    conn.execute("INSERT INTO review (version_id, kind, reviewer_id, decision, note) VALUES (%s, %s, %s, %s, %s)",
                 (version_id, may["allowed"], user.id, decision, note))
    conn.execute("UPDATE profile SET work_state = %s, updated_at = now() WHERE id = %s",
                 ("COMPLETE" if decision == "APPROVED" else "WORKING", v["profile_id"]))
    ledger.record(conn, user, f"VERSION_{decision}", "version", version_id, v["profile_id"], number=v["number"], kind=may["allowed"], note=note)
    if may["allowed"] == "INDEPENDENT":
        alerts.tell_owner(conn, v["profile_id"], f"VERSION_{decision}", f"Version {v['number']} was approved. Reports can be made from it."
                          if decision == "APPROVED" else f"Version {v['number']} was returned. Read the reviewer's note on the Reports tab.", str(version_id))
    return shaped(conn, user, [load(conn, version_id)])[0]
