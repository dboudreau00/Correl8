"""Work done after the answer: reading files, capturing links, daily upkeep. One table, safe with several workers."""
from __future__ import annotations

import importlib
import logging
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

import psycopg

from correl8 import sandbox, store
from correl8.db import Conn, Jsonb, all_rows, transaction, value

log = logging.getLogger("correl8.jobs")
ATTEMPTS, STUCK = 3, "30 minutes"
#: Seconds to wait when the file reader or storage is away: longer each time, and a little under two hours in all.
PAUSES = (15, 30, 60, 120, 240, 480) + (900,) * 6
#: Modules whose import registers handlers.
MODULES = ("correl8.items", "correl8.capture", "correl8.links", "correl8.upkeep", "correl8.sharing")
#: A job that has run this long is said on the Health page: nothing reads a file for ten minutes.
LONG = "10 minutes"
#: What a running job holds for as long as its worker lives: a lock on this number, made from the job's id.
_HELD = "('x' || substr(md5(id::text), 1, 16))::bit(64)::bigint"
_handlers: dict[str, tuple[Callable[[dict], None], Callable[[dict, str], None] | None]] = {}
_restarted: dict[str, Callable[[dict], None]] = {}
_local = threading.local()


def handler(kind: str, failed: Callable[[dict, str], None] | None = None, restarted: Callable[[dict], None] | None = None):
    """Register `fn(payload)`. It opens its own transactions, so nothing is held open while a file is read, and it must
    be safe to run twice. `failed(payload, message)` is told when the last attempt fails. A job that raises `store.Away` or
    `sandbox.Unavailable` is not at fault: it is put back to run later, and the attempt is not counted. `restarted(payload)`
    is told when the worker that ran it died and it was put back in the queue."""
    def keep(fn):
        _handlers[kind] = (fn, failed)
        if restarted:
            _restarted[kind] = restarted
        return fn
    return keep


def _holder() -> psycopg.Connection:
    """This worker's own connection, kept for as long as it lives. A job is taken on it and a lock on the job is held by it, so
    when the worker dies, or the database drops the connection, the lock goes with it and the next worker sees at once that
    nobody is running the job any more."""
    from correl8 import db
    pool, (had, conn) = db.pool(), getattr(_local, "held", (None, None))
    if conn is None or had is not pool or conn.closed or conn.broken:
        if conn is not None and not conn.closed:
            conn.close()                # of a pool that is no more
        conn = pool.getconn()
        conn.autocommit = True
        _local.held = (pool, conn)
    return conn


def enqueue(conn: Conn, kind: str, payload: dict, *, user=None, profile_id=None) -> str:
    """Queued with the caller's transaction: if that rolls back, there is no job."""
    return value(conn, "INSERT INTO job (kind, payload, profile_id, created_by) VALUES (%s, %s, %s, %s) RETURNING id",
                 (kind, Jsonb(payload), profile_id, user.id if user else None))


def _load() -> None:
    for name in MODULES:
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:
                raise


def _recover(conn: psycopg.Connection) -> list[dict]:
    """Put back what nobody is running: a job marked as running whose lock is free lost its worker, and one that ran for
    `STUCK` is given up on even if its worker still holds on. Gives the jobs that moved."""
    moved = []
    with conn.transaction():
        for job in conn.execute(f"""SELECT id, {_HELD} AS held, started_at < now() - interval '{STUCK}' AS stuck FROM job
                                    WHERE state = 'RUNNING' ORDER BY started_at FOR UPDATE SKIP LOCKED""").fetchall():
            free = conn.execute("SELECT pg_try_advisory_xact_lock(%s) AS free", (job["held"],)).fetchone()["free"]
            if free or job["stuck"]:
                moved += conn.execute(f"""UPDATE job SET state = CASE WHEN attempts >= {ATTEMPTS} THEN 'FAILED' ELSE 'QUEUED' END,
                                                 error = 'The worker stopped before it finished.', not_before = now(),
                                                 finished_at = CASE WHEN attempts >= {ATTEMPTS} THEN now() END
                                           WHERE id = %s RETURNING kind, payload, state""", (job["id"],)).fetchall()
    return moved


