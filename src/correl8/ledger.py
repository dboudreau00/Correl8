"""The append-only record of who did what, reads and exports included, and the check that it is intact."""
from __future__ import annotations

import contextvars
import datetime as dt
import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from correl8 import crypto, store
from correl8.db import Conn, Jsonb, all_rows, one, transaction, value

log = logging.getLogger("correl8.ledger")


@dataclass(frozen=True)
class Actor:
    id: str | None
    name: str


SYSTEM = Actor(None, "system")
#: Somebody with a shell on the server. Their rows also say which operating-system user, on which host.
CLI = Actor(None, "command line")
#: Names no account may take: they are how the product signs its own rows.
RESERVED_NAMES = frozenset({SYSTEM.name, CLI.name, "correl8"})

#: Rows after which the head of the chain is copied to locked storage without waiting: who may do what, what the
#: installation is held to, and what left it or was destroyed.
MATTERS = frozenset({
    "ACCOUNT_CREATED", "ACCOUNT_CHANGED", "ACCOUNT_RESET", "ACCOUNT_UNLOCKED", "MASTER_GRANTED", "MASTER_REMOVED", "OWNER_TAKEN",
    "ACCESS_CHANGED", "POLICY_LOADED", "DECLARATION_MADE", "KEYS_ROTATED", "SIGNING_KEY_MADE", "LEDGER_VERIFIED", "LEDGER_EXPORTED",
    "ITEM_SEALED", "ITEM_RULED_OUT", "ITEM_TRASHED", "ITEM_RESTORED", "ITEM_PURGED", "DUMP_ORIGINAL_DELETED", "REPORT_MADE",
    "PROFILE_MERGED", "PROFILE_SPLIT"})
#: Rows that take the words somebody searched for, when the request had any.
SEARCHES = frozenset({"EVIDENCE_SEARCHED", "PROFILES_LISTED", "PROFILES_EXPORTED", "EVENTS_LISTED", "REPORTS_LISTED", "SEARCHED"})
#: Unprotected rows, and the age of the oldest of them, at which the head is anchored whatever the rows are. After a row
#: that matters it is anchored at once, but no more often than SETTLE.
EVERY_ROWS, EVERY, SETTLE = 500, dt.timedelta(minutes=15), dt.timedelta(minutes=1)


@dataclass
class Origin:
    """Where the rows of one request, or one command, come from. `stamp` goes into the detail of each: the address and the
    session for a request, and for the command line `via`, `os_user` and `host`. One object is shared by everything that
    serves the request, which is why it is changed in place."""
    stamp: dict = field(default_factory=dict)
    q: str = ""                   # what was searched for, for the rows named in SEARCHES
    q_used: bool = False
    rows: int = 0                 # ledger rows written so far
    matters: bool = False         # one of them is in MATTERS
    user: object = None           # who is signed in, once that is known


_origin: contextvars.ContextVar[Origin | None] = contextvars.ContextVar("correl8_origin", default=None)


def begin(**stamp) -> Origin:
    """Start a request or a command. Every row recorded from here on, in this context, carries `stamp`."""
    origin = Origin({k: v for k, v in stamp.items() if v})
    _origin.set(origin)
    return origin


def origin() -> Origin | None:
    return _origin.get()


def record(conn: Conn, actor, action: str, object_type: str | None = None, object_id=None,
           profile_id=None, **detail) -> int:
    came = _origin.get()
    if came is not None:
        for key, v in came.stamp.items():
            detail.setdefault(key, v)
        if came.q and action in SEARCHES:
            detail.setdefault("q", came.q)
            came.q_used = True
        came.rows += 1
        came.matters = came.matters or action in MATTERS
    return value(conn, "SELECT ledger_append(%s, %s, %s, %s, %s, %s, %s)",
                 (actor.id, actor.name, action, object_type, object_id, profile_id, Jsonb(detail)))


@dataclass
class Verdict:
    rows: int
    problems: list[str] = field(default_factory=list)
    anchors: int = 0
    #: Rows after the newest locked copy. Nothing outside the database vouches for them yet: cut or rewritten, they pass.
    unanchored: int = 0
    unanchored_since: dt.datetime | None = None

    @property
    def intact(self) -> bool:
        return not self.problems

    def public(self) -> dict:
        return {"rows": self.rows, "anchors": self.anchors, "intact": self.intact, "problems": self.problems,
                "unanchored": self.unanchored, "unanchored_since": self.unanchored_since}

    def summary(self) -> dict:
        """For the row that records the check."""
        return {"intact": self.intact, "rows": self.rows, "anchors": self.anchors, "problems": len(self.problems),
                "unanchored": self.unanchored}

    def words(self) -> str:
        """What is not yet protected, as a sentence, or nothing."""
        if not self.unanchored:
            return ""
        since = f", the oldest from {self.unanchored_since:%Y-%m-%d %H:%M} UTC" if self.unanchored_since else ""
        return (f"{self.unanchored} {'row' if self.unanchored == 1 else 'rows'} since the last locked copy "
                f"{'is' if self.unanchored == 1 else 'are'} not yet protected{since}.")


