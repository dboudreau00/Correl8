"""What a backup is on disk: writing it, finding it, and checking it from end to end. docs/design/backup.md says why it is so.

    <installation>/objects/ab/<file id>      every stored file once, still encrypted
    <installation>/runs/<time>/database.c8   every table, compressed and encrypted under a key of this run's own
                              /catalogue.c8  encrypted: ledger anchors, lock dates, what was missing
                              /manifest.json sizes and hashes of it all, and a seal made with the key
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import hmac
import json
import os
import re
import zlib
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from psycopg import sql

from correl8 import accounts, crypto, store
from correl8.config import ConfigError, settings
from correl8.db import Conn, all_rows
from correl8.errors import Refused, conflict

FORMAT = 1
MANIFEST, DATABASE, CATALOGUE, PART = "manifest.json", "database.c8", "catalogue.c8", ".part"
_PURPOSE = b"correl8/backup/v1"
_FILE_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_HASH = re.compile(r"[0-9a-f]{64}")
#: The words of a date, a number and a byte string must not depend on how a server is set up.
SESSION = ("-c timezone=UTC -c datestyle=ISO,YMD -c intervalstyle=postgres -c extra_float_digits=1 -c bytea_output=hex "
           "-c client_encoding=UTF8 -c statement_timeout=0")


# -- files ----------------------------------------------------------------------------------------------------

def make_folder(path: Path) -> None:
    """With everything above it, and closed to all but the owner and the group."""
    if not path.is_dir():
        make_folder(path.parent)
        path.mkdir(mode=0o750, exist_ok=True)


@contextmanager
def new_file(path: Path) -> Iterator[BinaryIO]:
    """Written beside its name, settled on the disk, and only then given the name. Nobody outside the group may read it."""
    part = path.with_name(path.name + PART)
    part.unlink(missing_ok=True)
    try:
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640), "wb") as out:
            yield out
            out.flush()
            os.fsync(out.fileno())
            if hasattr(os, "posix_fadvise"):        # so that reading it back reads the disk, not memory
                os.posix_fadvise(out.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        os.replace(part, path)
    except BaseException:
        part.unlink(missing_ok=True)
        raise


class _Pull:
    """Pieces that are made as they are asked for, read as a file: short only at the end."""

    def __init__(self, pieces: Iterable[bytes]):
        self._pieces, self._rest = iter(pieces), b""

    def read(self, size: int = -1) -> bytes:
        parts, left = [self._rest], size - len(self._rest)
        while left > 0 or size < 0:
            piece = next(self._pieces, None)
            if piece is None:
                break
            parts.append(piece)
            left -= len(piece)
        whole = b"".join(parts)
        if size < 0:
            size = len(whole)
        self._rest = whole[size:]
        return whole[:size]


class Hashed:
    """A file whose hash is taken as it passes, in either direction."""

    def __init__(self, file: BinaryIO):
        self.file, self.sha, self.size = file, hashlib.sha256(), 0

    def _saw(self, data: bytes) -> bytes:
        self.sha.update(data)
        self.size += len(data)
        return data

    def read(self, size: int) -> bytes:
        return self._saw(self.file.read(size))

    def write(self, data: bytes) -> int:
        return self.file.write(self._saw(data))


def derive(secret: bytes, name: str) -> bytes:
    return hmac.new(secret, name.encode(), hashlib.sha256).digest()


def write_sealed(folder: Path, name: str, pieces: Iterable[bytes], secret: bytes) -> dict:
    """Compress and encrypt into a new file. Returns what the manifest says of it."""
    def squeezed() -> Iterator[bytes]:
        press = zlib.compressobj(6, zlib.DEFLATED, 31)
        for piece in pieces:
            if out := press.compress(piece):
                yield out
        yield press.flush()
    with new_file(folder / name) as out:
        hashed = Hashed(out)
        crypto.encrypt_stream(_Pull(squeezed()), hashed, derive(secret, name))
    return {"name": name, "size": hashed.size, "sha256": hashed.sha.hexdigest()}


def read_sealed(path: Path, secret: bytes) -> Iterator[bytes]:
    """The lines of a file `write_sealed` made."""
    with open(path, "rb") as file:
        try:
            with gzip.GzipFile(fileobj=_Pull(crypto.decrypt_stream(file, derive(secret, path.name))), mode="rb") as lines:
                yield from lines
        except (EOFError, gzip.BadGzipFile, zlib.error) as exc:
            raise crypto.Tampered("it does not unpack") from exc


# -- the database ---------------------------------------------------------------------------------------------

def _line(said: dict) -> bytes:
    return json.dumps(said).encode() + b"\n"


def copy_sql(table: str, columns: list[str], way: str) -> sql.Composed:
    return sql.SQL("COPY {} ({}) " + way).format(sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)))


def tables(conn: Conn) -> dict[str, list[str]]:
    """Every table and its columns, without those the database works out for itself."""
    return {r["name"]: r["columns"] for r in all_rows(conn, """
        SELECT c.relname AS name, array_agg(a.attname::text ORDER BY a.attnum) AS columns
          FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
         WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' GROUP BY c.relname ORDER BY c.relname""")}