def _take() -> dict | None:
    conn = _holder()
    for job in _recover(conn):
        if job["state"] == "FAILED":
            if told := _handlers.get(job["kind"], (None, None))[1]:
                told(job["payload"], "Reading it did not finish after several tries. Ask an administrator to look at the worker's log.")
        elif job["kind"] in _restarted:
            _restarted[job["kind"]](job["payload"])
    # The lock is taken while the row is still held, so nobody can find the job running and not yet locked.
    with conn.transaction():
        # A job put back in the queue as stuck may still be held by the worker that has it. That one is passed over, not waited for.
        for job in conn.execute("""SELECT * FROM job WHERE state = 'QUEUED' AND not_before <= now() ORDER BY created_at
                                    FOR UPDATE SKIP LOCKED LIMIT 20""").fetchall():
            if conn.execute(f"SELECT pg_try_advisory_lock({_HELD}) AS mine FROM job WHERE id = %s", (job["id"],)).fetchone()["mine"]:
                break
        else:
            return None
        return conn.execute("UPDATE job SET state = 'RUNNING', started_at = now(), attempts = attempts + 1 WHERE id = %s RETURNING *",
                            (job["id"],)).fetchone()


def _let_go(job: dict) -> None:
    """After the job's last state is on record. A connection that broke has let go already."""
    try:
        _holder().execute(f"SELECT pg_advisory_unlock({_HELD}) FROM job WHERE id = %s", (job["id"],))
    except psycopg.Error:
        log.warning("the lock on job %s was gone with its connection", job["id"])


def run_one() -> bool:
    """Take and run one job. False when there was none."""
    _load()
    job = _take()
    if job is None:
        return False
    try:
        return _run(job)
    finally:
        _let_go(job)


def _run(job: dict) -> bool:
    fn, failed = _handlers.get(job["kind"], (None, None))
    try:
        if fn is None:
            raise LookupError(f"nothing handles {job['kind']}")
        fn(job["payload"])
    except (store.Away, sandbox.Unavailable) as exc:
        log.warning("job %s (%s) could not run: %s", job["id"], job["kind"], exc)
        last = job["waits"] >= len(PAUSES)
        with transaction() as conn:
            conn.execute("""UPDATE job SET state = %s, error = %s, attempts = attempts - 1, waits = waits + 1,
                                   not_before = now() + make_interval(secs => %s), finished_at = CASE WHEN %s THEN now() END WHERE id = %s""",
                         ("FAILED" if last else "QUEUED", type(exc).__name__, 0 if last else PAUSES[job["waits"]], last, job["id"]))
        if last and failed:
            failed(job["payload"], "The file reader or the file storage was away for more than an hour. Have it read again when an "
                                   "administrator has both running.")
        return True
    except Exception as exc:  # noqa: BLE001 - a job that fails must not stop the worker
        log.exception("job %s (%s) failed", job["id"], job["kind"])
        last = job["attempts"] >= ATTEMPTS or fn is None
        with transaction() as conn:
            conn.execute("UPDATE job SET state = %s, error = %s, finished_at = now() WHERE id = %s",
                         ("FAILED" if last else "QUEUED", f"{type(exc).__name__}", job["id"]))
        if last and failed:
            failed(job["payload"], "Reading it failed. Ask an administrator to look at the worker's log, then have it read again.")
        return True
    with transaction() as conn:
        conn.execute("UPDATE job SET state = 'DONE', error = NULL, finished_at = now() WHERE id = %s", (job["id"],))
    return True


def run_all(limit: int = 1000) -> int:
    """Run until nothing is due. For tests and the demo."""
    done = 0
    while done < limit and run_one():
        done += 1
    return done


def work(stop: threading.Event) -> None:
    """The worker's loop: jobs as they come, upkeep once a day, and now and then what a killed process left behind."""
    from correl8 import backup
    _load()
    sweep_at, began = 0.0, time.monotonic()
    watch_at = 0.0
    while not stop.is_set():
        try:
            if time.monotonic() >= sweep_at:
                sweep_at = time.monotonic() + 3600
                store.sweep()
                backup.watch(time.monotonic() - began)
            if time.monotonic() >= watch_at:       # the head of the ledger to locked storage when it is due, and alerts from new rows
                from correl8 import audit, ledger, sharing
                watch_at = time.monotonic() + 20
                ledger.protect_quietly()
                audit.watch_quietly()
                sharing.watch()
            _daily()
            Path(tempfile.gettempdir(), "correl8-worker.alive").touch()      # the container's health check: it runs, and the database answers
            busy = run_one()
        except Exception:  # noqa: BLE001 - the database may be away for a moment
            log.exception("the worker hit a problem and will try again")
            busy = False
            stop.wait(5)
        if not busy:
            stop.wait(0.5)


def _daily() -> None:
    with transaction() as conn:
        if value(conn, "SELECT 1 FROM job WHERE kind = 'daily' AND created_at BETWEEN now() - interval '24 hours' AND clock_timestamp() LIMIT 1") is None \
                and value(conn, "SELECT pg_try_advisory_xact_lock(824003)") and "daily" in _handlers:
            enqueue(conn, "daily", {})


def waiting(conn: Conn) -> dict:
    return {r["state"]: r["n"] for r in all_rows(conn, "SELECT state, count(*) AS n FROM job GROUP BY state")}
