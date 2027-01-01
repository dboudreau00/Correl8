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
    return 0


def migrate(args) -> int:
    from correl8 import store
    from correl8.migrate import migrate as apply
    applied = apply()
    store.ensure_buckets()
    print(f"Applied {', '.join(applied)}." if applied else "The database is already up to date.")
    print("The storage buckets are there, with object lock on sealed evidence and reports.")
    return 0


def _operator():
    """Whoever is at the command line: the actor of their rows, which also say the operating-system user and the host. Set
    CORREL8_OPERATOR to a name where the system user says little, as in a container."""
    import getpass
    import socket

    from correl8 import ledger
    try:
        os_user = getpass.getuser()
    except (KeyError, OSError):
        os_user = f"uid {os.getuid()}" if hasattr(os, "getuid") else "unknown"
    ledger.begin(via="command line", os_user=os_user, host=socket.gethostname(), operator=os.environ.get("CORREL8_OPERATOR", "").strip()[:200])
    return ledger.CLI


_NEEDS_OWNER = ("The master administrator is changed only with the owner's database password, which the running service does not "
                "have. With Docker, run it in the migrate service:\n\n  docker compose run --rm migrate correl8 {command}\n")


def _as_owner(run, command: str) -> int | None:
    """Run `run(conn)` as the owner of the tables and commit. Says how when that password is not here."""
    import psycopg
    from psycopg.rows import dict_row

    from correl8.config import owner_database_url
    try:
        url = owner_database_url()
    except ConfigError:
        print(_NEEDS_OWNER.format(command=command), file=sys.stderr)
        return 2
    with psycopg.connect(url, row_factory=dict_row) as conn:
        run(conn)
    return None


def create_user(args) -> int:
    from correl8 import accounts
    from correl8.db import transaction
    actor, made = _operator(), {}

    def create(conn, master=None) -> None:
        made.update(accounts.create(conn, actor, email=args.email, name=args.name, role=args.role, clearance=args.clearance,
                                    sections=args.section or [], master=master))
    if args.master:
        if (refused := _as_owner(lambda conn: create(conn, True), f"create-user --master --role ADMIN --email {args.email} --name ...")) is not None:
            return refused
    else:
        with transaction() as conn:       # the first administrator of all is the master, and that one needs no more than this
            create(conn)
            first = args.role == "ADMIN" and conn.execute("SELECT is_master FROM app_user WHERE id = %s", (made["id"],)).fetchone()["is_master"]
        args.master = first
    print("Account created. These are shown once and cannot be fetched again.\n")
    if args.master:
        print("  This is a master administrator: the account that answers for this installation, and reads the whole activity log.")
    print(f"  Email               {args.email.strip()}\n  Temporary password  {made['password']}")
    print(f"  Authenticator       {made['otpauth']}\n  Recovery codes      {'  '.join(made['recovery_codes'])}")
    if sys.stdout.isatty():
        import segno
        segno.make(made["otpauth"], error="m").terminal(compact=True)
    return 0


def unlock_user(args) -> int:
    from correl8 import accounts
    from correl8.db import transaction
    actor = _operator()
    with transaction() as conn:
        accounts.unlock(conn, actor, args.email)
    print(f"{args.email.strip()} can sign in again. Wrong sign-ins are in the ledger, with the address each came from.")
    return 0


def reset_user(args) -> int:
    """For somebody who lost password, authenticator and recovery codes, and whom nobody in the portal may reset."""
    from correl8 import accounts
    from correl8.db import transaction
    actor = _operator()
    with transaction() as conn:
        row = conn.execute("SELECT id FROM app_user WHERE lower(email) = lower(%s)", (args.email.strip(),)).fetchone()
        if row is None:
            raise Refused(404, "No account has that email address.")
        made = accounts.reset(conn, actor, row["id"])
    print("Sign-in details reset. The old ones no longer work. These are shown once and cannot be fetched again.\n")
    print(f"  Email               {args.email.strip()}\n  Temporary password  {made['password']}")
    print(f"  Authenticator       {made['otpauth']}\n  Recovery codes      {'  '.join(made['recovery_codes'])}")
    return 0


def master(args) -> int:
    from correl8 import accounts
    actor, said = _operator(), {}
    refused = _as_owner(lambda conn: said.update(accounts.set_master(conn, actor, args.email, not args.remove)),
                        f"master --email {args.email}{' --remove' if args.remove else ''}")
    if refused is not None:
        return refused
    print(f"{said['name']} ({said['email']}) is {'no longer' if args.remove else 'now'} a master administrator. Every administrator was told.")
    return 0


def rotate_keys(args) -> int:
    from correl8.migrate import rotate_keys as rotate
    _operator()
    waiting = rotate()
    print(f"Every stored file and authenticator secret is now under key {settings().kek_id}.")
    if waiting:
        print(f"{sum(waiting.values())} dumps still wait to be read with a password under an older key. Run this again when they are done, and "
              "only then take the older key out of CORREL8_KEK_RETIRED.")
        return 1
    print("Older keys can be taken out of CORREL8_KEK_RETIRED. Keep them with the backups made before today.")
    return 0


