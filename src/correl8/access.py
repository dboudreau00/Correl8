"""Who may open what. Every read and write of a profile passes through here."""
from __future__ import annotations

import re

from correl8.accounts import TLP, User
from correl8.db import Conn, one, value
from correl8.errors import Refused, conflict, not_found

RESTRICTED = ("BEHAVIOUR", "IDEOLOGY", "IDENTITY")

#: Rows of `profile p` this user may see. Somebody who may not is never told the profile exists.
_OPEN = """(p.classification <= %(clearance)s::tlp AND (p.visibility = 'TEAM' OR p.owner_id = %(uid)s
              OR EXISTS (SELECT 1 FROM profile_access pa WHERE pa.profile_id = p.id AND pa.user_id = %(uid)s)))"""
#: One that was merged is as closed as the one it became, and as what that became: theirs are the only label and access list that can still be changed.
_BECAME = re.sub(r"\bp\.", "became.", _OPEN)
VISIBLE = f"""({_OPEN} AND (p.merged_into_id IS NULL OR NOT EXISTS (
              WITH RECURSIVE up(id) AS (SELECT p.merged_into_id UNION SELECT q.merged_into_id FROM profile q JOIN up ON q.id = up.id WHERE q.merged_into_id IS NOT NULL)
              SELECT 1 FROM up JOIN profile became ON became.id = up.id WHERE NOT {_BECAME})))"""


def under(condition: str, old: str, new: str) -> str:
    """One of these conditions for a table that goes by another name."""
    return re.sub(rf"\b{old}\.", f"{new}.", condition)


#: Rows of `account a` this user may see, given that they may open its profile. An identifier is known only to those who
#: may open the item it was read from.
ACCOUNT_SEEN = f"""(a.item_id IS NULL OR EXISTS (SELECT 1 FROM item ai JOIN profile ap ON ap.id = ai.profile_id
              WHERE ai.id = a.item_id AND ai.classification <= %(clearance)s::tlp AND {under(VISIBLE, "p", "ap")}))"""


def params(user: User, **more) -> dict:
    return {"clearance": user.clearance, "uid": user.id, "sections": sorted(user.sections), **more}


def lock(conn: Conn, *ids) -> None:
    """Hold several profiles until the transaction ends. Always in this order, and before the first ledger row, so that
    two people never wait for each other. What was read before this has to be read again."""
    conn.execute("SELECT id FROM profile WHERE id = ANY(%s::uuid[]) ORDER BY id FOR NO KEY UPDATE", ([str(i) for i in ids if i],))


def open_profile(conn: Conn, user: User, profile_id, *, write: bool = False, hold: bool = False) -> dict:
    """The profile, if this person may open it. `write` asks for more and locks it. `hold` only locks it."""
    if write or hold:       # first, so that the row and who may open it are read as they are once the lock is ours
        lock(conn, profile_id)
    row = one(conn, f"SELECT p.* FROM profile p WHERE p.id = %(id)s AND {VISIBLE}",
              params(user, id=profile_id))
    if row is None:
        raise not_found("That profile")
    if write:
        need_writer(user)
        if row["merged_into_id"]:
            raise conflict("This profile was merged into another one. Work on that one, or undo the merge.")
        if row["visibility"] == "RESTRICTED" and row["owner_id"] != user.id and not value(
                conn, "SELECT can_write FROM profile_access WHERE profile_id = %s AND user_id = %s", (profile_id, user.id)):
            raise Refused(403, "You can read this profile but not change it. Ask its owner for write access.")
    return row


def need_writer(user: User) -> None:
    if not user.can_write:
        raise Refused(403, "Your account can read but not change anything.")


def need_admin(user: User) -> None:
    if not user.is_admin:
        raise Refused(403, "Only an administrator can do that.")


def need_master(user: User) -> None:
    if not user.master:
        raise Refused(403, "Only a master administrator can do that. Ask the person who answers for this installation.")


def need_auditor(user: User) -> None:
    if not user.is_auditor:
        raise Refused(403, "Only an administrator or a reviewer can read the whole ledger.")


def need_fresh(user: User) -> None:
    if not user.fresh:
        raise Refused(403, "Enter a new authenticator code to continue.", code="confirm")


def need_section(user: User, section: str) -> None:
    if section in RESTRICTED and section not in user.sections:
        raise Refused(403, f"The {section.lower()} section is restricted, and your account is not cleared for it.")


def need_clearance(user: User, classification: str) -> None:
    if classification not in TLP:
        raise Refused(400, "That is not a TLP label.")
    if TLP.index(classification) > TLP.index(user.clearance):
        raise Refused(403, f"You cannot label something {classification}: you would not be able to open it yourself.")


def strictest(*labels: str) -> str:
    return max(labels, key=TLP.index)


def touched(conn: Conn, profile_id) -> None:
    """The live page moved on. A completed version stays as it was; the page itself is work in progress again."""
    conn.execute("""UPDATE profile SET updated_at = now(),
                           work_state = CASE WHEN work_state IN ('DRAFT', 'COMPLETE') THEN 'WORKING' ELSE work_state END
                     WHERE id = %s""", (profile_id,))
