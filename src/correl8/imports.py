"""Group maps read into a review: who is named, how they are tied, and what an analyst decides about each.

Reading a file creates nothing. Every party and every tie waits for a decision, and applying is refused while one is
missing. A match the reader may not open is not mentioned.
"""
from __future__ import annotations

import os
import re
import tempfile

from correl8 import access, crypto, groups, identifiers, ledger, sandbox, store, views
from correl8.accounts import User
from correl8.db import Conn, Jsonb, all_rows, one
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.sandbox.common import clean_name
from correl8.sandbox.roster import LINE, UNREAD, tie_for
from correl8.vocab import LABELS, RELATIONSHIPS

SOURCES = tuple(LABELS["import_source"])
PARTIES, TIES, SPEAKERS = 2000, 5000, 300
#: Replies between two people, in both directions together, before they suggest a tie.
REPLIES = 3


# -- starting -------------------------------------------------------------------------------------------------

def start(conn: Conn, user: User, profile_id, *, source: str, item_id=None, text: str | None = None, person: str | None = None,
          group: str | None = None) -> dict:
    """`group` names the crew a list on an actor's page belongs to. On a group's page it is that group."""
    from correl8 import items
    p = access.open_profile(conn, user, profile_id)
    access.need_writer(user)
    if source not in SOURCES:
        raise invalid("That is not a kind of group map Correl8 reads.")
    text = (text or "").strip()
    if bool(item_id) == bool(text):
        raise invalid("Paste the text, or choose an item that holds it.")
    if source == "CHAT" and text:
        raise invalid("Add the chat as evidence first, then start from it. Who spoke and who answered is read there.")
    group = " ".join((group or "").split())
    if group and (p["kind"] == "GROUP" or source not in ("STAFF_LIST", "ROSTER")):
        raise invalid("Only a roster or a staff list on an actor's page takes a group name.")
    if source == "STAFF_LIST" and p["kind"] != "GROUP" and not group:
        raise invalid("Say which group this list belongs to, so that its members have a group to belong to.")
    if item_id:
        item = _source(conn, user, p, item_id)
    if source == "CHAT":
        found = _from_chat(conn, item)
    else:
        params = {"source": source, "group": p["display_name"] if p["kind"] == "GROUP" else group,
                  "person": (person or "").strip() or (p["display_name"] if p["kind"] == "INDIVIDUAL" else "")}
        found = _parse(text.encode(), params) if text else _parse_item(conn, item, params)
    parties, ties, notes = _tidy(found)
    unread = [line for x in (found.get("unread") or [])[:UNREAD] if (line := clean_name(" ".join(str(x).split()), LINE))]
    _match(conn, user, p, parties)
    for k in parties:       # a group named for this list is a decision already made: the one there is, or a new one
        if group and k["kind"] == "GROUP" and identifiers.handle(k["name"]) == identifiers.handle(group):
            k["decision"] = "MATCH" if k["match_id"] else "NEW"
    if text:            # kept as evidence once it has been read, so a mistake in pasting leaves nothing behind
        item = items.add_text(conn, user, p["id"], title=f"{LABELS['import_source'][source]} (pasted)", body=text, imported=True)
    access.open_profile(conn, user, p["id"], write=True)
    if item_id:         # it could be moved, ruled out or read again until the profile was locked
        now = _source(conn, user, p, item_id)
        if (now["kind"], now["processing"]) != (item["kind"], item["processing"]):
            raise conflict("That item was changed while it was being read. Open it, then start the import again.")
    batch = one(conn, "INSERT INTO import_batch (profile_id, source, item_id, notes, unread, created_by) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (p["id"], source, item["id"], Jsonb(notes), Jsonb(unread), user.id))
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO import_row (batch_id, seq, row_kind, key, name, party_kind, identifiers, evidence, match_id, match_reason,
                                                   decision, decided_id)
                           VALUES (%s, %s, 'PARTY', %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        [(batch["id"], n, k["key"], k["name"], k["kind"], Jsonb(k["found"]), k["evidence"], k["match_id"], k["match_reason"],
                          k["decision"], k["match_id"] if k["decision"] == "MATCH" else None) for n, k in enumerate(parties)])
        cur.executemany("""INSERT INTO import_row (batch_id, seq, row_kind, key, tie_source, tie_target, tie_type, tie_role, valid_from, valid_to,
                                                   evidence)
                           VALUES (%s, %s, 'TIE', %s, %s, %s, %s, %s, %s, %s, %s)""",
                        [(batch["id"], n, f"tie:{n}", t["source"], t["target"], t["type"], t["role"], t["from"], t["to"], t["evidence"])
                         for n, t in enumerate(ties)])
    ledger.record(conn, user, "IMPORT_STARTED", "import", batch["id"], p["id"], source=source, item=str(item["id"]),
                  parties=len(parties), ties=len(ties), unread=len(unread))
    return _read(conn, user, batch["id"])


def _source(conn: Conn, user: User, page: dict, item_id) -> dict:
    from correl8 import items
    item = items.open_item(conn, user, item_id)
    if item["profile_id"] != page["id"]:
        raise not_found("That item")
    if item["state"] == "RULED_OUT" or item["purged_at"]:
        raise conflict("That item was ruled out or deleted, so nothing can be read from it.")
    return item


def _parse(data: bytes, params: dict) -> dict:
    fd, path = tempfile.mkstemp(prefix="c8-map-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return _run(path, params)
    finally:
        os.unlink(path)


def _parse_item(conn: Conn, item: dict, params: dict) -> dict:
    if item["kind"] in ("IMAGE", "DUMP", "CHAT", "LINK"):
        raise invalid("A group map is read from text or from a file that holds text.")
    try:
        path = store.fetch(store.get(conn, item["blob_id"]))
    except crypto.Tampered as exc:
        raise conflict("The stored file no longer matches its hash, so it was not read. Verify the item to tell its owner.") from exc
    try:
        return _run(path, params)
    finally:
        os.unlink(path)


def _run(path: str, params: dict) -> dict:
    try:
        with sandbox.run("roster", path, params) as (result, _):
            return result
    except sandbox.SandboxError as exc:
        raise invalid(str(exc)) from exc


def _from_chat(conn: Conn, item: dict) -> dict:
    """Speakers as parties, and a suggested tie where two people kept answering each other. Being in a channel is not
    membership, so nobody is tied to the group."""
    if item["kind"] != "CHAT":
        raise invalid("That item is not a chat.")
    if item["processing"] != "DONE":
        raise conflict("The chat has not been read yet. Try again when its speakers are listed.")
    speakers = all_rows(conn, """SELECT speaker_key, speaker, profile_id, message_count, first_at, last_at FROM chat_speaker
                                  WHERE item_id = %s AND NOT incidental ORDER BY message_count DESC, speaker_key""", (item["id"],))
    notes = ["Being in the same channel is not membership, so no one is tied to a group here."]
    if len(speakers) > SPEAKERS:
        notes.append(f"The {SPEAKERS} people who wrote most are listed, of {len(speakers):,}.")
    parties = []
    for s in speakers[:SPEAKERS]:
        when = f", {s['first_at']:%Y-%m-%d} to {s['last_at']:%Y-%m-%d}" if s["first_at"] and s["last_at"] else ""
        numbered = re.fullmatch(r"(user|channel)(\d{4,})", s["speaker_key"])       # Telegram's own ids in an export
        parties.append({"key": s["speaker_key"], "name": s["speaker"], "kind": "INDIVIDUAL", "said_to_be": s["profile_id"],
                        "identifiers": [f"Telegram ID: {numbered[1][0]}:{numbered[2]}"] if numbered else [s["speaker"]],
                        "evidence": f"{s['message_count']:,} messages{when}."})
    kept, pairs = {p["key"]: p["name"] for p in parties}, {}
    for r in all_rows(conn, """SELECT m.speaker_key AS a, r.speaker_key AS b, count(*) AS n, min(m.sent_at) AS first, max(m.sent_at) AS last
                                 FROM chat_message m JOIN chat_message r ON r.item_id = m.item_id AND r.seq = m.reply_to
                                WHERE m.item_id = %s AND m.speaker_key <> r.speaker_key GROUP BY 1, 2""", (item["id"],)):
        if r["a"] in kept and r["b"] in kept:
            pairs.setdefault(tuple(sorted((r["a"], r["b"]))), {})[r["a"]] = r
    ties = []
    for (a, b), by in sorted(pairs.items(), key=lambda x: (-sum(r["n"] for r in x[1].values()), x[0])):
        if len(by) < 2 or by[a]["n"] + by[b]["n"] < REPLIES:
            continue
        times = [r[k] for r in by.values() for k in ("first", "last") if r[k]]
        when = f" between {min(times):%Y-%m-%d} and {max(times):%Y-%m-%d}" if times else ""
        ties.append({"source": a, "target": b, "type": "COMMUNICATES_WITH", "role": "", "from": None, "to": None,
                     "evidence": f"{kept[a]} answered {kept[b]} {by[a]['n']} times and {kept[b]} answered {kept[a]} {by[b]['n']} times{when}. "
                                 "That shows they talked, not that they work together."})
    return {"parties": parties, "ties": ties, "notes": notes}


def _fit(tie: dict, kinds: dict) -> dict | None:
    """The tie in a form two profiles of these kinds can have, or None."""
    a, b = kinds.get(tie["source"]), kinds.get(tie["target"])
    if not a or not b or tie["source"] == tie["target"] or tie["type"] not in RELATIONSHIPS:
        return None
    if tie["type"] == "MEMBER_OF" and a == "GROUP":
        # STIX attributes a group to the actor behind it. Between two groups, "affiliate" is as much as it says.
        tie = tie | ({"type": "AFFILIATE_OF"} if b == "GROUP" else {"source": tie["target"], "target": tie["source"]})
        a, b = kinds[tie["source"]], kinds[tie["target"]]
    t = RELATIONSHIPS[tie["type"]]
    return tie if a in t["from"] and b in t["to"] else None


def _tidy(found: dict) -> tuple[list[dict], list[dict], list[str]]:
    notes = [str(n) for n in found.get("notes", [])]
    parties = [p for p in found["parties"] if p["name"].strip()]
    if len(parties) > PARTIES:
        notes.append(f"Only the first {PARTIES:,} names were kept, of {len(parties):,}.")
        parties = parties[:PARTIES]
    kinds = {p["key"]: p["kind"] for p in parties}
    ties, seen = [], set()
    for t in found["ties"]:
        t = _fit(t, kinds)
        if t and (same := (t["source"], t["target"], t["type"], t["role"], t["from"], t["to"])) not in seen:
            seen.add(same)
            ties.append(t)
    lost = len(found["ties"]) - len(ties)
    if lost:
        notes.append(f"{lost} ties were repeated, or were of a kind two such profiles cannot have, and were left out.")
    if len(ties) > TIES:
        notes.append(f"Only the first {TIES:,} ties were kept, of {len(ties):,}.")
    first = {}
    for t in ties:
        first.setdefault(t["source"], t["evidence"])
    for p in parties:
        p["evidence"] = (p.get("evidence") or first.get(p["key"]) or "; ".join(p["identifiers"]))[:300]
        aliases = [line[7:].strip() for line in p["identifiers"] if line.startswith("alias: ")]
        lines = [line for line in p["identifiers"] if not line.startswith("alias: ")]
        p["found"] = [{"type": f.type, "value": f.value, "norm": f.norm, "strong": f.strong}
                      for f in identifiers.extract("\n".join(lines))] + [{"alias": a} for a in aliases if a]
    return parties, ties[:TIES], notes


def _match(conn: Conn, user: User, page: dict, parties: list[dict]) -> None:
    """The best existing profile for each party, among those this analyst may open. A strong identifier decides; a shared
    handle is offered and says how little it proves."""
    pairs = [(f["type"], f["norm"]) for p in parties for f in p["found"] if "type" in f]
    held = views.holders(conn, user, pairs)
    names = {p["key"]: [h for n in (p["name"], *(f["alias"] for f in p["found"] if "alias" in f))
                        if (h := identifiers.handle(n)) and h not in identifiers.COMMON_HANDLES] for p in parties}
    by_name: dict = {}
    wanted = list({h for hs in names.values() for h in hs})
    for r in all_rows(conn, f"""SELECT DISTINCT p.id, p.kind, p.display_name, p.classification, n.norm
                                  FROM unnest(%(h)s::text[]) AS n(norm)
                                  JOIN profile p ON lower(p.display_name) = n.norm
                                       OR EXISTS (SELECT 1 FROM alias a WHERE a.profile_id = p.id AND a.norm = n.norm)
                                 WHERE p.merged_into_id IS NULL AND {access.VISIBLE} ORDER BY p.display_name""",
                      access.params(user, h=wanted)) if wanted else []:
        by_name.setdefault(r["norm"], []).append(r)
    known = views.refs(conn, user, [p["said_to_be"] for p in parties if p.get("said_to_be")])
    me = {identifiers.handle(page["display_name"])}
    for p in parties:
        p["match_id"], p["match_reason"], p["decision"] = None, None, None
        if p["kind"] == page["kind"] and me & set(names[p["key"]]) or p.get("said_to_be") == page["id"]:
            p["match_id"], p["match_reason"], p["decision"] = page["id"], "This is the profile the import was started from.", "MATCH"
            continue
        if p.get("said_to_be") in known:
            p["match_id"], p["match_reason"] = p["said_to_be"], "An analyst has already said who this speaker is."
            continue
        for strong in (True, False):
            hit = next(((f, h) for f in p["found"] if "type" in f and f["strong"] is strong
                        for h in held[(f["type"], f["norm"])] if h["kind"] == p["kind"]), None)
            if hit:
                label = views.type_label(hit[0]["type"])
                p["match_id"], p["match_reason"] = hit[1]["id"], (
                    f"Has the same {label}, a strong identifier." if strong else
                    f"Has the same {label}. That kind can be reused or shared, so check other signs.")
                break
            named = None if not strong else next((r for h in names[p["key"]] for r in by_name.get(h, []) if r["kind"] == p["kind"]), None)
            if named:
                p["match_id"], p["match_reason"] = named["id"], "Uses the same handle. Two people can, so check other signs."
                break


# -- reading and deciding -------------------------------------------------------------------------------------

def _open(conn: Conn, user: User, batch_id, *, write: bool = False) -> tuple[dict, dict]:
    b = one(conn, f"""SELECT b.*, u.name AS created_by_name, i.purged_at, i.state AS item_state, i.classification AS item_classification
                        FROM import_batch b JOIN app_user u ON u.id = b.created_by JOIN item i ON i.id = b.item_id JOIN profile p ON p.id = i.profile_id
                       WHERE b.id = %(id)s AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}""", access.params(user, id=batch_id))
    if b is None:
        raise not_found("That import")
    try:
        p = access.open_profile(conn, user, b["profile_id"])
    except Refused as exc:      # the same words as for an import that never was
        raise not_found("That import") from exc
    if write:
        p = access.open_profile(conn, user, b["profile_id"], write=True)       # the profile is locked now, so nobody else is deciding
        b["state"] = one(conn, "SELECT state FROM import_batch WHERE id = %s", (batch_id,))["state"]
        if b["state"] != "REVIEW":
            raise conflict("This import was already applied." if b["state"] == "APPLIED" else "This import was discarded. Start it again.")
    return b, p


def _rows(conn: Conn, batch_id) -> tuple[list[dict], list[dict]]:
    rows = all_rows(conn, "SELECT * FROM import_row WHERE batch_id = %s ORDER BY seq", (batch_id,))
    return [r for r in rows if r["row_kind"] == "PARTY"], [r for r in rows if r["row_kind"] == "TIE"]


def _read(conn: Conn, user: User, batch_id) -> dict:
    b, p = _open(conn, user, batch_id)
    parties, ties = _rows(conn, batch_id)
    gone = b["purged_at"] is not None
    known = views.refs(conn, user, [r[k] for r in parties for k in ("match_id", "decided_id")])
    pairs = [(f["type"], f["norm"]) for r in parties for f in r["identifiers"] if "type" in f]
    held = views.holders(conn, user, pairs, other_than=p["id"])
    mine = _held(conn, user, p["id"])
    names = {r["key"]: r["name"] for r in parties}
    return {"id": b["id"], "profile": views.profile_ref(p), "source": b["source"], "state": b["state"], "item_id": b["item_id"],
            "created_by": views.person(b["created_by"], b["created_by_name"]), "created_at": b["created_at"], "notes": b["notes"],
            "unread": [] if gone else b["unread"],
            "parties": [{
                "id": r["id"], "name": r["name"], "kind": r["party_kind"], "evidence": "" if gone else r["evidence"],
                "identifiers": [{**{k: f[k] for k in ("type", "value", "norm", "strong")}, "type_label": views.type_label(f["type"]),
                                 "on_profile": (f["type"], f["norm"]) in mine, "also_on": held[(f["type"], f["norm"])]}
                                for f in r["identifiers"] if "type" in f],
                "match": known.get(r["match_id"]), "match_reason": r["match_reason"] if r["match_id"] in known else None,
                # One matched to a page this reader may not open is as undecided to them as one that matched nothing.
                "decision": None if r["decision"] == "MATCH" and (r["decided_id"] or r["match_id"]) not in known else r["decision"],
                "decided": known.get(r["decided_id"])} for r in parties],
            "ties": [{"id": r["id"], "source_name": names.get(r["tie_source"], ""), "target_name": names.get(r["tie_target"], ""),
                      "type": r["tie_type"], "label": RELATIONSHIPS[r["tie_type"]]["label"], "role": r["tie_role"],
                      "valid_from": r["valid_from"], "valid_to": r["valid_to"], "evidence": "" if gone else r["evidence"],
                      "decision": r["decision"]} for r in ties]}


def _held(conn: Conn, user: User, profile_id) -> set:
    """The identifiers a profile has, as far as this reader may know."""
    return {(a["type"], a["norm"]) for a in all_rows(
        conn, f"SELECT a.type, a.norm FROM account a WHERE a.profile_id = %(id)s AND {access.ACCOUNT_SEEN}", access.params(user, id=profile_id))}


def read(conn: Conn, user: User, batch_id) -> dict:
    out = _read(conn, user, batch_id)
    ledger.record(conn, user, "IMPORT_VIEWED", "import", batch_id, out["profile"]["id"], item=str(out["item_id"]))
    return out


def decide(conn: Conn, user: User, batch_id, parties: list[dict] = (), ties: list[dict] = ()) -> dict:
    """`parties` are {id, decision, profile_id?} and `ties` {id, decision}. A decision of None takes one back."""
    b, page = _open(conn, user, batch_id, write=True)
    have_parties, have_ties = ({str(r["id"]): r for r in rows} for rows in _rows(conn, batch_id))
    chosen = [d.get("profile_id") or have_parties.get(str(d["id"]), {}).get("match_id") for d in parties if d["decision"] == "MATCH"]
    known = {str(i): r for i, r in views.refs(conn, user, chosen).items()}
    merged = {str(r["id"]) for r in all_rows(conn, "SELECT id FROM profile WHERE id = ANY(%s) AND merged_into_id IS NOT NULL",
                                             ([i for i in chosen if i],))}
    changes = []
    for d in parties:
        row, to = have_parties.get(str(d["id"])), None
        if row is None:
            raise not_found("One of those names")
        if d["decision"] not in ("NEW", "MATCH", "NAME_ONLY", "IGNORE", None):
            raise invalid("A name becomes a new profile, is matched to one, stays a name, or is ignored.")
        if d["decision"] == "MATCH":
            to = known.get(str(d.get("profile_id") or row["match_id"]))
            if to is None:
                raise not_found(f"The profile chosen for “{row['name']}”")
            if str(to["id"]) in merged:
                raise conflict(f"{to['display_name']} was merged into another profile. Choose the one it became.")
            if to["kind"] != row["party_kind"]:
                raise conflict(f"“{row['name']}” was read as {'a group' if row['party_kind'] == 'GROUP' else 'an actor'}, and "
                               f"{to['display_name']} is not one.")
        row["decision"] = d["decision"]
        changes.append((d["decision"], to and to["id"], row["id"]))
    for d in ties:
        row = have_ties.get(str(d["id"]))
        if row is None:
            raise not_found("One of those ties")
        if d["decision"] not in ("ACCEPT", "IGNORE", None):
            raise invalid("A tie is accepted or ignored.")
        row["decision"] = d["decision"]
        changes.append((d["decision"], None, row["id"]))
    ignored = {r["key"] for r in have_parties.values() if r["decision"] == "IGNORE"}
    changes += [("IGNORE", None, r["id"]) for r in have_ties.values()
                if r["decision"] != "IGNORE" and ignored & {r["tie_source"], r["tie_target"]}]
    with conn.cursor() as cur:
        cur.executemany("UPDATE import_row SET decision = %s, decided_id = %s WHERE id = %s", changes)
    out = _read(conn, user, batch_id)
    ledger.record(conn, user, "IMPORT_DECIDED", "import", batch_id, page["id"], parties=len(parties), ties=len(ties))
    return out


def settle_line(conn: Conn, user: User, batch_id, *, line: str, name: str | None, role: str = "") -> dict:
    """A line nobody could be read from, put right by a person: a name with its tie to the list's group, which then wait for a
    decision like the others, or nothing at all when `name` is empty."""
    _, page = _open(conn, user, batch_id, write=True)
    now = one(conn, "SELECT b.unread, i.purged_at FROM import_batch b JOIN item i ON i.id = b.item_id WHERE b.id = %s", (batch_id,))
    unread = [] if now["purged_at"] else now["unread"]
    if line not in unread:
        raise not_found("That line")
    unread.remove(line)
    name, role = clean_name(name or "", 200).strip(), " ".join(role.split())[:80]
    parties, ties = _rows(conn, batch_id)
    if name:
        if len(parties) >= PARTIES:
            raise conflict(f"An import holds at most {PARTIES:,} names. Apply this one, then import the rest.")
        crews = [r for r in parties if r["party_kind"] == "GROUP"]
        there = next((r for r in parties if r["party_kind"] == "INDIVIDUAL" and identifiers.handle(r["name"]) == identifiers.handle(name)), None)
        found = {"parties": [{"key": f"line:{len(parties)}:{identifiers.handle(name)}", "name": name, "kind": "INDIVIDUAL", "identifiers": [line]}],
                 "ties": []}
        (new,), _, _ = _tidy(found)
        _match(conn, user, page, [new])
        seq = max((r["seq"] for r in parties), default=-1) + 1
        if there is None:
            conn.execute("""INSERT INTO import_row (batch_id, seq, row_kind, key, name, party_kind, identifiers, evidence, match_id, match_reason,
                                                    decision, decided_id)
                            VALUES (%s, %s, 'PARTY', %s, %s, 'INDIVIDUAL', %s, %s, %s, %s, %s, %s)""",
                         (batch_id, seq, new["key"], new["name"], Jsonb(new["found"]), new["evidence"], new["match_id"], new["match_reason"],
                          new["decision"], new["match_id"] if new["decision"] == "MATCH" else None))
        if len(crews) == 1:         # a roster of several crews does not say which one
            n = max((r["seq"] for r in ties), default=-1) + 1
            conn.execute("""INSERT INTO import_row (batch_id, seq, row_kind, key, tie_source, tie_target, tie_type, tie_role, evidence)
                            VALUES (%s, %s, 'TIE', %s, %s, %s, %s, %s, %s)""",
                         (batch_id, n, f"tie:{n}", there["key"] if there else new["key"], crews[0]["key"], tie_for(role), role, line))
    conn.execute("UPDATE import_batch SET unread = %s WHERE id = %s", (Jsonb(unread), batch_id))
    out = _read(conn, user, batch_id)
    ledger.record(conn, user, "IMPORT_LINE_SETTLED", "import", batch_id, page["id"], added=bool(name))
    return out


def apply(conn: Conn, user: User, batch_id) -> dict:
    from correl8 import profiles
    b, page = _open(conn, user, batch_id)
    chosen = {r["decided_id"] for r in _rows(conn, batch_id)[0] if r["decided_id"]}
    access.lock(conn, page["id"], *chosen)      # all of them now, in one order, and none once the ledger is being written
    b, page = _open(conn, user, batch_id, write=True)
    if b["purged_at"] or b["item_state"] == "RULED_OUT":
        raise conflict("The item this was read from was ruled out or deleted. Discard the import.")
    parties, ties = _rows(conn, batch_id)
    if {r["decided_id"] for r in parties if r["decided_id"]} - chosen:
        raise conflict("Somebody changed the decisions a moment ago, so nothing was created. Read them again, then apply.")
    _ready(conn, user, parties, ties)
    label = access.strictest(page["classification"], b["item_classification"])
    into, created, matched = {}, 0, 0
    for r in parties:
        found = [f for f in r["identifiers"] if "type" in f]
        aliases = [f["alias"] for f in r["identifiers"] if "alias" in f]
        if r["decision"] == "NEW":
            made = profiles.create(conn, user, kind=r["party_kind"], display_name=r["name"], classification=label, visibility=page["visibility"],
                                   subject_basis=f"Named in a reviewed import ({LABELS['import_source'][b['source']].lower()}) and chosen there "
                                                 "for a profile of their own.",
                                   aliases=aliases, identifiers=[{"type": f["type"], "value": f["value"]} for f in found], force=True)
            into[r["key"]], created = access.open_profile(conn, user, made["id"]), created + 1
        elif r["decision"] == "MATCH":
            into[r["key"]] = to = access.open_profile(conn, user, r["decided_id"])
            matched += to["id"] != page["id"]
            _add_known(conn, user, to, page, b, r, found, aliases)
        if r["decision"] in ("NEW", "MATCH") and b["source"] == "CHAT":
            conn.execute("UPDATE chat_speaker SET profile_id = %s WHERE item_id = %s AND speaker_key = %s AND profile_id IS NULL",
                         (into[r["key"]]["id"], b["item_id"], r["key"]))
    names = {r["key"]: r["name"] for r in parties}
    made_ties = 0
    for t in ties:
        if t["decision"] != "ACCEPT":
            continue
        source, target = ((into.get(k), into[k]["display_name"] if k in into else names[k]) for k in (t["tie_source"], t["tie_target"]))
        if groups.existing(conn, user, t["tie_type"], *((p and p["id"], n) for p, n in (source, target))):
            continue
        home = _home(conn, user, page, [p for p, _ in (source, target) if p])
        groups.create(conn, user, home, type=t["tie_type"], source=source, target=target, role=t["tie_role"], valid_from=t["valid_from"],
                      valid_to=t["valid_to"], item_ids=[b["item_id"]] if home["id"] == page["id"] and b["source"] != "CHAT" else [],
                      suggested=b["source"] == "CHAT", explanation=t["evidence"], import_id=b["id"], classification=label)
        made_ties += 1
    conn.execute("UPDATE import_batch SET state = 'APPLIED', decided_at = now() WHERE id = %s", (batch_id,))
    ledger.record(conn, user, "IMPORT_APPLIED", "import", batch_id, page["id"], created=created, matched=matched, ties=made_ties)
    access.touched(conn, page["id"])
    return {"created": created, "matched": matched, "ties": made_ties}


def _ready(conn: Conn, user: User, parties: list[dict], ties: list[dict]) -> None:
    waiting = [r["name"] for r in parties if r["decision"] is None]
    open_ties = sum(t["decision"] is None for t in ties)
    if waiting or open_ties:
        raise conflict("Some of this import is still undecided, so nothing was created.",
                       ([f"{len(waiting)} names have no decision: {', '.join(waiting[:5])}{' and others' if len(waiting) > 5 else ''}."] if waiting else [])
                       + ([f"{open_ties} ties have no decision."] if open_ties else []))
    by = {r["key"]: r for r in parties}
    known = views.refs(conn, user, [r["decided_id"] for r in parties])
    wrong = [f"“{r['name']}” is matched to a profile you cannot open. Choose again." for r in parties
             if r["decision"] == "MATCH" and r["decided_id"] not in known]
    for t in ties:
        if t["decision"] != "ACCEPT":
            continue
        a, b = by[t["tie_source"]], by[t["tie_target"]]
        if {a["decision"], b["decision"]} == {"NAME_ONLY"}:
            wrong.append(f"“{a['name']}” and “{b['name']}” would both stay names, and a tie needs a profile at one end. Ignore the tie, or "
                         "make one of them a profile.")
        elif a["decision"] == b["decision"] == "MATCH" and a["decided_id"] == b["decided_id"]:
            wrong.append(f"“{a['name']}” and “{b['name']}” are matched to the same profile. Ignore the tie between them.")
    if wrong:
        raise conflict("Some of those decisions do not fit together, so nothing was created.", wrong[:20])


def _add_known(conn: Conn, user: User, to: dict, page: dict, batch: dict, row: dict, found: list, aliases: list) -> None:
    """What the import adds to a profile that was there before: identifiers and other names. An identifier keeps the item it
    came from, and is known to those who may open that. A name has no such tie, so it goes only where its readers may know it."""
    from correl8 import profiles
    have = _held(conn, user, to["id"])
    called = {a["norm"] for a in all_rows(conn, "SELECT norm FROM alias WHERE profile_id = %s", (to["id"],))} | {identifiers.handle(to["display_name"])}
    fresh = [f for f in found if (f["type"], f["norm"]) not in have]
    new_names = list({identifiers.handle(n): n for n in ([] if row["key"].startswith("other:") else [row["name"]]) + aliases
                      if identifiers.handle(n) not in called}.values())
    if not fresh and not new_names:
        return
    try:
        access.open_profile(conn, user, to["id"], write=True)
    except Refused:
        return          # a tie to it may be drawn from the other end, but its own page is not this analyst's to change
    if new_names and (access.strictest(to["classification"], batch["item_classification"], page["classification"]) != to["classification"]
                      or to["id"] != page["id"] and profiles.opens_wider(conn, to, page)):
        raise conflict(f"The import would show {', '.join(f'“{n}”' for n in new_names[:5])} on {to['display_name']}, and more people read that "
                       "page than may open the item the names come from. Nothing was created.",
                       [f"Add the names to {to['display_name']} yourself if its readers may know them, then apply again.",
                        f"Or give {to['display_name']} the label and the access of the item first."])
    for f in fresh:
        profiles.add_account(conn, user, to["id"], type=f["type"], value=f["value"], note="From a reviewed import.",
                             item_id=batch["item_id"], elsewhere=True)
    for name in new_names:
        profiles.add_alias(conn, user, to["id"], name, "From a reviewed import.")


def _home(conn: Conn, user: User, page: dict, ends: list[dict]) -> dict:
    """Whose page the claim goes on: the one the import was started from when it is an end, for the evidence is there."""
    for p in sorted(ends, key=lambda p: p["id"] != page["id"]):
        try:
            return access.open_profile(conn, user, p["id"], write=True)
        except Refused:
            continue
    raise conflict(f"You cannot change {' or '.join(p['display_name'] for p in ends)}, so the tie has nowhere to go. Ignore it, or ask for "
                   "write access.")


def discard(conn: Conn, user: User, batch_id) -> dict:
    b, page = _open(conn, user, batch_id, write=True)
    conn.execute("UPDATE import_batch SET state = 'DISCARDED', decided_at = now() WHERE id = %s", (batch_id,))
    ledger.record(conn, user, "IMPORT_DISCARDED", "import", batch_id, page["id"])
    return {"created": 0, "matched": 0, "ties": 0}