def verify(conn: Conn, *, check_anchors: bool = True, limit: int = 20) -> Verdict:
    """Recompute every hash here rather than in the database, so an altered function there cannot vouch for
    altered rows, then compare the chain with the heads kept in locked storage."""
    problems: list[str] = []
    previous, expected, hashes = b"\x00", 1, {}
    anchors = all_rows(conn, "SELECT seq, hash, object_key FROM ledger_anchor ORDER BY seq")
    # Listed before the walk, so that every row anchored by now is one the walk will reach.
    locked = {key: _row_of(key) for key in store.list_anchors()} if check_anchors else {}
    wanted = {a["seq"] for a in anchors} | set(locked.values())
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
        problems += _after_restore(conn, _check_anchors(anchors, locked, hashes))
    open_ = unprotected(conn)
    return Verdict(expected - 1, problems, len({a["object_key"] for a in anchors} | locked.keys()), open_["rows"], open_["since"])


def _after_restore(conn: Conn, problems: list[str]) -> list[str]:
    """RESTORE MARKER: the place for package `backup`. After a database is put back from a copy, locked anchors of rows
    written after that copy name rows that are gone, for good. Whatever records a restore should take exactly those
    problems out here, or reword them, and nothing else. Until then every problem stands."""
    return problems


def unprotected(conn: Conn) -> dict:
    """{rows, since, anchor, anchored_at}: how much of the ledger lies after the newest locked copy."""
    last = one(conn, "SELECT seq, created_at FROM ledger_anchor ORDER BY seq DESC LIMIT 1")
    tail = one(conn, "SELECT count(*) AS n, min(at) AS since FROM ledger WHERE seq > %s", (last["seq"] if last else 0,))
    return {"rows": tail["n"], "since": tail["since"], "anchor": last and last["seq"], "anchored_at": last and last["created_at"]}


def _row_of(key: str) -> int | None:
    """The row an anchor's name says it is for."""
    found = re.search(r"/(\d{1,18})\.json$", key)
    return int(found[1]) if found else None


def _check_anchors(anchors: list[dict], locked: dict[str, int | None], hashes: dict[int, bytes]) -> list[str]:
    """Each locked anchor against the row it names. One the database does not know, as when the worker stopped between the two
    writes, confirms the chain when it matches that row and is a problem when it does not. The locked copies decide, so
    forgetting an anchor hides nothing."""
    known, problems = {a["object_key"]: a["seq"] for a in anchors}, []
    keys = sorted(locked.keys() | known.keys())
    # There is a copy for every quarter of an hour of work, and each is read: several at a time.
    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="anchors") as readers:
        bodies = dict(zip(keys, readers.map(_read, keys), strict=True))
    for key in keys:
        seq = known.get(key, locked.get(key))
        wrong = _against(key, seq, hashes.get(seq), bodies[key])
        if wrong and key not in known:
            wrong = f"Anchor {key} is in locked storage but not in the database. {wrong}"
        problems += [wrong] if wrong else []
    return problems


def _read(key: str) -> bytes | None:
    try:
        return store.read_anchor(key)
    except crypto.Tampered:
        return None


def _against(key: str, seq: int | None, found: bytes | None, body: bytes | None) -> str | None:
    """What is wrong between one locked anchor and its row, or None."""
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


def anchor_due(conn: Conn) -> bool:
    """Whether the head should be copied now: rows that matter wait a minute at most, any row a quarter of an hour."""
    state = unprotected(conn)
    if not state["rows"]:
        return False
    now = value(conn, "SELECT now()")
    if state["rows"] >= EVERY_ROWS or now - state["since"] >= EVERY:
        return True
    settled = state["anchored_at"] is None or now - state["anchored_at"] >= SETTLE
    return settled and value(conn, "SELECT 1 FROM ledger WHERE seq > %s AND action = ANY(%s) LIMIT 1",
                             (state["anchor"] or 0, list(MATTERS))) is not None


def protect(*, force: bool = False) -> int | None:
    """Anchor in a transaction of its own, when it is due or when somebody asks. The row anchored, or None."""
    with transaction() as conn:
        return anchor(conn) if force or anchor_due(conn) else None


def protect_quietly() -> None:
    """For the worker and for the moment after a request: storage being away must not stop either."""
    try:
        protect()
    except Exception:  # noqa: BLE001 - tried again at the next turn
        log.warning("the ledger could not be anchored just now", exc_info=True)