class Tally:
    """How many rows, and a sum of their hashes that does not depend on the order they come in."""

    def __init__(self) -> None:
        self.rows, self._sum = 0, 0

    def add(self, row: bytes) -> bytes:
        self.rows += 1
        self._sum += int.from_bytes(hashlib.sha256(row).digest())
        return row

    def said(self) -> dict:
        return {"rows": self.rows, "digest": f"{self._sum % 2**256:064x}"}


def copied(conn: Conn, table: str, columns: list[str], tally: Tally) -> Iterator[bytes]:
    with conn.cursor() as cur, cur.copy(copy_sql(table, columns, "TO STDOUT")) as out:
        for row in out:
            yield tally.add(bytes(row))


def dump(conn: Conn, tick: Callable[[], None] = lambda: None) -> Iterator[bytes]:
    """Every row of every table, as the server itself writes them, in the snapshot `conn` holds. What is in the trash is evidence until
    its day comes, so the copy sees it too (migration 0022 hides it from everything else)."""
    conn.execute("SELECT set_config('correl8.trash', 'on', false)")
    yield _line({"correl8": "database", "format": FORMAT, "sequences": {r["name"]: r["last"] for r in all_rows(
        conn, "SELECT sequencename::text AS name, last_value AS last FROM pg_sequences WHERE schemaname = 'public' AND last_value IS NOT NULL")}})
    everything = tables(conn)
    for table, columns in everything.items():
        tally = Tally()
        yield _line({"table": table, "columns": columns})
        yield from copied(conn, table, columns, tally)
        yield b"\\.\n"                     # never a row: a backslash in one is doubled
        yield _line(tally.said())
        tick()
    yield _line({"tables": len(everything)})


def read_dump(lines: Iterator[bytes]) -> tuple[dict, Iterator[tuple[str, list[str], Iterator[bytes], dict]]]:
    """(the first line, the tables in turn). Each table is its name, its columns, its rows, and a dict that holds their number and
    digest once the rows have been read to the end, which is when they are known to be all there."""
    def said() -> dict:
        try:
            return json.loads(next(lines, b""))
        except ValueError as exc:
            raise crypto.Tampered("it is not laid out as a backup") from exc

    def rows(result: dict) -> Iterator[bytes]:
        tally = Tally()
        for line in lines:
            if line == b"\\.\n":
                break
            yield tally.add(line)
        result |= tally.said()
        if said() != tally.said():
            raise crypto.Tampered("the rows are not the ones that were written")

    def each() -> Iterator[tuple[str, list[str], Iterator[bytes], dict]]:
        seen = 0
        while "table" in (head := said()):
            result: dict = {}
            inside = rows(result)
            yield head["table"], head["columns"], inside, result
            for _ in inside:                # whatever the caller did not want
                pass
            seen += 1
        if head != {"tables": seen}:
            raise crypto.Tampered("tables are missing")

    first = said()
    if first.get("correl8") != "database" or first.get("format") != FORMAT:
        raise crypto.Tampered("it is not laid out as a backup")
    return first, each()


