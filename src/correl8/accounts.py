"""People, sign-in and sessions."""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import logging
from dataclasses import dataclass

from correl8 import crypto, ledger, security
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found

ABSOLUTE = dt.timedelta(hours=12)
IDLE = dt.timedelta(minutes=30)
FRESH = dt.timedelta(minutes=15)
MAX_FAILURES, LOCKOUT = 5, dt.timedelta(minutes=15)
MAX_FAILURES_ANYWHERE = 100
ROLES = ("VIEWER", "ANALYST", "REVIEWER", "ADMIN")
SECTIONS = ("BEHAVIOUR", "IDEOLOGY", "IDENTITY")
TLP = ("CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED")
_TOTP = b"correl8/totp/v1"
log = logging.getLogger("correl8.accounts")


@dataclass(frozen=True)
class User:
    id: str
    name: str
    email: str
    role: str
    clearance: str
    sections: frozenset[str]
    session_id: str
    mfa_at: dt.datetime
    must_change_password: bool = False

    @property
    def can_write(self) -> bool:
        return self.role != "VIEWER"

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"

    @property
    def fresh(self) -> bool:
        return dt.datetime.now(dt.UTC) - self.mfa_at < FRESH

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "email": self.email, "role": self.role,
                "clearance": self.clearance, "sections": sorted(self.sections),
                "must_change_password": self.must_change_password, "fresh": self.fresh}


def _seal_totp(secret: bytes) -> bytes:
    blob, kek_id = crypto.wrap(secret, _TOTP)
    return kek_id.encode() + b"\x00" + blob


def _open_totp(sealed: bytes) -> bytes:
    kek_id, _, blob = bytes(sealed).partition(b"\x00")
    return crypto.unwrap(blob, kek_id.decode(), _TOTP)


def create(conn: Conn, actor, *, email: str, name: str, role: str, clearance: str = "AMBER",
           sections: list[str] | None = None, password: str | None = None) -> dict:
    """A new account. The password and the authenticator secret are returned once and never again."""
    import secrets
    email = email.strip()
    if "@" not in email or role not in ROLES or clearance not in TLP or not name.strip():
        raise invalid("Give a name, an email address, a role and a clearance.")
    if set(sections or []) - set(SECTIONS):
        raise invalid("That section is not one Correl8 restricts.")
    if value(conn, "SELECT 1 FROM app_user WHERE lower(email) = lower(%s)", (email,)):
        raise conflict("An account with that email already exists.")
    chosen = password or "-".join(secrets.token_hex(2) for _ in range(4))
    secret = security.new_totp_secret()
    row = one(conn, """INSERT INTO app_user (email, name, password_hash, must_change_password, totp_secret, role,
                                             clearance, sections)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              (email, name.strip(), security.hash_password(chosen), password is None, _seal_totp(secret), role,
               clearance, sorted(set(sections or []))))
    codes = issue_recovery_codes(conn, row["id"])
    ledger.record(conn, actor, "ACCOUNT_CREATED", "user", row["id"], role=role, clearance=clearance)
    return {"id": row["id"], "password": chosen, "otpauth": security.totp_uri(secret, email), "recovery_codes": codes}


def issue_recovery_codes(conn: Conn, user_id) -> list[str]:
    codes = security.new_recovery_codes()
    conn.execute("DELETE FROM recovery_code WHERE user_id = %s", (user_id,))
    for code in codes:
        conn.execute("INSERT INTO recovery_code (user_id, code_hash) VALUES (%s, %s)",
                     (user_id, security.recovery_hash(code)))
    return codes


def _whose(email: str) -> bytes:
    return hashlib.sha256(email.strip().lower().encode("utf-8", "replace")).digest()


def _network(address: str) -> str:
    """Who is counted as one caller. One line of IPv6 is a whole /64, and can change its address at will."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address[:64] or "unknown"
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network((ip, 64), strict=False))


def _locked(conn: Conn, whose: bytes, network: str) -> bool:
    return value(conn, "SELECT 1 FROM sign_in_failure WHERE account = %s AND address IN (%s, '') AND locked_until > now() LIMIT 1",
                 (whose, network)) is not None


