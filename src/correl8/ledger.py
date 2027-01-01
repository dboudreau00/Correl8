"""The append-only record of who did what, reads and exports included, and the check that it is intact."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from correl8 import crypto, store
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
    restored: list[str] = field(default_factory=list)      # each recorded restore, in words

    @property
    def intact(self) -> bool:
        return not self.problems


def verify(conn: Conn, *, check_anchors: bool = True, limit: int = 20) -> Verdict:
    """Recompute every hash here rather than in the database, so an altered function there cannot vouch for
    altered rows, then compare the chain with the heads kept in locked storage."""
    problems: list[str] = []
    previous, expected, hashes = b"\x00", 1, {}
    anchors = all_rows(conn, "SELECT seq, hash, object_key FROM ledger_anchor ORDER BY seq")
    # Listed before the walk, so that every row anchored by now is one the walk will reach.
    locked = {key: _row_of(key) for key in store.list_anchors()} if check_anchors else {}
    restores = store.restores() if check_anchors else {}
    wanted = {a["seq"] for a in anchors} | set(locked.values()) | {_read_restore(b).get("row") for b in restores.values()}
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
    restored: list[str] = []
    if check_anchors and len(problems) < limit:
        left, restored, wrong = _left_behind(conn, restores, hashes)
        problems += wrong + _check_anchors(anchors, locked, hashes, left)
    return Verdict(expected - 1, problems, len({a["object_key"] for a in anchors} | locked.keys()), restored)


def _row_of(key: str) -> int | None:
    """The row an anchor's name says it is for."""
    found = re.search(r"/(\d{1,18})\.json$", key)
    return int(found[1]) if found else None


def _read_restore(body: bytes) -> dict:
    try:
        said = json.loads(body)
        return {"row": int(said["row"]), "hash": str(said["hash"]), "at": str(said["at"]), "backup": str(said["backup"]),
                "left_behind": [(str(key), str(version)) for key, version in said["left_behind"]], "replaces": {str(key) for key in said["replaces"]}}
    except (ValueError, KeyError, TypeError):
        return {}


def _left_behind(conn: Conn, restores: dict[str, bytes], hashes: dict[int, bytes]) -> tuple[set[str], list[str], list[str]]:
    """What the locked records of restores (`correl8 restore`) account for: the versions of anchors written after the backup that
    was put back, each restore in words, and what is wrong with a record. A record counts only when the ledger has the row and the
    hash it went back to, and a LEDGER_RESTORED row that names it. It never excuses an anchor at or before its own row."""
    left, words, problems, replaced = set(), [], [], set()
    named = {r["marker"] for r in all_rows(conn, "SELECT detail->>'marker' AS marker FROM ledger WHERE action = 'LEDGER_RESTORED'")}
    for key in sorted(restores, reverse=True):
        if key in replaced:                         # the ledger went back to before this restore
            continue
        said = _read_restore(restores[key])
        if not said:
            problems.append(f"The locked record of a restore {key} cannot be read.")
        elif key not in named:
            problems.append(f"The locked record {key} tells of a restore that the ledger does not.")
        elif hashes.get(said["row"], b"").hex() != said["hash"]:
            problems.append(f"Row {said['row']} is not the one the ledger was restored to ({key}).")
        else:
            behind = {version for anchor_, version in said["left_behind"] if (_row_of(anchor_) or 0) > said["row"]}
            left |= behind
            replaced |= said["replaces"]
            words.append(f"Restored on {said['at'][:16].replace('T', ' at ')} UTC to row {said['row']}, from backup {said['backup']}. "
                         f"Anchors written after that backup and left behind: {len(behind)}.")
    return left, words[::-1], problems


def _check_anchors(anchors: list[dict], locked: dict[str, int | None], hashes: dict[int, bytes], left: set[str] = frozenset()) -> list[str]:
    """Each locked anchor against the row it names. One the database does not know, as when the worker stopped between the two
    writes, confirms the chain when it matches that row and is a problem when it does not. The locked copies decide, so
    forgetting an anchor hides nothing."""
    known, problems = {a["object_key"]: a["seq"] for a in anchors}, []
    for key in sorted(locked.keys() | known.keys()):
        seq = known.get(key, locked.get(key))
        versions = {v for _, v in store.anchor_versions(key)} if left and key not in known else set()
        if versions and versions <= left:
            continue                                # every copy of it is from before a restore
        wrong = _against(key, seq, hashes.get(seq), left)
        if wrong and key not in known:
            wrong = f"Anchor {key} is in locked storage but not in the database. {wrong}"
        problems += [wrong] if wrong else []
    return problems


def _against(key: str, seq: int | None, found: bytes | None, left: set[str]) -> str | None:
    """What is wrong between one locked anchor and its row, or None."""
    try:
        body = store.read_anchor(key, left)
    except crypto.Tampered:
        body = None
    if body is None:
        return f"The locked anchor for row {seq} is gone."
    try:
        kept = json.loads(body)
        number, hash_ = kept["seq"], kept["hash"]
    except (ValueError, KeyError, TypeError):
        return f"The locked anchor {key} cannot be read."
    if found is None:
        return f"Row {seq} was anchored and is no longer in the ledger."
    if (number, hash_) != (seq, found.hex()):
        return f"Row {seq} does not match its locked anchor: the ledger was rebuilt."
    return None


def anchor(conn: Conn) -> int | None:
    """Copy the head of the chain to locked storage. None when it has not moved. It needs a transaction of its own: the copy
    cannot be taken back, so a row that might still be rolled back must never be the one anchored."""
    if value(conn, "SELECT pg_current_xact_id_if_assigned()::text") is not None:
        raise RuntimeError("anchor the ledger in a transaction that has changed nothing")
    head = one(conn, "SELECT seq, hash, at FROM ledger ORDER BY seq DESC LIMIT 1")
    if head is None or value(conn, "SELECT 1 FROM ledger_anchor WHERE seq = %s", (head["seq"],)):
        return None
    key = store.write_anchor(head["seq"], json.dumps(
        {"seq": head["seq"], "hash": head["hash"].hex(), "at": head["at"].isoformat()}).encode())
    conn.execute("INSERT INTO ledger_anchor (seq, hash, object_key) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                 (head["seq"], head["hash"], key))
    return head["seq"]
