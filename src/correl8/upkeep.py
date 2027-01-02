"""The daily job, the health checks for Settings, and the rules file with its words kept.

The job anchors the ledger, checks it, says what is due for deletion or has gone unreviewed, ends idle sessions and
re-hashes a rotating sample of locked files. A person confirms every deletion but one: the original of an unsealed
dump goes when its time is up, as the project map has it, and what matched, the listing and the hash stay.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import math
import socket
import tempfile
import threading
from urllib.parse import urlsplit

from correl8 import (
    access,
    accounts,
    alerts,
    audit,
    backup,
    claims,
    events,
    jobs,
    ledger,
    migrate,
    partners,
    policy,
    sandbox,
    store,
)
from correl8.config import settings
from correl8.db import Conn, all_rows, one, transaction, value
from correl8.errors import conflict, invalid

log = logging.getLogger("correl8.upkeep")
#: Locked files re-hashed each day. More when that would take longer than ROUND days to get round all of them.
SAMPLE, ROUND = 25, 30
#: Days before the original of a dump goes that its owner hears of it, as Home lists possibles.
NOTICE = 14


# -- declarations ---------------------------------------------------------------------------------------------

#: What an administrator states about this deployment, with the help text shown beside each.
DECLARATIONS = {
    "PROHIBITED_CONTENT_POLICY": "Say what may never be stored here, what to do when it turns up, and where that policy is "
                                 "written. Images and files are refused until this and the person responsible are on record.",
    "RESPONSIBLE_PERSON": "The name and role of the person who answers for what is stored here.",
    "LAWFUL_BASIS": "The legal ground for holding other people's data, such as victims' records found in dumps."}


def declare(conn: Conn, user, key: str, words: str, *, replaces: dt.datetime | None = None) -> None:
    """Kept for good: a new statement is added beside the old ones, and the latest is the one in force. `replaces` is when the one it
    takes the place of was made, so that nobody puts one aside without having read it."""
    access.need_admin(user)
    if key not in DECLARATIONS:
        raise invalid("That is not a declaration Correl8 asks for.")
    if len(words.strip()) < 3:
        raise invalid("Write the declaration out. A few words at least.")
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('declaration'), hashtext(%s))", (key,))
    now = one(conn, """SELECT d.declared_at, u.name FROM declaration d JOIN app_user u ON u.id = d.declared_by
                        WHERE d.key = %s ORDER BY d.declared_at DESC LIMIT 1""", (key,))
    if now and now["declared_at"] != replaces:
        raise conflict(f"This is on record already: {now['name']} declared it on {now['declared_at']:%Y-%m-%d at %H:%M} UTC. Read it, then "
                       "change it.")
    conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, %s, %s)", (key, words.strip(), user.id))
    ledger.record(conn, user, "DECLARATION_MADE", "declaration", None, key=key, value=words.strip())


# -- the rules file -------------------------------------------------------------------------------------------

def load_policy(conn: Conn, text: str, actor) -> dict:
    """`policy.load`, keeping the words as well. A stricter edition lowers what it no longer allows, at once. A milder one
    raises nothing: the page says what could be raised."""
    policy.parse(text)
    before = value(conn, "SELECT max(id) FROM policy_version")
    # Everybody who is grading finishes first, and whoever comes next reads the new rules.
    conn.execute("SELECT 1 FROM profile ORDER BY id FOR NO KEY UPDATE")
    row = policy.load(conn, text, actor)
    if bytes(row["sha256"]) == hashlib.sha256(text.encode()).digest():
        conn.execute("INSERT INTO policy_text (sha256, body) VALUES (%s, %s) ON CONFLICT DO NOTHING", (row["sha256"], text))
    if row["id"] != before:
        claims.recheck(conn, actor, [r["id"] for r in all_rows(
            conn, "SELECT id FROM claim WHERE confidence IS NOT NULL AND withdrawn_at IS NULL ORDER BY profile_id, id")], "the rules changed")
        events.recheck_all(conn, actor, "the rules changed")
    return row


def policy_text(conn: Conn, row: dict) -> str:
    kept = value(conn, "SELECT body FROM policy_text WHERE sha256 = %s", (row["sha256"],))
    if kept is not None:
        return kept
    shipped = policy.default_text()
    if bytes(row["sha256"]) == hashlib.sha256(shipped.encode()).digest():
        return shipped
    return "# The words of this edition were not kept. Load it again from its file under a new version.\n"


# -- the daily job --------------------------------------------------------------------------------------------

def _check_ledger() -> None:
    with transaction() as conn:
        verdict = ledger.verify(conn)
        ledger.record(conn, ledger.SYSTEM, "LEDGER_VERIFIED", intact=verdict.intact, rows=verdict.rows,
                      anchors=verdict.anchors, problems=len(verdict.problems))
        if not verdict.intact:
            alerts.tell_admins(conn, "LEDGER_BROKEN", "The ledger failed its check. Keep the database as it is, run "
                               "`correl8 ledger verify` and find out what changed it.")


def _anchor() -> None:
    with transaction() as conn:
        ledger.anchor(conn)


def _due_for_deletion() -> None:
    with transaction() as conn:
        for r in all_rows(conn, """SELECT profile_id, count(*) AS n FROM item
                                    WHERE state IN ('POSSIBLE', 'RULED_OUT') AND purged_at IS NULL AND retention_until <= now()
                                    GROUP BY profile_id"""):
            alerts.tell_owner(conn, r["profile_id"], "RETENTION_DUE", f"{r['n']} unaccepted or ruled-out "
                              f"{'item has' if r['n'] == 1 else 'items have'} reached the date for deletion. Open Evidence, "
                              "then delete them or give a reason to keep them longer.", "due")
        # The original of a dump goes by itself, a linked one's too, so this is said before and not after.
        for r in all_rows(conn, """SELECT i.profile_id, count(*) AS n, min(i.retention_until) AS first FROM item i JOIN blob b ON b.id = i.blob_id
                                    WHERE (i.kind = 'DUMP' OR i.state = 'LINKED') AND i.sealed_blob_id IS NULL AND i.purged_at IS NULL AND b.deleted_at IS NULL
                                      AND i.retention_until <= now() + make_interval(days => %s)
                                    GROUP BY i.profile_id""", (NOTICE,)):
            what = "The original of a dump" if r["n"] == 1 else f"The originals of {r['n']} dumps"
            alerts.tell_owner(conn, r["profile_id"], "RETENTION_DUE", f"{what} will be deleted from {r['first']:%Y-%m-%d} on. What matched, "
                              "the listing and the hash stay. To keep the file longer, open Evidence and give a reason.", "dump originals")


def _locks_ending() -> None:
    """A lock is what keeps sealed evidence from being deleted. Said a month before it ends, and once more when it has."""
    with transaction() as conn:
        for r in all_rows(conn, """SELECT i.id, i.profile_id, b.locked_until, b.locked_until <= now() AS ended FROM item i JOIN blob b ON b.id = i.sealed_blob_id
                                    WHERE i.state = 'SEALED' AND i.purged_at IS NULL AND b.deleted_at IS NULL AND b.locked_until <= now() + interval '30 days'
                                      AND NOT EXISTS (SELECT 1 FROM alert a WHERE a.item_id = i.id AND a.kind = 'SEAL_ENDS' AND a.dedupe LIKE
                                                      '%%' || to_char(b.locked_until AT TIME ZONE 'UTC', 'YYYY-MM-DD') || CASE WHEN b.locked_until <= now() THEN ' over' ELSE '' END)
                                    ORDER BY b.locked_until, i.id LIMIT 500"""):
            day = f"{r['locked_until'].astimezone(dt.UTC):%Y-%m-%d}"
            alerts.tell_owner(conn, r["profile_id"], "SEAL_ENDS", (f"The lock on a piece of sealed evidence ended on {day}, so storage no longer refuses to delete it. "
                              if r["ended"] else f"The lock on a piece of sealed evidence ends on {day}. ") + "Open it and lengthen the lock if the case goes on.",
                              f"{r['id']} {day}{' over' if r['ended'] else ''}", item_id=r["id"])


def _dump_originals() -> None:
    from correl8 import items
    items.drop_dump_originals()


def _trash() -> None:
    """What was deleted by a person and has waited its days is purged, a day after they were told."""
    from correl8 import items
    items.purge_trash()


def _stale_claims() -> None:
    with transaction() as conn:
        days = policy.current(conn)["content"]["retention"]["stale_claim_days"]
        for r in all_rows(conn, """SELECT profile_id, count(*) AS n FROM claim
                                    WHERE confidence IS NOT NULL AND withdrawn_at IS NULL
                                      AND last_reviewed_at <= now() - make_interval(days => %s)
                                    GROUP BY profile_id""", (days,)):
            alerts.tell_owner(conn, r["profile_id"], "STALE_CLAIM", f"{r['n']} graded "
                              f"{'claim has' if r['n'] == 1 else 'claims have'} not been reviewed in {days} days. Confirm "
                              "that each is current, or grade it again.", "stale")


def _end_sessions() -> None:
    """Already refused by `accounts.session_user`. Marked so that the list of a person's sessions is true. The rows
    stay: they say when somebody last signed in."""
    with transaction() as conn:
        conn.execute("""UPDATE session SET revoked_at = now()
                         WHERE revoked_at IS NULL AND (expires_at <= now() OR last_seen_at <= now() - %s)""", (accounts.IDLE,))


#: Every locked file a record still points at, the ones checked longest ago first.
_LOCKED = """SELECT t.* FROM (SELECT 'item' AS what, id, profile_id, sealed_blob_id AS blob_id FROM item
                               WHERE sealed_blob_id IS NOT NULL AND purged_at IS NULL AND integrity_failed_at IS NULL
                              UNION ALL SELECT 'report', id, profile_id, blob_id FROM report) t
              JOIN blob b ON b.id = t.blob_id AND b.deleted_at IS NULL
              LEFT JOIN integrity_check c ON c.blob_id = t.blob_id"""


def _rehash() -> None:
    with transaction() as conn:
        total = value(conn, f"SELECT count(*) FROM ({_LOCKED}) n")
        due = all_rows(conn, f"{_LOCKED} ORDER BY c.checked_at NULLS FIRST, t.blob_id LIMIT %s",
                       (max(SAMPLE, math.ceil(total / ROUND)),))
    failed = 0
    for target in due:
        try:
            with transaction() as conn:       # one file at a time, so one that cannot be read holds nothing else back
                _rehash_one(conn, target)
        except Exception:  # noqa: BLE001 - storage may be away; the rest are still tried
            log.exception("could not re-hash %s %s", target["what"], target["id"])
            failed += 1
    if failed:
        raise RuntimeError(f"{failed} locked files could not be checked")


def _rehash_one(conn: Conn, target: dict) -> None:
    if target["what"] == "item":
        from correl8 import items
        items.verify(conn, ledger.SYSTEM, one(conn, "SELECT * FROM item WHERE id = %s", (target["id"],)))
    else:
        matches = store.matches(store.get(conn, target["blob_id"]))
        ledger.record(conn, ledger.SYSTEM, "REPORT_VERIFIED", "report", target["id"], target["profile_id"], matches=matches)
        if not matches:
            message = "A stored report no longer matches its hash. Do not send it on, and ask an administrator to look."
            alerts.tell_owner(conn, target["profile_id"], "INTEGRITY", message, str(target["id"]))
            alerts.tell_admins(conn, "INTEGRITY", message, target["profile_id"])
    conn.execute("""INSERT INTO integrity_check (blob_id) VALUES (%s)
                    ON CONFLICT (blob_id) DO UPDATE SET checked_at = now()""", (target["blob_id"],))


@jobs.handler("daily")
def daily(payload: dict) -> None:
    """Safe to run twice: alerts are not repeated while unread. One step failing does not skip the others."""
    broken = []
    # The check comes before the anchor, so the anchor covers the row that records it.
    for step in (_check_ledger, _anchor, _dump_originals, _trash, _due_for_deletion, _locks_ending, _stale_claims, _end_sessions, _rehash):
        try:
            step()
        except Exception:  # noqa: BLE001
            log.exception("upkeep step %s failed", step.__name__)
            broken.append(step.__name__.lstrip("_"))
    if broken:
        raise RuntimeError("upkeep did not finish: " + ", ".join(broken))


# -- health ---------------------------------------------------------------------------------------------------

def _database(conn: Conn) -> tuple[bool, str]:
    row = one(conn, """SELECT current_setting('server_version') AS version,
                              has_table_privilege(current_user, 'ledger', 'UPDATE, DELETE, TRUNCATE, INSERT')
                              OR (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS can_rewrite""")
    ran = {r["name"] for r in all_rows(conn, "SELECT name FROM schema_migration")}
    pending = [name for name, _ in migrate.migration_files() if name not in ran]
    if pending:
        return False, f"{len(pending)} schema changes have not been applied. Run `correl8 migrate`."
    if row["can_rewrite"]:
        return False, "Correl8 is connected as a role that can rewrite the ledger. Point CORREL8_DATABASE_URL at its own role."
    return True, f"PostgreSQL {row['version'].split()[0]}. Correl8's role can only add to the ledger."


def _storage(conn: Conn) -> tuple[bool, str]:
    s = settings()
    host, _, port = s.s3_endpoint.rpartition(":")
    if not host:
        host, port = s.s3_endpoint, "443" if s.s3_secure else "80"
    try:
        socket.create_connection((host.strip("[]"), int(port)), timeout=3).close()    # the client itself waits minutes
    except OSError:
        return False, "The storage server does not answer. Check that it is running and CORREL8_S3_ENDPOINT."
    missing = [n for n in (store.POSSIBLES, *store.LOCKED) if not store.client().bucket_exists(store.bucket(n))]
    if missing:
        return False, f"These buckets are missing: {', '.join(store.bucket(n) for n in missing)}. Run `correl8 migrate`."
    unlocked = [n for n in store.LOCKED if not store.lock_enabled(n)]
    if unlocked:
        return False, f"Object lock is off on {', '.join(store.bucket(n) for n in unlocked)}, so evidence there can be deleted."
    return True, "All three buckets are there, and object lock is on for sealed evidence and reports."


def _probe_sandbox() -> tuple[bool, str]:
    with tempfile.NamedTemporaryFile(prefix="c8-probe-") as f:
        f.write(b"probe\n")
        f.flush()
        try:
            with sandbox.run("text", f.name) as (result, _):
                return sandbox.protection(result)
        except sandbox.SandboxError as exc:
            return False, str(exc)


def _sandbox(conn: Conn) -> tuple[bool, str]:
    """A real file through the real reader. A parser that is down would keep this page waiting, so it gets 10 seconds."""
    answer: list = []
    probe = threading.Thread(target=lambda: answer.append(_probe_sandbox()), daemon=True)
    probe.start()
    probe.join(10)
    return answer[0] if answer else (False, "The parser service did not answer. Check that it is running.")


def _worker(conn: Conn) -> tuple[bool, str]:
    row = one(conn, f"""SELECT
          (SELECT count(*) FROM job WHERE state = 'QUEUED' AND coalesce(not_before, created_at) < now() - interval '5 minutes') AS waiting,
          (SELECT count(*) FROM job WHERE state = 'FAILED' AND finished_at > now() - interval '1 day') AS failed,
          (SELECT count(*) FROM job WHERE state = 'RUNNING' AND started_at < now() - interval '{jobs.LONG}') AS long,
          (SELECT max(finished_at) FROM job WHERE state = 'DONE') AS last,
          EXISTS (SELECT 1 FROM job WHERE kind = 'daily' AND created_at BETWEEN now() - interval '26 hours' AND clock_timestamp()) AS daily""")
    failed = f" {row['failed']} jobs failed in the last day: see the worker's log." if row["failed"] else ""
    if row["waiting"]:
        return False, f"{row['waiting']} jobs have waited more than five minutes. Start `correl8 worker`.{failed}"
    if row["long"]:
        return False, (f"{row['long']} {'job has' if row['long'] == 1 else 'jobs have'} been running for more than ten minutes. A job whose "
                       f"worker stopped is taken again at once by the next one. If none is running, start `correl8 worker`.{failed}")
    if not row["daily"]:
        return False, f"The daily upkeep has not run in the last day. Start `correl8 worker`.{failed}"
    last = f" The last job finished on {row['last']:%Y-%m-%d at %H:%M} UTC." if row["last"] else ""
    return not row["failed"], f"Jobs are being taken.{last}{failed}"


def _anchored(conn: Conn) -> tuple[bool, str]:
    row = one(conn, """SELECT a.seq, a.created_at, a.created_at > now() - interval '26 hours' AS recent,
                              a.seq = (SELECT max(seq) FROM ledger) AS at_head
                         FROM ledger_anchor a ORDER BY a.seq DESC LIMIT 1""")
    if row is None:
        return False, "No copy of the ledger's head is in locked storage yet. Run `correl8 ledger anchor`."
    # How much is not under a locked copy yet, in numbers. A cut or a rewrite of those rows would pass the check.
    open_ = ledger.unprotected(conn)
    waiting = bool(open_["rows"]) and value(conn, "SELECT %s < now() - interval '1 hour'", (open_["since"],))
    return not waiting, (f"Row {row['seq']} was anchored on {row['created_at']:%Y-%m-%d at %H:%M} UTC. " + (
        "Every row is under a locked copy." if not open_["rows"] else
        f"{open_['rows']} {'row' if open_['rows'] == 1 else 'rows'} since then {'is' if open_['rows'] == 1 else 'are'} not yet protected, "
        f"the oldest from {open_['since']:%Y-%m-%d %H:%M} UTC.") + (" Start `correl8 worker`, or anchor now on Activity." if waiting else ""))


def _verified(conn: Conn) -> tuple[bool, str]:
    row = one(conn, """SELECT at, detail, at BETWEEN now() - interval '26 hours' AND clock_timestamp() AS recent FROM ledger
                        WHERE action = 'LEDGER_VERIFIED' ORDER BY seq DESC LIMIT 1""")
    if row is None:
        return False, "The ledger has not been checked yet. Check it on this page or run `correl8 ledger verify`."
    when = f"{row['at']:%Y-%m-%d at %H:%M} UTC"
    if not row["detail"].get("intact"):
        return False, f"The check on {when} found changes to the ledger. Run `correl8 ledger verify` for the rows."
    back = row["detail"].get("clock_back")
    return row["recent"], f"Intact when checked on {when}, {row['detail'].get('rows')} rows." + (
        f" {back} {'row has' if back == 1 else 'rows have'} an earlier time than the row before: this computer's clock was set back." if back else "")


def _keys(conn: Conn) -> tuple[bool, str]:
    from correl8 import keys
    s = settings()
    said = keys.wrong(conn)             # compared with the check value the database keeps, not found out on the day a file is wanted
    if said:
        return False, said
    away = keys.missing(conn)
    if away:
        return False, (f"Key {', '.join(sorted(away))} is missing, so {sum(away.values())} stored files under it cannot be opened. Restore it "
                       "to CORREL8_KEK_RETIRED.")
    return True, (f"New files are sealed under key {s.kek_id}, check value {keys.active_check()}. Every key that stored files need is present "
                  "and is the one the database knows.")


def _https(conn: Conn) -> tuple[bool, str]:
    url = settings().base_url
    if url.startswith("https://"):
        return True, f"It is reached at {url}."
    if urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1"):
        return True, f"It is reached from this computer only, at {url}. Put it behind HTTPS before anybody uses it from another one."
    return False, (f"{url} is not encrypted, so passwords and evidence can be read on the way. Put it behind a proxy that speaks HTTPS, and set "
                   "CORREL8_BASE_URL to the https address.")


CHECKS = (("database", "Database", _database), ("storage", "Storage and object lock", _storage),
          ("sandbox", "File reader is offline", _sandbox), ("worker", "Worker", _worker),
          ("anchor", "Last ledger anchor", _anchored), ("ledger", "Last ledger check", _verified),
          ("backup", "Last backup", backup.health_last), ("backup_check", "Last backup check", backup.health_check),
          ("addresses", "Where people sign in from", audit.health_addresses), ("signing", "Signing key", audit.health_signing),
          ("keys", "Encryption keys", _keys), ("partners", "Other firms", partners.health), ("https", "Encrypted connection", _https))


def health(conn: Conn, only=None) -> list[dict]:
    """Every check, or those with a key in `only`."""
    out = []
    for key, label, check in CHECKS:
        if only is not None and key not in only:
            continue
        try:
            with conn.transaction():          # one check that fails must not take the next ones with it
                ok, detail = check(conn)
        except Exception as exc:  # noqa: BLE001 - a health page reports, it does not fail
            log.exception("health check %s failed", key)
            ok, detail = False, f"This check could not run ({type(exc).__name__}). Look at the server's log."
        out.append({"key": key, "label": label, "ok": bool(ok), "detail": detail})
    return out
