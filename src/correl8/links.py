"""Whether the page behind a saved link was still there, on which day, and who says so. docs/design/forums.md says why it is so.

A person looks and says what they saw: still there, changed, or gone. Correl8 can also ask the address once, when somebody presses the
button and capture is set up. It then knows how the address answered and not what the page says: a forum answers "no such post" and
"sign in first" as readily as it shows a post. It never asks by itself.
"""
from __future__ import annotations

from correl8 import access, capture, jobs, ledger, views
from correl8.accounts import User
from correl8.db import Conn, all_rows, one, transaction
from correl8.errors import conflict, invalid
from correl8.vocab import LABELS

SAID = ("THERE", "CHANGED", "GONE")


def _link(conn: Conn, user: User, item_id, *, write: bool = False) -> dict:
    from correl8 import items
    item = items.open_item(conn, user, item_id, write=write)
    if not item["source_url"] or item["purged_at"]:
        raise conflict("This item has no address to look at.")
    return item


def of(conn: Conn, item_id) -> list[dict]:
    """LinkCheck[], newest first, for an item the caller has opened."""
    return [{**{k: r[k] for k in ("id", "at", "result", "by_person", "status", "note")}, "by": views.person(r["checked_by"], r["name"])} for r in all_rows(
        conn, "SELECT k.*, u.name FROM link_check k JOIN app_user u ON u.id = k.checked_by WHERE k.item_id = %s ORDER BY k.at DESC, k.id DESC LIMIT 100", (item_id,))]


def say(conn: Conn, user: User, item_id, result: str, note: str = "") -> list[dict]:
    """What a person saw when they looked at the page themselves."""
    access.need_writer(user)
    item = _link(conn, user, item_id, write=True)
    if result not in SAID:
        raise invalid("Say whether it is still there, changed or gone.")
    if result == "CHANGED" and not note.strip():
        raise invalid("Say what changed.")
    _keep(conn, user, item, result, True, None, note.strip()[:2000])
    return of(conn, item["id"])


def _keep(conn: Conn, user: User, item: dict, result: str, by_person: bool, status: int | None, note: str) -> None:
    conn.execute("INSERT INTO link_check (item_id, result, by_person, status, note, checked_by) VALUES (%s, %s, %s, %s, %s, %s)",
                 (item["id"], result, by_person, status, note, user.id))
    ledger.record(conn, user, "LINK_CHECKED", "item", item["id"], item["profile_id"], result=LABELS["link_result"][result], url=item["source_url"],
                  **({"status": status} if status else {}), **({"note": note} if note else {}))


def ask(conn: Conn, user: User, item_id) -> list[dict]:
    """Queue one question to the address, by the way that links are captured."""
    access.need_writer(user)
    item = _link(conn, user, item_id, write=True)
    if not capture.enabled():
        raise conflict("Link capture is not set up here, so Correl8 cannot ask. Look at the page yourself and say what you saw.")
    jobs.enqueue(conn, "check_link", {"item_id": str(item["id"]), "user_id": str(user.id)}, user=user, profile_id=item["profile_id"])
    ledger.record(conn, user, "LINK_ASKED", "item", item["id"], item["profile_id"], url=item["source_url"])
    return of(conn, item["id"])


@jobs.handler("check_link")
def check_link(payload: dict) -> None:
    with transaction() as conn:
        item = one(conn, "SELECT * FROM item WHERE id = %s AND purged_at IS NULL", (payload["item_id"],))
        user = capture._acting_for(conn, payload["user_id"])
    if item is None or user is None or not capture.enabled():
        return
    try:
        _, answer = capture.follow(item["source_url"], lambda where: capture.ask(where, capture.MAX_PAGE))
        status, note = answer.status, ""
    except capture.Blocked as exc:
        status, note = None, str(exc)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong on the way, the address did not answer
        status, note = None, f"It did not answer ({type(exc).__name__})."
    with transaction() as conn:
        from correl8 import items
        item = items.open_item(conn, user, item["id"])          # again: it may have been moved or closed to them meanwhile
        _keep(conn, user, item, "ANSWERS" if status and status < 400 else "NO_ANSWER", False, status, note)
