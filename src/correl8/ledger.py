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
    "PROFILE_MERGED", "PROFILE_SPLIT", "SHARING_ALLOWED", "SHARING_STOPPED", "PARTNER_INVITED", "PARTNER_JOINED", "PARTNER_CONFIRMED", "PARTNER_SAME_FIRM", "PARTNER_CHANGED", "PARTNER_SCOPE",
    "PARTNER_ENDED", "SHARE_RELEASED"})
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
    restored: list[str] = field(default_factory=list)      # each recorded restore, in words
    #: Rows with an earlier time than the row before them. Their order is proved all the same; the clock was set back.
    clock_back: list[int] = field(default_factory=list)
    #: Rows after the newest locked copy. Nothing outside the database vouches for them yet: cut or rewritten, they pass.
    unanchored: int = 0
    unanchored_since: dt.datetime | None = None

    @property
    def intact(self) -> bool:
        return not self.problems

    def public(self) -> dict:
        return {"rows": self.rows, "anchors": self.anchors, "intact": self.intact, "problems": self.problems, "clock": self.clock(),
                "unanchored": self.unanchored, "unanchored_since": self.unanchored_since, "restored": self.restored}

    def clock(self) -> str:
        if not self.clock_back:
            return ""
        which = ", ".join(map(str, self.clock_back[:10])) + (" and others" if len(self.clock_back) > 10 else "")
        return (f"The server's clock was set back: {'row' if len(self.clock_back) == 1 else 'rows'} {which} "
                f"{'has' if len(self.clock_back) == 1 else 'have'} an earlier time than the row before. The order of the rows is proved, and those times are not.")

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
    back, at = [], ""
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
            stamp = json.loads(row["payload"])[1]
            if stamp < at and dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(stamp) > dt.timedelta(seconds=1):
                back.append(row["seq"])
            previous, expected, at = row["hash"], row["seq"] + 1, stamp
            if row["seq"] in wanted:
                hashes[row["seq"]] = row["hash"]
    restored: list[str] = []
    if check_anchors and len(problems) < limit:
        left, restored, wrong = _left_behind(conn, restores, hashes)
        problems += wrong + _check_anchors(anchors, locked, hashes, left)
    open_ = unprotected(conn)
    return Verdict(expected - 1, problems, len({a["object_key"] for a in anchors} | locked.keys()), restored=restored, clock_back=back,
                   unanchored=open_["rows"], unanchored_since=open_["since"])


def unprotected(conn: Conn) -> dict:
    """{rows, since, anchor, anchored_at}: how much of the ledger lies after the newest locked copy."""
    last = one(conn, "SELECT seq, created_at FROM ledger_anchor ORDER BY seq DESC LIMIT 1")
    tail = one(conn, "SELECT count(*) AS n, min(at) AS since FROM ledger WHERE seq > %s", (last["seq"] if last else 0,))
    return {"rows": tail["n"], "since": tail["since"], "anchor": last and last["seq"], "anchored_at": last and last["created_at"]}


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
    keys = sorted(locked.keys() | known.keys())
    # There is a copy for every quarter of an hour of work, and each is read: several at a time.
    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="anchors") as readers:
        bodies = dict(zip(keys, readers.map(lambda key: _read(key, left), keys), strict=True))
    for key in keys:
        seq = known.get(key, locked.get(key))
        versions = {v for _, v in store.anchor_versions(key)} if left and key not in known else set()
        if versions and versions <= left:
            continue                                # every copy of it is from before a restore
        wrong = _against(key, seq, hashes.get(seq), bodies[key])
        if wrong and key not in known:
            wrong = f"Anchor {key} is in locked storage but not in the database. {wrong}"
        problems += [wrong] if wrong else []
    return problems


def _read(key: str, left: frozenset | set = frozenset()) -> bytes | None:
    """The first copy of an anchor that no recorded restore left behind."""
    try:
        return store.read_anchor(key, left)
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
