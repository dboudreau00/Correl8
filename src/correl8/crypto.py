"""Encryption of stored files and small secrets.

A file is sealed in 1 MiB chunks with AES-256-GCM under a key of its own. Each chunk's associated data holds its
position and whether it is the last, so chunks cannot be reordered, dropped or cut off without the read failing.
The file's key is stored beside its record, wrapped under the key-encryption key, which is never in the database.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import struct
from collections.abc import Iterator
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from correl8.config import settings

MAGIC = b"C8F1"
CHUNK = 1024 * 1024
TAG = 16


class Tampered(Exception):
    """Stored bytes that do not open, or do not match their recorded hash."""


def check_value(key: bytes) -> str:
    """What a key-encryption key is known by, for a label on its offline copy and for comparing: eight characters that say
    nothing useful about the 32 bytes they come from. Never the key."""
    return hmac.new(key, b"correl8/key-check/v1", hashlib.sha256).hexdigest()[:8]


def wrap(secret: bytes, purpose: bytes) -> tuple[bytes, str]:
    s = settings()
    nonce = os.urandom(12)
    return nonce + AESGCM(s.keks[s.kek_id]).encrypt(nonce, secret, purpose), s.kek_id


def unwrap(blob: bytes, kek_id: str, purpose: bytes) -> bytes:
    kek = settings().keks.get(kek_id)
    if kek is None:
        raise Tampered(f"key {kek_id} is not in the key ring")
    try:
        return AESGCM(kek).decrypt(blob[:12], blob[12:], purpose)
    except (InvalidTag, ValueError) as exc:          # a value too short to be a wrapped key is as unopenable as a wrong one
        raise Tampered("a stored key did not open under the key-encryption key") from exc


def _aad(index: int, last: bool) -> bytes:
    return MAGIC + struct.pack(">I?", index, last)


def encrypt_stream(source: BinaryIO, target: BinaryIO, key: bytes) -> int:
    """Write `source` sealed to `target`; returns the sealed size."""
    aead, prefix = AESGCM(key), os.urandom(8)
    target.write(MAGIC + prefix)
    written, index, chunk = 12, 0, source.read(CHUNK)
    while True:
        following = source.read(CHUNK) if len(chunk) == CHUNK else b""
        last = not following
        sealed = aead.encrypt(prefix + struct.pack(">I", index), chunk, _aad(index, last))
        target.write(sealed)
        written += len(sealed)
        if last:
            return written
        chunk, index = following, index + 1


def decrypt_stream(source: BinaryIO, key: bytes) -> Iterator[bytes]:
    head = _read_exact(source, 12)
    if head[:4] != MAGIC:
        raise Tampered("not a Correl8 file")
    aead, prefix, index = AESGCM(key), head[4:], 0
    chunk = _read_exact(source, CHUNK + TAG)
    while True:
        following = _read_exact(source, CHUNK + TAG) if len(chunk) == CHUNK + TAG else b""
        last = not following
        try:
            yield aead.decrypt(prefix + struct.pack(">I", index), chunk, _aad(index, last))
        except InvalidTag as exc:
            raise Tampered("the stored file was altered or cut short") from exc
        if last:
            return
        chunk, index = following, index + 1


def _read_exact(source: BinaryIO, size: int) -> bytes:
    """Up to `size` bytes, short only at the end: a network stream may return less than asked."""
    parts, left = [], size
    while left:
        part = source.read(left)
        if not part:
            break
        parts.append(part)
        left -= len(part)
    return b"".join(parts)
