"""Files at rest, in three buckets.

`possibles` holds what has not been judged yet: encrypted, deletable, on a clock. `sealed` and `reports` hold
evidence and finished reports under a COMPLIANCE lock, which no credential can shorten, the storage
administrator's included. Every file is hashed as it arrives and read back after it is written.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO

import blake3
from minio import Minio
from minio.commonconfig import COMPLIANCE
from minio.error import MinioException, S3Error
from minio.retention import Retention
from urllib3.exceptions import HTTPError

from correl8 import crypto, keys, outside
from correl8.config import settings
from correl8.db import Conn, all_rows, one, transaction
from correl8.errors import Refused

POSSIBLES, SEALED, REPORTS = "possibles", "sealed", "reports"
LOCKED = (SEALED, REPORTS)
_KEY_PURPOSE = b"correl8/file-key/v1"
_ANCHORS = "ledger-anchors/"
DELETED = "That file was deleted. Its hash and history remain."
#: The only answers that mean a file is not there. Every other error says something about the server, not about the file.
_GONE = {"NoSuchKey", "NoSuchVersion"}


class Away(Exception):
    """Storage did not answer as it should, or the key of a file is not at hand. Nothing is known to be wrong with the file,
    so nothing is marked. The message is safe to show."""


@contextmanager
def _asking():
    """Around every call to the storage server: a file that is gone is `crypto.Tampered`, and anything else `Away`."""
    try:
        yield
    except (MinioException, HTTPError, OSError) as exc:
        if isinstance(exc, S3Error) and exc.code in _GONE:
            raise crypto.Tampered(f"storage has no such file ({exc.code})") from exc
        raise Away("The storage server did not answer as it should, so the stored file could not be reached. Try again in a few "
                   "minutes, and tell an administrator if it goes on.") from exc


@lru_cache
def client() -> Minio:
    s = settings()
    return Minio(s.s3_endpoint, access_key=s.s3_access_key, secret_key=s.s3_secret_key, secure=s.s3_secure)


def bucket(name: str) -> str:
    return f"{settings().bucket_prefix}-{name}"


def ensure_buckets() -> None:
    c = client()
    for name in (POSSIBLES, *LOCKED):
        if not c.bucket_exists(bucket(name)):
            # Object lock can only be switched on when a bucket is made.
            c.make_bucket(bucket(name), object_lock=name in LOCKED)
    for name in LOCKED:
        if not lock_enabled(name):
            raise RuntimeError(f"bucket {bucket(name)} exists without object lock. Remove it or change the prefix")


def lock_enabled(name: str) -> bool:
    try:
        with _asking():
            client().get_object_lock_config(bucket(name))
        return True
    except Away as exc:
        if getattr(exc.__cause__, "code", "") == "ObjectLockConfigurationNotFoundError":
            return False
        raise


@dataclass(frozen=True)
class Received:
    """A file on local disk, hashed while it was read."""
    path: str
    size: int
    sha256: bytes
    blake3: bytes


def receive(source: BinaryIO, limit: int | None = None, *, empty: bool = False) -> Received:
    """`empty` takes a file of no bytes for what it is. Without it that is refused: far more often it is an upload that failed."""
    limit = limit or settings().max_upload_bytes
    sha, b3, size = hashlib.sha256(), blake3.blake3(), 0
    fd, path = tempfile.mkstemp(prefix="c8-in-")
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise Refused(413, f"That file is larger than the {limit // (1024 * 1024)} MB limit.")
                sha.update(chunk)
                b3.update(chunk)
                out.write(chunk)
        if size == 0 and not empty:
            raise Refused(400, "That file is empty: it has no bytes. If the file really is empty and that is what you mean to record, "
                          "tick “This file is empty” and add it again.", code="empty_file")
    except BaseException:
        os.unlink(path)
        raise
    return Received(path, size, sha.digest(), b3.digest())


def put(conn: Conn, received: Received, *, where: str, media_type: str, filename: str | None,
        created_by, locked_until: dt.datetime | None = None) -> dict:
    """Encrypt, store, read back, and record. The caller still owns the local file."""
    if where in LOCKED and locked_until is None:
        raise ValueError("a locked bucket needs a lock date")
    said = keys.wrong(conn)             # before a byte is stored: under a wrong key it would never open again
    if said:
        raise Refused(503, said, code="wrong_key")
    key = os.urandom(32)
    object_key = f"{dt.datetime.now(dt.UTC):%Y/%m}/{uuid.uuid4()}"
    with tempfile.TemporaryFile(prefix="c8-out-") as sealed:
        with open(received.path, "rb") as plain:
            size = crypto.encrypt_stream(plain, sealed, key)
        sealed.seek(0)
        with _asking():
            outside.changed("storage")
            result = client().put_object(
                bucket(where), object_key, sealed, size, content_type="application/octet-stream",
                retention=Retention(COMPLIANCE, locked_until) if locked_until else None)
    try:
        _verify(where, object_key, result.version_id, key, received.sha256)
    except crypto.Tampered as exc:
        raise Refused(502, "The storage server returned different bytes than it was given. Nothing was saved.") from exc
    wrapped, kek_id = crypto.wrap(key, _KEY_PURPOSE)
    return one(conn, """INSERT INTO blob (sha256, blake3, size, media_type, filename, bucket, object_key, version_id,
                                          locked_until, wrapped_key, kek_id, created_by)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
               (received.sha256, received.blake3, received.size, media_type[:200], filename, where, object_key,
                result.version_id, locked_until, wrapped, kek_id, created_by))


