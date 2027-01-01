"""Things that happened, across profiles. A grade needs a reason and accepted evidence, as a claim's does."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from correl8 import access, alerts, claims, ledger, policy, views, when
from correl8.accounts import TLP, User
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found

KINDS = ("ATTACK", "LEAK", "SALE", "DISPUTE", "BAN", "ARREST", "TAKEDOWN", "REBRAND", "SPLIT", "RECRUITMENT", "MEETING", "OTHER")
SORTS = {"starts_on": "e.starts_on", "updated": "e.updated_at", "title": "lower(e.title)"}
#: Rows of `event e` a person may read. An event whose every profiled participant is closed to them is closed too.
VISIBLE = f"""(e.removed_at IS NULL AND e.classification <= %(clearance)s::tlp AND (
    NOT EXISTS (SELECT 1 FROM event_participant ep WHERE ep.event_id = e.id AND ep.profile_id IS NOT NULL)
    OR EXISTS (SELECT 1 FROM event_participant ep JOIN profile p ON p.id = ep.profile_id WHERE ep.event_id = e.id AND {access.VISIBLE})))"""
_ONE = "Keep at least one profile you can open in this event, or remove the event."
_EVENT = "SELECT e.*, u.name AS created_by_name FROM event e JOIN app_user u ON u.id = e.created_by"
#: Changing one of these changes what the grade was given to.
_MEANING = ("title", "kind", "starts_on", "ends_on", "precision", "summary", "location", "starts_time", "ends_time", "utc_offset")


# -- reading --------------------------------------------------------------------------------------------------

def _shape(conn: Conn, user: User, rows: list[dict]) -> list[dict]:
    """EventCard. A participant whose profile the reader may not open is left out, name included."""
    ids = [r["id"] for r in rows]
    if not ids:
        return []
    people: dict = {i: [] for i in ids}
    for r in all_rows(conn, f"""SELECT ep.event_id, ep.name, ep.part, p.id, p.kind, p.display_name, p.classification
                                  FROM event_participant ep LEFT JOIN profile p ON p.id = ep.profile_id
                                 WHERE ep.event_id = ANY(%(ids)s) AND (ep.profile_id IS NULL OR {access.VISIBLE})
                                 ORDER BY lower(ep.name)""", access.params(user, ids=ids)):
        people[r["event_id"]].append({"profile": views.profile_ref(r) if r["id"] else None, "name": r["name"], "part": r["part"]})
    counts = {r["event_id"]: r["n"] for r in all_rows(
        conn, f"""SELECT x.event_id, count(*) AS n FROM event_item x JOIN item i ON i.id = x.item_id JOIN profile p ON p.id = i.profile_id
                   WHERE x.event_id = ANY(%(ids)s) AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE} GROUP BY x.event_id""", access.params(user, ids=ids))}
    return [{**{k: r[k] for k in ("id", "title", "kind", "starts_on", "ends_on", "precision", "summary", "location", "classification",
                                  "confidence", "updated_at", "starts_time", "ends_time", "utc_offset")},
             "when": when.event_times(r),          # the time of day as entered and in UTC, "" when only the day is known
             "items": counts.get(r["id"], 0), "participants": people[r["id"]],
             "created_by": views.person(r["created_by"], r["created_by_name"])} for r in rows]


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def listing(conn: Conn, user: User, page, *, since: dt.date | None = None, until: dt.date | None = None, kind: str | None = None,
            profile_id=None, q: str | None = None, sort: str = "-starts_on") -> dict:
    column = SORTS.get(sort.removeprefix("-"))
    if column is None:
        raise invalid("Events can be sorted by starts_on, updated or title.")
    where = [VISIBLE]
    if since:
        where.append("coalesce(e.ends_on, e.starts_on) >= %(since)s")
    if until:
        where.append("e.starts_on <= %(until)s")
    if kind:
        where.append("e.kind = %(kind)s")
    if profile_id:
        where.append(f"""EXISTS (SELECT 1 FROM event_participant ep JOIN profile p ON p.id = ep.profile_id
                                  WHERE ep.event_id = e.id AND p.id = %(profile)s AND {access.VISIBLE})""")
    if q and q.strip():
        where.append("(e.search @@ websearch_to_tsquery('simple', %(q)s) OR e.title ILIKE %(like)s)")
    p = access.params(user, since=since, until=until, kind=kind, profile=profile_id, q=(q or "").strip(), like=_like((q or "").strip()),
                      limit=page.limit if page else None, offset=page.offset if page else 0)
    found = " AND ".join(where)
    rows = all_rows(conn, f"""{_EVENT} WHERE {found} ORDER BY {column} {'DESC' if sort.startswith('-') else 'ASC'}, e.created_at DESC, e.id
                              LIMIT %(limit)s OFFSET %(offset)s""", p)
    total = value(conn, f"SELECT count(*) FROM event e WHERE {found}", p) if page else len(rows)
    return {"rows": _shape(conn, user, rows), "total": total}


def cards(conn: Conn, user: User, *, profile_id=None, q: str | None = None, limit: int = 5) -> list[dict]:
    return listing(conn, user, SimpleNamespace(limit=limit, offset=0), profile_id=profile_id, q=q)["rows"]


def for_profile(conn: Conn, user: User, profile_id) -> list[dict]:
    """Every EventCard of one profile, newest first."""
    return listing(conn, user, None, profile_id=profile_id)["rows"]


def titles_for_item(conn: Conn, user: User, item_id) -> list[dict]:
    return all_rows(conn, f"""SELECT e.id, e.title FROM event_item x JOIN event e ON e.id = x.event_id
                               WHERE x.item_id = %(item)s AND {VISIBLE} ORDER BY e.starts_on""", access.params(user, item=item_id))


def _may_write(conn: Conn, user: User, event_id) -> bool:
    """Whoever may change one of its profiles, or anybody who writes when it names no profile."""
    return user.can_write and value(conn, f"""
        SELECT NOT EXISTS (SELECT 1 FROM event_participant WHERE event_id = %(id)s AND profile_id IS NOT NULL)
            OR EXISTS (SELECT 1 FROM event_participant ep JOIN profile p ON p.id = ep.profile_id
                        WHERE ep.event_id = %(id)s AND p.merged_into_id IS NULL AND {access.VISIBLE}
                          AND (p.visibility = 'TEAM' OR p.owner_id = %(uid)s OR EXISTS (
                               SELECT 1 FROM profile_access w WHERE w.profile_id = p.id AND w.user_id = %(uid)s AND w.can_write)))""",
                                          access.params(user, id=event_id))


def open_event(conn: Conn, user: User, event_id, *, write: bool = False, profile_ids=(), item_ids=()) -> dict:
    """To change it, give the profiles and items that will be added, so that everything is locked here: profiles first,
    then items, then the event, as everywhere, so two people cannot wait for each other."""
    p = access.params(user, id=event_id)
    row = one(conn, f"{_EVENT} WHERE e.id = %(id)s AND {VISIBLE}", p)
    if row is None:
        raise not_found("That event")
    if write:
        access.need_writer(user)
        before = _profiles(conn, event_id)
        claims.lock_reach(conn, event_ids=[event_id], profile_ids=profile_ids)
        # None of its evidence can be ruled out between a check here and the commit.
        conn.execute("""SELECT 1 FROM item WHERE id IN (SELECT item_id FROM event_item WHERE event_id = %s) OR id = ANY(%s::uuid[])
                         ORDER BY id FOR SHARE""", (event_id, [str(i) for i in item_ids]))
        row = one(conn, f"{_EVENT} WHERE e.id = %(id)s AND {VISIBLE} FOR NO KEY UPDATE OF e", p)
        if row is None:
            raise not_found("That event")
        if _profiles(conn, event_id) != before:
            raise conflict("Somebody changed who is in this event a moment ago. Open it again, then repeat this.")
        if not _may_write(conn, user, event_id):
            raise Refused(403, "You can read this event but not change it. Ask the owner of one of its profiles for write access.")
    return row


def _profiles(conn: Conn, event_id) -> list:
    return [r["profile_id"] for r in all_rows(conn, """SELECT DISTINCT profile_id FROM event_participant
                                                        WHERE event_id = %s AND profile_id IS NOT NULL ORDER BY 1""", (event_id,))]


def detail(conn: Conn, user: User, event_id, *, record: bool = True) -> dict:
    row = open_event(conn, user, event_id)
    evidence = all_rows(conn, f"""SELECT i.*, u.name AS created_by_name FROM event_item x JOIN item i ON i.id = x.item_id
                                    JOIN app_user u ON u.id = i.created_by JOIN profile p ON p.id = i.profile_id
                                   WHERE x.event_id = %(id)s AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}
                                   ORDER BY i.created_at""", access.params(user, id=event_id))
    out = {**_shape(conn, user, [row])[0], "evidence": views.item_cards(conn, evidence, user), "rationale": row["rationale"],
           "reliability": row["reliability"], "credibility": row["credibility"], "can_write": _may_write(conn, user, event_id)}
    top = _ceilings(conn, [row["id"]])[row["id"]]
    out |= {"cap": top.cap, "cap_reasons": top.reasons, "to_raise": top.to_raise}
    if record:
        ledger.record(conn, user, "EVENT_OPENED", "event", event_id)
    return out


# -- writing --------------------------------------------------------------------------------------------------

def _record(conn: Conn, actor, action: str, event_id, **more) -> None:
    """One row for each profile it concerns, so each has it in its history."""
    for profile_id in _profiles(conn, event_id) or [None]:
        ledger.record(conn, actor, action, "event", event_id, profile_id, **more)


def _participants(conn: Conn, user: User, raw: list[dict], changed_from=frozenset()) -> tuple[list[dict], str]:
    """The rows to store, and the strictest label among their profiles. Adding or removing a profile changes its page, so
    it needs write access to it."""
    wanted = {str(r["profile_id"]) for r in raw if r.get("profile_id")}
    if len(wanted) != sum(bool(r.get("profile_id")) for r in raw):
        raise invalid("A profile can take part once. Put both parts in one entry.")
    opened = {i: access.open_profile(conn, user, i, write=i in wanted ^ changed_from) for i in sorted(wanted | changed_from)}
    out = []
    for r in raw:
        p = opened[str(r["profile_id"])] if r.get("profile_id") else None
        name = (r.get("name") or "").strip() or (p["display_name"] if p else "")
        if not name:
            raise invalid("Name each participant, or choose a profile.")
        out.append({"profile_id": p["id"] if p else None, "name": name, "part": r.get("part") or ""})
    return out, access.strictest("CLEAR", *(opened[i]["classification"] for i in wanted))


def _items(conn: Conn, user: User, ids) -> str:
    """Checks that the reader may open each, and gives their strictest label."""
    ids = list(set(ids))
    if not ids:
        return "CLEAR"
    rows = all_rows(conn, f"""SELECT i.classification FROM item i JOIN profile p ON p.id = i.profile_id
                               WHERE i.id = ANY(%(ids)s) AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}""",
                    access.params(user, ids=ids))
    if len(rows) != len(ids):
        raise not_found("One of those items")
    return access.strictest(*(r["classification"] for r in rows))


def _dates(starts_on, ends_on) -> None:
    if ends_on and ends_on < starts_on:
        raise invalid("It ends before it starts. Check the two dates.")


def _times(e: dict) -> dict:
    """The three columns of a time of day, checked together. A time is local to where it was read, so it needs its distance from
    UTC, and only an event known to the day has one. Without a start time there is neither an end time nor an offset."""
    start, end, offset = e.get("starts_time"), e.get("ends_time"), e.get("utc_offset")
    if start is None:
        if end is not None:
            raise invalid("An end time needs a start time.")
        return {"starts_time": None, "ends_time": None, "utc_offset": None}
    if e.get("precision", "DAY") != "DAY":
        raise invalid("A time of day belongs to an event that is known to the day. Set the precision to Day, or leave the time out.")
    if offset is None:
        raise invalid("Say which clock the time was read on: its offset from UTC, such as +02:00, or 0 when the time is in UTC.")
    if end is not None and (e.get("ends_on") or e["starts_on"]) == e["starts_on"] and end < start:
        raise invalid("It ends before it starts. Check the two times.")
    return {"starts_time": start, "ends_time": end, "utc_offset": offset}


def _add_participants(conn: Conn, event_id, rows: list[dict]) -> None:
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO event_participant (event_id, profile_id, name, part) VALUES (%s, %s, %s, %s)",
                        [(event_id, r["profile_id"], r["name"], r["part"]) for r in rows])
    for i in sorted({r["profile_id"] for r in rows if r["profile_id"]}):
        access.touched(conn, i)


def _add_items(conn: Conn, event_id, ids) -> None:
    conn.execute("INSERT INTO event_item (event_id, item_id) SELECT %s, unnest(%s::uuid[]) ON CONFLICT DO NOTHING", (event_id, list(ids)))


def create(conn: Conn, user: User, *, title: str, kind: str, starts_on: dt.date, ends_on: dt.date | None = None, precision: str = "DAY",
           summary: str = "", location: str = "", classification: str = "AMBER", participants: list[dict] = (), item_ids: list = (),
           starts_time: dt.time | None = None, ends_time: dt.time | None = None, utc_offset: int | None = None) -> dict:
    access.need_writer(user)
    access.need_clearance(user, classification)
    _dates(starts_on, ends_on)
    clock = _times({"starts_on": starts_on, "ends_on": ends_on, "precision": precision, "starts_time": starts_time, "ends_time": ends_time,
                    "utc_offset": utc_offset})
    people, label = _participants(conn, user, participants)
    label = access.strictest(classification, label, _items(conn, user, item_ids))
    event_id = value(conn, """INSERT INTO event (title, kind, starts_on, ends_on, precision, summary, location, classification, created_by,
                                                 starts_time, ends_time, utc_offset)
                              VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                     (title, kind, starts_on, ends_on, precision, summary, location, label, user.id, *clock.values()))
    _add_participants(conn, event_id, people)
    _add_items(conn, event_id, item_ids)
    _record(conn, user, "EVENT_ADDED", event_id, kind=kind, items=[str(i) for i in item_ids])
    return detail(conn, user, event_id, record=False)


