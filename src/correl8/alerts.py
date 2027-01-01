"""Messages to the people a change concerns. A message names nothing its reader may not open, and since that can change
after it was written, one about a shared identifier or a look-alike picture is put into words again each time it is read."""
from __future__ import annotations

import logging
import uuid

from correl8 import access, branding, views
from correl8.accounts import TLP, User
from correl8.db import Conn, all_rows, one, value
from correl8.vocab import LABELS


def tell_owner(conn: Conn, profile_id, kind: str, message: str, dedupe: str = "", *, item_id=None) -> None:
    """`item_id` is the item it is about, for whoever may open it when the alert is read."""
    conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe, item_id)
                    SELECT owner_id, id, %(k)s, %(m)s, %(d)s, %(i)s FROM profile WHERE id = %(p)s
                    ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""",
                 {"k": kind, "m": message, "d": f"{kind}:{profile_id}:{dedupe or message}", "i": item_id, "p": profile_id})


def _waits(conn: Conn, kind: str, profile_id, ending: str) -> bool:
    """Whether the owner of this profile has such an alert unread. Somebody who owns both profiles hears of a pair once."""
    return value(conn, """SELECT 1 FROM alert a JOIN profile p ON p.id = a.profile_id AND p.owner_id = a.user_id
                           WHERE a.profile_id = %s AND a.kind = %s AND a.read_at IS NULL AND right(a.dedupe, length(%s)) = %s LIMIT 1""",
                 (profile_id, kind, ending, ending)) is not None


log = logging.getLogger("correl8.alerts")


def tell_admins(conn: Conn, kind: str, message: str, profile_id=None) -> None:
    """Every active administrator, the master among them. The service log gets the kind and nothing of the message, which can
    name people: a site that forwards its logs hears that there is something to read, and reads it in the portal."""
    log.warning("alert for the administrators: %s", kind)
    conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe)
                    SELECT id, %(p)s, %(k)s, %(m)s, %(d)s FROM app_user WHERE role = 'ADMIN' AND is_active
                    ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""",
                 {"p": profile_id, "k": kind, "m": message, "d": f"{kind}:{message}"})


#: An account `a` that reader may not know of: it was read from material above their clearance, or on another closed page.
_HIDDEN = f"""EXISTS (SELECT 1 FROM item ai JOIN profile ap ON ap.id = ai.profile_id WHERE ai.id = a.item_id AND (
                ai.classification > %(clearance)s::tlp OR (ai.profile_id <> a.profile_id AND NOT {access.under(access.VISIBLE, "p", "ap")})))"""
_ELSEWHERE = "another profile you cannot open also has it. Ask an administrator who owns it."


def shared_identifier(conn: Conn, profile_id, type_: str, norm: str, label: str, classification: str = "CLEAR", *,
                      item_id=None, imported: bool = False) -> list[dict]:
    """Other profiles holding the same strong identifier. Both owners hear of it, but an owner who may not open the
    other profile is told only that there is one, and one who owns both hears of the pair once. `classification` is the
    label of what the identifier was just read from: an owner not cleared for that, or for where the other profile has it
    from, hears nothing. `item_id` is that item, and `imported` says it was pasted to start an import."""
    others = all_rows(conn, """SELECT p.id, p.kind, p.display_name, p.owner_id, p.classification, p.visibility
                                 FROM account a JOIN profile p ON p.id = a.profile_id
                                WHERE a.type = %s AND a.norm = %s AND a.profile_id <> %s AND a.strong
                                  AND p.merged_into_id IS NULL ORDER BY p.id""", (type_, norm, profile_id))
    if not others:
        return []
    me = one(conn, """SELECT p.id, p.kind, p.display_name, p.owner_id, EXISTS (SELECT 1 FROM account a WHERE a.profile_id = p.id AND a.type = %s
                                AND a.norm = %s AND a.held_by = 'ACTOR') AS holds FROM profile p WHERE p.id = %s""", (type_, norm, profile_id))
    for other in others:
        if _from_its_own_map(conn, me, other, type_, norm, item_id, imported):
            continue
        both = me["owner_id"] == other["owner_id"]
        if both and _waits(conn, "SHARED_IDENTIFIER", other["id"], f":{type_}:{norm}:{me['id']}"):
            continue
        for reader, seen in ((me, other),) if both else ((me, other), (other, me)):
            p = {"type": type_, "norm": norm, "label": classification, "here": reader["id"], "there": seen["id"]} | one(
                conn, "SELECT id AS uid, clearance FROM app_user WHERE id = %s", (reader["owner_id"],))
            may = one(conn, f"""SELECT %(label)s::tlp <= %(clearance)s::tlp AND NOT EXISTS (
                                         SELECT 1 FROM account a WHERE a.type = %(type)s AND a.norm = %(norm)s
                                            AND a.profile_id IN (%(here)s, %(there)s) AND {_HIDDEN}) AS hear,
                                       {access.VISIBLE} AS name FROM profile p WHERE p.id = %(there)s""", p)
            if may["hear"]:
                tell_owner(conn, reader["id"], "SHARED_IDENTIFIER",
                           _both_hold(label, seen["display_name"] if may["name"] else None) if me["holds"] or not may["name"] else
                           f"{label}, held by {other['display_name']}, is mentioned in evidence on {me['display_name']}.",
                           f"{type_}:{norm}:{seen['id']}", item_id=item_id)
    return others


