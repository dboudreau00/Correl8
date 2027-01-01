"""Automatic backups: making them on a schedule, checking them, thinning them out, and saying so when it does not work.

A run copies the database first, in one snapshot, and then the stored files that snapshot names (docs/design/backup.md).
Everything is recorded in the ledger, which is also where Health and the schedule read it from."""
from __future__ import annotations

import datetime as dt
import errno
import json
import logging
import os
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from correl8 import __version__, accounts, alerts, backup_set, crypto, jobs, ledger, store
from correl8.backup_set import CATALOGUE, DATABASE, PART, Checked, Run
from correl8.config import ConfigError, settings
from correl8.db import Conn, all_rows, one, transaction, value
from correl8.errors import Refused, conflict

log = logging.getLogger("correl8.backup")
ONE_AT_A_TIME = 824004
MARKER = ".correl8-backup"
#: The newest backup is read from end to end this often.
CHECK_DAYS = 7
#: A row that is further in the future than this was written while the clock stood ahead. It says nothing of how long ago it was.
_SLIP = dt.timedelta(minutes=-5)
#: After a failure it is tried again this soon, or at the next interval when that is sooner.
AGAIN = dt.timedelta(hours=1)
#: Left free on the disk of the backup folder, which may be the disk the database is on.
RESERVE = 512 * 1024 * 1024
#: Storage keeps milliseconds of a lock's date, and the record microseconds.
SLACK = dt.timedelta(seconds=1)

Say = Callable[[str], None]


def _quiet(_: str) -> None: ...


def alive() -> None:
    """A sign of life for the container's health check."""
    Path(tempfile.gettempdir(), "correl8-backup.alive").touch()


