"""Work done after the answer: reading files, capturing links, daily upkeep. One table, safe with several workers."""
from __future__ import annotations

import importlib
import logging
import threading
import time
from collections.abc import Callable

from correl8 import sandbox, store
from correl8.db import Conn, Jsonb, all_rows, one, transaction, value

log = logging.getLogger("correl8.jobs")
ATTEMPTS, STUCK = 3, "30 minutes"
#: Seconds to wait when the file reader or storage is away: longer each time, and a little under two hours in all.
PAUSES = (15, 30, 60, 120, 240, 480) + (900,) * 6
#: Modules whose import registers handlers.
MODULES = ("correl8.items", "correl8.capture", "correl8.upkeep")
_handlers: dict[str, tuple[Callable[[dict], None], Callable[[dict, str], None] | None]] = {}


def handler(kind: str, failed: Callable[[dict, str], None] | None = None):
    """Register `fn(payload)`. It opens its own transactions, so nothing is held open while a file is read, and it must
    be safe to run twice. `failed(payload, message)` is told when the last attempt fails. A job that raises `store.Away` or
    `sandbox.Unavailable` is not at fault: it is put back to run later, and the attempt is not counted."""
    def keep(fn):
        _handlers[kind] = (fn, failed)
        return fn
    return keep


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


def _take() -> dict | None:
    with transaction() as conn:
        stuck = all_rows(conn, f"""UPDATE job SET state = CASE WHEN attempts >= {ATTEMPTS} THEN 'FAILED' ELSE 'QUEUED' END,
                                error = 'The worker stopped before it finished.'
                          WHERE state = 'RUNNING' AND started_at < now() - interval '{STUCK}' RETURNING kind, payload, state""")
    for job in stuck:
        if job["state"] == "FAILED" and (told := _handlers.get(job["kind"], (None, None))[1]):
            told(job["payload"], "Reading it did not finish after several tries. Ask an administrator to look at the worker's log.")
    with transaction() as conn:
        return one(conn, """UPDATE job SET state = 'RUNNING', started_at = now(), attempts = attempts + 1
                             WHERE id = (SELECT id FROM job WHERE state = 'QUEUED' AND not_before <= now() ORDER BY created_at
                                         FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *""")


def run_one() -> bool:
    """Take and run one job. False when there was none."""
    _load()
    job = _take()
    if job is None:
        return False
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
    _load()
    sweep_at = watch_at = 0.0
    while not stop.is_set():
        try:
            if time.monotonic() >= sweep_at:
                sweep_at = time.monotonic() + 3600
                store.sweep()
            if time.monotonic() >= watch_at:       # the head of the ledger to locked storage when it is due, and alerts from new rows
                from correl8 import audit, ledger
                watch_at = time.monotonic() + 20
                ledger.protect_quietly()
                audit.watch_quietly()
            _daily()
            busy = run_one()
        except Exception:  # noqa: BLE001 - the database may be away for a moment
            log.exception("the worker hit a problem and will try again")
            busy = False
            stop.wait(5)
        if not busy:
            stop.wait(0.5)


def _daily() -> None:
    with transaction() as conn:
        if value(conn, "SELECT 1 FROM job WHERE kind = 'daily' AND created_at > now() - interval '24 hours' LIMIT 1") is None \
                and value(conn, "SELECT pg_try_advisory_xact_lock(824003)") and "daily" in _handlers:
            enqueue(conn, "daily", {})


def waiting(conn: Conn) -> dict:
    return {r["state"]: r["n"] for r in all_rows(conn, "SELECT state, count(*) AS n FROM job GROUP BY state")}