def _from_its_own_map(conn: Conn, a: dict, b: dict, type_: str, norm: str, item_id, imported: bool) -> bool:
    """Whether this only says that a group's own map names one of its people. The review of that map shows it already."""
    if a["kind"] == b["kind"]:
        return False
    group = next(p["id"] for p in (a, b) if p["kind"] == "GROUP")
    return imported and group == a["id"] or value(conn, """
        SELECT 1 FROM import_batch m WHERE m.profile_id = %(g)s AND (m.item_id = %(i)s OR EXISTS (
            SELECT 1 FROM account a WHERE a.item_id = m.item_id AND a.profile_id IN (%(g)s, %(a)s, %(b)s) AND a.type = %(t)s AND a.norm = %(n)s)) LIMIT 1""",
        {"g": group, "i": item_id, "a": a["id"], "b": b["id"], "t": type_, "n": norm}) is not None


def _both_hold(identifier: str, name: str | None) -> str:
    return f"{identifier} is a strong identifier, and " + (f"{name} also has it. Compare the two." if name else _ELSEWHERE)


def _said(message: str, other: dict | None = None, item_id=None) -> dict:
    return {"message": message, "other": other, "item_id": item_id}


def shared_words(conn: Conn, user: User, row: dict) -> dict:
    """{message, other, item_id}: what a SHARED_IDENTIFIER alert may say to this reader today, who may open its profile. Its
    dedupe key holds the identifier and the other profile."""
    type_, _, rest = row["dedupe"].removeprefix(f"SHARED_IDENTIFIER:{row['profile_id']}:").partition(":")
    norm, _, other_id = rest.rpartition(":")
    try:
        ends = views.refs(conn, user, [row["profile_id"], uuid.UUID(other_id)])
        other = ends.get(uuid.UUID(other_id))
    except ValueError:
        ends, other = views.refs(conn, user, [row["profile_id"]]), None
    home = ends[row["profile_id"]]

    def held(profile_id) -> str | None:
        return value(conn, f"""SELECT a.value FROM account a WHERE a.profile_id = %(id)s AND a.type = %(type)s AND a.norm = %(norm)s
                                  AND a.held_by = 'ACTOR' AND {access.ACCOUNT_SEEN}""", access.params(user, id=profile_id, type=type_, norm=norm))

    def mentioned(profile_id) -> dict | None:
        """An item of that profile with it in, the one the alert was made for where there is a choice."""
        return one(conn, """SELECT i.id, i.title, f.value FROM item_identifier f JOIN item i ON i.id = f.item_id
                             WHERE i.profile_id = %(id)s AND f.type = %(type)s AND f.norm = %(norm)s AND i.purged_at IS NULL
                               AND i.classification <= %(clearance)s::tlp
                             ORDER BY i.id IS NOT DISTINCT FROM %(first)s::uuid DESC, i.created_at DESC, i.id LIMIT 1""",
                   access.params(user, id=profile_id, type=type_, norm=norm, first=row["item_id"]))

    mine, theirs = held(home["id"]), other and held(other["id"])
    here, there = None if mine else mentioned(home["id"]), mentioned(other["id"]) if other and not theirs else None
    if other and mine and theirs:
        return _said(_both_hold(f"{views.type_label(type_)} {mine[:80]}", other["display_name"]), other)
    if other and (theirs and here or mine and there):
        item, holder, page = (here, other, home) if here else (there, home, other)
        return _said(f"{item['value'][:80]}, held by {holder['display_name']}, is mentioned in “{item['title'][:80]}” on {page['display_name']}.",
                     other, item["id"])
    if not other and (mine or here):
        return _said(_both_hold(f"{views.type_label(type_)} {(mine or here['value'])[:80]}", None), None, here and here["id"])
    if other and value(conn, """SELECT count(DISTINCT x.profile_id) FROM (
                 SELECT profile_id FROM account WHERE type = %(type)s AND norm = %(norm)s AND held_by = 'ACTOR'
                 UNION ALL SELECT i.profile_id FROM item_identifier f JOIN item i ON i.id = f.item_id
                            WHERE f.type = %(type)s AND f.norm = %(norm)s AND i.purged_at IS NULL) x WHERE x.profile_id IN (%(a)s, %(b)s)""",
                       {"type": type_, "norm": norm, "a": home["id"], "b": other["id"]}) < 2:
        return _said("An identifier on this profile was found on another one too. One of the two no longer has it.")
    return _said("An identifier on this profile was also found in something you cannot open. Ask an administrator to compare the two.")