class _Reader:
    """A connection that breaks half way is not a file that was cut short."""

    def __init__(self, response):
        self._response = response

    def read(self, size: int) -> bytes:
        with _asking():
            return self._response.read(size)


def _open(where: str, object_key: str, version_id: str | None, key: bytes) -> Iterator[bytes]:
    with _asking():
        response = client().get_object(bucket(where), object_key, version_id=version_id)
    try:
        yield from crypto.decrypt_stream(_Reader(response), key)
    finally:
        response.close()
        response.release_conn()


def _verify(where, object_key, version_id, key, expected: bytes) -> None:
    sha = hashlib.sha256()
    for chunk in _open(where, object_key, version_id, key):
        sha.update(chunk)
    if sha.digest() != expected:
        raise crypto.Tampered("the hash does not match")


def fetch(blob: dict) -> str:
    """The original bytes in a local file, only if they still match the hash taken on arrival."""
    if blob["deleted_at"] is not None:
        raise Refused(410, DELETED)
    try:
        key = crypto.unwrap(blob["wrapped_key"], blob["kek_id"], _KEY_PURPOSE)
    except crypto.Tampered as exc:         # says nothing about the bytes, and a wrong key would mark every file there is
        raise Away(f"This server cannot open the file's key with {blob['kek_id']}, so the file was not read. Ask an administrator "
                   "to check CORREL8_KEK and CORREL8_KEK_RETIRED.") from exc
    sha = hashlib.sha256()
    fd, path = tempfile.mkstemp(prefix="c8-get-")
    try:
        with os.fdopen(fd, "wb") as out:
            for chunk in _open(blob["bucket"], blob["object_key"], blob["version_id"], key):
                sha.update(chunk)
                out.write(chunk)
        if sha.digest() != blob["sha256"]:
            raise crypto.Tampered("the hash does not match")
    except BaseException:
        os.unlink(path)
        raise
    return path


def handle(blob: dict) -> BinaryIO:
    """`fetch`, as an open file that no longer has a name, so that nothing is left behind however the reading ends."""
    path = fetch(blob)
    try:
        return open(path, "rb")
    finally:
        os.unlink(path)


def matches(blob: dict) -> bool:
    """Whether the bytes still match. `Away` when that could not be found out."""
    try:
        handle(blob).close()
        return True
    except crypto.Tampered:
        return False


def get(conn: Conn, blob_id) -> dict:
    row = one(conn, "SELECT * FROM blob WHERE id = %s", (blob_id,))
    if row is None:
        raise Refused(404, "No such file.")
    return row


def seal(conn: Conn, blob: dict, *, until: dt.datetime, actor_id) -> dict:
    """A locked copy of a received file. `put` hashes what it stores, so the copy cannot differ unnoticed."""
    path = fetch(blob)
    try:
        return put(conn, Received(path, blob["size"], blob["sha256"], blob["blake3"]), where=SEALED,
                   media_type=blob["media_type"], filename=blob["filename"], created_by=actor_id, locked_until=until)
    finally:
        os.unlink(path)


