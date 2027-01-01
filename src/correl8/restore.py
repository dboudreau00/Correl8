"""Putting a backup back, into an empty installation only. It says done when every file has been read back from storage and the
ledger agrees with its anchors, and not before. docs/design/backup.md says what each step is for."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from correl8 import backup_set, crypto, ledger, store
from correl8 import migrate as schema
from correl8.backup import SLACK, many, size_words
from correl8.backup_set import DATABASE, Checked, Run
from correl8.config import owner_database_url, settings
from correl8.db import Conn, all_rows, one, value
from correl8.errors import conflict

#: If one of these has a row, somebody has used the installation.
USED = ("app_user", "profile", "item", "blob", "ledger")
AGAIN = "Nothing in the backup was changed. Put right what is named here, then run the same command again."


def restore(folder: str | Path, *, keep_storage: bool = False, owner_url: str | None = None, app_url: str | None = None,
            say: Callable[[str], None] = print) -> dict:
    owner_url, app_url = owner_url or owner_database_url(), app_url or settings().database_url
    run = backup_set.find(Path(folder))
    said = run.manifest
    say(f"Backup {run.name}, made by Correl8 {said['correl8']}. Its ledger ends at row {said['ledger']['row']}.")
    _can_read(run)
    with psycopg.connect(owner_url, row_factory=dict_row, options="-c timezone=UTC") as conn:
        _unused(conn)
    say("Checking the whole backup before anything is touched.")
    checked = backup_set.check(run)
    if not checked.opened and not checked.problems:
        raise conflict("A restore needs the key. Set CORREL8_KEK to the copy you stored when Correl8 was installed.")
    backup_set.refuse_if_wrong(checked, "This backup cannot be restored as it is, and nothing was changed. An older one in the same folder may be whole: name its folder.")
    say(f"It is whole: {many(checked.files, 'file')}, {size_words(checked.bytes)}.")
    there = _storage(run, checked, keep_storage)
    _schema(owner_url, app_url, dict(said["migrations"]))
    store.ensure_buckets()
    say(f"Putting {many(len(run.objects), 'stored file')} back.")
    files = _files(run, checked, there)
    _anchors(checked)
    say("Loading the database.")
    done = _database(owner_url, run, checked, files, there)
    schema.migrate(owner_url, app_url)
    with psycopg.connect(app_url, row_factory=dict_row, options="-c timezone=UTC") as conn:
        verdict = ledger.verify(conn)
        ledger.record(conn, ledger.SYSTEM, "LEDGER_VERIFIED", intact=verdict.intact, rows=verdict.rows, anchors=verdict.anchors,
                      problems=len(verdict.problems))
    if not verdict.intact and said["ledger"]["intact"]:
        raise conflict("The files and the database are back, but the ledger does not pass its check. Do not work with this installation.", verdict.problems)
    return done | {"run": run.name, "row": said["ledger"]["row"], "intact": verdict.intact, "rows": verdict.rows, "anchors": verdict.anchors,
                   "missing": [m["id"] for m in checked.catalogue["missing"]]}


# -- before anything is touched -------------------------------------------------------------------------------

def _can_read(run: Run) -> None:
    ours = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in schema.migration_files()}
    if strange := [name for name, sha in run.manifest["migrations"] if ours.get(name) != sha]:
        raise conflict(f"This backup was made by another version of Correl8 ({run.manifest['correl8']}). Install that version or a later one, and "
                       "restore with it.", [f"{name} is not part of this version" for name in strange[:5]])


def _unused(conn: Conn) -> None:
    used = [t for t in USED if value(conn, "SELECT to_regclass(%s)::text", (f"public.{t}",)) and
            value(conn, sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(sql.Identifier(t)))]
    if used:
        raise conflict("This installation already holds data, and a restore only goes into an empty one. Nothing was changed.",
                       ["On a new machine, or in a new folder, run ./install.sh --restore FOLDER.",
                        "To throw away what is here first: ./install.sh --uninstall"])
    others = value(conn, """SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()
                               AND backend_type = 'client backend'""")
    if others:
        raise conflict("Something else is connected to the database. Stop the app, worker and backup services, then run this again.")


def _storage(run: Run, checked: Checked, keep: bool) -> dict[tuple[str, str], list[str | None]]:
    """What storage already holds, by bucket and key. Files of this backup may be there: an earlier try was stopped."""
    ours = {(b["bucket"], b["object_key"]) for b in checked.blobs} | {(store.REPORTS, k) for part in ("anchors", "restores") for k in checked.catalogue[part]}
    there, strange = defaultdict(list), set()
    if store.client().bucket_exists(store.bucket(store.POSSIBLES)):
        store.ensure_buckets()
        for where, key, version in store.everything():
            there[where, key].append(version)
            if (where, key) not in ours and not key.startswith(store.RESTORES):
                strange.add(key)
    if strange and not keep:
        raise conflict(f"Storage is not empty: it holds {many(len(strange), 'file')} that this backup does not have. Nothing was changed.",
                       ["On a new machine, or in a new folder, run ./install.sh --restore FOLDER.",
                        "If only the database was lost and this is its own storage, add --keep-storage."])
    return there


def _schema(owner_url: str, app_url: str, wanted: dict[str, str]) -> None:
    """The tables as they were when the backup was made. What is newer is applied to the rows afterwards, as an update does."""
    with psycopg.connect(owner_url, row_factory=dict_row) as conn:
        made = value(conn, "SELECT to_regclass('public.schema_migration')::text")
        have = {r["name"] for r in all_rows(conn, "SELECT name FROM schema_migration")} if made else set()
        if have - set(wanted):
            _unused(conn)                           # asked again: the check of a large backup takes hours
            conn.execute("DROP SCHEMA public CASCADE")
            conn.execute("CREATE SCHEMA public")
    schema.migrate(owner_url, app_url, upto=set(wanted))


# -- files ----------------------------------------------------------------------------------------------------

def _files(run: Run, checked: Checked, there: dict) -> dict:
    """Every file back under its own name and lock, and read back. Returns {id: version}, and how many locks had run out."""
    versions, expired = {}, 0
    for blob in checked.blobs:
        if blob["id"] not in run.objects:
            continue
        until = _lock(blob, checked.catalogue["locks"].get(blob["id"]))
        expired += blob["bucket"] in store.LOCKED and until is None
        known = there.get((blob["bucket"], blob["object_key"]), [])
        for version in sorted(known, key=lambda v, b=blob: v != b["version_id"]):       # the one on record first
            if _as_it_should(blob | {"version_id": version}, until):
                break
        else:
            with open(backup_set.stored(run.place, blob["id"]), "rb") as file:
                version = store.put_back(blob["bucket"], blob["object_key"], file, run.objects[blob["id"]][0], until)
            if not _as_it_should(blob | {"version_id": version}, until):
                raise conflict(f"Storage gave back something else for file {blob['id']} than was put there, or did not lock it. {AGAIN}")
        versions[blob["id"]] = version
    return {"versions": versions, "expired": expired}


def _lock(blob: dict, later: str | None) -> dt.datetime | None:
    """Until when to lock it: never earlier than the record says. None when that day has passed, for storage takes no such date."""
    if blob["bucket"] not in store.LOCKED:
        return None
    until = max(blob["locked_until"], dt.datetime.fromisoformat(later)) if later else blob["locked_until"]
    return until if until > dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1) else None


def _as_it_should(blob: dict, until: dt.datetime | None) -> bool:
    try:
        locked = store.look(blob["bucket"], blob["object_key"], blob["version_id"])[1]
        store._verify(blob["bucket"], blob["object_key"], blob["version_id"], store.file_key(blob), blob["sha256"])
        return until is None or locked is not None and locked >= until - SLACK
    except crypto.Tampered:
        return False


def _anchors(checked: Checked) -> None:
    """The locked copies of the ledger's head, and the records of earlier restores. One that is there already stays."""
    until = dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(days=3650)
    for part in ("restores", "anchors"):
        for key, body in checked.catalogue[part].items():
            if body.encode() not in [store.read_version(store.REPORTS, k, v) for k, v in store.anchor_versions(key) if k == key]:
                store.put_back(store.REPORTS, key, io.BytesIO(body.encode()), len(body.encode()), until)