def change(conn: Conn, user: User, event_id, fields: dict) -> dict:
    """`fields` holds only what was sent. A change to what the event says clears its grade, as rewording a claim does."""
    old = open_event(conn, user, event_id, write=True, item_ids=fields.get("item_ids") or (),
                     profile_ids=[r["profile_id"] for r in fields.get("participants") or () if r.get("profile_id")])
    fields = dict(fields)
    people, item_ids = fields.pop("participants", None), fields.pop("item_ids", None)
    if any(fields.get(k, "") is None for k in fields if k not in ("ends_on", "starts_time", "ends_time", "utc_offset")):
        raise invalid("Only the end date and the times of day can be left empty.")
    _dates(fields.get("starts_on", old["starts_on"]), fields.get("ends_on", old["ends_on"]))
    if "starts_time" in fields and fields["starts_time"] is None:       # taking the time of day away takes its end and its offset with it
        fields |= {"ends_time": None, "utc_offset": None}
    if {"starts_time", "ends_time", "utc_offset", "precision", "starts_on", "ends_on"} & set(fields):
        fields |= _times({k: fields.get(k, old[k]) for k in ("starts_on", "ends_on", "precision", "starts_time", "ends_time", "utc_offset")})
    label = fields.get("classification", old["classification"])
    access.need_clearance(user, label)
    changed = {k for k in _MEANING if k in fields and fields[k] != old[k]}
    if people is not None:
        # Somebody who cannot see a participant cannot remove them either: those rows stay.
        seen = {str(r["profile_id"]) for r in all_rows(conn, f"""SELECT ep.profile_id FROM event_participant ep JOIN profile p
                      ON p.id = ep.profile_id WHERE ep.event_id = %(id)s AND {access.VISIBLE}""", access.params(user, id=event_id))}
        before = {(str(r["profile_id"] or ""), r["name"], r["part"]) for r in all_rows(
            conn, "SELECT profile_id, name, part FROM event_participant WHERE event_id = %s AND (profile_id IS NULL OR profile_id = ANY(%s::uuid[]))",
            (event_id, list(seen)))}
        people, _ = _participants(conn, user, people, frozenset(seen))
        if before == {(str(r["profile_id"] or ""), r["name"], r["part"]) for r in people}:
            people = None
        else:
            changed.add("participants")
            had = {str(i) for i in _profiles(conn, event_id)}
            if had and had <= seen and not any(r["profile_id"] for r in people):
                raise conflict(_ONE)
    if changed:         # before anything below turns a finished profile into work in progress
        claims.supersede(conn, user, event_ids=[event_id], why="an event was changed")
    if people is not None:
        conn.execute("DELETE FROM event_participant WHERE event_id = %s AND (profile_id IS NULL OR profile_id = ANY(%s::uuid[]))",
                     (event_id, list(seen)))
        _add_participants(conn, event_id, people)
        for i in sorted(seen - {str(r["profile_id"]) for r in people}):
            access.touched(conn, i)
            ledger.record(conn, user, "EVENT_LEFT_PROFILE", "event", event_id, i)
        if one(conn, f"SELECT 1 FROM event e WHERE e.id = %(id)s AND {VISIBLE}", access.params(user, id=event_id)) is None:
            raise conflict(_ONE)
    if item_ids is not None:
        _items(conn, user, item_ids)
        if all_rows(conn, f"""DELETE FROM event_item x USING item i JOIN profile p ON p.id = i.profile_id
                               WHERE x.event_id = %(id)s AND i.id = x.item_id AND i.id <> ALL(%(keep)s::uuid[])
                                 AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE} RETURNING x.item_id""",
                    access.params(user, id=event_id, keep=list(item_ids))) and not changed:
            claims.supersede(conn, user, event_ids=[event_id], why="an event was changed")
        _add_items(conn, event_id, item_ids)
    # Never below what it is made of, the parts this person cannot see included.
    floor = value(conn, """SELECT max(c) FROM (SELECT p.classification AS c FROM event_participant ep JOIN profile p ON p.id = ep.profile_id
                                                WHERE ep.event_id = %(id)s
                           UNION ALL SELECT i.classification FROM event_item ei JOIN item i ON i.id = ei.item_id WHERE ei.event_id = %(id)s) x""",
                  {"id": event_id})
    columns = {k: v for k, v in fields.items() if k in _MEANING} | {"classification": access.strictest(label, floor or "CLEAR")}
    if TLP.index(columns["classification"]) > TLP.index(old["classification"]):
        claims.supersede(conn, user, event_ids=[event_id], why="an event was given a stricter label")
    conn.execute(f"UPDATE event SET {', '.join(f'{k} = %({k})s' for k in columns)}, updated_at = now() WHERE id = %(id)s",
                 columns | {"id": event_id})
    if changed and old["confidence"]:
        _ungrade(conn, user, event_id, "it was changed")
    elif item_ids is not None:
        _hold(conn, user, [event_id])
    told = [k for k in columns if columns[k] != old[k]]
    _record(conn, user, "EVENT_CHANGED", event_id, fields=sorted(changed | set(told) | ({"items"} if item_ids is not None else set())),
            was={k: old[k] for k in told}, now={k: columns[k] for k in told},
            then={"classification": access.strictest(old["classification"], columns["classification"]), "closed": False})
    return detail(conn, user, event_id, record=False)


