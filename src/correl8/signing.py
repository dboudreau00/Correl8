"""The installation's signing key. What leaves Correl8 as a pack or an export carries a manifest signed with it, so that a
recipient can tell the file that was made from one that was changed on the way.

Ed25519, made on first use. The private half is sealed under the key-encryption key and never leaves this module. Public
halves are kept for good. Its fingerprint is the SHA-256 of the 32 bytes of the public key, in hex: the master
administrator notes it somewhere outside Correl8, and a recipient compares it with the one the check script prints.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from correl8 import crypto, ledger
from correl8.db import Conn, all_rows, one
from correl8.store import Away

log = logging.getLogger("correl8.signing")
_PURPOSE = b"correl8/signing/v1"
#: The names the signature and the public key go by in a ZIP, beside the manifest they are for.
SIGNATURE, PUBLIC = "manifest.sig", "signing-key.pub"


@dataclass(frozen=True)
class Key:
    id: str
    public: bytes
    created_at: dt.datetime
    retired_at: dt.datetime | None = None

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.public)

    def shown(self) -> dict:
        return {"fingerprint": self.fingerprint, "created_at": self.created_at, "retired_at": self.retired_at}


def fingerprint(public: bytes) -> str:
    return hashlib.sha256(public).hexdigest()


def _key(row: dict) -> Key:
    return Key(str(row["id"]), bytes(row["public_key"]), row["created_at"], row["retired_at"])


def _private(row: dict) -> Ed25519PrivateKey | None:
    """None when it does not open: the key-encryption key it was sealed under is gone, or the row was altered."""
    try:
        key = Ed25519PrivateKey.from_private_bytes(crypto.unwrap(bytes(row["sealed"]), row["kek_id"], _PURPOSE))
    except (crypto.Tampered, ValueError):
        return None
    return key if key.public_key().public_bytes_raw() == bytes(row["public_key"]) else None


def _in_use(conn: Conn) -> dict | None:
    return one(conn, "SELECT * FROM signing_key WHERE retired_at IS NULL")


def _make(conn: Conn, replaces: dict | None) -> dict:
    private = Ed25519PrivateKey.generate()
    sealed, kek_id = crypto.wrap(private.private_bytes_raw(), _PURPOSE)
    if replaces:
        conn.execute("UPDATE signing_key SET retired_at = now() WHERE id = %s AND retired_at IS NULL", (replaces["id"],))
    made = one(conn, """INSERT INTO signing_key (public_key, sealed, kek_id) VALUES (%s, %s, %s)
                        ON CONFLICT DO NOTHING RETURNING *""", (private.public_key().public_bytes_raw(), sealed, kek_id))
    if made is None:                 # somebody else made one at the same moment
        return _in_use(conn)
    # In the chain, and so under the locked anchors: a key put into the table by hand has no such row.
    ledger.record(conn, ledger.SYSTEM, "SIGNING_KEY_MADE", "signing_key", made["id"], fingerprint=fingerprint(made["public_key"]),
                  **({"replaces": fingerprint(replaces["public_key"]), "reason": "the key before it could not be opened"} if replaces else {}))
    return made


class Locked(Away):
    """The key that signs is sealed under a key-encryption key that is not here. It is not replaced for that: the people who were told its
    fingerprint would be left with one that is no longer used. The message is safe to show."""


def replace(conn: Conn) -> Key:
    """A new key, because the one before it is lost for good. Only by a command an operator gives."""
    return _key(_make(conn, _in_use(conn)))


def _usable(conn: Conn) -> tuple[dict, Ed25519PrivateKey]:
    from correl8.config import settings
    row = _in_use(conn)
    if row and row["kek_id"] not in settings().keks:
        raise Locked(f"The key that signs packs and exports is sealed under {row['kek_id']}, which this server was not given, so nothing can be signed. "
                     f"Put {row['kek_id']} back into CORREL8_KEK_RETIRED. If it is lost for good, run `correl8 new-signing-key`.")
    private = _private(row) if row else None
    if private is None:
        if row:
            log.warning("the signing key %s does not open, so a new one is made", fingerprint(row["public_key"]))
        row = _make(conn, row)
        private = _private(row)
        if private is None:
            raise crypto.Tampered("the signing key does not open under the key-encryption key")
    return row, private


def current(conn: Conn) -> Key:
    """The key in use, made now if there is none or if the one there can no longer be opened."""
    return _key(_usable(conn)[0])


def sign(conn: Conn, data: bytes) -> tuple[Key, bytes]:
    row, private = _usable(conn)
    return _key(row), private.sign(data)


def envelope(conn: Conn, manifest: bytes) -> tuple[Key, dict[str, bytes]]:
    """The two files that go beside a manifest: its signature in hex, and the public key with its fingerprint."""
    key, signature = sign(conn, manifest)
    return key, {SIGNATURE: signature.hex().encode() + b"\n",
                 PUBLIC: f"ed25519 {key.public.hex()}\nfingerprint {key.fingerprint}\n".encode()}


def every(conn: Conn) -> list[Key]:
    """Newest first. Retired keys stay, to check what they signed."""
    return [_key(r) for r in all_rows(conn, "SELECT * FROM signing_key ORDER BY created_at DESC, id")]


def verifies(public: bytes, signature: bytes, data: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, data)
    except (InvalidSignature, ValueError):
        return False
    return True


def rewrap(conn: Conn) -> None:
    """Put the private half under the key-encryption key in use now. For `correl8 rotate-keys`."""
    from correl8.config import settings
    row = _in_use(conn)
    if row is None or row["kek_id"] == settings().kek_id:
        return
    try:
        sealed, kek_id = crypto.wrap(crypto.unwrap(bytes(row["sealed"]), row["kek_id"], _PURPOSE), _PURPOSE)
    except crypto.Tampered:           # its old key is gone already: the next signature makes a new one, and says so
        return
    conn.execute("UPDATE signing_key SET sealed = %s, kek_id = %s WHERE id = %s", (sealed, kek_id, row["id"]))