def size_words(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def many(n: int, thing: str) -> str:
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


# -- making one -----------------------------------------------------------------------------------------------

@contextmanager
def _alone(url: str) -> Iterator[Conn]:
    """One backup at a time. The connection holds the lock, and its loss ends the run."""
    with psycopg.connect(url, autocommit=True, row_factory=dict_row, options="-c timezone=UTC") as guard:
        if not value(guard, "SELECT pg_try_advisory_lock(%s)", (ONE_AT_A_TIME,)):
            raise Refused(409, "A backup is being made or checked already. Try again when it is done.", code="busy")
        yield guard


def folder_of(given: str | Path | None) -> Path:
    """The backup folder, only if it is the one that was prepared: the empty folder under a disk that is not mounted is not."""
    if not (given or settings().backup_dir):
        raise conflict("No backup folder is set. Run ./install.sh --configure, or set CORREL8_BACKUP_DIR.")
    folder = Path(given or settings().backup_dir)
    try:
        if (folder / MARKER).is_file():
            return folder
    except OSError as exc:
        raise conflict(f"The backup folder cannot be looked into: {_disk_says(exc)}") from exc
    raise conflict(f"The backup folder is not the one that was prepared: there is no {MARKER} file in it. Check that its disk is mounted, "
                   "then restart the backup service (docker compose restart backup). ./install.sh --configure prepares a new folder.")


def _disk_says(exc: OSError) -> str:
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return "The backup folder is full. Free some space, choose another folder or keep fewer backups (./install.sh --configure)."
    if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
        return "Correl8 cannot write to the backup folder. Check that its disk is not read-only and that the folder belongs to user 10001."
    return f"The disk of the backup folder answered with an error ({exc.strerror}). Check the disk."


def _why(exc: Exception) -> str:
    """What went wrong, safe to show and to keep."""
    if isinstance(exc, Refused):
        return exc.message
    if isinstance(exc, store.Away):
        return str(exc)
    if isinstance(exc, OSError):
        return _disk_says(exc)
    if isinstance(exc, psycopg.OperationalError):
        return "The database stopped answering while the backup was made."
    return f"It stopped on an error ({type(exc).__name__}). The log of the backup service says more."


def run(folder: str | Path | None = None, *, keep: int | None = None, reread: bool = False, url: str | None = None, say: Say = _quiet) -> dict:
    """Make one backup, check it, and only then record it and thin out old ones. Raises when it could not be made, after that
    has been recorded and the administrators told. `reread` looks at every file copied before, and copies again what is damaged."""
    url, began = url or settings().database_url, time.monotonic()
    with _alone(url) as guard:
        try:
            place = folder_of(folder)
            made = _make(guard, place, url, keep or settings().backup_keep, reread or _last_check_failed(guard), say)
        except Exception as exc:
            _failed(url, exc)
            if isinstance(exc, Refused):
                raise
            raise conflict(_why(exc)) from exc
        made["seconds"] = round(time.monotonic() - began, 1)
        unmarked = made.pop("unmarked")
        with guard.transaction():
            ledger.record(guard, ledger.SYSTEM, "BACKUP_MADE", **{k: v for k, v in made.items() if k != "folder"})
            if made["incomplete"]:
                alerts.tell_admins(guard, "BACKUP_INCOMPLETE", "The last backup was made, but some stored files were gone, damaged or not locked as "
                                   "they should be. Run `correl8 backup run` for the list, and check the storage server.")
        _mark(guard, unmarked)
        _thin_out(guard, Path(made["folder"]).parent.parent, keep or settings().backup_keep)
        if value(guard, "SELECT 1 FROM blob WHERE deleted_at IS NOT NULL AND removed_at IS NULL LIMIT 1"):
            jobs.enqueue(guard, "remove_files", {})         # what had to wait while this copied
    return made


def _make(guard: Conn, folder: Path, url: str, keep: int, reread: bool, say: Say) -> dict:
    guard.execute("SELECT pg_advisory_lock(%s)", (store.COPYING,))       # a deletion in hand ends first
    with psycopg.connect(url, row_factory=dict_row, options=backup_set.SESSION) as conn:
        conn.isolation_level, conn.read_only = psycopg.IsolationLevel.REPEATABLE_READ, True
        place = _own(conn, folder)
        head = one(conn, "SELECT seq, hash FROM ledger ORDER BY seq DESC LIMIT 1")
        blobs = all_rows(conn, """SELECT id::text AS id, sha256, size, bucket, object_key, version_id, locked_until, wrapped_key, kek_id FROM blob
                                   WHERE deleted_at IS NULL AND removed_at IS NULL ORDER BY created_at, id""")
        _keys_open(conn, blobs)
        backup_set.make_folder(place / "runs")
        for left in (place / "runs").glob(f"*{PART}"):                    # by a run that was stopped
            shutil.rmtree(left)
        before, _ = backup_set.runs(place)
        if len(before) > keep:
            thin(place, keep)
            before = before[-keep:]
        known = _trusted(before[-1]) if before else {}
        new = [b for b in blobs if b["id"] not in known or not backup_set.stored(place, b["id"]).exists()]
        last = next(f["size"] for f in before[-1].manifest["files"] if f["name"] == DATABASE) if before else \
            value(conn, "SELECT pg_database_size(current_database())") // 4
        _room(place, sum(b["size"] for b in new) + last * 2)
        say(f"Copying the database and {many(len(new), 'stored file')} not in a backup yet ({size_words(sum(b['size'] for b in new))}).")
        secret, key = backup_set.new_secret()
        intact = ledger.verify(conn, check_anchors=False).intact
        name = _name(max((p.name for p in (place / "runs").iterdir()), default=""))
        part = place / "runs" / (name + PART)
        part.mkdir(mode=0o750)
        brought: list[Path] = []
        try:
            files = [backup_set.write_sealed(part, DATABASE, backup_set.dump(conn, alive), secret)]
            migrations = [[r["name"], bytes(r["sha256"]).hex()] for r in all_rows(conn, "SELECT name, sha256 FROM schema_migration ORDER BY name")]
            conn.rollback()                                               # a snapshot held for hours would keep the database from tidying up
            copy = _Copy(place, known, reread, brought)
            for blob in blobs:
                copy.take(blob)
                alive()
            files.append(backup_set.write_sealed(part, CATALOGUE, [_catalogue(head["seq"], copy)], secret))
            backup_set.write_manifest(part, {
                "format": backup_set.FORMAT, "run": name, "made_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "correl8": __version__,
                "ledger": {"row": head["seq"], "hash": head["hash"].hex(), "intact": intact}, "migrations": migrations, "key": key,
                "previous": before[-1].sha256.hex() if before else None, "files": files,
                "objects": [[i, size, sha] for i, (size, sha) in copy.have.items()]}, secret)
            checked = backup_set.check(backup_set.load(part), only=set(), tick=alive)       # each new file was read back as it was copied
            backup_set.refuse_if_wrong(checked, "The backup folder gave back something else than was written to it. Check the disk.")
            value(guard, "SELECT 1")                                      # still holding the lock, so nothing was deleted meanwhile
            os.rename(part, place / "runs" / name)
        except BaseException as exc:
            shutil.rmtree(part, ignore_errors=True)
            if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
                for path in brought:                                      # a full disk stops more than the backup
                    path.unlink(missing_ok=True)
            raise
    guard.execute("SELECT pg_advisory_unlock(%s)", (store.COPYING,))
    done = backup_set.load(place / "runs" / name)
    with guard.transaction():
        guard.execute("SELECT set_config('correl8.trash', 'on', true)")           # what is in the trash is marked there too
        marked = {r["id"] for r in all_rows(guard, """SELECT coalesce(sealed_blob_id, blob_id)::text AS id FROM item
                                                       WHERE integrity_failed_at IS NOT NULL OR purged_at IS NOT NULL""")}
    unmarked = [i for i in copy.lost if i not in marked]
    for line in copy.words():
        say(line)
    return {"run": name, "folder": str(done.folder), "manifest": done.sha256.hex(), "row": head["seq"], "row_hash": head["hash"].hex(),
            "ledger_intact": intact, "files": len(done.objects), "bytes": done.size, "new_files": len(brought), "new_bytes": copy.bytes + sum(
                f["size"] for f in files), "missing": len(copy.missing), "incomplete": bool(unmarked or copy.loose), "unmarked": unmarked}


def _name(newest: str) -> str:
    """The time, and always after the last one, whatever was done to the clock."""
    shape = "%Y-%m-%dT%H%M%SZ"
    now = dt.datetime.now(dt.UTC)
    try:
        now = max(now, dt.datetime.strptime(newest, shape).replace(tzinfo=dt.UTC) + dt.timedelta(seconds=1))
    except ValueError:
        pass
    return now.strftime(shape)


def _trusted(newest: Run) -> dict[str, tuple[int, str]]:
    """What the run before says its files are, if nobody changed it. Otherwise every file is read again."""
    try:
        newest.secret()
        return newest.objects
    except (crypto.Tampered, backup_set.WrongKey):
        return {}


def _keys_open(conn: Conn, blobs: list[dict]) -> None:
    """A backup made under the wrong key is worth nothing, and would push out the good ones."""
    try:
        for blob in {b["kek_id"]: b for b in blobs}.values():
            store.file_key(blob)
        for row in all_rows(conn, "SELECT totp_secret FROM app_user"):
            accounts._open_totp(row["totp_secret"])
    except crypto.Tampered as exc:
        raise conflict("CORREL8_KEK is not the key that the stored files and accounts are under, so no backup was made with it. Put the right key "
                       "back in .env.") from exc


def _room(place: Path, needed: int) -> None:
    free = shutil.disk_usage(place).free
    if free < needed + RESERVE:
        raise conflict(f"The backup folder has {size_words(free)} free. This backup may need {size_words(needed)}, and {size_words(RESERVE)} are always left "
                       "free. Make some space, choose another folder or keep fewer backups (./install.sh --configure).")


class _Copy:
    """The stored files of one run. A file is asked for by the key and version on its record, never found by listing."""

    def __init__(self, place: Path, known: dict[str, tuple[int, str]], reread: bool, brought: list[Path]):
        self.place, self.known, self.reread, self.brought = place, known, reread, brought
        self.have: dict[str, tuple[int, str]] = {}
        self.locks: dict[str, str] = {}         # where storage has a later date than the record
        self.lost: list[str] = []               # not in storage, or damaged there
        self.missing: list[str] = []            # and in no earlier backup either
        self.loose: list[str] = []              # not locked as the record says
        self.bytes = 0

    def take(self, blob: dict) -> None:
        file_id, path = blob["id"], backup_set.stored(self.place, blob["id"])
        try:
            size, until = store.look(blob["bucket"], blob["object_key"], blob["version_id"])
            self._lock(blob, until)
        except crypto.Tampered:
            size = None
            self.lost.append(file_id)
        entry = self._held(path, blob)
        if entry is None and size is not None:
            entry = self._fetch(path, blob)
        if entry:
            self.have[file_id] = entry
        else:
            self.missing.append(file_id)

    def _lock(self, blob: dict, until: dt.datetime | None) -> None:
        if blob["bucket"] not in store.LOCKED:
            return
        if until is None or until < blob["locked_until"] - SLACK:
            self.loose.append(blob["id"])
        elif until > blob["locked_until"] + SLACK:
            self.locks[blob["id"]] = until.isoformat()

    def _held(self, path: Path, blob: dict) -> tuple[int, str] | None:
        """The copy an earlier run made, if it is good."""
        try:
            size = path.stat().st_size
            entry = self.known.get(blob["id"])
            return entry if entry and entry[0] == size and not self.reread else backup_set.opens(path, blob)
        except (FileNotFoundError, crypto.Tampered):
            return None

    def _fetch(self, path: Path, blob: dict) -> tuple[int, str] | None:
        """Copied, and read back from the folder until the bytes that were taken in come out."""
        backup_set.make_folder(path.parent)
        try:
            with backup_set.new_file(path) as out:
                sent = backup_set.Hashed(out)
                for chunk in store.raw(blob):
                    sent.write(chunk)
        except crypto.Tampered:                 # gone since it was looked at
            self.lost.append(blob["id"])
            return None
        self.brought.append(path)
        try:
            entry = backup_set.opens(path, blob)
        except crypto.Tampered:
            if backup_set.as_it_lies(path) != (sent.size, sent.sha.hexdigest()):
                raise conflict("The backup folder gave back something else than was written to it. Check the disk.") from None
            path.unlink()                       # as damaged in storage as it is here
            self.brought.remove(path)
            self.lost.append(blob["id"])
            return None
        self.bytes += entry[0]
        return entry

    def words(self) -> list[str]:
        return [f"Stored file {i} is {what}." for ids, what in (
            (self.missing, "gone or damaged in storage and in no earlier backup, so it is not in this one"),
            ([i for i in self.lost if i not in set(self.missing)], "gone or damaged in storage. The backup still has it"),
            (self.loose, "not locked in storage as its record says")) for i in ids]


def _catalogue(row: int, copy: _Copy) -> bytes:
    """What storage knows and the database does not: the anchors up to the last ledger row in the backup, and earlier restores."""
    kept = store.restores()
    left = {v for body in kept.values() for _, v in ledger._read_restore(body).get("left_behind", [])}
    anchors = {}
    for key in sorted(store.list_anchors()):
        if (ledger._row_of(key) or row + 1) <= row and (body := store.read_anchor(key, left)) is not None:
            anchors[key] = body.decode("utf-8", "replace")
            alive()
    return json.dumps({"base_url": settings().base_url, "bucket_prefix": settings().bucket_prefix, "locks": copy.locks,
                       "missing": [{"id": i} for i in copy.missing], "anchors": anchors,
                       "restores": {key: body.decode("utf-8", "replace") for key, body in kept.items()}}).encode() + b"\n"


def _mark(guard: Conn, lost: list[str]) -> None:
    """An exhibit whose file is gone is marked, and its owner told, the way the daily check does it."""
    from correl8 import items
    with guard.transaction():
        guard.execute("SELECT set_config('correl8.trash', 'on', true)")       # a file is lost in the trash too
        found = all_rows(guard, """SELECT * FROM item WHERE coalesce(sealed_blob_id, blob_id)::text = ANY(%s) AND purged_at IS NULL
                                      AND integrity_failed_at IS NULL""", (lost,))
    for item in found:
        try:
            with guard.transaction():
                guard.execute("SELECT set_config('correl8.trash', 'on', true)")
                items.verify(guard, ledger.SYSTEM, item)
        except (Refused, store.Away):
            log.exception("could not check item %s", item["id"])


def _failed(url: str, exc: Exception) -> None:
    """On record and told, if the database is there to tell. If it is not, the worker notices that a backup is late."""
    if isinstance(exc, Refused) and exc.code == "empty":
        return
    if not isinstance(exc, Refused | OSError | store.Away | psycopg.OperationalError):       # those say it all in `_why`
        log.error("the backup failed", exc_info=exc)
    try:
        with psycopg.connect(url, row_factory=dict_row) as conn:
            ledger.record(conn, ledger.SYSTEM, "BACKUP_FAILED", reason=_why(exc))
            alerts.tell_admins(conn, "BACKUP_FAILED", f"A backup could not be made. {_why(exc)}")
    except psycopg.Error:
        log.exception("the failed backup could not be recorded")


# -- thinning -------------------------------------------------------------------------------------------------

def thin(place: Path, keep: int) -> dict:
    """Remove the oldest runs over the number to keep, then the stored files no remaining run names. A run that cannot be read might
    need any of them, so while there is one no file goes."""
    good, bad = backup_set.runs(place)
    removed = []
    for old in good[:-max(1, keep)]:
        parted = old.folder.with_name(old.name + PART)      # never half a run under a finished name
        os.rename(old.folder, parted)
        shutil.rmtree(parted)
        removed.append(old.name)
    good, files = good[len(removed):], 0
    if good and not bad and all(_trusted(r) or not r.objects for r in good):
        named = {i for r in good for i in r.objects}
        for path in (place / "objects").glob("*/*"):
            if path.name.removesuffix(PART) not in named or path.name.endswith(PART):
                path.unlink()
                files += 1
    return {"runs": removed, "files": files, "unreadable": sorted(bad)}


def _thin_out(guard: Conn, place: Path, keep: int) -> None:
    try:
        gone = thin(place, keep)
    except OSError:
        log.exception("old backups could not be removed")
        return
    if gone["unreadable"]:
        log.warning("these backups cannot be read, so no stored file is removed while they are there: %s", ", ".join(gone["unreadable"]))
    if gone["runs"]:
        with guard.transaction():
            ledger.record(guard, ledger.SYSTEM, "BACKUPS_REMOVED", runs=gone["runs"], files=gone["files"], kept=keep)


# -- checking -------------------------------------------------------------------------------------------------

def verify(folder: str | Path | None = None, *, url: str | None = None) -> Checked:
    """Read the newest backup in a folder, or the one given, from end to end. With the live database at hand its manifest is also
    compared with the ledger, and the result recorded there."""
    try:
        url = url or settings().database_url
        with _alone(url) as guard:
            found = backup_set.find(_named(guard, folder))
            checked = backup_set.check(found, tick=alive)
            _compare(guard, checked)
            return checked
    except psycopg.OperationalError:
        log.warning("the database does not answer, so the backup is not compared with the ledger")
    except ConfigError:
        pass
    if not folder:
        raise conflict("Say which backup folder to check.")
    return backup_set.check(backup_set.find(Path(folder)))


def _own(conn: Conn, folder: Path) -> Path:
    """This installation's part of the backup folder: named by the first row of its ledger, which a restored copy shares."""
    first = value(conn, "SELECT hash FROM ledger ORDER BY seq LIMIT 1")
    if first is None:
        raise Refused(409, "There is nothing to back up yet: the ledger is empty.", code="empty")
    return folder / first.hex()[:12]


def _named(conn: Conn, given: str | Path | None) -> Path:
    """A folder, or the name of one of this installation's own backups as `backup list` shows it, or nothing for the newest of them."""
    if given and (Path(given).exists() or not settings().backup_dir):
        return Path(given)
    own = _own(conn, folder_of(None))
    return own / "runs" / given if given and (own / "runs" / given).is_dir() else Path(given or own)


def _compare(guard: Conn, checked: Checked) -> None:
    found = checked.run
    if value(guard, "SELECT to_regclass('ledger')::text") is None or not value(guard, "SELECT 1 FROM ledger LIMIT 1") \
            or _own(guard, Path()).name != found.place.name:
        return                                              # another installation's
    made = one(guard, "SELECT detail FROM ledger WHERE action = 'BACKUP_MADE' AND detail->>'run' = %s ORDER BY seq DESC LIMIT 1", (found.name,))
    if made and made["detail"]["manifest"] != found.sha256.hex():
        checked.problems.append("Its manifest is not the one the ledger recorded when the backup was made.")
    with guard.transaction():
        ledger.record(guard, ledger.SYSTEM, "BACKUP_VERIFIED", run=found.name, intact=not checked.problems, files=checked.files, bytes=checked.bytes,
                      opened=checked.opened, problems=len(checked.problems), in_ledger=bool(made))
        if checked.problems:
            alerts.tell_admins(guard, "BACKUP_DAMAGED", f"Backup {found.name} did not pass its check. Stored files that are damaged in it are copied again "
                               "by the next backup. Check the disk of the backup folder.")


def _last(conn: Conn, *actions: str) -> dict | None:
    return one(conn, "SELECT seq, at, now() - at AS ago, action, detail FROM ledger WHERE action = ANY(%s) ORDER BY seq DESC LIMIT 1", (list(actions),))


def _last_check_failed(conn: Conn) -> bool:
    last = _last(conn, "BACKUP_VERIFIED")
    return last is not None and not last["detail"].get("intact")


# -- the schedule ---------------------------------------------------------------------------------------------

def serve() -> None:
    """The backup service: a backup when one is due, and now and then a full check. Runs until it is stopped."""
    alive()
    s = settings()
    if not s.backup_every_hours:
        print("Automatic backups are off. ./install.sh --configure turns them on.", flush=True)
    else:
        print(f"A backup {_every()}, {s.backup_keep} kept.", flush=True)
    noted = False
    while True:
        alive()
        try:
            noted = noted or _note_settings()
            if s.backup_every_hours and due():
                turn()
        except Refused as exc:
            if exc.code not in ("empty", "busy"):                 # not worth a word: it is asked again in half a minute
                print("\n".join([exc.message, *exc.reasons]), flush=True)
        except Exception:  # noqa: BLE001 - the database may be away for a moment
            log.exception("the backup service hit a problem and will try again")
        time.sleep(30)


def turn() -> None:
    """One backup, and a full check when the last is old or did not pass."""
    print("Backup started.", flush=True)
    print(made_words(run(say=lambda line: print(line, flush=True))), flush=True)
    with transaction() as conn:
        last = _last(conn, "BACKUP_VERIFIED")
    if last is None or not last["detail"].get("intact") or last["ago"] > dt.timedelta(days=CHECK_DAYS):
        checked = verify()
        print("The full check passed." if not checked.problems else "\n".join(["The full check did not pass.", *checked.problems]), flush=True)


def _note_settings() -> bool:
    """Turning backups off, or keeping fewer, belongs in the audit log."""
    s = settings()
    now = {"every_hours": s.backup_every_hours, "keep": s.backup_keep}
    with transaction() as conn:
        last = _last(conn, "BACKUP_SETTINGS")
        if last is None or {k: last["detail"].get(k) for k in now} != now:
            ledger.record(conn, ledger.SYSTEM, "BACKUP_SETTINGS", **now)
    return True


def due() -> bool:
    every = dt.timedelta(hours=settings().backup_every_hours)
    with transaction() as conn:
        bare = not _any_here(conn)
        good, tried = _last(conn, "BACKUP_MADE"), _last(conn, "BACKUP_MADE", "BACKUP_FAILED", "BACKUP_VERIFIED")
    if tried and (tried["action"] == "BACKUP_FAILED" or tried["detail"].get("intact") is False):
        return tried["ago"] >= min(AGAIN, every)
    return bare or good is None or not _SLIP < good["ago"] < every


def _any_here(conn: Conn) -> bool:
    """Whether the folder has a backup of this installation. After a restore, or with another folder set, the first is due at once."""
    try:
        return any(not p.name.endswith(PART) for p in (_own(conn, folder_of(None)) / "runs").glob("*"))
    except Refused:
        return False


# -- saying how it stands -------------------------------------------------------------------------------------

def made_words(made: dict) -> str:
    return (f"Backup {made['run']} is made and checked: {many(made['files'], 'stored file')} and the database, {size_words(made['bytes'])}, of which "
            f"{size_words(made['new_bytes'])} new, in {made['seconds']} s. It holds the ledger up to row {made['row']}.")


def key_words(found: Run) -> str:
    """Whether the key on this machine is the one of this backup. Nothing when there is no key here."""
    try:
        found.secret()
        return "opens with the "
    except ConfigError:
        return ""
    except backup_set.WrongKey:
        return "NEEDS ANOTHER KEY, "
    except crypto.Tampered:
        return "CHANGED AFTER IT WAS MADE, "


def _every() -> str:
    hours = settings().backup_every_hours
    return "every hour" if hours == 1 else f"every {hours} hours"


def _when(row: dict) -> str:
    return f"{row['at']:%Y-%m-%d at %H:%M} UTC"


def late(conn: Conn) -> bool:
    """More than two intervals since the last good backup, or since backups were turned on or the ledger was restored."""
    last = _last(conn, "BACKUP_MADE", "BACKUP_SETTINGS", "LEDGER_RESTORED")
    return last is None or not _SLIP < last["ago"] <= 2 * dt.timedelta(hours=settings().backup_every_hours)


def watch(up_for: float) -> None:
    """For the worker, now and then: a backup service that is dead cannot say so itself. `up_for` is how many seconds the worker has
    run: after a machine was off, the service gets an hour to catch up."""
    if not settings().backup_every_hours or up_for < 3600:
        return
    with transaction() as conn:
        if late(conn):
            alerts.tell_admins(conn, "BACKUP_LATE", "No backup has been made for more than two intervals. Check that the backup service is running "
                               "(./install.sh --status) and that the backup folder can be written to.")


def health_last(conn: Conn) -> tuple[bool, str]:
    s = settings()
    if not s.backup_every_hours:
        return False, "Automatic backups are off. A failed disk would lose every case. Turn them on with ./install.sh --configure."
    good, bad = _last(conn, "BACKUP_MADE"), _last(conn, "BACKUP_FAILED")
    plan = f" One is made {_every()}, and {s.backup_keep} are kept."
    if bad and (good is None or bad["seq"] > good["seq"]):
        return False, f"The backup on {_when(bad)} failed. {bad['detail'].get('reason', '')} " + (
            f"The last good one is from {_when(good)}." if good else "There is no good one yet.")
    if good is None:
        return False, "No backup has been made yet. The backup service makes the first within a few minutes of starting."
    d = good["detail"]
    said = f"Made on {_when(good)}: {many(d['files'], 'stored file')} and the database, {size_words(d['bytes'])}, up to ledger row {d['row']}."
    if good["ago"] <= _SLIP:
        return False, f"{said} That is in the future: this computer's clock stood ahead then, or is behind now. Check the clock. A new backup is made all the same."
    if late(conn):
        return False, f"{said} That is more than two intervals ago. Check that the backup service is running."
    if d.get("incomplete"):
        return False, f"{said} Some stored files were gone, damaged or not locked. Run `correl8 backup run` for the list."
    if d.get("missing"):
        said += f" Not in it, because they were already marked as damaged: {d['missing']}."
    return True, said + plan


def health_check(conn: Conn) -> tuple[bool, str]:
    last = _last(conn, "BACKUP_VERIFIED")
    if last is None:
        return False, "No backup has been checked from end to end yet." + (
            " Automatic backups are off." if not settings().backup_every_hours else " The first check follows the first backup.")
    d = last["detail"]
    if not d.get("intact"):
        return False, f"Backup {d.get('run')} did not pass its check on {_when(last)}: {many(d.get('problems', 0), 'problem')}. Run `correl8 backup verify` for the list."
    return _SLIP < last["ago"] <= dt.timedelta(days=2 * CHECK_DAYS), f"Backup {d.get('run')} was read from end to end on {_when(last)}. " + (
        f"All {d.get('files')} files opened and matched." if d.get("opened") else f"All {d.get('files')} files are as they were written.")