def _ceilings(conn: Conn, event_ids: list) -> dict:
    """{id: claims.Ceiling}. What happened is held to the same sources and seals as what is said."""
    items: dict = {i: [] for i in event_ids}
    for r in all_rows(conn, """SELECT x.event_id, 'SUPPORTS' AS role, i.state, i.origin, i.origin_group FROM event_item x
                                 JOIN item i ON i.id = x.item_id WHERE x.event_id = ANY(%s)""", (list(event_ids),)):
        items[r["event_id"]].append(r)
    caps = policy.current(conn)["content"]["caps"]
    return {i: claims.ceiling({"section": "ACTIVITY", "basis": None, "stance": None}, found, caps) for i, found in items.items()}


def grade(conn: Conn, user: User, event_id, *, confidence: str, reliability: str, credibility: str, rationale: str) -> dict:
    old = open_event(conn, user, event_id, write=True)
    if not rationale.strip():
        raise invalid("Say in a sentence why you give it this grade.")
    top = _ceilings(conn, [old["id"]])[old["id"]]
    if top.cap is None:
        raise conflict("It cannot be graded yet.", ["Nothing accepted as evidence supports it. Add an item that is linked or sealed."])
    if claims.ORDER[confidence] > claims.ORDER[top.cap]:
        raise conflict(f"The evidence allows {top.cap.lower()} confidence at most.", top.reasons + top.to_raise)
    conn.execute("""UPDATE event SET confidence = %s, reliability = %s, credibility = %s, rationale = %s, updated_at = now() WHERE id = %s""",
                 (confidence, reliability, credibility, rationale.strip(), event_id))
    _record(conn, user, "EVENT_GRADED", event_id, confidence=confidence, grade=reliability + credibility, rationale=rationale.strip(),
            was={"confidence": old["confidence"], "grade": (old["reliability"] or "") + (old["credibility"] or ""),
                 "rationale": old["rationale"]} if old["confidence"] or old["rationale"] else None)
    claims.supersede_above(conn, user, confidence, event_id=event_id)
    return detail(conn, user, event_id, record=False)


