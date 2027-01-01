"""What a new installation still has to do, in the order it has to be done, worked out from the data each time.

Home shows it until everything is done or the reader puts it away. A line says only what its reader may know: somebody who
may not open the one actor there is has still to make a first one.

To add a line, write a function `(conn, user) -> Step | None` and put it in SETUP (administrators, before anything else) or in
CASE (everybody who may change things), where it belongs in the order. None leaves it out. A health check needs no function: one
whose key is in HEALTH has a line of its own as soon as it is in `upkeep.CHECKS`.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass

from correl8 import access, claims, ledger, upkeep
from correl8.accounts import User
from correl8.db import Conn, all_rows, one, value


@dataclass(frozen=True)
class Step:
    key: str
    label: str
    to: str                 # the page of the portal it is done on. What follows "#step-" is the control to go to
    done: bool
    detail: str = ""        # why, or what is missing


#: Health checks that are part of setting up. Those that do not exist here are left out.
HEALTH = ("keys", "backup", "backups", "https")


# -- setting up -----------------------------------------------------------------------------------------------

def _declarations(conn: Conn, user: User) -> Step:
    made = value(conn, "SELECT count(DISTINCT key) FROM declaration WHERE key = ANY(%s)", (list(upkeep.DECLARATIONS),))
    return Step("declarations", "Make the three declarations", "/settings?tab=declarations#step-declare", made == len(upkeep.DECLARATIONS),
                f"{made} of {len(upkeep.DECLARATIONS)} on record. Files are refused until the first two are.")


def _second_person(conn: Conn, user: User) -> Step:
    people = value(conn, "SELECT count(*) FROM app_user WHERE is_active AND role IN ('ADMIN', 'REVIEWER')")
    return Step("second_person", "Add a second administrator or a reviewer", "/users#step-add_user", people > 1,
                "A report that names a person needs somebody other than its author to approve it.")


def _health(conn: Conn) -> list[Step]:
    return [Step(h["key"], h["label"], f"/settings?tab=health#step-{h['key']}", h["ok"], h["detail"])
            for h in sorted(upkeep.health(conn, HEALTH), key=lambda h: HEALTH.index(h["key"]))]


# -- the first case -------------------------------------------------------------------------------------------

_OPEN = f"p.merged_into_id IS NULL AND {access.VISIBLE}"
_CHANGEABLE = f"""{_OPEN} AND (p.visibility = 'TEAM' OR p.owner_id = %(uid)s
                   OR EXISTS (SELECT 1 FROM profile_access w WHERE w.profile_id = p.id AND w.user_id = %(uid)s AND w.can_write))"""
_ITEMS = f"""SELECT 1 FROM item i JOIN profile p ON p.id = i.profile_id WHERE {_OPEN} AND i.classification <= %(clearance)s::tlp
              AND i.purged_at IS NULL AND i.kind <> 'ANALYSIS'"""


def _page(conn: Conn, user: User) -> str | None:
    """The profile the next step is most likely about: the one with the most accepted evidence, then the newest."""
    p = one(conn, f"""SELECT p.id, p.kind FROM profile p WHERE {_CHANGEABLE}
                       ORDER BY (SELECT count(*) FROM item i WHERE i.profile_id = p.id AND i.state IN ('LINKED', 'SEALED')
                                    AND i.classification <= %(clearance)s::tlp) DESC, p.created_at DESC, p.id LIMIT 1""", access.params(user))
    return p and f"/{'groups' if p['kind'] == 'GROUP' else 'actors'}/{p['id']}"


def _there(conn: Conn, user: User, sql: str) -> bool:
    return bool(all_rows(conn, sql + " LIMIT 1", access.params(user)))


def _first_actor(conn: Conn, user: User) -> Step:
    return Step("first_actor", "Make a profile of the first actor", "/actors?new=actor", _there(conn, user, f"SELECT 1 FROM profile p WHERE {_OPEN}"),
                "Paste a post or a list of identifiers. The text is kept as evidence.")


def _first_evidence(conn: Conn, user: User) -> Step:
    return Step("first_evidence", "Add evidence", (_page(conn, user) or "/evidence") + "?new=evidence", _there(conn, user, _ITEMS),
                "Pictures, chats, dumps, text or addresses. Everything arrives as a possible.")


def _first_judged(conn: Conn, user: User) -> Step:
    return Step("first_judged", "Judge it: is this about them?", "/evidence", _there(conn, user, _ITEMS + " AND i.state <> 'POSSIBLE'"),
                "Link what is, rule out what is not, and seal what a report will rest on.")


def _first_claim(conn: Conn, user: User) -> Step:
    done = bool(all_rows(conn, f"""SELECT 1 FROM claim c JOIN profile p ON p.id = c.profile_id
                                    WHERE c.confidence IS NOT NULL AND c.withdrawn_at IS NULL AND {claims.READABLE} AND {_OPEN} LIMIT 1""",
                         claims.readable_params(user)))
    waiting = all_rows(conn, f"""SELECT 1 FROM claim c JOIN profile p ON p.id = c.profile_id
                                  WHERE c.confidence IS NULL AND c.withdrawn_at IS NULL AND {claims.READABLE} AND {_OPEN} LIMIT 1""", claims.readable_params(user))
    return Step("first_claim", "Write a claim, rest it on that evidence and grade it",
                (_page(conn, user) or "/actors") + ("#step-claims_graded" if waiting else "#step-first_claim"), done,
                "One statement, such as the actor's role. The grade says how sure you are, and why.")


def _first_report(conn: Conn, user: User) -> Step:
    from correl8 import reports
    done = any(r["type"] != "WORKING" for r in reports.listing(conn, user, limit=20)["rows"])
    page = _page(conn, user)
    return Step("first_report", "Submit a version and make the first report", page + "?tab=reports#step-submit" if page else "/actors", done,
                "The bar at the bottom of a profile lists what is still missing.")


SETUP: list[Callable[[Conn, User], Step | None]] = [_declarations, _second_person]
CASE: list[Callable[[Conn, User], Step | None]] = [_first_actor, _first_evidence, _first_judged, _first_claim, _first_report]


# -- the list -------------------------------------------------------------------------------------------------

def read(conn: Conn, user: User) -> dict:
    """FirstSteps. Nothing for somebody who can only read."""
    steps = [check(conn, user) for check in SETUP] + _health(conn) if user.is_admin else []
    steps += [check(conn, user) for check in CASE] if user.can_write else []
    return {"hidden": value(conn, "SELECT 1 FROM first_steps_hidden WHERE user_id = %s", (user.id,)) is not None,
            "steps": [asdict(s) for s in steps if s]}


def hide(conn: Conn, user: User, hidden: bool) -> dict:
    """Put the list away for this person, or bring it back."""
    if hidden:
        changed = conn.execute("INSERT INTO first_steps_hidden (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (user.id,)).rowcount
    else:
        changed = conn.execute("DELETE FROM first_steps_hidden WHERE user_id = %s", (user.id,)).rowcount
    out = read(conn, user)
    if changed:
        ledger.record(conn, user, "FIRST_STEPS_HIDDEN" if hidden else "FIRST_STEPS_SHOWN", left=[s["key"] for s in out["steps"] if not s["done"]])
    return out
