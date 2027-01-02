"""Applies the numbered SQL files, each once, and refuses to run if one that ran has since changed."""
from __future__ import annotations

import hashlib
from importlib.resources import files
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from correl8.config import ConfigError, owner_database_url, settings

#: Tables the running application may add to but never alter or empty.
APPEND_ONLY = ("ledger_anchor", "policy_version", "policy_text", "profile_version", "review", "gate_override",
               "declaration", "style_calibration", "style_fingerprint", "style_comparison",
               "style_saved", "exported_file", "version_holds", "report_holds", "version_offer", "key_check", "link_check",
               "share_source", "share_receipt")
#: All of a stored file's record that the running application may change.
BLOB_CHANGES = ("locked_until", "deleted_at", "removed_at")


def migration_files() -> list[tuple[str, str]]:
    folder = files("correl8") / "migrations"
    return sorted((f.name, f.read_text()) for f in folder.iterdir() if f.name.endswith(".sql"))


def migrate(owner_url: str | None = None, app_url: str | None = None, *, upto: set[str] | None = None) -> list[str]:
    """`upto` is for a restore: only the files the backup was made under, and no rights given yet."""
    applied: list[str] = []
    with psycopg.connect(owner_url or owner_database_url()) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(824002)")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migration
                        (name text PRIMARY KEY, sha256 bytea NOT NULL, applied_at timestamptz DEFAULT now())""")
        seen = dict(conn.execute("SELECT name, sha256 FROM schema_migration").fetchall())
        for name, text in migration_files():
            digest = hashlib.sha256(text.encode()).digest()
            if name in seen:
                if seen[name] != digest:
                    raise RuntimeError(f"{name} was edited after it ran. Add a new file instead")
                continue
            if upto is not None and name not in upto:
                continue
            conn.execute(text)
            conn.execute("INSERT INTO schema_migration (name, sha256) VALUES (%s, %s)", (name, digest))
            applied.append(name)
        if upto is None:
            _grant(conn, app_url or settings().database_url)
    return applied


def _grant(conn: psycopg.Connection, app_url: str) -> None:
    """The application's own role: it owns nothing, and cannot touch the ledger except by appending."""
    url = urlsplit(app_url)
    role, password = unquote(url.username or ""), unquote(url.password or "")
    owner = conn.execute("SELECT current_user").fetchone()[0]
    if not role or role == owner:
        raise RuntimeError("CORREL8_DATABASE_URL must name its own role, not the schema owner")
    r = sql.Identifier(role)
    if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is None:
        conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS").format(r))
    conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(r, sql.Literal(password)))
    for statement in (
        "GRANT USAGE ON SCHEMA public TO {}",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}",
        "GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {}",
        "REVOKE ALL ON ledger, schema_migration FROM {}",
        "GRANT SELECT ON ledger, schema_migration TO {}",
        "REVOKE DELETE ON blob, item, claim, profile, app_user, report, event, profile_merge FROM {}",
    ):
        conn.execute(sql.SQL(statement).format(r))
    conn.execute(sql.SQL("REVOKE UPDATE ON blob FROM {}").format(r))
    conn.execute(sql.SQL("GRANT UPDATE ({}) ON blob TO {}").format(sql.SQL(", ").join(map(sql.Identifier, BLOB_CHANGES)), r))
    for table in APPEND_ONLY:
        if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is None:       # a later file makes it
            continue
        conn.execute(sql.SQL("REVOKE UPDATE, DELETE ON {} FROM {}").format(sql.Identifier(table), r))


