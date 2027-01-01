"""The `correl8` command. Exit codes: 0 done, 1 refused or a check failed, 2 a setting or argument is wrong."""
from __future__ import annotations

import argparse
import base64
import os
import secrets
import signal
import sys
import threading
from pathlib import Path

from correl8.config import ConfigError, load_env_file, settings
from correl8.errors import Refused


def env_file() -> str:
    """A new .env. Every secret is random. compose.yml reads the first four names, Correl8 the rest."""
    owner, app, storage_key = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(32)
    storage_user = f"correl8-{secrets.token_hex(4)}"
    kek = base64.b64encode(secrets.token_bytes(32)).decode()
    return f"""# Written by `correl8 setup`. Keep this file private.
# Keep a copy of CORREL8_KEK somewhere safe and apart from the backups: without it no stored file can ever be opened.
POSTGRES_PASSWORD={owner}
CORREL8_APP_PASSWORD={app}
MINIO_ROOT_USER={storage_user}
MINIO_ROOT_PASSWORD={storage_key}
CORREL8_OWNER_DATABASE_URL=postgresql://correl8:{owner}@127.0.0.1:5432/correl8
CORREL8_DATABASE_URL=postgresql://correl8_app:{app}@127.0.0.1:5432/correl8
CORREL8_S3_ENDPOINT=127.0.0.1:9000
CORREL8_S3_ACCESS_KEY={storage_user}
CORREL8_S3_SECRET_KEY={storage_key}
CORREL8_KEK={kek}
CORREL8_BASE_URL=http://localhost:8080
"""


def _check_of(path: Path) -> str:
    from correl8 import crypto
    value = next(line.split("=", 1)[1] for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("CORREL8_KEK="))
    return crypto.check_value(base64.b64decode(value.strip()))


def setup(args) -> int:
    path = Path(args.path)
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"{path} already exists, so nothing was written. Move it away first if you mean to start again.", file=sys.stderr)
        return 1
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
        out.write(env_file())
    print(f"Wrote {path}, readable by you alone. Next, with Docker:\n\n  docker compose up -d --wait\n"
          "  docker compose run --rm app correl8 create-user --email you@example.test --name \"Your name\" --role ADMIN --clearance RED\n\n"
          "Without Docker: `correl8 migrate`, then the same `correl8 create-user`.")
    print("Copy CORREL8_KEK from it to somewhere safe. Without that key no stored file can be opened.")
    print(f"Label the copy with the key's check value: {_check_of(path)}. Settings and Health show the same value, never the key.")
    return 0


def migrate(args) -> int:
    from correl8 import store
    from correl8.migrate import migrate as apply
    applied = apply()
    store.ensure_buckets()
    print(f"Applied {', '.join(applied)}." if applied else "The database is already up to date.")
    print("The storage buckets are there, with object lock on sealed evidence and reports.")
    return 0


def create_user(args) -> int:
    from correl8 import accounts, ledger
    from correl8.db import transaction
    with transaction() as conn:
        made = accounts.create(conn, ledger.SYSTEM, email=args.email, name=args.name, role=args.role,
                               clearance=args.clearance, sections=args.section or [])
    print("Account created. These are shown once and cannot be fetched again.\n")
    print(f"  Email               {args.email.strip()}\n  Temporary password  {made['password']}")
    print(f"  Authenticator       {made['otpauth']}\n  Recovery codes      {'  '.join(made['recovery_codes'])}")
    if sys.stdout.isatty():
        import segno
        segno.make(made["otpauth"], error="m").terminal(compact=True)
    return 0


def unlock_user(args) -> int:
    from correl8 import accounts, ledger
    from correl8.db import transaction
    with transaction() as conn:
        accounts.unlock(conn, ledger.SYSTEM, args.email)
    print(f"{args.email.strip()} can sign in again. Wrong sign-ins are in the ledger, with the address each came from.")
    return 0


def rotate_keys(args) -> int:
    from correl8.migrate import rotate_keys as rotate
    left = rotate()
    if not left:
        print(f"Every stored file and authenticator secret is now under key {settings().kek_id}.")
        print("Older keys can be taken out of CORREL8_KEK_RETIRED. Keep them with the backups made before today.")
        return 0
    print(f"Everything that opened is now under key {settings().kek_id}. This did not, and is still under an older key:")
    for f in left.get("files", []):
        print(f"  {f['what']} of “{f['title']}” on {f['profile']}, under {f['key']} (stored file {f['blob']})")
    for email in left.get("secrets", []):
        print(f"  the sign-in secret of {email}: reset that account on the Admin page")
    if left.get("waiting"):
        print(f"  {sum(left['waiting'].values())} dumps that still wait to be read with a password. Run this again when they are done.")
    print("Keep the old key in CORREL8_KEK_RETIRED. A file listed here opens only under the key it was stored with: if CORREL8_KEK was "
          "ever set to another value, that value is the one to find.")
    return 1


def _need_right_key() -> None:
    """Before the first file is taken in or read: a wrong key would store files that never open again."""
    from correl8 import keys
    for line in keys.at_start():
        print(line, file=sys.stderr, flush=True)


def serve(args) -> int:
    import uvicorn
    settings()                      # a missing setting is said plainly, before anything starts
    _need_right_key()
    # X-Forwarded-For is read by Correl8, and only as far as CORREL8_TRUSTED_PROXIES says. No log of addresses: what people
    # search for is in them, and a log has no clearance. There are no web sockets, whose refusals would be logged too.
    uvicorn.run("correl8.api:create_app", factory=True, host=args.host, port=args.port, proxy_headers=False,
                server_header=False, access_log=False, ws="none")
    return 0


