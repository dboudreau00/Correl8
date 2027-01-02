"""People, sign-in and sessions."""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import ipaddress
import logging
import re
import unicodedata
from dataclasses import dataclass

from correl8 import crypto, ledger, security
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found

ABSOLUTE = dt.timedelta(hours=12)
IDLE = dt.timedelta(minutes=30)
FRESH = dt.timedelta(minutes=15)
MAX_FAILURES, LOCKOUT = 5, dt.timedelta(minutes=15)
MAX_FAILURES_ANYWHERE = 100
#: How long a browser is remembered as one an account has signed in from.
DEVICE = dt.timedelta(days=90)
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
    #: The master administrator: the one who answers for the installation, and reads the whole ledger. A flag on an
    #: administrator's account, which only the command line can set.
    master: bool = False

    @property
    def can_write(self) -> bool:
        return self.role != "VIEWER"

    @property
    def is_auditor(self) -> bool:
        return self.role in ("ADMIN", "REVIEWER")

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"

    @property
    def fresh(self) -> bool:
        return dt.datetime.now(dt.UTC) - self.mfa_at < FRESH

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "email": self.email, "role": self.role,
                "clearance": self.clearance, "sections": sorted(self.sections),
                "must_change_password": self.must_change_password, "fresh": self.fresh, "master": self.master}


def _seal_totp(secret: bytes) -> bytes:
    blob, kek_id = crypto.wrap(secret, _TOTP)
    return kek_id.encode() + b"\x00" + blob


def _open_totp(sealed: bytes) -> bytes:
    kek_id, _, blob = bytes(sealed).partition(b"\x00")
    return crypto.unwrap(blob, kek_id.decode(), _TOTP)


def _as_read(name: str) -> str:
    """A name as a reader takes it in: case, width and spacing aside."""
    return " ".join("".join(c for c in unicodedata.normalize("NFKC", name) if unicodedata.category(c) not in ("Cf", "Cc")).casefold().split())


def _name_free(conn: Conn, name: str) -> None:
    """The log names people. Nobody may be called what the product calls itself, or what a colleague is called."""
    wanted = _as_read(name)
    if wanted in ledger.RESERVED_NAMES:
        raise invalid(f"“{name.strip()}” is how Correl8 signs its own work in the activity log. Give the person's own name.")
    if any(_as_read(r["name"]) == wanted for r in all_rows(conn, "SELECT name FROM app_user WHERE is_active")):
        raise conflict("An active account already has that name, and the activity log could not tell the two apart. Add an "
                       "initial, a second name or a team.")


def _tell_admins(conn: Conn, kind: str, message: str) -> None:
    from correl8 import alerts  # here, because it reads this module
    alerts.tell_admins(conn, kind, message)


