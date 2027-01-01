"""Files at rest, in three buckets.

`possibles` holds what has not been judged yet: encrypted, deletable, on a clock. `sealed` and `reports` hold
evidence and finished reports under a COMPLIANCE lock, which no credential can shorten, the storage
administrator's included. Every file is hashed as it arrives and read back after it is written.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import tempfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import BinaryIO

import blake3
from minio import Minio
from minio.commonconfig import COMPLIANCE
from minio.error import S3Error
from minio.retention import Retention

from correl8 import crypto
from correl8.config import settings
from correl8.db import Conn, one, value
from correl8.errors import Refused

POSSIBLES, SEALED, REPORTS = "possibles", "sealed", "reports"
LOCKED = (SEALED, REPORTS)
_KEY_PURPOSE = b"correl8/file-key/v1"
_ANCHORS = "ledger-anchors/"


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
        client().get_object_lock_config(bucket(name))
        return True
    except S3Error:
        return False


@dataclass(frozen=True)
class Received:
    """A file on local disk, hashed while it was read."""
    path: str
    size: int
    sha256: bytes
    blake3: bytes


def receive(source: BinaryIO, limit: int | None = None) -> Received:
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
        if size == 0:
            raise Refused(400, "That file is empty.")
    except BaseException:
        os.unlink(path)
        raise
    return Received(path, size, sha.digest(), b3.digest())


def put(conn: Conn, received: Received, *, where: str, media_type: str, filename: str | None,
        created_by, locked_until: dt.datetime | None = None) -> dict:
    """Encrypt, store, read back, and record. The caller still owns the local file."""
    if where in LOCKED and locked_until is None:
        raise ValueError("a locked bucket needs a lock date")
    key = os.urandom(32)
    object_key = f"{dt.datetime.now(dt.UTC):%Y/%m}/{uuid.uuid4()}"
    with tempfile.TemporaryFile(prefix="c8-out-") as sealed:
        with open(received.path, "rb") as plain:
            size = crypto.encrypt_stream(plain, sealed, key)
        sealed.seek(0)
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


def _open(where: str, object_key: str, version_id: str | None, key: bytes) -> Iterator[bytes]:
    try:
        response = client().get_object(bucket(where), object_key, version_id=version_id)
    except S3Error as exc:
        raise crypto.Tampered(f"storage has no such file ({exc.code})") from exc
    try:
        yield from crypto.decrypt_stream(response, key)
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
        raise Refused(410, "That file was deleted under its retention rule. Its hash and history remain.")
    key = crypto.unwrap(blob["wrapped_key"], blob["kek_id"], _KEY_PURPOSE)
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


def matches(blob: dict) -> bool:
    try:
        os.unlink(fetch(blob))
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


def extend_lock(conn: Conn, blob: dict, until: dt.datetime) -> None:
    client().set_object_retention(bucket(blob["bucket"]), blob["object_key"], Retention(COMPLIANCE, until),
                                  version_id=blob["version_id"])
    conn.execute("UPDATE blob SET locked_until = %s WHERE id = %s", (until, blob["id"]))


def delete(conn: Conn, blob: dict) -> None:
    """Remove an unlocked file. The row stays, with its hash. The row goes first: if storage then refuses, the
    transaction rolls back and nothing claims to be deleted."""
    if blob["deleted_at"] is not None:
        return
    if value(conn, "UPDATE blob SET deleted_at = now() WHERE id = %s RETURNING id", (blob["id"],)):
        client().remove_object(bucket(blob["bucket"]), blob["object_key"], version_id=blob["version_id"])


# -- ledger anchors -------------------------------------------------------------------------------------------

def write_anchor(seq: int, body: bytes) -> str:
    import io
    key = f"{_ANCHORS}{seq:012d}.json"
    until = dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(days=3650)
    client().put_object(bucket(REPORTS), key, io.BytesIO(body), len(body), content_type="application/json",
                        retention=Retention(COMPLIANCE, until))
    return key


def read_anchor(key: str) -> bytes | None:
    """The FIRST version written. A later one under the same key cannot replace it."""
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
    return {o.object_name for o in client().list_objects(bucket(REPORTS), prefix=_ANCHORS, recursive=True,
                                                         include_version=True)}
