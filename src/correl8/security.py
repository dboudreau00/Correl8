"""Passwords, one-time codes and session tokens."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

STEP = 30
_hasher = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4)
#: Checked when the account does not exist, so that answer takes as long as a wrong password.
_NOBODY = _hasher.hash(secrets.token_urlsafe(24))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def check_password(stored: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored or _NOBODY, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def password_problem(password: str, email: str = "") -> str | None:
    if len(password) < 12:
        return "Use at least 12 characters."
    if len(password) > 256:
        return "Use at most 256 characters."
    if len(set(password)) < 5:
        return "That password repeats too few characters."
    if email and email.split("@")[0].lower() in password.lower():
        return "Leave your email name out of the password."
    return None


def new_totp_secret() -> bytes:
    return secrets.token_bytes(20)


def totp_code(secret: bytes, step: int) -> str:
    digest = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_match(secret: bytes, code: str, last_step: int, now: float | None = None) -> int | None:
    """The step a code belongs to, or None. A step at or before the last one used never matches, so a code
    works once."""
    code = code.replace(" ", "")
    current = int((time.time() if now is None else now) // STEP)
    for step in (current - 1, current, current + 1):
        if step > last_step and hmac.compare_digest(totp_code(secret, step), code):
            return step
    return None


def totp_uri(secret: bytes, email: str) -> str:
    key = base64.b32encode(secret).decode().rstrip("=")
    return f"otpauth://totp/Correl8:{quote(email)}?secret={key}&issuer=Correl8"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def new_recovery_codes(count: int = 10) -> list[str]:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    pick = lambda: "".join(secrets.choice(alphabet) for _ in range(5))  # noqa: E731
    return [f"{pick()}-{pick()}-{pick()}" for _ in range(count)]


def recovery_hash(code: str) -> bytes:
    return hashlib.sha256(code.strip().lower().encode()).digest()
