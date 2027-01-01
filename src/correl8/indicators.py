"""What another system can use: ATT&CK technique ids, and the identifiers a detection tool can match on.

The ATT&CK catalogue is not here, so an id is checked by its shape, and nothing says what the technique is called.
"""
from __future__ import annotations

import re

from correl8 import identifiers as ids
from correl8 import ownership, views
from correl8.accounts import User
from correl8.db import Conn, all_rows
from correl8.errors import invalid
from correl8.vocab import LABELS

_TECHNIQUE = re.compile(r"T\d{4}(?:\.\d{3})?")
#: What can be seen on a network, in a mailbox or on a disk. Accounts and handles cannot, and are in the list of identifiers.
NETWORK = ("IPV4", "IPV6", "DOMAIN", "ONION", "URL", "EMAIL")
MATCHED = (*NETWORK, *ids.HASHES, *ids.WALLETS, "TXID")


def techniques(given) -> list[str]:
    """Technique ids as they are kept: T1566 or T1566.001, each once, in order."""
    out = sorted({t.strip().upper() for t in given or () if t.strip()})
    if wrong := [t for t in out if not _TECHNIQUE.fullmatch(t)]:
        raise invalid(f"“{wrong[0][:40]}” is not an ATT&CK technique id. They look like T1566, or T1566.001 for a sub-technique.")
    if len(out) > 50:
        raise invalid("Give a claim up to 50 techniques. Make a second claim for the others.")
    return out


def technique_url(technique: str) -> str:
    return "https://attack.mitre.org/techniques/" + technique.replace(".", "/") + "/"


def defanged(type_: str, value: str) -> str:
    """A value that no mail program or browser turns into a link."""
    from correl8.reports import show
    if type_ == "IPV6":
        return value.replace(":", "[:]")
    text = show(value)
    return text.replace("@", "[@]") if type_ in ("EMAIL", "LN_ADDR") else text


HEADER = ["type", "value", "defanged_value", "tlp", "first_seen", "last_seen", "belongs_to", "source_item", "source_item_id"]


def table(conn: Conn, user: User, profile_id, rows: list[dict]) -> list[list]:
    """Indicators of a profile, from its `Account` rows as this reader sees them. Each has the stricter label of the profile and of the item it
    was read from. One that is not the actor's own says whose it is: an exchange's address is nothing to block."""
    marks = {r["id"]: r for r in all_rows(conn, """SELECT a.id, greatest(p.classification, i.classification, q.classification) AS label, i.title
        FROM account a JOIN profile p ON p.id = a.profile_id LEFT JOIN item i ON i.id = a.item_id LEFT JOIN profile q ON q.id = i.profile_id
       WHERE a.profile_id = %s""", (profile_id,))}
    return [[views.type_label(a["type"]), a["norm"], defanged(a["type"], a["norm"]), LABELS["tlp"][marks[a["id"]]["label"]], a["first_seen"], a["last_seen"],
             ownership.belongs(a["held_by"], a["holder"]), marks[a["id"]]["title"], a["item_id"]]
            for a in rows if a["type"] in MATCHED]
