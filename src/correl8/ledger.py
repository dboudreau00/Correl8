"""The append-only record of who did what, reads and exports included, and the check that it is intact."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from correl8 import store
from correl8.db import Conn, Jsonb, all_rows, one, value


@dataclass(frozen=True)
class Actor:
    id: str | None
    name: str


SYSTEM = Actor(None, "system")


def record(conn: Conn, actor, action: str, object_type: str | None = None, object_id=None,
           profile_id=None, **detail) -> int:
    return value(conn, "SELECT ledger_append(%s, %s, %s, %s, %s, %s, %s)",
                 (actor.id, actor.name, action, object_type, object_id, profile_id, Jsonb(detail)))


@dataclass
class Verdict:
    rows: int
    problems: list[str] = field(default_factory=list)
    anchors: int = 0

    @property
    def intact(self) -> bool:
        return not self.problems


def verify(conn: Conn, *, check_anchors: bool = True, limit: int = 20) -> Verdict:
    """Recompute every hash here rather than in the database, so an altered function there cannot vouch for
    altered rows, then compare the chain with the heads kept in locked storage."""
    problems: list[str] = []
    previous, expected, hashes = b"\x00", 1, {}
    anchors = all_rows(conn, "SELECT seq, hash, object_key FROM ledger_anchor ORDER BY seq")
    wanted = {a["seq"] for a in anchors}
    with conn.cursor(name="ledger_walk") as cur:
        cur.itersize = 2000
        cur.execute("""SELECT l.seq, l.prev_hash, l.hash,
                              jsonb_build_array(l.seq, to_char(l.at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                                l.actor_id, l.actor_name, l.action, l.object_type, l.object_id, l.profile_id,
                                l.detail)::text AS payload
                         FROM ledger l ORDER BY l.seq""")
        for row in cur:
            if len(problems) >= limit:
                break
            if row["seq"] != expected:
                problems.append(f"Row {expected} is missing.")
            if row["prev_hash"] != previous:
                problems.append(f"Row {row['seq']} does not follow the row before it.")
            if hashlib.sha256(row["prev_hash"] + row["payload"].encode()).digest() != row["hash"]:
                problems.append(f"Row {row['seq']} was changed after it was written.")
            previous, expected = row["hash"], row["seq"] + 1
            if row["seq"] in wanted:
                hashes[row["seq"]] = row["hash"]
    if check_anchors and len(problems) < limit:
        problems += _check_anchors(anchors, hashes)
    return Verdict(expected - 1, problems, len(anchors))


def _check_anchors(anchors: list[dict], hashes: dict[int, bytes]) -> list[str]:
    problems = []
    locked = store.list_anchors()
    known = {a["object_key"] for a in anchors}
    problems += [f"Anchor {key} is in locked storage but not in the database." for key in locked if key not in known]
    for anchor in anchors:
        body = store.read_anchor(anchor["object_key"])
        if body is None:
            problems.append(f"The locked anchor for row {anchor['seq']} is gone.")
            continue
        kept = json.loads(body)
        found = hashes.get(anchor["seq"])
        if found is None:
            problems.append(f"Row {anchor['seq']} was anchored and is no longer in the ledger.")
        elif found.hex() != kept["hash"]:
            problems.append(f"Row {anchor['seq']} does not match its locked anchor: the ledger was rebuilt.")
    return problems


def anchor(conn: Conn) -> int | None:
    """Copy the head of the chain to locked storage. None when it has not moved."""
    head = one(conn, "SELECT seq, hash, at FROM ledger ORDER BY seq DESC LIMIT 1")
    if head is None or value(conn, "SELECT 1 FROM ledger_anchor WHERE seq = %s", (head["seq"],)):
        return None
    key = store.write_anchor(head["seq"], json.dumps(
        {"seq": head["seq"], "hash": head["hash"].hex(), "at": head["at"].isoformat()}).encode())
    conn.execute("INSERT INTO ledger_anchor (seq, hash, object_key) VALUES (%s, %s, %s)",
                 (head["seq"], head["hash"], key))
    return head["seq"]
