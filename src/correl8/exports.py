"""Files that leave Correl8: CSV tables and the evidence pack. Each one's hash is kept, so that it is known for our own
output if somebody uploads it again."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from importlib.resources import files
from urllib.parse import quote

from fastapi.responses import Response

from correl8 import crypto, store
from correl8.db import Conn, all_rows, one, transaction
from correl8.errors import conflict
from correl8.jsonutil import dumps

#: What a spreadsheet passes over before it looks for a formula, and what begins one. The wide forms count too.
_BLANK = "".join(c for c in map(chr, range(0x3001)) if c.isspace() or c < " ")
_BEGINS = tuple("=+-@\uff1d\uff0b\uff0d\uff20")


#: Where a semicolon or a tab parts the cells, as in much of Europe, a cell of ours is cut there, and a formula could stand after the cut.
_INSIDE = re.compile(f"([;\t\r\n][{re.escape(_BLANK)}]*)(?=[{re.escape(''.join(_BEGINS))}])")


def _formula(text: str) -> bool:
    return text.startswith(("\t", "\r", "\n")) or text.lstrip(_BLANK).startswith(_BEGINS)


def cell(v) -> str:
    """One value as a spreadsheet may safely hold it. Handles come from criminals, and some carry formulas."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int | float):
        return str(v)
    if isinstance(v, dt.datetime):
        return v.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%SZ")
    if isinstance(v, list | tuple | set | frozenset):
        v = "; ".join(str(x) for x in v)
    text = str(v).replace("\x00", "")
    text = _INSIDE.sub(r"\1'", text)
    return "'" + text if _formula(text) else text


def csv_bytes(header, rows) -> bytes:
    """UTF-8 with a byte order mark, without which Excel garbles anything that is not Latin."""
    out = io.StringIO(newline="")
    w = csv.writer(out, quoting=csv.QUOTE_ALL)
    w.writerow([cell(h) for h in header])
    w.writerows([cell(v) for v in row] for row in rows)
    return b"\xef\xbb\xbf" + out.getvalue().encode("utf-8", "replace")


def attachment(name: str) -> dict:
    """Headers that make a browser save a file under this name and never open it here."""
    plain = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.") or "correl8"
    return {"content-disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}",
            "x-content-type-options": "nosniff"}


def csv_response(name: str, header, rows, conn: Conn | None = None) -> Response:
    """A CSV download. The caller authorises, calls `gates.need_intact` for a profile, and writes the ledger row. Give
    `conn` where there is one."""
    body = csv_bytes(header, rows)
    if conn is None:
        with transaction() as own:
            remember(own, {name: body})
    else:
        remember(conn, {name: body})
    return Response(body, media_type="text/csv; charset=utf-8", headers=attachment(name if name.endswith(".csv") else name + ".csv"))


def text_mark(text: str) -> bytes:
    """What a text of ours is known by, however its lines were broken on the way back."""
    return hashlib.sha256(" ".join(text.replace("\ufeff", "").split()).encode("utf-8", "replace")).digest()