# -- the database ---------------------------------------------------------------------------------------------

def _database(owner_url: str, run: Run, checked: Checked, files: dict, there: dict) -> dict:
    """All of it in one transaction: an installation is restored or still empty."""
    with psycopg.connect(owner_url, row_factory=dict_row, options=backup_set.SESSION) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(824002)")                # as `migrate`
        conn.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(sql.SQL(", ").join(map(sql.Identifier, USED))))
        _unused(conn)                                                       # somebody may have started the app meanwhile
        try:
            # The rows come as they were, and the rules they were written under are not asked again. Only the owner can do this.
            conn.execute("SET LOCAL session_replication_role = replica")
        except psycopg.errors.InsufficientPrivilege as exc:
            raise conflict("The owner of the database may not load rows as they were. Give CORREL8_OWNER_DATABASE_URL a superuser for the restore.") from exc
        _load(conn, run)
        for id_, version in files["versions"].items():
            conn.execute("UPDATE blob SET version_id = %s WHERE id = %s AND version_id IS DISTINCT FROM %s", (version, id_, version))
        conn.execute("SET LOCAL session_replication_role = origin")
        jobs = conn.execute("""UPDATE job SET state = 'QUEUED', started_at = NULL, attempts = greatest(attempts - 1, 0), not_before = now()
                                WHERE state = 'RUNNING'""").rowcount
        conn.execute("UPDATE session SET revoked_at = now() WHERE revoked_at IS NULL")
        # A copy that is put back calls nobody until a master administrator of it says so: it may be a trial on a second machine.
        conn.execute("UPDATE installation SET sharing = false")
        row, hash_ = run.manifest["ledger"]["row"], run.manifest["ledger"]["hash"]
        head = one(conn, "SELECT seq, hash FROM ledger ORDER BY seq DESC LIMIT 1")
        if (head["seq"], head["hash"].hex()) != (row, hash_):
            raise conflict("The ledger in this backup does not end where its manifest says. Nothing was restored.")
        now = dt.datetime.now(dt.UTC)
        marker = f"{now:%Y%m%dT%H%M%S}-{row:012d}"
        left = [[key, version] for key, version in store.anchor_versions() if (ledger._row_of(key) or 0) > row]
        ledger.record(conn, ledger.SYSTEM, "LEDGER_RESTORED", backup=run.name, manifest=run.sha256.hex(), row=row, row_hash=hash_,
                      marker=f"{store.RESTORES}{marker}.json", files=len(files["versions"]), locks_run_out=files["expired"],
                      missing=len(checked.catalogue["missing"]), anchors_left_behind=len(left), jobs_queued_again=jobs)
        for blob in checked.blobs:
            if blob["id"] in files["versions"]:
                ledger.record(conn, ledger.SYSTEM, "FILE_RESTORED", "blob", blob["id"], backup=run.name, matches=True)
        # Last, because it cannot be taken back. Should the commit fail, the next try replaces it.
        store.write_restore(marker, json.dumps({
            "row": row, "hash": hash_, "at": now.isoformat(timespec="seconds"), "backup": run.name, "manifest": run.sha256.hex(), "left_behind": left,
            "replaces": sorted(store.restores().keys() - checked.catalogue["restores"].keys())}).encode())
    known = {(b["bucket"], b["object_key"]) for b in checked.blobs}
    return {"files": len(files["versions"]), "expired": files["expired"], "left_behind": len(left),
            "strays": sum(1 for where, key in there if (where, key) not in known and not key.startswith((store.RESTORES, store.ANCHORS)))}


def _load(conn: Conn, run: Run) -> None:
    here = backup_set.tables(conn)
    first, tables = backup_set.read_dump(backup_set.read_sealed(run.folder / DATABASE, run.secret()))
    for table, columns, rows, result in tables:
        if here.pop(table, None) != columns:
            raise conflict(f"The table {table} in this backup is not the one this version has. Nothing was restored.")
        conn.execute(sql.SQL("DELETE FROM {}").format(sql.Identifier(table)))
        with conn.cursor() as cur, cur.copy(backup_set.copy_sql(table, columns, "FROM STDIN")) as into:
            for row in rows:
                into.write(row)
        tally = backup_set.Tally()
        for _ in backup_set.copied(conn, table, columns, tally):
            pass
        if tally.said() != result:
            raise conflict(f"The database did not give back the rows of {table} as they were. Nothing was restored.")
    if here:
        raise conflict(f"This backup has no {', '.join(here)}. Nothing was restored.")
    for name, last in first["sequences"].items():
        conn.execute("SELECT setval(%s::regclass, %s)", (f"public.{name}", last))