def remove(conn: Conn, user: User, event_id) -> None:
    open_event(conn, user, event_id, write=True)
    conn.execute("UPDATE event SET removed_at = now(), updated_at = now() WHERE id = %s", (event_id,))
    _record(conn, user, "EVENT_REMOVED", event_id)
    claims.supersede(conn, user, event_ids=[event_id], why="an event was removed")


def recheck(conn: Conn, actor, item_ids: list) -> list[str]:
    """Hold each graded event on these items to what still supports it. Call it in the transaction that changed the
    items. Returns the titles of those that dropped."""
    return _hold(conn, actor, [r["event_id"] for r in all_rows(
        conn, "SELECT DISTINCT event_id FROM event_item WHERE item_id = ANY(%s) ORDER BY event_id", (list(item_ids),))])


def recheck_all(conn: Conn, actor, why: str) -> None:
    _hold(conn, actor, [r["id"] for r in all_rows(conn, "SELECT id FROM event WHERE confidence IS NOT NULL AND removed_at IS NULL ORDER BY id")], why)


def _hold(conn: Conn, actor, event_ids: list, why: str = "its support changed") -> list[str]:
    event_ids = list(event_ids)
    if not event_ids:
        return []
    claims.lock_reach(conn, event_ids=event_ids)
    rows = all_rows(conn, "SELECT id, title, confidence FROM event WHERE id = ANY(%s) AND confidence IS NOT NULL AND removed_at IS NULL ORDER BY id",
                    (event_ids,))
    caps, dropped = _ceilings(conn, [r["id"] for r in rows]), []
    for r in rows:
        cap = caps[r["id"]].cap
        if cap and claims.ORDER[r["confidence"]] <= claims.ORDER[cap]:
            continue
        if cap:
            conn.execute("UPDATE event SET confidence = %s, updated_at = now() WHERE id = %s", (cap, r["id"]))
            _tell(conn, r["id"], "EVENT_LOWERED", f"An event on this profile dropped from {r['confidence'].lower()} to {cap.lower()} because "
                  f"{why}. Look at it again.")
            _record(conn, actor, "EVENT_LOWERED", r["id"], was=r["confidence"], now=cap, reason=why)
        else:
            _ungrade(conn, actor, r["id"], "the evidence under it was taken away")
        dropped.append(r)
    claims.supersede(conn, actor, event_ids=[r["id"] for r in dropped], why=f"an event dropped because {why}")
    return [r["title"] for r in dropped]


def _ungrade(conn: Conn, actor, event_id, why: str) -> None:
    was = value(conn, "SELECT confidence FROM event WHERE id = %s", (event_id,))
    conn.execute("UPDATE event SET confidence = NULL, reliability = NULL, credibility = NULL, updated_at = now() WHERE id = %s", (event_id,))
    _tell(conn, event_id, "EVENT_UNGRADED", f"An event on this profile lost its grade because {why}. Look at it again and grade it.")
    _record(conn, actor, "EVENT_UNGRADED", event_id, was=was, reason=why)


def _tell(conn: Conn, event_id, kind: str, message: str) -> None:
    """No title: the owner of a profile may not be cleared for the event."""
    for profile_id in _profiles(conn, event_id):
        alerts.tell_owner(conn, profile_id, kind, message, str(event_id))