def create(conn: Conn, actor, *, email: str, name: str, role: str, clearance: str = "AMBER",
           sections: list[str] | None = None, password: str | None = None, master: bool | None = None) -> dict:
    """A new account. The password and the authenticator secret are returned once and never again. `master` makes a master
    administrator, which the database allows only to the owner of its tables; left out, the first administrator that the
    command line makes on a system without a master is one."""
    import secrets
    email = email.strip()
    if "@" not in email or role not in ROLES or clearance not in TLP or not name.strip():
        raise invalid("Give a name, an email address, a role and a clearance.")
    if set(sections or []) - set(SECTIONS):
        raise invalid("That section is not one Correl8 restricts.")
    if value(conn, "SELECT 1 FROM app_user WHERE lower(email) = lower(%s)", (email,)):
        raise conflict("An account with that email already exists.")
    _within(actor, clearance, sections or [])
    _name_free(conn, name)
    if master and role != "ADMIN":
        raise invalid("A master administrator is an administrator. Give the role ADMIN.")
    if master is None:
        master = role == "ADMIN" and not isinstance(actor, User) and value(conn, "SELECT 1 FROM app_user WHERE is_master LIMIT 1") is None
    chosen = password or "-".join(secrets.token_hex(2) for _ in range(4))
    secret = security.new_totp_secret()
    row = one(conn, """INSERT INTO app_user (email, name, password_hash, must_change_password, totp_secret, role,
                                             clearance, sections, is_master)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              (email, name.strip(), security.hash_password(chosen), password is None, _seal_totp(secret), role,
               clearance, sorted(set(sections or [])), bool(master)))
    codes = issue_recovery_codes(conn, row["id"])
    ledger.record(conn, actor, "ACCOUNT_CREATED", "user", row["id"], role=role, clearance=clearance,
                  sections=sorted(set(sections or [])), **({"master": True} if master else {}))
    if role == "ADMIN":
        _tell_admins(conn, "ADMIN_CHANGED", f"{actor.name} made {'a master administrator' if master else 'an administrator'} "
                     f"account for {name.strip()} ({email}), cleared for {clearance.replace('_', '+')}.")
    elif isinstance(actor, User):           # somebody with two accounts could review their own work
        _tell_admins(conn, "ACCOUNT_MADE", f"{actor.name} made an account for {name.strip()} ({email}): {_level(role).lower()}, cleared for {_level(clearance)}, "
                     f"restricted sections {_level(sorted(set(sections or [])))}.")
    return {"id": row["id"], "password": chosen, "otpauth": security.totp_uri(secret, email), "recovery_codes": codes}


def _within(actor, clearance: str, sections) -> None:
    """An administrator hands out no more than they hold. A master, and the command line, may."""
    if isinstance(actor, User) and not actor.master and (TLP.index(clearance) > TLP.index(actor.clearance) or set(sections) - actor.sections):
        raise Refused(403, "You can give, or reset, no more clearance and sections than you hold yourself. Ask a master administrator.")


def set_master(conn: Conn, actor, email: str, on: bool) -> dict:
    """Grant or remove the master flag. `conn` must belong to the owner of the tables: the database refuses anybody else."""
    row = one(conn, "SELECT id, name, email, role, is_active, is_master FROM app_user WHERE lower(email) = lower(%s) FOR NO KEY UPDATE",
              (email.strip(),))
    if row is None:
        raise not_found("An account with that email")
    if on and (row["role"] != "ADMIN" or not row["is_active"]):
        raise conflict("Only an active administrator can be a master administrator. Make the account an administrator first.")
    if row["is_master"] == on:
        raise conflict(f"{row['name']} is {'already' if on else 'not'} a master administrator.")
    if not on and row["is_active"] and value(conn, "SELECT count(*) FROM app_user WHERE is_master AND is_active") == 1:
        raise conflict("This is the only active master administrator. Make another one first.")
    conn.execute("UPDATE app_user SET is_master = %s WHERE id = %s", (on, row["id"]))
    ledger.record(conn, actor, "MASTER_GRANTED" if on else "MASTER_REMOVED", "user", row["id"])
    _tell_admins(conn, "ADMIN_CHANGED", f"{row['name']} ({row['email']}) {'is now' if on else 'is no longer'} a master administrator. "
                 "This was done from the command line on the server.")
    return row


def issue_recovery_codes(conn: Conn, user_id) -> list[str]:
    codes = security.new_recovery_codes()
    conn.execute("DELETE FROM recovery_code WHERE user_id = %s", (user_id,))
    for code in codes:
        conn.execute("INSERT INTO recovery_code (user_id, code_hash) VALUES (%s, %s)",
                     (user_id, security.recovery_hash(code)))
    return codes


def _whose(email: str) -> bytes:
    return hashlib.sha256(email.strip().lower().encode("utf-8", "replace")).digest()


def _account(conn: Conn, email: str) -> bytes:
    """By the address on record, so that every spelling the database takes for it has one count."""
    return _whose(value(conn, "SELECT email FROM app_user WHERE lower(email) = lower(%s)", (email.strip(),)) or email)


def _network(address: str) -> str:
    """Who is counted as one caller. One line of IPv6 is a whole /64, and can change its address at will."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address[:64] or "unknown"
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return str(ip) if ip.version == 4 else str(ipaddress.ip_network((ip, 64), strict=False))


def unknown_mark(email: str) -> str:
    """What a wrong sign-in for no account is known by in the ledger: the same for the same typing, so one typo can be told
    from a sweep over many addresses. Keyed, because people type passwords into this box."""
    from correl8.config import settings
    s = settings()
    return hmac.new(hashlib.sha256(b"correl8/unknown-account/v1" + s.keks[s.kek_id]).digest(), _whose(email), "sha256").hexdigest()[:16]


def _place(conn: Conn, email: str, address: str, device: str) -> tuple[str, bool]:
    """Where wrong tries by this caller are counted, and whether that is a browser the account has signed in from. Such a
    browser has a count of its own, so that nobody else's wrong tries can close the door on it."""
    if device:
        mark = security.token_hash(device)
        if value(conn, """SELECT 1 FROM known_device d JOIN app_user u ON u.id = d.user_id
                           WHERE d.token_hash = %s AND lower(u.email) = lower(%s) AND d.last_used_at > now() - %s""",
                 (mark, email.strip(), DEVICE)) is not None:
            return f"browser:{mark.hex()[:32]}", True
    return _network(address), False


def _locked(conn: Conn, whose: bytes, place: str, known: bool = False) -> bool:
    """The lock on the whole account, for guessing from many places, does not hold for a browser the account has used."""
    return value(conn, "SELECT 1 FROM sign_in_failure WHERE account = %s AND address = ANY(%s) AND locked_until > now() LIMIT 1",
                 (whose, [place] if known else [place, ""])) is not None


def before_sign_in(conn: Conn, email: str, address: str = "", device: str = "") -> tuple[str | None, bool]:
    """The stored hash to compare the password with, and whether it is worth comparing. Comparing takes a tenth of a second,
    so it is done between two transactions, while no connection and no lock is held: `security.check_password`."""
    stored = value(conn, "SELECT password_hash FROM app_user WHERE lower(email) = lower(%s)", (email.strip(),))
    return stored, not _locked(conn, _account(conn, email), *_place(conn, email, address, device))


def remember_device(conn: Conn, user_id, device: str = "") -> str | None:
    """After a sign-in: the cookie to give this browser, or None when it needs none. What the browser sent is never sent back:
    a cookie of the shape given out here is remembered for this account as well (one browser, several accounts: one cookie),
    and anything else is replaced by a new one."""
    if re.fullmatch(r"[A-Za-z0-9_-]{20,100}", device):
        held, made = security.token_hash(device), None
        if value(conn, "UPDATE known_device SET last_used_at = now() WHERE token_hash = %s AND user_id = %s RETURNING 1", (held, user_id)) is not None:
            return None
    else:
        made = security.new_token()
        held = security.token_hash(made)
    conn.execute("INSERT INTO known_device (token_hash, user_id) VALUES (%s, %s) ON CONFLICT DO NOTHING", (held, user_id))
    conn.execute("DELETE FROM known_device WHERE user_id = %s AND last_used_at < now() - %s", (user_id, DEVICE))
    return made


def sign_in(conn: Conn, email: str, password: str, code: str, address: str = "",
            checked: tuple[str | None, bool] | None = None, device: str = "") -> tuple[str, dict] | None:
    """A session token and the account, or None. The caller commits either way, so failures are counted and
    recorded; which part was wrong is written to the ledger and never told to the person. `checked` is the hash from
    `before_sign_in` and whether the password matched it. `device` is the cookie of a browser that signed in before."""
    whose, network = _account(conn, email), _network(address)
    place, known = _place(conn, email, address, device)
    # Everybody who tries this account from here waits for each other, so a burst is counted one by one.
    conn.execute("INSERT INTO sign_in_failure (account, address) VALUES (%s, %s) ON CONFLICT (account, address) DO UPDATE SET last_at = now()",
                 (whose, place))
    locked = _locked(conn, whose, place, known)
    row = one(conn, "SELECT * FROM app_user WHERE lower(email) = lower(%s) FOR NO KEY UPDATE", (email.strip(),))
    actor = ledger.Actor(row["id"], row["name"]) if row else ledger.SYSTEM
    target = ("user", row["id"]) if row else ()
    # Whose browser it is, where that is known, and for no account a mark of what was typed.
    said = {"address": network} | ({"known_browser": True} if known else {}) | ({} if row else {"account": unknown_mark(email)})
    if locked:
        if value(conn, """UPDATE sign_in_failure SET turned_away = turned_away + 1 WHERE account = %s AND address = %s
                          RETURNING turned_away""", (whose, place)) == 1:
            ledger.record(conn, actor, "SIGN_IN_FAILED", *target, reason="locked after repeated failures", **said)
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
        if _count_failure(conn, whose, place, known) and row:
            _tell_admins(conn, "SIGN_IN_LOCKED", f"Sign-in to the account of {row['name']} was locked for {LOCKOUT // dt.timedelta(minutes=1)} "
                         f"minutes after {MAX_FAILURES} wrong tries from {network or 'an unknown address'}"
                         f"{', on a browser the account has used before' if known else ''}. If that was not {row['name']}, "
                         "look at Activity for that address. Users has an Unlock button.")
        if row is None:
            from correl8 import audit
            n = audit.count_in(conn, dt.timedelta(minutes=1), "no such account", network)        # rows are for good, and anybody can make these
            if n > audit.MOST_ANONYMOUS + 1:
                return None
            if n == audit.MOST_ANONYMOUS + 1:
                said = {"address": network, "not_listed": "more sign-ins for no account from this address in this minute"}
        ledger.record(conn, actor, "SIGN_IN_FAILED", *target, reason=reason, **said)
        return None
    # Right tries from a new place also forgive the account as a whole. A known browser only ever had a count of its own.
    conn.execute("DELETE FROM sign_in_failure WHERE account = %s AND address = ANY(%s)", (whose, [place] if known else [place, ""]))
    token = security.new_token()
    session = value(conn, "INSERT INTO session (user_id, token_hash, expires_at) VALUES (%s, %s, now() + %s) RETURNING id",
                    (row["id"], security.token_hash(token), ABSOLUTE))
    ledger.record(conn, actor, "SIGNED_IN", "user", row["id"], **said, session=str(session))
    return token, row


def _count_failure(conn: Conn, whose: bytes, place: str, known: bool = False) -> bool:
    """Five wrong tries from one place end the trying from there. Somebody who only knows an email address can so lock out
    themselves and not its owner. The account as a whole has a far higher limit, for guessing from many places at once.
    True when this try is the one that locked the place."""
    locked = False
    for address, limit in ((place, MAX_FAILURES),) if known else ((place, MAX_FAILURES), ("", MAX_FAILURES_ANYWHERE)):
        started = value(conn, """INSERT INTO sign_in_failure AS f (account, address, failures) VALUES (%(whose)s, %(address)s, 1)
                        ON CONFLICT (account, address) DO UPDATE SET last_at = now(), turned_away = 0,
                          failures = CASE WHEN f.failures + 1 >= %(limit)s THEN 0 ELSE f.failures + 1 END,
                          locked_until = CASE WHEN f.failures + 1 >= %(limit)s THEN now() + %(lock)s ELSE f.locked_until END
                        RETURNING failures = 0 AND locked_until > now()""",
                        {"whose": whose, "address": address, "limit": limit, "lock": LOCKOUT})
        locked = locked or bool(started)
    conn.execute("""DELETE FROM sign_in_failure WHERE ctid = ANY(ARRAY(SELECT ctid FROM sign_in_failure
                     WHERE last_at < now() - interval '1 day' LIMIT 100 FOR UPDATE SKIP LOCKED))""")
    return locked


def unlock(conn: Conn, actor, email: str | None = None, *, user_id=None) -> dict:
    """End every lock on an account, and forget the wrong tries that led to it."""
    row = one(conn, "SELECT id, name, email FROM app_user WHERE id = %s", (user_id,)) if user_id else \
        one(conn, "SELECT id, name, email FROM app_user WHERE lower(email) = lower(%s)", ((email or "").strip(),))
    if row is None:
        raise not_found("That account" if user_id else "An account with that email")
    conn.execute("DELETE FROM sign_in_failure WHERE account = %s", (_whose(row["email"]),))
    conn.execute("UPDATE app_user SET failed_logins = 0, locked_until = NULL WHERE id = %s", (row["id"],))
    ledger.record(conn, actor, "ACCOUNT_UNLOCKED", "user", row["id"])
    _tell_admins(conn, "ACCOUNT_UNLOCKED", f"{actor.name} ended the sign-in lock on the account of {row['name']}.")
    return row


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
                row["session_id"], row["mfa_at"], row["must_change_password"], row["is_master"] and row["role"] == "ADMIN")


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