def serve(args) -> int:
    import uvicorn
    settings()                      # a missing setting is said plainly, before anything starts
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
    from correl8 import audit, ledger
    from correl8.db import transaction
    actor = _operator()
    with transaction() as conn:
        v = ledger.verify(conn)
        audit.failed_check(conn, v)       # the administrators hear of a failure, whoever ran the check
        ledger.record(conn, actor, "LEDGER_VERIFIED", **v.summary())
    if v.intact:
        print(f"The ledger is intact: {v.rows} rows, compared with {v.anchors} anchors in locked storage.")
        if v.unanchored:
            print(f"{v.words()} Rows cut or rewritten there would pass this check. `correl8 ledger anchor` protects them now.")
        return 0
    print("The ledger is NOT intact. Keep the database as it is and find out what changed it.", file=sys.stderr)
    for problem in v.problems:
        print(f"  {problem}", file=sys.stderr)
    return 1


def ledger_anchor(args) -> int:
    from correl8 import ledger
    from correl8.db import transaction
    actor = _operator()
    with transaction() as conn:
        seq = ledger.anchor(conn)
    if seq:
        with transaction() as conn:       # after the anchor, which must be alone in its transaction
            ledger.record(conn, actor, "LEDGER_ANCHORED", row=seq)
    print(f"Anchored the ledger at row {seq}." if seq else "Nothing new since the last anchor.")
    return 0


def ledger_export(args) -> int:
    """The whole ledger, or the rows between two dates or two row numbers, as a signed ZIP that is checked without Correl8."""
    import shutil

    from correl8 import audit, handover, ledger
    from correl8.api.core import moment
    from correl8.db import transaction
    actor = _operator()
    out = Path(args.out)
    if out.exists() and not out.is_dir():
        print(f"{out} already exists, so nothing was written. Name another file or a folder.", file=sys.stderr)
        return 1
    said = {k: v for k, v in (("from", args.start), ("to", args.end), ("first", args.first), ("last", args.last)) if v}
    with transaction() as conn:
        clause, p = audit.where(conn, None, start=moment(args.start, end=False) if args.start else None,
                                end=moment(args.end, end=True) if args.end else None, end_whole_day=bool(args.end) and len(args.end) == 10,
                                first=args.first, last=args.last)
        made = handover.export(conn, actor, clause, p, said)
    target = out / made["filename"] if out.is_dir() else out
    try:
        shutil.copyfile(made["path"], target)
    finally:
        handover.discard(made["path"])
    ledger.protect_quietly()
    print(f"Wrote {target}: {made['rows']} rows, {made['first_seq']} to {made['last_seq']}"
          f"{'' if made['complete'] else ', a chosen part'}.\n  SHA-256      {made['sha256']}\n  Signing key  {made['fingerprint']}\n"
          "Give both values to the recipient by another channel. They check the file with the verify.py inside it.")
    return 0


def policy_load(args) -> int:
    from correl8 import upkeep
    from correl8.db import transaction
    try:
        text = Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"{args.file} could not be read ({type(exc).__name__}). Give the path of a policy file.", file=sys.stderr)
        return 1
    actor = _operator()
    with transaction() as conn:
        row = upkeep.load_policy(conn, text, actor)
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
    p.add_argument("--master", action="store_true", help="make a master administrator (needs the owner's database password; the "
                   "first administrator of all is one without this)")
    add(commands, "unlock-user", unlock_user, "let an account sign in again after too many wrong tries").add_argument("--email", required=True)
    add(commands, "reset-user", reset_user, "give an account a new temporary password and authenticator").add_argument("--email", required=True)
    p = add(commands, "master", master, "make an administrator a master administrator, or take that away")
    p.add_argument("--email", required=True)
    p.add_argument("--remove", action="store_true", help="take the master flag away; the last active master stays")
    add(commands, "rotate-keys", rotate_keys, "put every stored file's key under the key named by CORREL8_KEK_ID")
    p = add(commands, "serve", serve, "run the web service")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    add(commands, "worker", worker, "run queued jobs and the daily upkeep")
    add(commands, "parser", parser_service, "run the confined file reader on the spool").add_argument("--spool")
    group = commands.add_parser("ledger", help="check or anchor the ledger").add_subparsers(required=True, metavar="action")
    add(group, "verify", ledger_verify, "recompute the ledger and compare it with its anchors")
    add(group, "anchor", ledger_anchor, "copy the head of the ledger to locked storage")
    p = add(group, "export", ledger_export, "write the ledger, or part of it, as a signed ZIP that is checked without Correl8")
    p.add_argument("--out", default=".", help="a file name, or a folder to write it into")
    p.add_argument("--from", dest="start", help="a day (2027-01-01) or a time, UTC")
    p.add_argument("--to", dest="end", help="a day or a time, UTC; a day includes all of it")
    p.add_argument("--first", type=int, help="the first row number")
    p.add_argument("--last", type=int, help="the last row number")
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
    finally:
        if "correl8.ledger" in sys.modules:        # what `_operator` began ends with the command
            sys.modules["correl8.ledger"]._origin.set(None)


if __name__ == "__main__":
    sys.exit(main())