def _until_stopped() -> threading.Event:
    stop = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: stop.set())
    return stop


def worker(args) -> int:
    from correl8 import jobs
    settings()
    _need_right_key()
    print("The worker is taking jobs. Ctrl+C stops it after the one in hand.", flush=True)
    jobs.work(_until_stopped())
    return 0


def parser_service(args) -> int:
    """The confined reader. It reads no .env and needs no secret: only the shared spool folder."""
    from correl8 import sandbox
    spool = Path(args.spool or os.environ.get("CORREL8_SPOOL_DIR", "spool"))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"The parser is watching {spool}.", flush=True)
    sandbox.serve(spool)
    return 0


def ledger_verify(args) -> int:
    from correl8 import ledger
    from correl8.db import transaction
    with transaction() as conn:
        v = ledger.verify(conn)
        ledger.record(conn, ledger.SYSTEM, "LEDGER_VERIFIED", intact=v.intact, rows=v.rows, anchors=v.anchors,
                      problems=len(v.problems))
    if v.intact:
        print(f"The ledger is intact: {v.rows} rows, compared with {v.anchors} anchors in locked storage.")
        return 0
    print("The ledger is NOT intact. Keep the database as it is and find out what changed it.", file=sys.stderr)
    for problem in v.problems:
        print(f"  {problem}", file=sys.stderr)
    return 1


def ledger_anchor(args) -> int:
    from correl8 import ledger
    from correl8.db import transaction
    with transaction() as conn:
        seq = ledger.anchor(conn)
    print(f"Anchored the ledger at row {seq}." if seq else "Nothing new since the last anchor.")
    return 0


def evidence_verify(args) -> int:
    """Every stored file hashed again, not the day's sample. The result is a row in the ledger."""
    from correl8 import items, ledger
    found = items.verify_all(ledger.SYSTEM)
    print(f"{found['matched']} of {found['files']} stored files match the hash taken when they arrived.")
    for f in found["failed_files"]:
        print(f"  does not match: {f['what']} {f['id']} (stored file {f['blob']})", file=sys.stderr)
    if found["unreachable"]:
        print(f"  {found['unreachable']} could not be reached or opened. Check the storage server and the keys, then run this again.", file=sys.stderr)
    return 0 if found["matched"] == found["files"] else 1


def policy_load(args) -> int:
    from correl8 import ledger, upkeep
    from correl8.db import transaction
    try:
        text = Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"{args.file} could not be read ({type(exc).__name__}). Give the path of a policy file.", file=sys.stderr)
        return 1
    with transaction() as conn:
        row = upkeep.load_policy(conn, text, ledger.SYSTEM)
    print(f"Policy edition {row['version']} is in force.")
    return 0


def demo(args) -> int:
    from correl8 import demo as story
    story.run(print)
    return 0


def _arguments() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="correl8", description="Correl8: a threat actor profiler.")
    commands = top.add_subparsers(dest="command", required=True, metavar="command")

    def add(group, name: str, run, help_: str) -> argparse.ArgumentParser:
        p = group.add_parser(name, help=help_, description=help_)
        p.set_defaults(run=run)
        return p

    add(commands, "setup", setup, "write a .env file with new secrets").add_argument("--path", default=".env")
    add(commands, "migrate", migrate, "create or update the database and the storage buckets")
    p = add(commands, "create-user", create_user, "create an account and print its sign-in details once")
    p.add_argument("--email", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--role", default="ANALYST", choices=("VIEWER", "ANALYST", "REVIEWER", "ADMIN"))
    p.add_argument("--clearance", default="AMBER", choices=("CLEAR", "GREEN", "AMBER", "AMBER_STRICT", "RED"))
    p.add_argument("--section", action="append", choices=("BEHAVIOUR", "IDEOLOGY", "IDENTITY"),
                   help="a restricted section this person may open; repeat for more")
    add(commands, "unlock-user", unlock_user, "let an account sign in again after too many wrong tries").add_argument("--email", required=True)
    add(commands, "rotate-keys", rotate_keys, "put every stored file's key under the key named by CORREL8_KEK_ID")
    p = add(commands, "serve", serve, "run the web service")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    add(commands, "worker", worker, "run queued jobs and the daily upkeep")
    add(commands, "parser", parser_service, "run the confined file reader on the spool").add_argument("--spool")
    group = commands.add_parser("ledger", help="check or anchor the ledger").add_subparsers(required=True, metavar="action")
    add(group, "verify", ledger_verify, "recompute the ledger and compare it with its anchors")
    add(group, "anchor", ledger_anchor, "copy the head of the ledger to locked storage")
    group = commands.add_parser("evidence", help="check the stored files").add_subparsers(required=True, metavar="action")
    add(group, "verify", evidence_verify, "hash every stored file again and record the result").add_argument(
        "--all", action="store_true", required=True, help="every stored file, not the daily sample")
    group = commands.add_parser("policy", help="change the rules reports are held to").add_subparsers(required=True, metavar="action")
    add(group, "load", policy_load, "load a new edition of the policy file").add_argument("file")
    add(commands, "demo", demo, "fill an empty database with a fictional case")
    return top


def main(argv: list[str] | None = None) -> int:
    args = _arguments().parse_args(argv)
    import psycopg
    try:
        if args.run not in (setup, parser_service):       # those two work without any settings
            load_env_file()
        return args.run(args)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    except Refused as exc:
        print("\n".join([exc.message, *(f"  {r}" for r in exc.reasons)]), file=sys.stderr)
        return 1
    except psycopg.OperationalError:
        print("The database did not answer. Check that it is running and that .env points at it.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
