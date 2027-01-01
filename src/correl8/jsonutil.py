"""JSON for database values, and the one canonical form used wherever JSON is hashed."""
from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import json
import uuid


def _default(v):
    if isinstance(v, dt.datetime):
        if v.tzinfo is not None:
            v = v.astimezone(dt.UTC)
        return v.isoformat().replace("+00:00", "Z")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):             # a time of day, to the minute, as it was entered
        return v.isoformat(timespec="minutes")
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, bytes | memoryview):
        return bytes(v).hex()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, set | frozenset):
        return sorted(v)
    raise TypeError(f"{type(v).__name__} is not JSON serialisable")


def dumps(value) -> str:
    return json.dumps(value, default=_default, ensure_ascii=False)


def canonical(value) -> bytes:
    return json.dumps(value, default=_default, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(value) -> bytes:
    return hashlib.sha256(canonical(value)).digest()


def bounded(body: bytes, most: int = 60_000):
    """`json.loads` for what came from outside. A few megabytes of empty brackets become gigabytes of objects, so they are counted first."""
    if body.count(b"{") + body.count(b"[") > most or body.count(b",") > 6 * most:
        raise ValueError("too many parts")
    return json.loads(body)


def plain(value):
    """A copy holding only JSON types."""
    return json.loads(dumps(value))