def put_back(blob: dict, received: Received) -> None:
    """Store bytes again where an unlocked file was lost or damaged: the same place, the same key, so its record does not
    change. The caller has compared both hashes with the record. Read back before it counts."""
    if blob["bucket"] != POSSIBLES or received.sha256 != bytes(blob["sha256"]):
        raise ValueError("only the unlocked copy of a file is put back, and only with the bytes on record")
    try:
        key = crypto.unwrap(blob["wrapped_key"], blob["kek_id"], _KEY_PURPOSE)
    except crypto.Tampered as exc:
        raise Away(f"This server cannot open the file's key with {blob['kek_id']}, so the file was not put back. Ask an administrator "
                   "to check CORREL8_KEK and CORREL8_KEK_RETIRED.") from exc
    with tempfile.TemporaryFile(prefix="c8-out-") as sealed:
        with open(received.path, "rb") as plain:
            size = crypto.encrypt_stream(plain, sealed, key)
        sealed.seek(0)
        with _asking():
            outside.changed("storage")
            client().put_object(bucket(POSSIBLES), blob["object_key"], sealed, size, content_type="application/octet-stream")
    try:
        _verify(POSSIBLES, blob["object_key"], blob["version_id"], key, received.sha256)
    except crypto.Tampered as exc:
        raise Refused(502, "The storage server returned different bytes than it was given. Nothing was put back.") from exc


def extend_lock(conn: Conn, blob: dict, until: dt.datetime) -> None:
    with _asking():
        outside.changed("storage")
        client().set_object_retention(bucket(blob["bucket"]), blob["object_key"], Retention(COMPLIANCE, until),
                                      version_id=blob["version_id"])
    conn.execute("UPDATE blob SET locked_until = %s WHERE id = %s", (until, blob["id"]))


def delete(conn: Conn, blob: dict) -> None:
    """Put on record that an unlocked file is deleted. It cannot be opened from then on, and its hash stays. The bytes go
    after the commit, in `remove_deleted`: what storage deletes cannot be rolled back, so the record comes first."""
    conn.execute("UPDATE blob SET deleted_at = now() WHERE id = %s AND deleted_at IS NULL", (blob["id"],))


def remove_deleted(limit: int = 2000) -> int:
    """Take away the bytes of files on record as deleted. Safe to repeat: whatever fails is tried again the next time."""
    with transaction() as conn:
        # In no order, so that a few files storage will not let go cannot hold up the rest.
        due = all_rows(conn, "SELECT * FROM blob WHERE deleted_at IS NOT NULL AND removed_at IS NULL ORDER BY random() LIMIT %s", (limit,))
    done, failed = 0, []
    for blob in due:
        try:
            with _asking():
                outside.changed("storage")
                client().remove_object(bucket(blob["bucket"]), blob["object_key"], version_id=blob["version_id"])
        except crypto.Tampered:
            pass                            # gone already
        except Away as exc:
            failed.append(exc)
            if len(failed) == 5:            # the server, rather than one file
                break
            continue
        with transaction() as conn:
            conn.execute("UPDATE blob SET removed_at = now() WHERE id = %s", (blob["id"],))
        done += 1
    if failed:
        raise failed[0]
    return done


def sweep(older_than: int = 3600) -> None:
    """Delete what a process that was killed left in the temporary folder. Nothing in use goes this long unwritten."""
    for path in Path(tempfile.gettempdir()).glob("c8-*"):
        try:
            if time.time() - path.lstat().st_mtime > older_than:
                shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
        except OSError:                     # somebody else's, or gone meanwhile
            continue


# -- ledger anchors -------------------------------------------------------------------------------------------

def write_anchor(seq: int, body: bytes) -> str:
    import io
    key = f"{_ANCHORS}{seq:012d}.json"
    until = dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(days=3650)
    with _asking():
        outside.changed("storage")
        client().put_object(bucket(REPORTS), key, io.BytesIO(body), len(body), content_type="application/json",
                            retention=Retention(COMPLIANCE, until))
    return key


def read_anchor(key: str) -> bytes | None:
    """The FIRST version written. A later one under the same key cannot replace it."""
    with _asking():
        versions = [o for o in client().list_objects(bucket(REPORTS), prefix=key, include_version=True)
                    if o.object_name == key and not o.is_delete_marker]
        if not versions:
            return None
        first = min(versions, key=lambda o: o.last_modified)
        response = client().get_object(bucket(REPORTS), key, version_id=first.version_id)
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()


def list_anchors() -> set[str]:
    with _asking():
        return {o.object_name for o in client().list_objects(bucket(REPORTS), prefix=_ANCHORS, recursive=True,
                                                             include_version=True)}