_ESCAPED = re.compile(rb"\\(.)", re.DOTALL)
_MEANS = {b"b": b"\b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v"}


def fields(row: bytes, columns: list[str]) -> dict[str, str | None]:
    """One row as COPY writes it."""
    return {c: None if v == b"\\N" else _ESCAPED.sub(lambda m: _MEANS.get(m[1], m[1]), v).decode()
            for c, v in zip(columns, row.rstrip(b"\n").split(b"\t"), strict=True)}


def _bytes(value: str) -> bytes:
    return bytes.fromhex(value.removeprefix("\\x"))


def _blob(row: dict) -> dict:
    return row | {k: _bytes(row[k]) for k in ("sha256", "blake3", "wrapped_key")} | {
        "size": int(row["size"]), "locked_until": row["locked_until"] and dt.datetime.fromisoformat(row["locked_until"])}


# -- a run ----------------------------------------------------------------------------------------------------

def _seal(manifest: dict, secret: bytes) -> str:
    said = {k: v for k, v in manifest.items() if k != "seal"}
    return hmac.new(derive(secret, MANIFEST), json.dumps(said, sort_keys=True).encode(), hashlib.sha256).hexdigest()


class WrongKey(Exception):
    """The key this backup was made under is not the one here. The message is safe to show."""


@dataclass(frozen=True)
class Run:
    folder: Path
    manifest: dict
    sha256: bytes                                           # of the manifest as it lies on disk
    objects: dict[str, tuple[int, str]] = field(repr=False)     # file id: size, SHA-256 of the encrypted bytes

    @property
    def name(self) -> str:
        return self.folder.name

    @property
    def place(self) -> Path:
        return self.folder.parent.parent

    @property
    def size(self) -> int:
        return sum(f["size"] for f in self.manifest["files"]) + sum(size for size, _ in self.objects.values())

    def secret(self) -> bytes:
        """The key of this run. `WrongKey` when CORREL8_KEK does not open it, `crypto.Tampered` when somebody changed the manifest."""
        kid = self.manifest["key"]["id"]
        try:
            if kid not in settings().keks:
                raise WrongKey(f"This backup was made under the key called {kid}, which is not here. Set CORREL8_KEK to that key and CORREL8_KEK_ID "
                               f"to {kid}, or add {kid}=THE-KEY to CORREL8_KEK_RETIRED.")
            secret = crypto.unwrap(bytes.fromhex(self.manifest["key"]["wrapped"]), kid, _PURPOSE)
        except crypto.Tampered as exc:
            raise WrongKey(f"CORREL8_KEK is not the key this backup was made under (it was called {kid}). Use the copy of the key you stored when "
                           "Correl8 was installed.") from exc
        if not hmac.compare_digest(_seal(self.manifest, secret), str(self.manifest.get("seal"))):
            raise crypto.Tampered(f"{MANIFEST} was changed after the backup was made")
        return secret


def stored(place: Path, file_id: str) -> Path:
    return place / "objects" / file_id[:2] / file_id


def _renamed(name: str, said: dict) -> bool:
    """One from before 0.6.0 does not hold its own name. Such a name may not give a later day than the one it was made on."""
    if "run" in said:
        return said["run"] != name
    made_at = said["made_at"]
    try:
        return dt.datetime.strptime(name, "%Y-%m-%dT%H%M%SZ").replace(tzinfo=dt.UTC) > dt.datetime.fromisoformat(made_at) + dt.timedelta(days=1)
    except ValueError:
        return False