def before_sign_in(conn: Conn, email: str, address: str = "") -> tuple[str | None, bool]:
    """The stored hash to compare the password with, and whether it is worth comparing. Comparing takes a tenth of a second,
    so it is done between two transactions, while no connection and no lock is held: `security.check_password`."""
    stored = value(conn, "SELECT password_hash FROM app_user WHERE lower(email) = lower(%s)", (email.strip(),))
    return stored, not _locked(conn, _whose(email), _network(address))


def sign_in(conn: Conn, email: str, password: str, code: str, address: str = "",
            checked: tuple[str | None, bool] | None = None) -> tuple[str, dict] | None:
    """A session token and the account, or None. The caller commits either way, so failures are counted and
    recorded; which part was wrong is written to the ledger and never told to the person. `checked` is the hash from
    `before_sign_in` and whether the password matched it."""
    whose, network = _whose(email), _network(address)
    # Everybody who tries this account from here waits for each other, so a burst is counted one by one.
    conn.execute("INSERT INTO sign_in_failure (account, address) VALUES (%s, %s) ON CONFLICT (account, address) DO UPDATE SET last_at = now()",
                 (whose, network))
    locked = _locked(conn, whose, network)
    row = one(conn, "SELECT * FROM app_user WHERE lower(email) = lower(%s) FOR NO KEY UPDATE", (email.strip(),))
    actor = ledger.Actor(row["id"], row["name"]) if row else ledger.SYSTEM
    target = ("user", row["id"]) if row else ()
    if locked:
        if value(conn, """UPDATE sign_in_failure SET turned_away = turned_away + 1 WHERE account = %s AND address = %s
                          RETURNING turned_away""", (whose, network)) == 1:
            ledger.record(conn, actor, "SIGN_IN_FAILED", *target, reason="locked after repeated failures", address=network)
        return None
    stored = row["password_hash"] if row else None
    good = checked[1] if checked and checked[0] == stored else security.check_password(stored, password)
    reason = None
    if row is None:
        reason = "no such account"
    elif not row["is_active"]:
        reason = "account is off"
    elif not good:
        reason = "wrong password"
    elif not _second_factor(conn, row, code):
        reason = "wrong code"
    if reason:
        _count_failure(conn, whose, network)
        ledger.record(conn, actor, "SIGN_IN_FAILED", *target, reason=reason, address=network)
        return None
    conn.execute("DELETE FROM sign_in_failure WHERE account = %s AND address IN (%s, '')", (whose, network))
    token = security.new_token()
    conn.execute("INSERT INTO session (user_id, token_hash, expires_at) VALUES (%s, %s, now() + %s)",
                 (row["id"], security.token_hash(token), ABSOLUTE))
    ledger.record(conn, actor, "SIGNED_IN", "user", row["id"], address=network)
    return token, row


def _count_failure(conn: Conn, whose: bytes, network: str) -> None:
    """Five wrong tries from one place end the trying from there. Somebody who only knows an email address can so lock out
    themselves and not its owner. The account as a whole has a far higher limit, for guessing from many places at once."""
    for address, limit in ((network, MAX_FAILURES), ("", MAX_FAILURES_ANYWHERE)):
        conn.execute("""INSERT INTO sign_in_failure AS f (account, address, failures) VALUES (%(whose)s, %(address)s, 1)
                        ON CONFLICT (account, address) DO UPDATE SET last_at = now(), turned_away = 0,
                          failures = CASE WHEN f.failures + 1 >= %(limit)s THEN 0 ELSE f.failures + 1 END,
                          locked_until = CASE WHEN f.failures + 1 >= %(limit)s THEN now() + %(lock)s ELSE f.locked_until END""",
                     {"whose": whose, "address": address, "limit": limit, "lock": LOCKOUT})
    conn.execute("""DELETE FROM sign_in_failure WHERE ctid = ANY(ARRAY(SELECT ctid FROM sign_in_failure
                     WHERE last_at < now() - interval '1 day' LIMIT 100 FOR UPDATE SKIP LOCKED))""")


