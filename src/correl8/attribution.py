"""Competing hypotheses about who or what is behind a profile.

Ranked by how little speaks against each, not by how much speaks for it: evidence that fits every explanation tells them
apart no better than none. One that names a real person is shown only to people cleared for that section.
"""
from __future__ import annotations

from correl8 import access, claims, ledger
from correl8.accounts import User
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.vocab import LABELS

#: What can speak for or against one. Our own exports cannot, here as under a claim.
_JUDGED = "i.state IN ('LINKED', 'SEALED') AND i.purged_at IS NULL AND i.origin <> 'CORREL8_EXPORT'"


def hypotheses(conn: Conn, user: User, profile_id) -> list[dict]:
    p = access.open_profile(conn, user, profile_id)
    rows = all_rows(conn, """SELECT * FROM hypothesis WHERE profile_id = %s AND removed_at IS NULL AND (NOT names_person OR %s)
                              ORDER BY created_at""", (p["id"], "IDENTITY" in user.sections))
    if not rows:
        return []
    readable = {i["id"] for i in all_rows(conn, f"SELECT i.id FROM item i WHERE i.profile_id = %s AND {_JUDGED} AND i.classification <= %s::tlp",
                                          (p["id"], user.clearance))}
    by: dict = {r["id"]: [] for r in rows}
    for s in all_rows(conn, f"""SELECT h.hypothesis_id, h.item_id, h.stance FROM hypothesis_item h JOIN item i ON i.id = h.item_id
                                 WHERE h.hypothesis_id = ANY(%s) AND {_JUDGED}""", (list(by),)):
        by[s["hypothesis_id"]].append(s)
    out = []
    for r in rows:
        stances = {str(s["item_id"]): s["stance"] for s in by[r["id"]] if s["item_id"] in readable}
        out.append({**{k: r[k] for k in ("id", "statement", "names_person", "status", "reason")}, "stances": stances,
                    # Counted whole, so that two readers see the same order.
                    "inconsistent": sum(s["stance"] == "INCONSISTENT" for s in by[r["id"]]), "unanswered": len(readable) - len(stances)})
    return sorted(out, key=lambda h: (h["status"] == "REJECTED", h["inconsistent"], h["unanswered"]))


def _view(conn: Conn, user: User, row: dict) -> dict:
    return next(h for h in hypotheses(conn, user, row["profile_id"]) if h["id"] == row["id"])


def _open(conn: Conn, user: User, hypothesis_id) -> dict:
    def read() -> dict:
        row = one(conn, "SELECT * FROM hypothesis WHERE id = %s AND removed_at IS NULL", (hypothesis_id,))
        if row is None or row["names_person"] and "IDENTITY" not in user.sections:
            raise not_found("That hypothesis")
        return row

    was = read()
    try:
        access.open_profile(conn, user, was["profile_id"])
        # With the profiles whose versions hold any explanation of this one: a change to the leading one changes two.
        claims.lock_reach(conn, profile_ids=[was["profile_id"]], claim_ids=[r["id"] for r in all_rows(
            conn, "SELECT id FROM hypothesis WHERE profile_id = %s", (was["profile_id"],))])
        access.open_profile(conn, user, was["profile_id"], write=True)
    except Refused as exc:
        if exc.status == 404:           # the same words as for one that never was
            raise not_found("That hypothesis") from exc
        raise
    row = read()        # as it is now that the lock is held
    if row["profile_id"] != was["profile_id"]:
        raise conflict("That hypothesis was moved to another profile a moment ago. Open it again, then repeat this.")
    return row


def _end(conn: Conn, user: User, hypothesis_id, why: str, says: list[dict] | None = None) -> None:
    """Reports that give it as it was are marked superseded, as for a claim. Nothing here says which one, or whether it names a person."""
    claims._end(conn, user, [hypothesis_id], why, says=says, said="An explanation in this version changed.")


def _kept(row: dict, text: str):
    """Words for the ledger, or their hash when they name a person."""
    return claims.on_record("IDENTITY" if row["names_person"] else "ATTRIBUTION", text)


def add(conn: Conn, user: User, profile_id, statement: str, names_person: bool = False) -> dict:
    access.open_profile(conn, user, profile_id, write=True)
    if names_person:
        access.need_section(user, "IDENTITY")
    if len(statement.strip()) < 5:
        raise invalid("State the hypothesis in a sentence, so that evidence can count against it.")
    row = one(conn, "INSERT INTO hypothesis (profile_id, statement, names_person, created_by) VALUES (%s, %s, %s, %s) RETURNING *",
              (profile_id, statement.strip(), names_person, user.id))
    ledger.record(conn, user, "HYPOTHESIS_ADDED", "hypothesis", row["id"], profile_id, names_person=names_person, statement=_kept(row, row["statement"]))
    access.touched(conn, profile_id)
    return _view(conn, user, row)


