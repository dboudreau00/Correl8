"""Many identifiers at once, from a pasted post or list, on a profile that is there already. What was pasted is kept as an
item, so that each of them has something to rest on."""
from __future__ import annotations

from correl8 import access, payments, profiles
from correl8.accounts import User
from correl8.db import Conn
from correl8.errors import invalid
from correl8.identifiers import TYPES, make


def accounts(conn: Conn, user: User, profile_id, *, text: str, accounts: list[dict], cluster: str = "", relevance: str | None = None,
             reason: str = "") -> dict:
    """{item, added, changed, unchanged}. `accounts` are {type, value, held_by, holder}, as the person decided. All of them or none."""
    access.open_profile(conn, user, profile_id)
    access.need_writer(user)
    bad = [f"“{a['value'][:80]}” is not a {TYPES[a['type']].display_name if a['type'] in TYPES else 'kind of identifier Correl8 knows'}."
           for a in accounts if make(a["type"], a["value"]) is None]
    if bad:
        raise invalid("Some identifiers could not be read, so nothing was added. Correct or leave them out, then try again.", bad[:20])
    item = payments.keep(conn, user, profile_id, text, relevance, reason)
    have = {(a["type"], a["norm"]): a for a in profiles.accounts_of(conn, user, profile_id)}
    out = {"item": {"id": item["id"], "title": item["title"], "state": item["state"]}, "added": 0, "changed": 0, "unchanged": 0}
    for a in accounts:
        found = make(a["type"], a["value"])
        was = have.get((found.type, found.norm))
        now, new = profiles.keep_account(conn, user, profile_id, type=a["type"], value=a["value"], held_by=a["held_by"], holder=a["holder"] or "",
                                         item_id=item["id"], cluster=cluster)
        same = was and all(was[k] == now[k] for k in ("held_by", "holder", "cluster"))
        out["added" if new and not was else "unchanged" if same else "changed"] += 1
        have[found.type, found.norm] = now
    return out