def unlock(conn: Conn, actor, email: str) -> None:
    """End every lock on an account, and forget the wrong tries that led to it."""
    row = one(conn, "SELECT id FROM app_user WHERE lower(email) = lower(%s)", (email.strip(),))
    if row is None:
        raise not_found("An account with that email")
    conn.execute("DELETE FROM sign_in_failure WHERE account = %s", (_whose(email),))
    conn.execute("UPDATE app_user SET failed_logins = 0, locked_until = NULL WHERE id = %s", (row["id"],))
    ledger.record(conn, actor, "ACCOUNT_UNLOCKED", "user", row["id"])


def _second_factor(conn: Conn, row: dict, code: str) -> bool:
    if len(code.replace(" ", "")) == 6:
        try:
            step = security.totp_match(_open_totp(row["totp_secret"]), code, row["totp_last_step"])
        except (crypto.Tampered, ValueError, TypeError):
            # Answered as a wrong code: an error here would tell a stranger that the password was right.
            log.exception("the authenticator secret of account %s could not be used", row["id"])
            step = None
        if step is None:
            return False
        conn.execute("UPDATE app_user SET totp_last_step = %s WHERE id = %s", (step, row["id"]))
        return True
    return value(conn, """UPDATE recovery_code SET used_at = now()
                           WHERE user_id = %s AND code_hash = %s AND used_at IS NULL RETURNING id""",
                 (row["id"], security.recovery_hash(code))) is not None


def session_user(conn: Conn, token: str) -> User | None:
    row = one(conn, """UPDATE session s SET last_seen_at = now()
                         FROM app_user u
                        WHERE s.token_hash = %s AND u.id = s.user_id AND u.is_active AND s.revoked_at IS NULL
                          AND s.expires_at > now() AND s.last_seen_at > now() - %s
                    RETURNING s.id AS session_id, s.mfa_at, u.*""", (security.token_hash(token), IDLE))
    if row is None:
        return None
    return User(row["id"], row["name"], row["email"], row["role"], row["clearance"], frozenset(row["sections"]),
                row["session_id"], row["mfa_at"], row["must_change_password"])


def sign_out(conn: Conn, user: User) -> None:
    conn.execute("UPDATE session SET revoked_at = now() WHERE id = %s", (user.session_id,))
    ledger.record(conn, user, "SIGNED_OUT", "user", user.id)


def confirm_again(conn: Conn, user: User, code: str) -> None:
    """A fresh second factor on the session in hand, asked for before destructive or privileged steps."""
    row = one(conn, "SELECT * FROM app_user WHERE id = %s FOR NO KEY UPDATE", (user.id,))
    if row["locked_until"] and row["locked_until"] > dt.datetime.now(dt.UTC):
        raise Refused(429, "Too many wrong codes. Try again in 15 minutes.", code="too_many")
    if not _second_factor(conn, row, code):
        raise Refused(403, "That code did not work. Wait for the next one and try again.", code="bad_code")
    conn.execute("UPDATE app_user SET failed_logins = 0 WHERE id = %s", (user.id,))
    conn.execute("UPDATE session SET mfa_at = now() WHERE id = %s", (user.session_id,))
    ledger.record(conn, user, "CONFIRMED_AGAIN", "user", user.id)


def count_bad_code(conn: Conn, user_id) -> None:
    """For somebody who is signed in. Kept apart from wrong sign-ins, which anybody can make in another person's name."""
    conn.execute("""UPDATE app_user SET failed_logins = CASE WHEN failed_logins + 1 >= %(max)s THEN 0 ELSE failed_logins + 1 END,
                           locked_until = CASE WHEN failed_logins + 1 >= %(max)s THEN now() + %(lock)s ELSE locked_until END
                     WHERE id = %(id)s""", {"max": MAX_FAILURES, "lock": LOCKOUT, "id": user_id})