def shared_branding(conn: Conn, item_id) -> None:
    """A branding picture is new, or has just been called one. The owners of its profile and of each profile with a picture that
    looks like it hear of it, once while it is unread, as with a shared identifier: an owner who may not open the other profile
    is told only that there is one, and one not cleared for both pictures hears nothing."""
    me = one(conn, f"SELECT i.id, i.profile_id, i.branding, i.title, i.classification FROM item i WHERE i.id = %s AND {branding.COUNTED}", (item_id,))
    if me is None or me["branding"] is None:
        return
    heard = set()                # one picture of theirs is enough to tell them by, the closest
    for other in branding.elsewhere(conn, item_id):
        sides = ((me, other, f"{item_id}:{other['profile_id']}"), (other, me, f"{other['id']}:{me['profile_id']}"))
        if value(conn, "SELECT count(DISTINCT owner_id) FROM profile WHERE id IN (%s, %s)", (me["profile_id"], other["profile_id"])) == 1:
            if _waits(conn, "SHARED_BRANDING", other["profile_id"], f":{me['profile_id']}"):
                continue
            sides = sides[:1]
        for mine, theirs, dedupe in sides:
            if (mine["profile_id"], theirs["profile_id"]) in heard:
                continue
            may = one(conn, f"""SELECT greatest(%(mine)s::tlp, %(theirs)s::tlp) <= u.clearance AS hear,
                                       (SELECT p.display_name FROM profile p WHERE p.id = %(there)s AND {_OWNER_SEES}) AS name
                                  FROM profile h JOIN app_user u ON u.id = h.owner_id WHERE h.id = %(here)s""",
                      {"mine": mine["classification"], "theirs": theirs["classification"], "here": mine["profile_id"], "there": theirs["profile_id"]})
            if may["hear"]:
                tell_owner(conn, mine["profile_id"], "SHARED_BRANDING", _looks_like(mine, may["name"]), dedupe, item_id=mine["id"])
                heard.add((mine["profile_id"], theirs["profile_id"]))


#: `access.VISIBLE` for the owner `u` of another profile, whoever is asking.
_OWNER_SEES = access.VISIBLE.replace("%(clearance)s::tlp", "u.clearance").replace("%(uid)s", "u.id")


def _looks_like(picture: dict, name: str | None) -> str:
    what = LABELS["branding"].get(picture["branding"], "Picture")
    return f"{what} “{picture['title'][:80]}” looks like a picture on " + (
        f"{name}. Compare the two." if name else "another profile you cannot open. Ask an administrator who owns it.")


def branding_words(conn: Conn, user: User, row: dict) -> dict:
    """{message, other, item_id}: what a SHARED_BRANDING alert may say to this reader today. Its dedupe key holds the picture here and the other profile."""
    try:
        item_id, other_id = map(uuid.UUID, row["dedupe"].removeprefix(f"SHARED_BRANDING:{row['profile_id']}:").split(":"))
    except ValueError:
        item_id = other_id = None
    here = one(conn, f"""SELECT i.title, i.branding FROM item i JOIN profile p ON p.id = i.profile_id
                          WHERE i.id = %(id)s AND i.classification <= %(clearance)s::tlp AND {branding.COUNTED} AND {access.VISIBLE}""",
               access.params(user, id=item_id))
    if here is None or not any(TLP.index(r["classification"]) <= TLP.index(user.clearance) for r in branding.elsewhere(conn, item_id, other_id)):
        return _said("A picture on this profile looked like one on another profile, and one of the two cannot be opened now. Ask an "
                     "administrator to compare them.")
    other = views.refs(conn, user, [other_id]).get(other_id)
    return _said(_looks_like(here, other["display_name"] if other else None), other, item_id)


def items_open(conn: Conn, user: User, ids) -> set:
    """Which of these items this reader may open now."""
    return {r["id"] for r in all_rows(conn, f"""SELECT i.id FROM item i JOIN profile p ON p.id = i.profile_id
                                                 WHERE i.id = ANY(%(ids)s::uuid[]) AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}""",
                                      access.params(user, ids=[i for i in ids if i]))}