def load(folder: Path) -> Run:
    """Raises ValueError for a manifest that cannot be read."""
    try:
        raw = (folder / MANIFEST).read_bytes()
        said = json.loads(raw)
        objects = {i: (int(size), sha) for i, size, sha in said["objects"]}
        files = {f["name"]: f for f in said["files"]}
        if said["format"] != FORMAT:
            raise ValueError("it was made by another version of Correl8")
        if set(files) != {DATABASE, CATALOGUE} or not all(_FILE_ID.fullmatch(i) and _HASH.fullmatch(sha) for i, (_, sha) in objects.items()):
            raise ValueError("it names files a backup does not have")
        _ = said["key"]["id"], said["key"]["wrapped"], int(said["ledger"]["row"]), said["ledger"]["hash"], dict(said["migrations"]), said["made_at"]
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("its manifest is not complete") from exc
    if _renamed(folder.name.removesuffix(PART), said):
        raise ValueError("its folder has another name than it was made under, so it may be older than it looks")
    return Run(folder, said, hashlib.sha256(raw).digest(), objects)


def new_secret() -> tuple[bytes, dict]:
    secret = os.urandom(32)
    wrapped, kid = crypto.wrap(secret, _PURPOSE)
    return secret, {"id": kid, "wrapped": wrapped.hex()}


def write_manifest(folder: Path, manifest: dict, secret: bytes) -> None:
    with new_file(folder / MANIFEST) as out:
        out.write(json.dumps(manifest | {"seal": _seal(manifest, secret)}, indent=1).encode() + b"\n")


def runs(place: Path) -> tuple[list[Run], dict[str, str]]:
    """(the finished runs of one installation, the oldest first; those that cannot be read, and why)."""
    good, bad = [], {}
    for folder in sorted((place / "runs").glob("*")):
        if folder.name.endswith(PART) or not folder.is_dir():
            continue
        try:
            good.append(load(folder))
        except (OSError, ValueError) as exc:
            bad[folder.name] = str(exc)
    return good, bad


def places(folder: Path) -> list[Path]:
    """The installations that have backups here."""
    return [folder] if (folder / "runs").is_dir() else sorted(p.parent for p in folder.glob("*/runs") if p.is_dir())


def find(folder: Path) -> Run:
    """A run given by its own folder, or the newest in a backup folder."""
    try:
        if (folder / MANIFEST).is_file():
            return load(folder.resolve())
        found = [(p, *runs(p)) for p in places(folder)]
    except PermissionError as exc:
        raise conflict(f"{folder} cannot be read by the user Correl8 runs as. Give that user the right to read it.") from exc
    except (OSError, ValueError) as exc:
        raise conflict(f"The backup in {folder} cannot be used: {exc}.") from exc
    if len([1 for _, good, _ in found if good]) > 1:
        raise conflict(f"{folder} holds the backups of several installations. Name the one you mean.",
                       [f"{p} (newest {good[-1].name})" for p, good, _ in found if good])
    for _, good, bad in found:
        if good:
            if newer := [name for name in bad if name > good[-1].name]:
                raise conflict(f"The newest backup, {newer[-1]}, cannot be used: {bad[newer[-1]]}. To use the one before it, name its folder.",
                               [str(good[-1].folder)])
            return good[-1]
    raise conflict(f"There is no backup in {folder}." + ("" if folder.is_dir() else " There is no such folder."),
                   [f"{name}: {why}" for _, _, bad in found for name, why in bad.items()])


# -- checking one ---------------------------------------------------------------------------------------------

@dataclass
class Checked:
    run: Run
    opened: bool = False                                    # with the key, so that every file was decrypted
    problems: list[str] = field(default_factory=list)
    damaged: set[str] = field(default_factory=set)          # ids of stored files that do not match or are not there
    files: int = 0
    bytes: int = 0
    blobs: list[dict] = field(default_factory=list)         # the records of files that should be in it
    catalogue: dict = field(default_factory=dict)


def opens(path: Path, blob: dict) -> tuple[int, str]:
    """(size, SHA-256) of an encrypted copy, when what is inside is still the file that was taken in. Else `crypto.Tampered`."""
    sha = hashlib.sha256()
    with open(path, "rb") as file:
        hashed = Hashed(file)
        for chunk in crypto.decrypt_stream(hashed, store.file_key(blob)):
            sha.update(chunk)
    if sha.digest() != blob["sha256"]:
        raise crypto.Tampered("what is inside is not the file that was taken in")
    return hashed.size, hashed.sha.hexdigest()


