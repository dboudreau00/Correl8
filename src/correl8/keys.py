"""Whether the keys this server was started with are the keys its database was made with.

A file taken in under a wrong key is hashed, stored and shown as kept, and can never be opened again. So the key is compared
before anything is written: `correl8 serve`, `correl8 worker` and every `store.put` call `check`. What is compared is a check
value (`crypto.check_value`), kept in `key_check` the first time a key is proven on something already stored under its name.
"""
from __future__ import annotations

from correl8 import crypto
from correl8.config import settings
from correl8.db import Conn, all_rows, one

_FILE_KEY, _TOTP = b"correl8/file-key/v1", b"correl8/totp/v1"
#: The names of the keys that authenticator secrets are under. A secret is the name, a NUL, and the wrapped bytes.
_SIGN_IN_KEYS = """SELECT DISTINCT convert_from(substring(totp_secret FROM 1 FOR position('\\x00'::bytea IN totp_secret) - 1), 'UTF8') AS kek_id
                     FROM app_user WHERE position('\\x00'::bytea IN totp_secret) > 1"""


class WrongKey(Exception):
    """The message is for the person who runs the server, and is safe to show."""


def _noted(conn: Conn) -> dict[str, str]:
    return {r["kek_id"]: r["check_value"] for r in all_rows(conn, "SELECT kek_id, check_value FROM key_check")}


def _opens_what_is_stored(conn: Conn, kek_id: str) -> bool:
    """Try the key on one stored file key and one authenticator secret under its name. True when there is nothing to try."""
    blob = one(conn, "SELECT wrapped_key FROM blob WHERE kek_id = %s ORDER BY created_at LIMIT 1", (kek_id,))
    user = one(conn, "SELECT totp_secret FROM app_user WHERE substring(totp_secret FROM 1 FOR %s) = %s ORDER BY created_at LIMIT 1",
               (len(kek_id.encode()) + 1, kek_id.encode() + b"\x00"))
    try:
        if blob:
            crypto.unwrap(bytes(blob["wrapped_key"]), kek_id, _FILE_KEY)
        if user:
            crypto.unwrap(bytes(user["totp_secret"]).partition(b"\x00")[2], kek_id, _TOTP)
    except crypto.Tampered:
        return False
    return True


def wrong(conn: Conn, *, note: bool = True) -> str | None:
    """What is wrong with a key this server holds, in a sentence, or None. A key the database has not met is tried on what is
    stored under its name, and its check value is noted when it opens that, or when there is nothing under that name yet."""
    s, noted = settings(), _noted(conn)
    for kek_id, key in s.keks.items():
        mine, name = crypto.check_value(key), "CORREL8_KEK" if kek_id == s.kek_id else f"the key {kek_id} in CORREL8_KEK_RETIRED"
        if kek_id in noted:
            if noted[kek_id] != mine:
                return (f"{name} is not the key this database was made with. The database expects key {kek_id} with check value "
                        f"{noted[kek_id]}, and the key given has check value {mine}. Put the right key in place and start again. "
                        "Nothing was written.")
            continue
        if not _opens_what_is_stored(conn, kek_id):
            return (f"{name} is not the key this database was made with: it does not open what is stored under the name {kek_id}. "
                    f"The key given has check value {mine}. Put the right key in place and start again. Nothing was written.")
        if note:
            conn.execute("INSERT INTO key_check (kek_id, check_value) VALUES (%s, %s) ON CONFLICT DO NOTHING", (kek_id, mine))
    return None


def check(conn: Conn) -> None:
    """Raise `WrongKey` unless every key this server holds is the one the database knows by that name."""
    said = wrong(conn)
    if said:
        raise WrongKey(said)


def missing(conn: Conn) -> dict[str, int]:
    """{key name: stored files under it} for keys that files or sign-in secrets need and this server does not hold."""
    ring = list(settings().keks)
    out = {r["kek_id"]: r["n"] for r in all_rows(conn, """SELECT kek_id, count(*) AS n FROM blob
                                                          WHERE removed_at IS NULL AND kek_id <> ALL(%s) GROUP BY kek_id""", (ring,))}
    for r in all_rows(conn, _SIGN_IN_KEYS):
        if r["kek_id"] not in ring:
            out.setdefault(r["kek_id"], 0)
    return out


def sign_in_stopped(conn: Conn) -> str | None:
    """Why nobody can sign in, when that is the server's key and not the person. It is said to everybody alike, before anything
    they typed is looked at, so it gives away nothing about an account."""
    said = wrong(conn, note=False)
    if said is None:
        away = sorted({r["kek_id"] for r in all_rows(conn, _SIGN_IN_KEYS)} - set(settings().keks))
        if away:
            said = f"Sign-in secrets are sealed under the key {', '.join(away)}, which this server was not given."
    return said and ("Nobody can sign in at the moment, and nothing is wrong with your account: the server was started with a key that "
                     "does not open its database. Ask the person who runs it to look at its log and at CORREL8_KEK.")


def listing(conn: Conn) -> list[dict]:
    """KeyInfo[]: every key this server holds or the database needs, by name and check value. Never a key."""
    s, noted, away = settings(), _noted(conn), missing(conn)
    files = {r["kek_id"]: r["n"] for r in all_rows(conn, "SELECT kek_id, count(*) AS n FROM blob WHERE removed_at IS NULL GROUP BY kek_id")}
    names = sorted(set(s.keks) | set(noted) | set(away), key=lambda k: (k != s.kek_id, k))
    return [{"id": k, "active": k == s.kek_id, "present": k in s.keks, "files": files.get(k, 0),
             "check": crypto.check_value(s.keks[k]) if k in s.keks else noted.get(k),
             "matches": None if k not in s.keks or k not in noted else noted[k] == crypto.check_value(s.keks[k])} for k in names]


def active_check() -> str:
    s = settings()
    return crypto.check_value(s.keks[s.kek_id])


def note_active(conn: Conn) -> None:
    """After a rotation: the key now in use is proven on everything it wrapped."""
    conn.execute("INSERT INTO key_check (kek_id, check_value) VALUES (%s, %s) ON CONFLICT DO NOTHING", (settings().kek_id, active_check()))



def at_start() -> list[str]:
    """For `correl8 serve` and `correl8 worker`. Raises `ConfigError` (exit 2) when a key is wrong. Gives the lines to print
    about keys that are needed and not there: those stop nothing from being written, so they do not stop the start."""
    import psycopg

    from correl8.config import ConfigError
    from correl8.db import transaction
    try:
        with transaction() as conn:
            said, away = wrong(conn), missing(conn)
    except psycopg.errors.UndefinedTable as exc:
        raise ConfigError("The database is older than this program. Run `correl8 migrate` first.") from exc
    if said:
        raise ConfigError(said)
    return [f"Key {k} is not in CORREL8_KEK_RETIRED: {n} stored files{' and sign-in secrets' if not n else ''} under it cannot be opened "
            "until it is put back." for k, n in sorted(away.items())]