_ONLY_MASTER = ("Only a master administrator can demote, lower, switch off or reset an administrator. Ask one, or use the "
                "`correl8` command on the server.")


def _by_master(actor) -> bool:
    """The command line answers for itself: whoever has a shell there has the database too."""
    return not isinstance(actor, User) or actor.master


def _level(v) -> str:
    from correl8.vocab import LABELS
    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, list):
        return ", ".join(LABELS["restricted_section"].get(x, x).lower() for x in v) or "none"
    return LABELS["role"].get(v) or LABELS["tlp"].get(v) or str(v)


def update(conn: Conn, actor, user_id, *, role: str | None = None, clearance: str | None = None,
           sections: list[str] | None = None, is_active: bool | None = None) -> None:
    # All of them, always in the same order, before anything is counted: two administrators who change each other at the same
    # moment would otherwise each still see the other.
    conn.execute("SELECT 1 FROM app_user WHERE role = 'ADMIN' AND is_active ORDER BY id FOR NO KEY UPDATE")
    row = one(conn, "SELECT * FROM app_user WHERE id = %s FOR NO KEY UPDATE", (user_id,))
    if row is None:
        raise not_found("That account")
    if role and role not in ROLES or clearance and clearance not in TLP or set(sections or []) - set(SECTIONS):
        raise invalid("That role, clearance or section is not one Correl8 knows.")
    was = {"role": row["role"], "clearance": row["clearance"], "sections": sorted(row["sections"]), "is_active": row["is_active"]}
    wanted = {"role": role, "clearance": clearance, "sections": sorted(set(sections)) if sections is not None else None, "is_active": is_active}
    now = {k: v for k, v in wanted.items() if v is not None and v != was[k]}
    if not now:
        return
    own = isinstance(actor, User) and str(actor.id) == str(row["id"])
    lowers = ("role" in now and was["role"] == "ADMIN") or now.get("is_active") is False \
        or ("clearance" in now and TLP.index(now["clearance"]) < TLP.index(was["clearance"])) \
        or ("sections" in now and not set(was["sections"]) <= set(now["sections"]))
    raises = ("clearance" in now and TLP.index(now["clearance"]) > TLP.index(was["clearance"])) \
        or ("sections" in now and bool(set(now["sections"]) - set(was["sections"])))
    if was["role"] == "ADMIN" and lowers and not _by_master(actor):
        raise Refused(403, _ONLY_MASTER)
    if raises and not own:
        _within(actor, now.get("clearance", "CLEAR"), set(now.get("sections", [])) - set(was["sections"]))
    if own and raises:
        raise Refused(403, "Nobody raises their own clearance or opens a restricted section for themselves. Ask another administrator.")
    losing_admin = was["role"] == "ADMIN" and was["is_active"] and ("role" in now or now.get("is_active") is False)
    if losing_admin and value(conn, "SELECT count(*) FROM app_user WHERE role = 'ADMIN' AND is_active") == 1:
        raise conflict("This is the only active administrator. Make another one first.")
    if row["is_master"] and "role" in now:
        raise conflict(f"{row['name']} is a master administrator, and a master is an administrator. Take that away first, on the "
                       f"server: `correl8 master --email {row['email']} --remove`.")
    if row["is_master"] and now.get("is_active") is False and value(conn, "SELECT count(*) FROM app_user WHERE is_master AND is_active") == 1:
        raise conflict("This is the only active master administrator. Make another one first with `correl8 master` on the server.")
    if now.get("is_active") is True:
        _name_free(conn, row["name"])
    conn.execute("""UPDATE app_user SET role = coalesce(%s, role), clearance = coalesce(%s::tlp, clearance),
                           sections = coalesce(%s, sections), is_active = coalesce(%s, is_active) WHERE id = %s""",
                 (now.get("role"), now.get("clearance"), now.get("sections"), now.get("is_active"), user_id))
    if now.get("is_active") is False:
        conn.execute("UPDATE session SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL", (user_id,))
    # What it was and what it is, for the fields that changed: a row that stands alone.
    ledger.record(conn, actor, "ACCOUNT_CHANGED", "user", user_id, was={k: was[k] for k in now}, now=now)
    words = ", ".join(f"{k.replace('is_active', 'account').replace('_', ' ')} {_level(was[k])} to {_level(v)}" for k, v in now.items())
    if "ADMIN" in (was["role"], now.get("role")):
        _tell_admins(conn, "ADMIN_CHANGED", f"{actor.name} changed the {'master ' if row['is_master'] else ''}administrator account of "
                     f"{row['name']}: {words}.")
    if now.get("is_active") is False:
        left = one(conn, """SELECT count(*) AS n, count(*) FILTER (WHERE visibility = 'RESTRICTED') AS closed FROM profile
                             WHERE owner_id = %s AND merged_into_id IS NULL""", (user_id,))
        if left["n"]:
            _tell_admins(conn, "OWNER_LEFT", f"The account of {row['name']} was switched off. It owns {left['n']} "
                         f"{'profile' if left['n'] == 1 else 'profiles'}, {left['closed']} of them restricted. A master administrator "
                         "can give them to somebody else on the Users page.")