def change(conn: Conn, user: User, hypothesis_id, *, statement: str | None = None, status: str | None = None, reason: str | None = None) -> dict:
    row = _open(conn, user, hypothesis_id)
    statement, status = row["statement"] if statement is None else statement.strip(), status or row["status"]
    reason = row["reason"] if reason is None else reason.strip()
    if len(statement) < 5:
        raise invalid("State the hypothesis in a sentence, so that evidence can count against it.")
    if status not in LABELS["hypothesis_status"]:
        raise invalid("A hypothesis is open, leading or rejected.")
    if status == "REJECTED" and len(reason) < 5:
        raise invalid("Say why it is rejected. Rejected hypotheses are printed in the attribution report with their reasons.")
    if status == "LEADING":
        before = one(conn, "SELECT id, names_person FROM hypothesis WHERE profile_id = %s AND status = 'LEADING' AND removed_at IS NULL AND id <> %s",
                     (row["profile_id"], row["id"]))
        if before and before["names_person"] and "IDENTITY" not in user.sections:
            raise conflict("The leading hypothesis is in the identity section, which is restricted. Ask somebody cleared for it to change it.")
        if before:       # only one leads
            conn.execute("UPDATE hypothesis SET status = 'OPEN' WHERE id = %s", (before["id"],))
            ledger.record(conn, user, "HYPOTHESIS_CHANGED", "hypothesis", before["id"], row["profile_id"], was="LEADING", now="OPEN")
            _end(conn, user, before["id"], "another explanation leads now")
    conn.execute("UPDATE hypothesis SET statement = %s, status = %s, reason = %s WHERE id = %s", (statement, status, reason, row["id"]))
    ledger.record(conn, user, "HYPOTHESIS_CHANGED", "hypothesis", row["id"], row["profile_id"], was=row["status"], now=status,
                  reworded=statement != row["statement"],
                  **{k: {"was": _kept(row, row[k]), "now": _kept(row, new)} for k, new in (("statement", statement), ("reason", reason)) if new != row[k]})
    if (statement, status, reason) != (row["statement"], row["status"], row["reason"]):
        _end(conn, user, row["id"], "an explanation was rejected" if status == "REJECTED" != row["status"] else "an explanation was changed")
    access.touched(conn, row["profile_id"])
    return _view(conn, user, row)


def remove(conn: Conn, user: User, hypothesis_id) -> None:
    row = _open(conn, user, hypothesis_id)
    conn.execute("UPDATE hypothesis SET removed_at = now() WHERE id = %s", (row["id"],))
    ledger.record(conn, user, "HYPOTHESIS_REMOVED", "hypothesis", row["id"], row["profile_id"])
    _end(conn, user, row["id"], "an explanation was removed")
    claims.recheck_profile(conn, user, row["profile_id"], "a competing hypothesis was removed", "IDENTITY")
    access.touched(conn, row["profile_id"])


def weigh(conn: Conn, user: User, hypothesis_id, item_id, stance: str | None) -> dict:
    """How one item bears on it. None takes the answer back."""
    row = _open(conn, user, hypothesis_id)
    item = one(conn, "SELECT state, origin FROM item WHERE id = %s AND profile_id = %s AND classification <= %s::tlp AND purged_at IS NULL",
               (item_id, row["profile_id"], user.clearance))
    if item is None:
        raise not_found("That item")
    was = value(conn, "SELECT stance FROM hypothesis_item WHERE hypothesis_id = %s AND item_id = %s", (row["id"], item_id))
    if stance is None:
        conn.execute("DELETE FROM hypothesis_item WHERE hypothesis_id = %s AND item_id = %s", (row["id"], item_id))
    else:
        if stance not in LABELS["hypothesis_stance"]:
            raise invalid("An item is consistent, inconsistent or not applicable.")
        if item["origin"] == "CORREL8_EXPORT":
            raise conflict("That file was exported by Correl8. Its own output cannot speak for or against a hypothesis.")
        if item["state"] not in ("LINKED", "SEALED"):
            raise conflict("Accept the item first. Only material that concerns this actor can speak for or against a hypothesis.")
        conn.execute("""INSERT INTO hypothesis_item (hypothesis_id, item_id, stance, updated_by) VALUES (%s, %s, %s, %s)
                        ON CONFLICT (hypothesis_id, item_id) DO UPDATE SET stance = EXCLUDED.stance, updated_by = EXCLUDED.updated_by""",
                     (row["id"], item_id, stance, user.id))
    ledger.record(conn, user, "HYPOTHESIS_WEIGHED", "hypothesis", row["id"], row["profile_id"], item=str(item_id), stance=stance)
    if stance != was and stance == "INCONSISTENT":
        _end(conn, user, row["id"], "something speaks against an explanation")
    elif stance != was and was:
        _end(conn, user, row["id"], "an explanation is weighed in another way", [{"hypotheses": [{"id": str(row["id"]), "stances": {str(item_id): was}}]}])
    access.touched(conn, row["profile_id"])
    return _view(conn, user, row)
