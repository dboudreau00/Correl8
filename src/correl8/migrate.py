"""Applies the numbered SQL files, each once, and refuses to run if one that ran has since changed."""
from __future__ import annotations

import hashlib
from importlib.resources import files
from urllib.parse import unquote, urlsplit

import psycopg
from psycopg import sql

from correl8.config import owner_database_url, settings

#: Tables the running application may add to but never alter or empty.
APPEND_ONLY = ("ledger_anchor", "policy_version", "profile_version", "review", "gate_override", "declaration",
               "style_calibration", "style_fingerprint", "style_comparison")


def migration_files() -> list[tuple[str, str]]:
    folder = files("correl8") / "migrations"
    return sorted((f.name, f.read_text()) for f in folder.iterdir() if f.name.endswith(".sql"))


def migrate(owner_url: str | None = None, app_url: str | None = None) -> list[str]:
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
            conn.execute(text)
            conn.execute("INSERT INTO schema_migration (name, sha256) VALUES (%s, %s)", (name, digest))
            applied.append(name)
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
        "REVOKE DELETE ON blob, item, claim, profile, app_user, report FROM {}",
    ):
        conn.execute(sql.SQL(statement).format(r))
    for table in APPEND_ONLY:
        conn.execute(sql.SQL("REVOKE UPDATE, DELETE ON {} FROM {}").format(sql.Identifier(table), r))