def as_it_lies(path: Path) -> tuple[int, str]:
    with open(path, "rb") as file:
        hashed = Hashed(file)
        while hashed.read(1024 * 1024):
            pass
    return hashed.size, hashed.sha.hexdigest()


def check(run: Run, only: set[str] | None = None, tick: Callable[[], None] = lambda: None) -> Checked:
    """Read a run from end to end: every file as it was written and, with the key, every row of the database there and every stored
    file opening to the bytes that were taken in. `only` leaves out the stored files that are not in it."""
    out = Checked(run)
    secret = None
    try:
        secret = run.secret()
        out.opened = True
    except ConfigError:
        pass                                                # no key at all on this machine: what can be done without it
    except (WrongKey, crypto.Tampered) as exc:
        out.problems.append(f"{exc}".rstrip(".") + ".")
    for f in run.manifest["files"]:
        _check_file(out, run.folder / f["name"], f["name"], (f["size"], f["sha256"]))
        tick()
    records: dict[str, dict] = {}
    if secret and not out.problems:
        try:
            out.catalogue = json.loads(b"".join(read_sealed(run.folder / CATALOGUE, secret)))
            records = _check_database(out, run, secret, tick)
        except (crypto.Tampered, ValueError, KeyError) as exc:
            out.problems.append(f"The copy of the database does not open: {exc}.")
            records = {}
    for file_id, expected in run.objects.items():
        if only is None or file_id in only:
            if not _check_file(out, stored(run.place, file_id), f"stored file {file_id}", expected, records.get(file_id)):
                out.damaged.add(file_id)
            tick()
    return out


def _check_file(out: Checked, path: Path, name: str, expected: tuple[int, str], blob: dict | None = None) -> bool:
    try:
        found = opens(path, blob) if blob else as_it_lies(path)
        wrong = None if found == expected else "is not as it was written"
    except FileNotFoundError:
        wrong = "is missing"
    except crypto.Tampered as exc:
        wrong = f"does not open ({exc})"
    except OSError as exc:
        wrong = f"cannot be read ({exc.strerror})"
    if wrong:
        out.problems.append(f"{name[0].upper()}{name[1:]} {wrong}.")
        return False
    out.files += 1
    out.bytes += expected[0]
    return True


def _check_database(out: Checked, run: Run, secret: bytes, tick: Callable[[], None]) -> dict[str, dict]:
    """Every row there, every key opening, and every file the rows name in the run. Returns the records of those files by id."""
    _, tables_ = read_dump(read_sealed(run.folder / DATABASE, secret))
    keys: dict[str, int] = {}
    for table, columns, rows, _ in tables_:
        for row in rows:
            if table == "blob":
                blob = _blob(fields(row, columns))
                if blob["deleted_at"] is None and blob["removed_at"] is None:
                    out.blobs.append(blob)
            elif table == "app_user":
                try:
                    accounts._open_totp(_bytes(fields(row, columns)["totp_secret"]))
                except crypto.Tampered:
                    keys["authenticator secrets"] = keys.get("authenticator secrets", 0) + 1
        tick()
    records, missing = {}, {m["id"] for m in out.catalogue["missing"]}
    for blob in out.blobs:
        try:
            store.file_key(blob)
            records[blob["id"]] = blob
        except crypto.Tampered:
            keys[f"files under key {blob['kek_id']}"] = keys.get(f"files under key {blob['kek_id']}", 0) + 1
        if blob["id"] not in run.objects and blob["id"] not in missing:
            out.problems.append(f"Stored file {blob['id']} is on record and not in the backup.")
    out.problems += [f"{n} {what} cannot be opened with the keys here. Add the older key to CORREL8_KEK_RETIRED." for what, n in keys.items()]
    return records


def refuse_if_wrong(checked: Checked, sentence: str) -> None:
    if checked.problems:
        rest = len(checked.problems) - 20
        raise Refused(409, sentence, checked.problems[:20] + ([f"and {rest} more"] if rest > 0 else []))
