"""People, sign-in and sessions."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from correl8 import crypto, ledger, security
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found

ABSOLUTE = dt.timedelta(hours=12)
IDLE = dt.timedelta(minutes=30)
FRESH = dt.timedelta(minutes=15)
MAX_FAILURES, LOCKOUT = 5, dt.timedelta(minutes=15)
ROLES = ("VIEWER", "ANALYST", "REVIEWER", "ADMIN")
SECTIONS = ("BEHAVIOUR", "IDEOLOGY", "IDENTITY")
TLP = ("CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED")
_TOTP = b"correl8/totp/v1"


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


def sign_in(conn: Conn, email: str, password: str, code: str) -> tuple[str, dict] | None:
    """A session token and the account, or None. The caller commits either way, so failures are counted and
    recorded; which part was wrong is written to the ledger and never told to the person."""
    row = one(conn, "SELECT * FROM app_user WHERE lower(email) = lower(%s) FOR UPDATE", (email.strip(),))
    good = security.check_password(row["password_hash"] if row else None, password)
    if row is None:
        ledger.record(conn, ledger.SYSTEM, "SIGN_IN_FAILED", reason="no such account")
        return None
    actor = ledger.Actor(row["id"], row["name"])
    now = dt.datetime.now(dt.UTC)
    reason = None
    if not row["is_active"]:
        reason = "account is off"
    elif row["locked_until"] and row["locked_until"] > now:
        reason = "locked after repeated failures"
    elif not good:
        reason = "wrong password"
    elif not _second_factor(conn, row, code):
        reason = "wrong code"
    if reason:
        failures = row["failed_logins"] + 1
        locked = now + LOCKOUT if failures >= MAX_FAILURES else row["locked_until"]
        if reason in ("wrong password", "wrong code"):
            conn.execute("UPDATE app_user SET failed_logins = %s, locked_until = %s WHERE id = %s",
                         (0 if failures >= MAX_FAILURES else failures, locked, row["id"]))
        ledger.record(conn, actor, "SIGN_IN_FAILED", "user", row["id"], reason=reason)
        return None
    conn.execute("UPDATE app_user SET failed_logins = 0, locked_until = NULL WHERE id = %s", (row["id"],))
    token = security.new_token()
    conn.execute("INSERT INTO session (user_id, token_hash, expires_at) VALUES (%s, %s, %s)",
                 (row["id"], security.token_hash(token), now + ABSOLUTE))
    ledger.record(conn, actor, "SIGNED_IN", "user", row["id"])
    return token, row


def _second_factor(conn: Conn, row: dict, code: str) -> bool:
    if len(code.replace(" ", "")) == 6:
        step = security.totp_match(_open_totp(row["totp_secret"]), code, row["totp_last_step"])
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
    row = one(conn, "SELECT * FROM app_user WHERE id = %s FOR UPDATE", (user.id,))
    if row["locked_until"] and row["locked_until"] > dt.datetime.now(dt.UTC):
        raise Refused(429, "Too many wrong codes. Try again in 15 minutes.")
    if not _second_factor(conn, row, code):
        raise Refused(403, "That code did not work. Wait for the next one and try again.", code="bad_code")
    conn.execute("UPDATE session SET mfa_at = now() WHERE id = %s", (user.session_id,))
    ledger.record(conn, user, "CONFIRMED_AGAIN", "user", user.id)


def count_bad_code(conn: Conn, user_id) -> None:
    conn.execute("""UPDATE app_user SET failed_logins = CASE WHEN failed_logins + 1 >= %(max)s THEN 0 ELSE failed_logins + 1 END,
                           locked_until = CASE WHEN failed_logins + 1 >= %(max)s THEN now() + %(lock)s ELSE locked_until END
                     WHERE id = %(id)s""", {"max": MAX_FAILURES, "lock": LOCKOUT, "id": user_id})


def change_password(conn: Conn, user: User, current: str, new: str) -> None:
    row = one(conn, "SELECT password_hash FROM app_user WHERE id = %s", (user.id,))
    if not security.check_password(row["password_hash"], current):
        raise Refused(403, "The current password is not right.")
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
    row = one(conn, "SELECT * FROM app_user WHERE id = %s FOR UPDATE", (user_id,))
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
    codes = issue_recovery_codes(conn, user_id)
    ledger.record(conn, actor, "ACCOUNT_RESET", "user", user_id)
    return {"id": user_id, "password": password, "otpauth": security.totp_uri(secret, row["email"]),
            "recovery_codes": codes}


def listing(conn: Conn) -> list[dict]:
    return all_rows(conn, """SELECT u.id, u.name, u.email, u.role, u.clearance, u.sections, u.is_active, u.created_at,
                                    (SELECT max(s.created_at) FROM session s WHERE s.user_id = u.id) AS last_sign_in
                               FROM app_user u ORDER BY u.is_active DESC, lower(u.name)""")