def remember(conn: Conn, made: dict[str, bytes | store.Received]) -> None:
    """Keep the hash of each file, and of its words where it is text, so that neither comes back as evidence."""
    marks = {}
    for name, data in made.items():
        if isinstance(data, store.Received):
            marks[data.sha256] = name
            continue
        marks[hashlib.sha256(data).digest()] = name
        try:
            text = data.decode()
        except UnicodeDecodeError:
            continue
        if text.strip("\ufeff \r\n\t"):
            marks[text_mark(text)] = name
    with conn.cursor() as cur:          # in one order, so that two exports at once cannot wait for each other
        cur.executemany("INSERT INTO exported_file (sha256, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        [(mark, marks[mark][:300]) for mark in sorted(marks)])


# -- the evidence pack ----------------------------------------------------------------------------------------

_KEEP = {".txt", ".csv", ".json", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif"}
#: What of a ledger row's detail says something about the exhibit itself.
_DETAIL = ("state", "was", "now", "reason", "sha256", "days", "until", "matches", "kind")
PACK_LIMIT = 16 * 1024 ** 3


def _exhibit_name(e: dict) -> str:
    """Names come from uploads, so only a harmless extension of one is kept."""
    ext = os.path.splitext(e["filename"] or "")[1].lower()
    return f"exhibits/{e['number']}{ext if ext in _KEEP else '.txt' if e['media_type'].startswith('text/plain') else '.bin'}"


def hold_back(conn: Conn, exhibits: list[dict]) -> None:
    """Say on each exhibit why its file is not in the pack, or None when it is."""
    gone = {str(r["id"]) for r in all_rows(conn, """SELECT i.id FROM item i JOIN blob b ON b.id = coalesce(i.sealed_blob_id, i.blob_id)
                                                     WHERE i.id = ANY(%s::uuid[]) AND b.deleted_at IS NOT NULL""", ([e["id"] for e in exhibits],))}
    for e in exhibits:
        e["held_back"] = "The original was deleted when its time was up. Its hash remains." if e["id"] in gone else \
            "The original dump holds other people's data, so it stays in Correl8." if e["kind"] == "DUMP" else None


def evidence_pack(conn: Conn, version: dict, content: dict, readme: str) -> tuple[store.Received, dict[str, bytes]]:
    """A ZIP of the cited exhibits, their custody log, a manifest of hashes, and a script that checks it, with the files in
    it that are ours and not evidence. `hold_back` has been called. The caller removes the ZIP."""
    from correl8 import items, when
    from correl8.reports import show
    exhibits, case = with_references(conn, content["exhibits"]), case_file(conn, content)
    if not exhibits:
        raise conflict("This version cites no evidence, so there is nothing to pack.")
    blobs = {str(r["item_id"]): r for r in all_rows(conn, """
        SELECT i.id AS item_id, b.* FROM item i JOIN blob b ON b.id = coalesce(i.sealed_blob_id, i.blob_id)
         WHERE i.id = ANY(%s::uuid[])""", ([e["id"] for e in exhibits],))}
    sums: dict[str, str] = {}
    ours: dict[str, bytes] = {}
    fd, path = tempfile.mkstemp(prefix="c8-pack-")
    os.close(fd)
    try:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            def add(name: str, data: bytes) -> None:
                sums[name], ours[name] = hashlib.sha256(data).hexdigest(), data
                z.writestr(name, data)

            entries = []
            for e in exhibits:
                name, why = _exhibit_name(e), e["held_back"]
                if not why:
                    try:
                        local = store.fetch(blobs[e["id"]])
                    except crypto.Tampered as exc:
                        from correl8.gates import FilesChanged
                        raise FilesChanged([e["id"]]) from exc
                    try:
                        z.write(local, name)
                    finally:
                        os.unlink(local)
                    sums[name] = e["sha256"]
                entries.append({"exhibit": e["number"], "file": None if why else name, "held_back": why, "item_id": e["id"],
                                "exhibit_ref": e.get("exhibit_ref") or "", "occurred_offset": e.get("occurred_offset"),
                                "note": items.NOT_CAPTURED if e.get("address_only") else "",
                                **{k: e[k] for k in ("title", "kind", "state", "classification", "sha256", "blake3", "size", "media_type",
                                                     "filename", "source_url", "captured_at", "occurred_at", "sealed_at", "locked_until")}})
            register = [[e["number"], show(e["title"]), e["kind"], e["state"], e["classification"], show(e["filename"] or ""),
                         show(e["source_url"] or ""), e["captured_at"], e["sealed_at"], e["size"], e["sha256"], e["blake3"],
                         show(e.get("exhibit_ref") or ""), when.moment(e["occurred_at"], e.get("occurred_offset")),
                         items.NOT_CAPTURED if e.get("address_only") else "", show(case.get("case_reference") or ""),
                         show(case.get("officer_in_case") or "")] for e in exhibits]
            add("register.csv", csv_bytes(["Exhibit", "Title", "Kind", "State", "Classification", "Original name", "Source", "Captured",
                                           "Sealed", "Bytes", "SHA-256", "BLAKE3", "Exhibit reference", "Date of the material", "Note",
                                           "Case reference", "Officer in the case"], register))
            add("custody.csv", csv_bytes(["Ledger row", "Time", "Exhibit", "By", "Action", "Detail", "Row hash"], custody(conn, exhibits)))
            add("README.txt", readme.encode())
            add("verify.py", (files("correl8") / "templates" / "verify_pack.py").read_bytes())
            # The manifest comes last and is signed: it names the hash of every other file, so one signature covers the pack.
            from correl8 import signing
            manifest = json.dumps(json.loads(dumps({
                "made_by": "Correl8", "profile": content["profile"]["id"], "version": version["number"], "version_id": version["id"],
                "case": {k: case.get(k) or "" for k in CASE} | ({"entered_after_the_version": True} if case.get("case_entered_later") else {}),
                "version_sha256": version["content_sha256"], "policy": content["policy"], "classification": content["classification"],
                "exhibits": entries, **{k: version["seal"][k] for k in ("ledger_head",) if version.get("seal")},
                "signed_by": signing.current(conn).fingerprint, "files": dict(sorted(sums.items()))})), indent=2, ensure_ascii=True).encode()
            add("manifest.json", manifest)
            for name, data in signing.envelope(conn, manifest)[1].items():
                add(name, data)
            add("SHA256SUMS", "".join(f"{sums[n]}  {n}\n" for n in sorted(sums)).encode())
        with open(path, "rb") as f:
            return store.receive(f, PACK_LIMIT), ours
    finally:
        os.unlink(path)


CASE = ("case_reference", "legal_basis", "officer_in_case")


def case_file(conn: Conn, content: dict) -> dict:
    """The profile as the version froze it, with the case file's references as they are now where it was frozen without any. They
    say which case a pack belongs to and nothing about the actor, so a pack made later carries them, marked as entered later."""
    p = content["profile"]
    if any(p.get(k) for k in CASE):
        return p
    now = one(conn, "SELECT case_reference, legal_basis, officer_in_case FROM profile WHERE id = %s", (p["id"],))
    return p | now | {"case_entered_later": True} if now and any(now.values()) else p


def with_references(conn: Conn, exhibits: list[dict]) -> list[dict]:
    """The exhibits, each with the reference it has now where it was frozen without one: a reference can be given to sealed evidence too."""
    now = {str(r["id"]): r["exhibit_ref"] for r in all_rows(conn, "SELECT id, exhibit_ref FROM item WHERE id = ANY(%s::uuid[]) AND exhibit_ref <> ''",
                                                            ([e["id"] for e in exhibits],))}
    return [e | {"exhibit_ref": now[str(e["id"])]} if not e.get("exhibit_ref") and str(e["id"]) in now else e for e in exhibits]


def _plainly(said) -> str:
    if isinstance(said, dict):
        return "(" + ", ".join(f"{k} {_plainly(v)}" for k, v in said.items()) + ")"
    return "nothing" if said is None else str(said)


def custody(conn: Conn, exhibits: list[dict], *, without=(), limit: int | None = None) -> list[list]:
    """The ledger rows of these exhibits, oldest first: row, time, exhibit, who, what, detail, hash."""
    from correl8.reports import show
    from correl8.vocab import ACTIONS
    number = {e["id"]: e["number"] for e in exhibits}
    from correl8.custody import ABOUT
    return [[r["seq"], r["at"], number[str(r["exhibit"])], show(r["actor_name"]),
             ACTIONS.get(r["action"], r["action"].replace("_", " ").capitalize()),
             show("; ".join(f"{k}: {_plainly(r['detail'][k])}" for k in _DETAIL if r["detail"].get(k) is not None)), bytes(r["hash"]).hex()]
            for r in all_rows(conn, f"""SELECT x.* FROM unnest(%s::uuid[]) e(id), LATERAL (
                                            SELECT l.*, e.id AS exhibit FROM ledger l WHERE l.object_type = 'item' AND l.object_id = e.id
                                            UNION ALL SELECT l.*, e.id FROM ledger l WHERE {ABOUT.format("e.id")}) x
                                         WHERE x.action <> ALL(%s) ORDER BY x.seq, x.exhibit LIMIT %s""", (list(number), list(without), limit))]