def change_password(conn: Conn, user: User, current: str, new: str) -> None:
    row = one(conn, "SELECT password_hash, locked_until FROM app_user WHERE id = %s FOR NO KEY UPDATE", (user.id,))
    if row["locked_until"] and row["locked_until"] > dt.datetime.now(dt.UTC):
        raise Refused(429, "Too many wrong tries. Try again in 15 minutes.", code="too_many")
    if not security.check_password(row["password_hash"], current):
        raise Refused(403, "The current password is not right.", code="bad_code")
    if problem := security.password_problem(new, user.email):
        raise invalid(problem)
    if new == current:
        raise invalid("Choose a password you are not already using.")
    conn.execute("UPDATE app_user SET password_hash = %s, must_change_password = false WHERE id = %s",
                 (security.hash_password(new), user.id))
    conn.execute("UPDATE session SET revoked_at = now() WHERE user_id = %s AND id <> %s AND revoked_at IS NULL",
                 (user.id, user.session_id))
    ledger.record(conn, user, "PASSWORD_CHANGED", "user", user.id)


def update(conn: Conn, actor: User, user_id, *, role: str | None = None, clearance: str | None = None,
           sections: list[str] | None = None, is_active: bool | None = None) -> None:
    # All of them, always in the same order, before anything is counted: two administrators who change each other at the same
    # moment would otherwise each still see the other.
    conn.execute("SELECT 1 FROM app_user WHERE role = 'ADMIN' AND is_active ORDER BY id FOR NO KEY UPDATE")
    row = one(conn, "SELECT * FROM app_user WHERE id = %s FOR NO KEY UPDATE", (user_id,))
    if row is None:
        raise not_found("That account")
    if role and role not in ROLES or clearance and clearance not in TLP or set(sections or []) - set(SECTIONS):
        raise invalid("That role, clearance or section is not one Correl8 knows.")
    losing_admin = row["role"] == "ADMIN" and row["is_active"] and (role not in (None, "ADMIN") or is_active is False)
    if losing_admin and value(conn, "SELECT count(*) FROM app_user WHERE role = 'ADMIN' AND is_active") == 1:
        raise conflict("This is the only active administrator. Make another one first.")
    conn.execute("""UPDATE app_user SET role = coalesce(%s, role), clearance = coalesce(%s::tlp, clearance),
                           sections = coalesce(%s, sections), is_active = coalesce(%s, is_active) WHERE id = %s""",
                 (role, clearance, sorted(set(sections)) if sections is not None else None, is_active, user_id))
    if is_active is False:
        conn.execute("UPDATE session SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL", (user_id,))
    ledger.record(conn, actor, "ACCOUNT_CHANGED", "user", user_id, role=role, clearance=clearance,
                  sections=sections, is_active=is_active)


def reset(conn: Conn, actor, user_id) -> dict:
    """A new temporary password and authenticator secret, for somebody who lost theirs."""
    import secrets
    row = one(conn, "SELECT * FROM app_user WHERE id = %s", (user_id,))
    if row is None:
        raise not_found("That account")
    password, secret = "-".join(secrets.token_hex(2) for _ in range(4)), security.new_totp_secret()
    conn.execute("""UPDATE app_user SET password_hash = %s, must_change_password = true, totp_secret = %s,
                           totp_last_step = 0, failed_logins = 0, locked_until = NULL WHERE id = %s""",
                 (security.hash_password(password), _seal_totp(secret), user_id))
    conn.execute("UPDATE session SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL", (user_id,))
    conn.execute("DELETE FROM sign_in_failure WHERE account = %s", (_whose(row["email"]),))
    codes = issue_recovery_codes(conn, user_id)
    ledger.record(conn, actor, "ACCOUNT_RESET", "user", user_id)
    return {"id": user_id, "password": password, "otpauth": security.totp_uri(secret, row["email"]),
            "recovery_codes": codes}


def listing(conn: Conn) -> list[dict]:
    return all_rows(conn, """SELECT u.id, u.name, u.email, u.role, u.clearance, u.sections, u.is_active, u.created_at,
                                    (SELECT max(s.created_at) FROM session s WHERE s.user_id = u.id) AS last_sign_in
                               FROM app_user u ORDER BY u.is_active DESC, lower(u.name)""")