def rotate_keys(owner_url: str | None = None) -> dict:
    """Put the key of every stored file, and every authenticator secret, under the key named by CORREL8_KEK_ID. Each file's
    change is a row in the ledger. Safe to repeat. A key that does not open is left as it is and the rest goes on: one bad
    file must not hold up a whole deployment. Returns what is still under an older key, and {} when nothing is:
    `files` [{blob, key, what, title, profile}], `secrets` [email], and `waiting` {key: dumps that wait to be read with a password}."""
    from correl8 import accounts, crypto, keys, ledger, store
    active = settings().kek_id
    try:
        url = owner_url or owner_database_url()
    except ConfigError as exc:
        raise ConfigError("rotate-keys changes what only the owner of the database may change, and this container was not given the owner's "
                          "address. Run it where `correl8 migrate` runs: docker compose run --rm migrate correl8 rotate-keys") from exc
    files, secrets, moved = [], [], 0
    with psycopg.connect(url, row_factory=dict_row, autocommit=True) as conn:
        said = keys.wrong(conn, note=False)
        if said:                # a new key whose name the database knows under another value would be a second wrong key
            raise ConfigError(said)
        for b in conn.execute("SELECT id, wrapped_key, kek_id FROM blob WHERE kek_id <> %s AND removed_at IS NULL ORDER BY id", (active,)).fetchall():
            try:
                key = crypto.unwrap(b["wrapped_key"], b["kek_id"], store._KEY_PURPOSE)
            except crypto.Tampered:
                files.append({"blob": b["id"], "key": b["kek_id"]} | _whose_file(conn, b["id"]))
                continue
            with conn.transaction():
                wrapped, kek_id = crypto.wrap(key, store._KEY_PURPOSE)
                conn.execute("SELECT rotate_blob_key(%s, %s, %s)", (b["id"], wrapped, kek_id))
            moved += 1
        with conn.transaction():
            for u in conn.execute("SELECT id, email, totp_secret FROM app_user ORDER BY id FOR NO KEY UPDATE").fetchall():
                if bytes(u["totp_secret"]).startswith(active.encode() + b"\x00"):
                    continue
                try:
                    opened = accounts._open_totp(u["totp_secret"])
                except (crypto.Tampered, ValueError):
                    secrets.append(u["email"])
                    continue
                conn.execute("UPDATE app_user SET totp_secret = %s WHERE id = %s", (accounts._seal_totp(opened), u["id"]))
            from correl8 import partners, signing
            signing.rewrap(conn)            # the key that signs packs and exports, if one was made
            partners.rewrap(conn)           # and what is shared with each firm this one is connected to
            keys.note_active(conn)
            # A service that still runs with the settings it was started with may have taken a file in meanwhile.
            known = {f["blob"] for f in files}
            files += [{"blob": b["id"], "key": b["kek_id"]} | _whose_file(conn, b["id"]) for b in conn.execute(
                "SELECT id, kek_id FROM blob WHERE kek_id <> %s AND removed_at IS NULL", (active,)).fetchall() if b["id"] not in known]
            ledger.record(conn, ledger.SYSTEM, "KEYS_ROTATED", to_key=active, files_moved=moved, files_left=len(files), secrets_left=len(secrets))
        # The password of a dump that still waits to be read is under the key of the day it was given.
        waiting = {r["kek"]: r["n"] for r in conn.execute("""SELECT payload->>'kek' AS kek, count(*) AS n FROM job
                                                              WHERE payload->>'kek' <> %s GROUP BY 1""", (active,))}
    return {k: v for k, v in (("files", files), ("secrets", secrets), ("waiting", waiting)) if v}


def _whose_file(conn: psycopg.Connection, blob_id) -> dict:
    """What a stored file is to the people who use it, for a line an operator can act on."""
    row = conn.execute("""SELECT CASE WHEN i.blob_id = %(b)s THEN 'the file as it arrived' WHEN i.sealed_blob_id = %(b)s THEN 'the sealed copy'
                                      ELSE 'the picture shown' END AS what, i.title, p.display_name AS profile, i.purged_at IS NOT NULL AS gone
                            FROM item i JOIN profile p ON p.id = i.profile_id WHERE %(b)s IN (i.blob_id, i.sealed_blob_id, i.display_blob_id)
                           UNION ALL SELECT 'a report', 'version ' || v.number || ', ' || r.type, p.display_name, false
                            FROM report r JOIN profile_version v ON v.id = r.version_id JOIN profile p ON p.id = r.profile_id WHERE r.blob_id = %(b)s
                           LIMIT 1""", {"b": blob_id}).fetchone()
    return {k: row[k] for k in ("what", "title", "profile")} if row else {"what": "a file no record points at", "title": "", "profile": ""}