def reset(conn: Conn, actor, user_id) -> dict:
    """A new temporary password and authenticator secret, for somebody who lost theirs."""
    import secrets
    row = one(conn, "SELECT * FROM app_user WHERE id = %s", (user_id,))
    if row is None:
        raise not_found("That account")
    if row["role"] == "ADMIN" and not _by_master(actor):
        raise Refused(403, _ONLY_MASTER)
    _within(actor, row["clearance"], row["sections"])
    password, secret = "-".join(secrets.token_hex(2) for _ in range(4)), security.new_totp_secret()
    conn.execute("""UPDATE app_user SET password_hash = %s, must_change_password = true, totp_secret = %s,
                           totp_last_step = 0, failed_logins = 0, locked_until = NULL WHERE id = %s""",
                 (security.hash_password(password), _seal_totp(secret), user_id))
    conn.execute("UPDATE session SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL", (user_id,))
    conn.execute("DELETE FROM sign_in_failure WHERE account = %s", (_whose(row["email"]),))
    conn.execute("DELETE FROM known_device WHERE user_id = %s", (user_id,))
    codes = issue_recovery_codes(conn, user_id)
    ledger.record(conn, actor, "ACCOUNT_RESET", "user", user_id)
    if row["role"] != "ADMIN":          # whoever holds the new details is that person from here on, so the person and the other administrators hear of it
        words = f"{actor.name} reset the sign-in details of {row['name']}. The old password, authenticator and recovery codes no longer work."
        _tell_admins(conn, "ADMIN_CHANGED", words)
        conn.execute("INSERT INTO alert (user_id, kind, message, dedupe) VALUES (%s, 'ADMIN_CHANGED', %s, %s) ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING",
                     (user_id, words, f"RESET:{user_id}:{dt.datetime.now(dt.UTC).isoformat()}"))
    if row["role"] == "ADMIN":
        _tell_admins(conn, "ADMIN_CHANGED", f"{actor.name} reset the sign-in details of the {'master ' if row['is_master'] else ''}"
                     f"administrator {row['name']}. The old password, authenticator and recovery codes no longer work.")
    return {"id": user_id, "password": password, "otpauth": security.totp_uri(secret, row["email"]),
            "recovery_codes": codes}


def listing(conn: Conn) -> list[dict]:
    """UserRow. Where each last signed in from, the wrong tries of the last day and a lock, so that nobody has to read the log
    for them."""
    return all_rows(conn, """
        SELECT u.id, u.name, u.email, u.role, u.clearance, u.sections, u.is_active, u.created_at, u.is_master,
               (SELECT max(s.created_at) FROM session s WHERE s.user_id = u.id) AS last_sign_in,
               (SELECT l.detail->>'address' FROM ledger l WHERE l.actor_id = u.id AND l.action = 'SIGNED_IN'
                 ORDER BY l.seq DESC LIMIT 1) AS last_address,
               (SELECT count(*) FROM ledger l WHERE l.object_id = u.id AND l.action = 'SIGN_IN_FAILED'
                   AND l.at > now() - interval '1 day') AS failed_day,
               greatest(CASE WHEN u.locked_until > now() THEN u.locked_until END, (SELECT max(f.locked_until) FROM sign_in_failure f
                   WHERE f.account = sha256(convert_to(lower(btrim(u.email)), 'UTF8')) AND f.locked_until > now())) AS locked_until
          FROM app_user u ORDER BY u.is_active DESC, lower(u.name)""")
