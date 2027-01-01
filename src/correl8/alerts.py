"""Messages to the people a change concerns. A message names nothing its reader may not open, and since that can change
after it was written, one about a shared identifier is put into words again each time it is read."""
from __future__ import annotations

import uuid

from correl8 import access, views
from correl8.accounts import User
from correl8.db import Conn, all_rows, one, value


def tell_owner(conn: Conn, profile_id, kind: str, message: str, dedupe: str = "") -> None:
    conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe)
                    SELECT owner_id, id, %(k)s, %(m)s, %(d)s FROM profile WHERE id = %(p)s
                    ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""",
                 {"k": kind, "m": message, "d": f"{kind}:{profile_id}:{dedupe or message}", "p": profile_id})


def tell_admins(conn: Conn, kind: str, message: str, profile_id=None) -> None:
    conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe)
                    SELECT id, %(p)s, %(k)s, %(m)s, %(d)s FROM app_user WHERE role = 'ADMIN' AND is_active
                    ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""",
                 {"p": profile_id, "k": kind, "m": message, "d": f"{kind}:{message}"})


#: An account `a` that reader may not know of: it was read from material above their clearance, or on another closed page.
_HIDDEN = f"""EXISTS (SELECT 1 FROM item ai JOIN profile ap ON ap.id = ai.profile_id WHERE ai.id = a.item_id AND (
                ai.classification > %(clearance)s::tlp OR (ai.profile_id <> a.profile_id AND NOT {access.under(access.VISIBLE, "p", "ap")})))"""
_ELSEWHERE = "another profile you cannot open also has it. Ask an administrator who owns it."


def shared_identifier(conn: Conn, profile_id, type_: str, norm: str, label: str, classification: str = "CLEAR") -> list[dict]:
    """Other profiles holding the same strong identifier. Both owners hear of it, but an owner who may not open the
    other profile is told only that there is one. `classification` is the label of what the identifier was just read
    from: an owner not cleared for that, or for where the other profile has it from, hears nothing."""
    others = all_rows(conn, """SELECT p.id, p.display_name, p.owner_id, p.classification, p.visibility
                                 FROM account a JOIN profile p ON p.id = a.profile_id
                                WHERE a.type = %s AND a.norm = %s AND a.profile_id <> %s AND a.strong
                                  AND p.merged_into_id IS NULL ORDER BY p.id""", (type_, norm, profile_id))
    if not others:
        return []
    me = one(conn, "SELECT id, display_name, owner_id FROM profile WHERE id = %s", (profile_id,))
    for other in others:
        for reader, seen in ((me, other), (other, me)):
            p = {"type": type_, "norm": norm, "label": classification, "here": reader["id"], "there": seen["id"]} | one(
                conn, "SELECT id AS uid, clearance FROM app_user WHERE id = %s", (reader["owner_id"],))
            may = one(conn, f"""SELECT %(label)s::tlp <= %(clearance)s::tlp AND NOT EXISTS (
                                         SELECT 1 FROM account a WHERE a.type = %(type)s AND a.norm = %(norm)s
                                            AND a.profile_id IN (%(here)s, %(there)s) AND {_HIDDEN}) AS hear,
                                       {access.VISIBLE} AS name FROM profile p WHERE p.id = %(there)s""", p)
            if may["hear"]:
                tell_owner(conn, reader["id"], "SHARED_IDENTIFIER", f"{label} is a strong identifier, and "
                           + (f"{seen['display_name']} also has it. Compare the two." if may["name"] else _ELSEWHERE),
                           f"{type_}:{norm}:{seen['id']}")
    return others


def shared_words(conn: Conn, user: User, row: dict) -> str:
    """What a SHARED_IDENTIFIER alert may say to this reader today. Its dedupe key holds the identifier and the other profile."""
    type_, _, rest = row["dedupe"].removeprefix(f"SHARED_IDENTIFIER:{row['profile_id']}:").partition(":")
    norm, _, other_id = rest.rpartition(":")
    try:
        other = views.refs(conn, user, [uuid.UUID(other_id)])
    except ValueError:
        other = {}

    def held(profile_id) -> str | None:
        """The identifier as this reader may see it there: on the page, or in an item they may open."""
        return value(conn, f"""SELECT a.value FROM account a WHERE a.profile_id = %(id)s AND a.type = %(type)s AND a.norm = %(norm)s
                                  AND {access.ACCOUNT_SEEN}
                               UNION ALL SELECT f.value FROM item_identifier f JOIN item i ON i.id = f.item_id
                                WHERE i.profile_id = %(id)s AND f.type = %(type)s AND f.norm = %(norm)s AND i.purged_at IS NULL
                                  AND i.classification <= %(clearance)s::tlp LIMIT 1""",
                     access.params(user, id=profile_id, type=type_, norm=norm))

    here = held(row["profile_id"])
    if here is None or (other and held(next(iter(other))) is None):
        return "An identifier on this profile was also found in something you cannot open. Ask an administrator to compare the two."
    name = next(iter(other.values()))["display_name"] if other else None
    return f"{views.type_label(type_)} {here[:80]} is a strong identifier, and " + (f"{name} also has it. Compare the two." if name else _ELSEWHERE)
