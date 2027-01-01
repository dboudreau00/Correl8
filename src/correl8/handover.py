"""The ledger as a file to hand to an auditor or a court: a ZIP that is checked without Correl8.

    ledger.jsonl     one line a row: the exact text its hash covers, the hash of the row before it, and its own hash
    ledger.csv       the same rows for people, with names beside the ids
    anchors.json     the copies of the chain's head that were put into locked storage
    manifest.json    which rows, by whom, when, under which filters, and the SHA-256 of every file here
    manifest.sig, signing-key.pub    the Ed25519 signature on the manifest, and the key to check it with
    SHA256SUMS, README.txt, verify.py

An unbroken run of rows shows that none is missing. A filtered export shows only that each row is as it was written,
and both the manifest and the check say which of the two a file is.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import shutil
import tempfile
import zipfile
from importlib.resources import files

from correl8 import __version__, audit, exports, ledger, signing
from correl8.db import Conn, Jsonb, all_rows, one, value
from correl8.jsonutil import dumps

#: The same text `ledger.verify` rebuilds, and the database's own `ledger_payload` makes.
PAYLOAD = """jsonb_build_array(l.seq, to_char(l.at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
               l.actor_id, l.actor_name, l.action, l.object_type, l.object_id, l.profile_id, l.detail)::text"""
_HEADER = ["Row", "Time (UTC)", "Actor", "Actor email", "Actor id", "Action", "Action code", "Object type", "Object id", "Object",
           "Profile id", "Profile", "Address", "Session", "Detail", "Row hash"]
_README = """LEDGER EXPORT FROM CORREL8

Made:      {made} UTC, by {by}
Rows:      {rows}, from row {first} to row {last}{part}
Filters:   {filters}
Signed by: {fingerprint}

What is here
  ledger.jsonl     the record. One line a row: "payload" is the exact text the row's hash covers
                   (row number, time, actor id, actor name, action, object type, object id, profile id, detail),
                   "prev_hash" the hash of the row before it, "hash" its own: SHA-256 of prev_hash followed by payload
  ledger.csv       the same rows for reading, with the names that belonged to the ids on the day of the export
  anchors.json     the heads of the chain that Correl8 copied into locked storage, by row number
  manifest.json    what this export is, and the SHA-256 of each file in it
  manifest.sig     the Ed25519 signature on manifest.json, in hex
  signing-key.pub  the key that made it, and its fingerprint (the SHA-256 of the 32 bytes of the key)
  SHA256SUMS       the hash of every file
  verify.py        checks all of the above

To check it, unpack it and run:  python3 verify.py

The script prints the fingerprint of the signing key. Ask the sender for the fingerprint by another channel and compare:
Correl8 shows it in Settings and prints it on the cover of every report. The signature can also be checked with any
Ed25519 tool: the message is manifest.json, byte for byte.
{note}
Names in this log are account names and case material. Handle the file as its strictest row demands.
"""
_WHOLE = "\nThis is an unbroken run of rows: the check shows that none is missing between the first and the last.\n"
_PART = ("\nThis is a chosen part of the ledger. The check shows that each row is as it was written. It cannot show that no row\n"
         "is missing between them: ask for an unbroken run of rows for that.\n")


def _csv_line(cells) -> str:
    out = io.StringIO(newline="")
    csv.writer(out, quoting=csv.QUOTE_ALL).writerow([exports.cell(c) for c in cells])
    return out.getvalue()


def _readable(conn: Conn, batch: list[dict], out) -> None:
    for r, row in zip(batch, audit.whole(conn, batch), strict=True):
        thing, profile = row["object"] or {}, row["profile"] or {}
        out.write(_csv_line([r["seq"], r["at"], r["actor_name"], row["actor_email"], r["actor_id"], row["label"], r["action"],
                             r["object_type"], r["object_id"], thing.get("label"), r["profile_id"], profile.get("display_name"),
                             row["address"], row["session"], json.dumps(json.loads(dumps(r["detail"])), ensure_ascii=False, sort_keys=True),
                             bytes(r["hash"]).hex()]).encode("utf-8", "replace"))


def export(conn: Conn, actor, where: str = "true", params: dict | None = None, filters: dict | None = None) -> dict:
    """Build the ZIP in a temporary file and record it. Gives {path, filename, sha256, size, rows, first_seq, last_seq,
    complete, fingerprint}; the caller sends the file and removes it. `where` is a condition on `ledger l`."""
    key = signing.current(conn)          # before anything is read: making it is a ledger row of its own
    made = dt.datetime.now(dt.UTC).replace(microsecond=0)
    sums: dict[str, str] = {}
    folder = tempfile.mkdtemp(prefix="c8-ledger-")
    record, readable, path = (os.path.join(folder, n) for n in ("ledger.jsonl", "ledger.csv", "export.zip"))
    rows, first, last, last_hash, before = 0, None, None, None, None
    complete = True
    try:
        with open(record, "wb") as jsonl, open(readable, "wb") as sheet:
            sheet.write(b"\xef\xbb\xbf" + _csv_line(_HEADER).encode())
            batch: list[dict] = []
            with conn.cursor(name="ledger_export") as cur:
                cur.itersize = 2000
                cur.execute(f"SELECT l.*, {PAYLOAD} AS payload FROM ledger l WHERE {where} ORDER BY l.seq", params or None)
                for r in cur:
                    jsonl.write(json.dumps({"seq": r["seq"], "prev_hash": bytes(r["prev_hash"]).hex(), "hash": bytes(r["hash"]).hex(),
                                            "payload": r["payload"]}, ensure_ascii=True).encode() + b"\n")
                    complete = complete and (before is None or r["seq"] == before + 1)
                    rows, last, last_hash, before = rows + 1, r["seq"], bytes(r["hash"]).hex(), r["seq"]
                    first = r["seq"] if first is None else first
                    batch.append(r)
                    if len(batch) == 2000:
                        _readable(conn, batch, sheet)
                        batch = []
            _readable(conn, batch, sheet)
        head = one(conn, "SELECT seq, hash FROM ledger ORDER BY seq DESC LIMIT 1")
        anchors = [{"seq": a["seq"], "hash": bytes(a["hash"]).hex(), "locked_at": a["created_at"], "object": a["object_key"]}
                   for a in all_rows(conn, "SELECT seq, hash, created_at, object_key FROM ledger_anchor ORDER BY seq")]
        by = f"{actor.name} ({actor.email})" if getattr(actor, "email", None) else actor.name
        said = ", ".join(f"{k}: {v}" for k, v in sorted((filters or {}).items())) or "none, the whole ledger"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            def add(name: str, data: bytes) -> None:
                sums[name] = hashlib.sha256(data).hexdigest()
                z.writestr(name, data)

            for name, local in (("ledger.jsonl", record), ("ledger.csv", readable)):
                with open(local, "rb") as f:
                    digest = hashlib.sha256()
                    while chunk := f.read(1024 * 1024):
                        digest.update(chunk)
                sums[name] = digest.hexdigest()
                z.write(local, name)
            add("anchors.json", json.dumps(json.loads(dumps(anchors)), indent=1).encode())
            add("README.txt", _README.format(made=f"{made:%Y-%m-%d %H:%M:%S}", by=by, rows=rows, first=first, last=last, filters=said,
                                             part="" if complete else " (a chosen part)", fingerprint=key.fingerprint,
                                             note=_WHOLE if complete else _PART).encode())
            add("verify.py", (files("correl8") / "templates" / "verify_pack.py").read_bytes())
            manifest = json.dumps(json.loads(dumps({
                "made_by": "Correl8", "version": __version__, "kind": "ledger-export", "exported_at": made,
                "exported_by": {"id": actor.id, "name": actor.name, "email": getattr(actor, "email", None)},
                "filters": filters or {}, "complete": complete, "rows": rows, "first_seq": first, "last_seq": last, "last_hash": last_hash,
                "ledger_head": {"seq": head["seq"], "hash": bytes(head["hash"]).hex()} if head else None,
                "signed_by": key.fingerprint, "files": dict(sorted(sums.items()))})), indent=2, ensure_ascii=True).encode()
            add("manifest.json", manifest)
            for name, data in signing.envelope(conn, manifest)[1].items():
                add(name, data)
            add("SHA256SUMS", "".join(f"{sums[n]}  {n}\n" for n in sorted(sums)).encode())
        digest, size = hashlib.sha256(), os.path.getsize(path)
        with open(path, "rb") as f:
            while chunk := f.read(1024 * 1024):
                digest.update(chunk)
        span = f"{first}-{last}" if rows else "empty"
        filename = f"correl8-ledger-{made:%Y%m%d-%H%M%S}-rows-{span}{'' if complete else '-part'}.zip"
        # Known for ours, should somebody upload it as evidence.
        conn.execute("INSERT INTO exported_file (sha256, name) VALUES (%s, %s) ON CONFLICT DO NOTHING", (digest.digest(), filename))
        id_ = value(conn, """INSERT INTO ledger_export (made_by, made_by_name, made_at, filters, first_seq, last_seq, row_count, complete,
                                                       filename, sha256, size, fingerprint)
                             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                    (actor.id, actor.name, made, Jsonb(filters or {}), first, last, rows, complete, filename, digest.digest(), size,
                     key.fingerprint))
        ledger.record(conn, actor, "LEDGER_EXPORTED", "ledger_export", id_, filters=filters or {}, rows=rows, first=first, last=last,
                      complete=complete, sha256=digest.hexdigest(), signed_by=key.fingerprint)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        for local in (record, readable):
            if os.path.exists(local):
                os.unlink(local)
    return {"id": id_, "path": path, "filename": filename, "sha256": digest.hexdigest(), "size": size, "rows": rows, "first_seq": first,
            "last_seq": last, "complete": complete, "fingerprint": key.fingerprint, "made_at": made}


def discard(path: str) -> None:
    """Remove an export's temporary file and its folder."""
    shutil.rmtree(os.path.dirname(path), ignore_errors=True)


def listing(conn: Conn, limit: int = 50, offset: int = 0) -> dict:
    """Page<LedgerExport>, newest first: what was handed over, to compare a file somebody holds with."""
    rows = all_rows(conn, """SELECT id, made_by, made_by_name, made_at, filters, first_seq, last_seq, row_count, complete, filename, sha256,
                                    size, fingerprint FROM ledger_export ORDER BY made_at DESC, id LIMIT %s OFFSET %s""", (limit, offset))
    return {"total": value(conn, "SELECT count(*) FROM ledger_export"),
            "rows": [{"id": r["id"], "by": {"id": r["made_by"], "name": r["made_by_name"]}, "at": r["made_at"], "filters": r["filters"],
                      "first_seq": r["first_seq"], "last_seq": r["last_seq"], "rows": r["row_count"], "complete": r["complete"],
                      "filename": r["filename"], "sha256": bytes(r["sha256"]).hex(), "size": r["size"], "fingerprint": r["fingerprint"]}
                     for r in rows]}
