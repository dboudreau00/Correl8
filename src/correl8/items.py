"""Evidence: taken in, read by the confined reader, judged, sealed, and let go.

A file is hashed and stored before anything opens it. Reading it is a job: `read_item` runs the reader, then saves what
it found in one transaction that only the first run to finish may make, so running it again adds nothing.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import re
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import BinaryIO
from urllib.parse import urlsplit

import numpy as np
from psycopg import Rollback

from correl8 import (
    access,
    alerts,
    claims,
    crypto,
    events,
    identifiers,
    jobs,
    ledger,
    policy,
    sandbox,
    store,
    views,
)
from correl8.accounts import User
from correl8.db import Conn, Jsonb, all_rows, one, transaction, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.sandbox.common import clean_name

TASKS = {"IMAGE": "image", "CHAT": "chat", "DUMP": "dump", "FILE": "text"}
ACCEPTED = ("LINKED", "SEALED")
MAX_TEXT, SHOWN_TEXT, MAX_LISTING, SHOWN_LISTING = 2_000_000, 100_000, 5000, 2000
MAX_DISPLAY = 64 * 1024 * 1024
_PASSWORD = b"correl8/zip-password/v1"


# -- opening --------------------------------------------------------------------------------------------------

def open_item(conn: Conn, user: User, item_id, write: bool = False) -> dict:
    """A row of `views.ITEM`. Writing locks its profile and then the item."""
    profile_id = value(conn, f"""SELECT i.profile_id FROM item i JOIN profile p ON p.id = i.profile_id
                                  WHERE i.id = %(id)s AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}""",
                       access.params(user, id=item_id))
    if profile_id is None:
        raise not_found("That item")
    access.open_profile(conn, user, profile_id, write=write)
    row = one(conn, f"{views.ITEM} WHERE i.id = %s AND i.classification <= %s::tlp" + (" FOR NO KEY UPDATE OF i" if write else ""),
              (item_id, user.clearance))
    if row is None:
        raise not_found("That item")
    if row["profile_id"] != profile_id:      # moved by a split or a merge while this waited for the lock
        raise conflict("That item was moved to another profile a moment ago. Reload the page and try again.")
    return row


def _open_to_judge(conn: Conn, user: User, item_id) -> dict:
    """`open_item` for a change that can reach other profiles through claims, versions and comparisons. All of them are locked
    at once, in order, before the item and before anything is written."""
    open_item(conn, user, item_id)
    access.need_writer(user)
    claims.lock_reach(conn, item_ids=[item_id, *(m["id"] for m in _comparisons_of(conn, item_id))])
    return open_item(conn, user, item_id, write=True)


def _card(conn: Conn, user: User, item_id) -> dict:
    return views.item_cards(conn, [_row(conn, item_id)], user)[0]


def _row(conn: Conn, item_id) -> dict:
    return one(conn, f"{views.ITEM} WHERE i.id = %s", (item_id,))


def _not_purged(item: dict) -> None:
    if item["purged_at"]:
        raise conflict("That item was deleted under its retention rule. Only its title, hash and history remain.")


def _evidence(conn: Conn, item: dict) -> dict:
    """The stored file to trust: the locked copy when there is one."""
    return store.get(conn, item["sealed_blob_id"] or item["blob_id"])


def _utc(when: dt.datetime | None) -> dt.datetime | None:
    when = when.replace(tzinfo=dt.UTC) if when and when.tzinfo is None else when
    if when and not 1900 <= when.year <= 2200:
        raise invalid("Give a date between 1900 and 2200.")
    return when


# -- taking in ------------------------------------------------------------------------------------------------

def may_add(conn: Conn, user: User, profile_id, *, file: bool = True) -> None:
    """Asked before anything is stored. The lock this takes is let go again, so a large upload does not hold the profile."""
    with conn.transaction(force_rollback=True):
        access.open_profile(conn, user, profile_id, write=True)
    if file and value(conn, """SELECT count(DISTINCT key) FROM declaration
                                WHERE key IN ('PROHIBITED_CONTENT_POLICY', 'RESPONSIBLE_PERSON')""") < 2:
        raise Refused(451, "Files are not accepted yet. An administrator has to record the prohibited-content policy and the person "
                      "responsible under Settings first. Text and links can be added now.", code="declaration_needed")


def _name(raw: str | None) -> str | None:
    """A filename that is only a name: no folders, no control or direction-changing characters."""
    name = re.split(r"[\\/]", raw or "")[-1]
    return re.sub(r"[^\w.,()+ -]", "_", clean_name(name)).strip(" .")[:150] or None


def _link(url: str) -> str:
    url = url.strip()
    try:
        parts = urlsplit(url)
        good = parts.scheme in ("http", "https") and parts.hostname and len(url) <= 2000 and not re.search(r"[\s\x00-\x1f]", url)
    except ValueError:
        good = False
    if not good:
        raise invalid("Give a full web address that starts with http:// or https://.")
    return url


def _provenance(kind: str, provenance_class: str | None, authority: str | None) -> None:
    if kind == "CHAT" and not provenance_class:
        raise invalid("Say on what footing the chat was obtained: as a party, from an open group, seized, disclosed, leaked, "
                      "from a third party, or not known.")
    if provenance_class in ("SEIZED", "DISCLOSED") and not (authority or "").strip():
        raise invalid("Seized or disclosed material needs the authority it was obtained under, such as a warrant or a case number.")


def _refuse_copy(conn: Conn, user: User, profile_id, sha256: bytes) -> None:
    same = one(conn, """SELECT i.title, i.processing FROM item i JOIN blob b ON b.id = i.blob_id
                         WHERE b.sha256 = %s AND i.profile_id = %s AND i.purged_at IS NULL AND i.classification <= %s::tlp LIMIT 1""",
               (sha256, profile_id, user.clearance))
    if same:
        raise conflict(f"This profile already has that file, as “{same['title']}”. Open it there"
                       + (" and have it read again." if same["processing"] == "FAILED" else "."))


def _take(conn: Conn, user: User, profile_id, received, *, kind: str, title: str, media_type: str, filename: str | None = None,
          classification: str | None = None, source_url: str | None = None, provenance_class: str | None = None,
          authority: str | None = None, unique: bool = True, blob: dict | None = None, **columns) -> dict:
    """Store the bytes, then the row, then the ledger entry that holds their hash. `blob` is given when they are stored."""
    _provenance(kind, provenance_class, authority)
    source_url = _link(source_url) if source_url else None
    if classification:
        access.need_clearance(user, classification)
    if unique:
        _refuse_copy(conn, user, profile_id, received.sha256)
    if not re.fullmatch(r"[\w.+-]{1,80}/[\w.+-]{1,100}", media_type or ""):
        media_type = "application/octet-stream"
    if columns.get("origin", "EXTERNAL") == "EXTERNAL" and _ours(conn, received.sha256, _words(received)):
        columns["origin"] = "CORREL8_EXPORT"            # our own output, come back
    blob = blob or store.put(conn, received, where=store.POSSIBLES, media_type=media_type, filename=filename, created_by=user.id)
    p = access.open_profile(conn, user, profile_id, write=True)
    if unique:
        _refuse_copy(conn, user, profile_id, received.sha256)
    row = _insert(conn, user, {
        "profile_id": p["id"], "kind": kind, "title": _title(title), "blob_id": blob["id"], "source_url": source_url,
        "classification": access.strictest(classification or p["classification"], p["classification"]),
        "provenance_class": provenance_class, "authority": (authority or "").strip() or None,
        "origin_group": _same_file(conn, received.sha256) or uuid.uuid4(),
        "retention_until": _on_the_clock(conn)} | columns, blob)
    access.touched(conn, p["id"])
    return row


def _words(received) -> str | None:
    """The text of a small plain file. Any other kind is opened only by the confined reader."""
    if received.size > MAX_TEXT:
        return None
    with open(received.path, "rb") as f:
        try:
            return f.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            return None


def _ours(conn: Conn, sha256: bytes | None, text: str | None) -> bool:
    """Whether Correl8 made this file, or the words in it. Rule 6: nothing it made supports a claim."""
    from correl8 import reports
    return bool(sha256 and reports.is_ours(conn, sha256)) or bool(text and reports.is_ours_text(conn, text))


def _title(text: str) -> str:
    return clean_name(text.strip(), 300).strip() or "Untitled"


def _insert(conn: Conn, actor, columns: dict, blob: dict) -> dict:
    columns = {"created_by": actor.id} | columns
    item_id = value(conn, f"INSERT INTO item ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) RETURNING id",
                    tuple(Jsonb(v) if isinstance(v, dict) else v for v in columns.values()))
    ledger.record(conn, actor, "ITEM_ADDED", "item", item_id, columns["profile_id"], kind=columns["kind"],
                  sha256=bytes(blob["sha256"]).hex(), size=blob["size"],
                  **({"from_item": str(columns["parent_id"])} if columns.get("parent_id") else {}))
    return _row(conn, item_id)


def _on_the_clock(conn: Conn) -> dt.datetime:
    return dt.datetime.now(dt.UTC) + dt.timedelta(days=policy.current(conn)["content"]["retention"]["possible_days"])


def add_file(conn: Conn, user: User, profile_id, received, *, kind: str, media_type: str, filename: str | None, title: str | None = None,
             description: str = "", occurred_at: dt.datetime | None = None, source_url: str | None = None,
             classification: str | None = None, provenance_class: str | None = None, authority: str | None = None,
             password: str | None = None, acquisition: str = "MANUAL_UPLOAD", origin_group=None, blob: dict | None = None) -> dict:
    """A possible, queued to be read. The caller owns `received` and removes it. Gives the item row. `origin_group` is for
    a caller who knows it is the same source as another item, and `blob` for one that has stored the file already."""
    if kind not in TASKS:
        raise invalid("A file is added as an image, a chat, a dump or a file.")
    if password and kind != "DUMP":
        raise invalid("A password is only used to open a dump. Leave it out, or add the file as a dump.")
    may_add(conn, user, profile_id)
    name = _name(filename)
    row = _take(conn, user, profile_id, received, kind=kind, title=title or name or "Untitled", media_type=media_type, filename=name,
                classification=classification, source_url=source_url, provenance_class=provenance_class, authority=authority,
                description=description, occurred_at=_utc(occurred_at), acquisition=acquisition, blob=blob,
                **({"origin_group": origin_group} if origin_group else {}))
    _queue(conn, user, row, password)
    return row


@contextmanager
def _bytes(data: bytes):
    received = store.receive(io.BytesIO(data))
    try:
        yield received
    finally:
        os.unlink(received.path)


def add_text(conn: Conn, user: User, profile_id, *, title: str, body: str, occurred_at: dt.datetime | None = None,
             written_by_subject: bool = False, provenance_class: str | None = None, authority: str | None = None,
             classification: str | None = None, source_url: str | None = None, description: str = "", kind: str = "TEXT") -> dict:
    """Pasted text, kept as a file like everything else. Nothing has to be opened, so it is read at once."""
    body = body.replace("\x00", "")
    if not body.strip():
        raise invalid("There is no text in it.")
    may_add(conn, user, profile_id, file=False)
    found = _digest(body)
    with _bytes(body.encode("utf-8", "replace")) as received:
        row = _take(conn, user, profile_id, received, kind=kind, title=title, media_type="text/plain", acquisition="PASTED",
                    occurred_at=_utc(occurred_at), written_by_subject=written_by_subject, provenance_class=provenance_class,
                    authority=authority, classification=classification, source_url=source_url, description=description)
    _keep_reading(conn, row, found)
    _join_copies(conn, user, row, found)
    return _row(conn, row["id"])


def add_link(conn: Conn, user: User, profile_id, *, url: str, title: str | None = None, note: str = "") -> dict:
    """The address, the time and the note, as a small JSON record that can be hashed and sealed."""
    url, now = _link(url), dt.datetime.now(dt.UTC)
    may_add(conn, user, profile_id, file=False)
    parts = urlsplit(url)
    record = json.dumps({"url": url, "captured_at": now.isoformat(), "note": note}, ensure_ascii=False, indent=1)
    with _bytes(record.encode("utf-8", "replace")) as received:
        row = _take(conn, user, profile_id, received, kind="LINK", title=title or f"{parts.hostname}{parts.path}".rstrip("/"),
                    media_type="application/json", source_url=url, description=note, acquisition="PASTED", captured_at=now)
    _keep_reading(conn, row, _digest(f"{url}\n{note}".strip(), prose=False))
    same = value(conn, "SELECT origin_group FROM item WHERE kind = 'LINK' AND source_url = %s AND id <> %s ORDER BY created_at LIMIT 1",
                 (url, row["id"]))
    if same:                     # two references to one page are one source
        regroup(conn, user, [row["id"]], same)
    from correl8 import capture
    if capture.enabled():
        jobs.enqueue(conn, "capture_link", {"item_id": str(row["id"])}, user=user, profile_id=row["profile_id"])
    return _row(conn, row["id"])


def add_generated(conn: Conn, user: User, profile_id, *, title: str, body: str, origin: str, derived: dict) -> dict:
    """Something Correl8 worked out from this profile's own material. `origin` decides what it may support."""
    may_add(conn, user, profile_id, file=False)
    with _bytes(body.encode("utf-8", "replace")) as received:
        return _take(conn, user, profile_id, received, kind="ANALYSIS", title=title, media_type="text/plain", origin=origin, unique=False,
                     acquisition="GENERATED", state="LINKED", relevance="MODERATE", derived=derived, text_body=body, processing="DONE",
                     relevance_reason="Made by Correl8 from this profile's own material.", retention_until=None, origin_group=uuid.uuid4())


# -- one source or several ------------------------------------------------------------------------------------

def _same_file(conn: Conn, sha256: bytes):
    return value(conn, """SELECT i.origin_group FROM item i JOIN blob b ON b.id = i.blob_id
                           WHERE b.sha256 = %s AND i.origin = 'EXTERNAL' ORDER BY i.created_at LIMIT 1""", (sha256,))


def simhash(text: str) -> int | None:
    """64 bits that move little when a text is lightly edited. None when it is too short for that to mean anything."""
    words = re.findall(r"\w+", text.lower())[:60_000]
    grams = {" ".join(words[i:i + 3]) for i in range(len(words) - 2)}
    if len(grams) < 40:
        return None
    digests = np.frombuffer(b"".join(hashlib.blake2b(g.encode(), digest_size=8).digest() for g in grams), dtype=np.uint8)
    votes = np.unpackbits(digests).reshape(-1, 64).sum(axis=0, dtype=np.int64)
    return int.from_bytes(np.packbits(votes * 2 > len(grams)).tobytes(), "big", signed=True)


def text_key(text: str) -> bytes | None:
    """What two texts share when only their case, spacing or punctuation differ. A short repost is known by it."""
    folded = "".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))
    return hashlib.sha256(folded.encode("utf-8", "replace")).digest() if folded else None


@dataclass(frozen=True)
class Digest:
    """All that is worked out from a text. It takes time, so it is done before anything is locked."""
    text: str
    simhash: int | None
    key: bytes | None
    found: list


def _digest(text: str, *, prose: bool = True) -> Digest:
    text = text[:MAX_TEXT]
    # An index entry has a size limit, and nothing that long is an identifier.
    found = [f for f in identifiers.extract(text) if len(f.norm.encode()) <= 1000]
    return Digest(text, simhash(text) if prose else None, text_key(text) if prose else None, found)


def _copied_from(conn: Conn, item: dict, found: Digest) -> object | None:
    """The origin group of the oldest other item with the same bytes, the same words, or almost the same long text. None when
    the item is counted with a copy of it already."""
    groups = [r["origin_group"] for r in all_rows(conn, """SELECT origin_group FROM (
            SELECT i.id, i.origin_group, i.origin, i.created_at FROM blob b JOIN item i ON i.blob_id = b.id
             WHERE b.sha256 = (SELECT sha256 FROM blob WHERE id = %(blob)s)
            UNION SELECT id, origin_group, origin, created_at FROM item WHERE text_key = %(key)s
            UNION SELECT id, origin_group, origin, created_at FROM item WHERE simhash IS NOT NULL
                     AND bit_count((simhash # %(mark)s::bigint)::bit(64)) <= 3) x
        WHERE id <> %(id)s AND origin = 'EXTERNAL' ORDER BY created_at, id""",
        {"blob": item["blob_id"], "key": found.key, "mark": found.simhash, "id": item["id"]})]
    return groups[0] if groups and item["origin_group"] not in groups else None


def _join_copies(conn: Conn, actor, item: dict, found: Digest) -> None:
    """Count an item that has just been read as one source with what it is a copy of. What came in with it goes along: a dump
    and its matches, or a link and its captured page. Call it after the ledger row, whose lock lets one writer at a time look,
    so that two copies arriving together still find each other."""
    item = one(conn, "SELECT id, profile_id, parent_id, kind, acquisition, blob_id, origin, origin_group FROM item WHERE id = %s", (item["id"],))
    if item["origin"] != "EXTERNAL" or (group := _copied_from(conn, item, found)) is None:
        return
    root = item["parent_id"] or item["id"]
    captured = item["acquisition"] == "LINK_CAPTURE"
    with_it = [r["id"] for r in all_rows(conn, "SELECT id FROM item WHERE origin_group = %s", (item["origin_group"],))]
    strangers = value(conn, """SELECT 1 FROM item WHERE origin_group = %(g)s AND (profile_id <> %(p)s OR NOT (
                                      id = %(root)s OR parent_id IS NOT DISTINCT FROM %(root)s
                                      OR %(captured)s AND (kind = 'LINK' OR acquisition = 'LINK_CAPTURE'))) LIMIT 1""",
                      {"g": item["origin_group"], "p": item["profile_id"], "root": root, "captured": captured})
    regroup(conn, actor, [item["id"]] if strangers else with_it, group)


def regroup(conn: Conn, actor, item_ids: list, group) -> None:
    """Count these items as one source with `group`. Claims that leaned on them as separate sources drop at once."""
    conn.execute("UPDATE item SET origin_group = %s WHERE id = ANY(%s)", (group, item_ids))
    claims.recheck(conn, actor, _claims_on(conn, item_ids), "what it rests on was found to be one source")
    events.recheck(conn, actor, item_ids)


def _claims_on(conn: Conn, item_ids: list) -> list:
    return [r["id"] for r in all_rows(conn, """SELECT DISTINCT c.id FROM claim_item ci JOIN claim c ON c.id = ci.claim_id
                                               WHERE ci.item_id = ANY(%s) AND c.withdrawn_at IS NULL ORDER BY c.id""", (item_ids,))]


def same_source_as(conn: Conn, user: User, item_id, other_id) -> dict:
    item = _open_to_judge(conn, user, item_id)
    if other_id is not None and str(other_id) == str(item_id):
        raise invalid("Choose another item.")
    group = open_item(conn, user, other_id)["origin_group"] if other_id else uuid.uuid4()
    regroup(conn, user, [item["id"]], group)
    ledger.record(conn, user, "ITEM_SOURCE_SET", "item", item["id"], item["profile_id"], same_as=str(other_id) if other_id else None)
    return _card(conn, user, item["id"])


# -- reading ---------------------------------------------------------------------------------------------------

def _queue(conn: Conn, user: User, item: dict, password: str | None) -> None:
    payload = {"item_id": str(item["id"])}
    if password:
        # Wrapped like a file key, and erased from the row as soon as the job is over.
        secret, kek_id = crypto.wrap(password.encode(), _PASSWORD)
        payload |= {"secret": secret.hex(), "kek": kek_id, "ticket": str(uuid.uuid4())}
    jobs.enqueue(conn, "read_item", payload, user=user, profile_id=item["profile_id"])


def _forget_password(conn: Conn, payload: dict) -> None:
    if "ticket" in payload:
        conn.execute("UPDATE job SET payload = payload - 'secret' - 'kek' WHERE kind = 'read_item' AND payload->>'ticket' = %s",
                     (payload["ticket"],))


def _could_not_read(payload: dict, message: str) -> None:
    with transaction() as conn:
        _forget_password(conn, payload)
        item = _pending(conn, payload["item_id"])
        if item:
            conn.execute("UPDATE item SET processing = 'FAILED', derived = derived || %s WHERE id = %s", (Jsonb({"note": message}), item["id"]))
            ledger.record(conn, ledger.SYSTEM, "ITEM_READ_FAILED", "item", item["id"], item["profile_id"], reason=message)


def _pending(conn: Conn, item_id) -> dict | None:
    """The item, if it still waits to be read, locked after its profile as everywhere else."""
    for _ in range(3):
        claims.lock_reach(conn, item_ids=[r["id"] for r in all_rows(conn, "SELECT id FROM item WHERE id = %(i)s OR parent_id = %(i)s", {"i": item_id})])
        held = value(conn, "SELECT profile_id FROM item WHERE id = %s", (item_id,))
        item = one(conn, f"""{views.ITEM} WHERE i.id = %s AND i.processing = 'PENDING' AND i.purged_at IS NULL
                              FOR NO KEY UPDATE OF i""", (item_id,))
        if item is None or item["profile_id"] == held:
            return item
    raise RuntimeError("the item kept moving between profiles")


def _waiting(payload: dict) -> None:
    """Say on the item why nothing has come of it yet."""
    with transaction() as conn:
        conn.execute("""UPDATE item SET derived = derived || %s WHERE id = %s AND processing = 'PENDING' AND purged_at IS NULL""",
                     (Jsonb({"note": "The file reader or the file storage is away. It is tried again on its own, less often as time goes on."}),
                      payload["item_id"]))


@jobs.handler("read_item", failed=_could_not_read)
def read_item(payload: dict) -> None:
    try:
        _read(payload)
    except (store.Away, sandbox.Unavailable):
        _waiting(payload)
        raise


def _read(payload: dict) -> None:
    with transaction() as conn:
        item = one(conn, "SELECT * FROM item WHERE id = %s AND processing = 'PENDING' AND purged_at IS NULL", (payload["item_id"],))
        if item is None:
            return _forget_password(conn, payload)
        blob, params, skipped = _evidence(conn, item), {}, []
        if item["kind"] == "DUMP":
            params["needles"], skipped = _needles(conn, item["profile_id"], item["classification"])
            params["filename"] = blob["filename"] or "dump"
            if "secret" in payload:
                params["password"] = crypto.unwrap(bytes.fromhex(payload["secret"]), payload["kek"], _PASSWORD).decode()
    try:
        path = store.fetch(blob)
    except crypto.Tampered:
        with transaction() as conn:
            broken(conn, ledger.SYSTEM, item["id"])
        return _could_not_read(payload, "The stored file no longer matches the hash taken when it arrived, so it was not opened.")
    try:
        with sandbox.run(TASKS[item["kind"]], path, params) as (result, folder):
            shown = sandbox.read_output(folder, "display.webp", MAX_DISPLAY) if item["kind"] == "IMAGE" else None
    except sandbox.Unavailable:
        raise
    except sandbox.SandboxError as exc:
        return _could_not_read(payload, str(exc))
    finally:
        os.unlink(path)
    with transaction() as conn:
        _save(conn, payload, item, _plain(result), shown, skipped)


def _plain(found):
    """What the reader sent, without the one character Postgres cannot hold."""
    if isinstance(found, str):
        return found.replace("\x00", "")
    if isinstance(found, list):
        return [_plain(v) for v in found]
    if isinstance(found, dict):
        return {_plain(k): _plain(v) for k, v in found.items()}
    return found


def _save(conn: Conn, payload: dict, item: dict, result: dict, shown: bytes | None, skipped: list[str]) -> None:
    """Everything one reading found, or nothing. Files go to storage before the locks are taken."""
    matches, display, text, more = [], None, "", {}
    if shown:
        with _bytes(shown) as received:
            display = store.put(conn, received, where=store.POSSIBLES, media_type="image/webp", filename=None, created_by=None)
    if item["kind"] == "DUMP":
        matches = _store_matches(conn, item, result)
    elif item["kind"] == "CHAT":
        text = "\n".join(f"{m['speaker']}: {m['body']}" for m in result["messages"])
        more = {"chat": {"kind": result["kind"], "notes": result["notes"]}}
    elif item["kind"] == "IMAGE":
        text = result["ocr"]
        more = {"image": {k: result[k] for k in ("width", "height", "format", "exif", "ocr_state")}, "dhash": result["dhash"]}
    else:
        text = result["text"]
        more = {"format": result["kind"]} | ({} if text.strip() else {"note": "No text could be read from it. The file itself is kept."})
    found = _digest(text)
    item = _pending(conn, item["id"])
    if item is None:             # another run finished first
        raise Rollback
    _forget_password(conn, payload)
    if item["kind"] == "DUMP":
        derived = {"listing": sorted(result["listing"], key=lambda f: not f.get("matches"))[:MAX_LISTING], "lines": result["lines"],
                   "matched": result["matched"], "needles": result["needles"], "skipped": skipped + result["skipped"],
                   "truncated": result["truncated"] or len(result["listing"]) > MAX_LISTING, "note": _dump_note(result)}
        conn.execute("UPDATE item SET processing = 'DONE', derived = %s WHERE id = %s", (Jsonb(derived), item["id"]))
        made = _keep_matches(conn, item, matches)
    else:
        if item["kind"] == "CHAT":
            _keep_chat(conn, item["id"], result["messages"])
        elif display:
            conn.execute("UPDATE item SET display_blob_id = %s WHERE id = %s", (display["id"], item["id"]))
        _keep_reading(conn, item, found, more)
        made = [(item, found)]
    ledger.record(conn, ledger.SYSTEM, "ITEM_READ", "item", item["id"], item["profile_id"],
                  **({"matched": result["matched"], "lines": result["lines"], "new_items": len(matches)} if item["kind"] == "DUMP" else {}))
    for row, words in made:
        _join_copies(conn, ledger.SYSTEM, row, words)


def _keep_reading(conn: Conn, item: dict, found: Digest, derived: dict | None = None) -> None:
    """Text, identifiers, and the alerts about them."""
    conn.execute("UPDATE item SET text_body = %s, simhash = %s, text_key = %s, derived = %s, processing = 'DONE' WHERE id = %s",
                 (found.text, found.simhash, found.key, Jsonb(derived or {}), item["id"]))
    _keep_identifiers(conn, item, found.found)


def _keep_identifiers(conn: Conn, item: dict, found: list) -> None:
    if not found:
        return
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO item_identifier (item_id, type, value, norm, strong) VALUES (%s, %s, %s, %s, %s)
                           ON CONFLICT DO NOTHING""", [(item["id"], f.type, f.value[:2000], f.norm, f.strong) for f in found])
    strong = {(f.type, f.norm): f.value for f in found if f.strong}
    if not strong:
        return
    for r in all_rows(conn, """SELECT DISTINCT a.type, a.norm FROM unnest(%s::text[], %s::text[]) AS w(type, norm)
                                 JOIN account a ON a.type = w.type AND a.norm = w.norm JOIN profile p ON p.id = a.profile_id
                                WHERE a.strong AND a.profile_id <> %s AND p.merged_into_id IS NULL""",
                      ([t for t, _ in strong], [n for _, n in strong], item["profile_id"])):
        # Told only to owners cleared for the item: the value, and that it is there at all, come from it.
        alerts.shared_identifier(conn, item["profile_id"], r["type"], r["norm"],
                                 f"{views.type_label(r['type'])} {strong[r['type'], r['norm']][:24]}", classification=item["classification"])


def _keep_chat(conn: Conn, item_id, messages: list[dict]) -> None:
    refs, speakers = {}, {}
    with conn.cursor() as cur, cur.copy(
            "COPY chat_message (item_id, seq, speaker, speaker_key, sent_at, body, clean, reply_to) FROM STDIN") as copy:
        for m in messages:
            reply = refs.get(str(m["reply"])) if m["reply"] is not None else None
            copy.write_row((item_id, m["seq"], m["speaker"], m["key"], m["at"], m["body"], m["clean"], reply))
            if m["ref"] is not None:
                refs[str(m["ref"])] = m["seq"]
            s = speakers.setdefault(m["key"], {"name": m["speaker"], "n": 0, "at": []})
            s["n"] += 1
            if m["at"]:
                s["at"] = [min(s["at"] + [m["at"]]), max(s["at"] + [m["at"]])]
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO chat_speaker (item_id, speaker_key, speaker, message_count, first_at, last_at)
                           VALUES (%s, %s, %s, %s, %s, %s)""",
                        [(item_id, k, s["name"], s["n"], *(s["at"] or (None, None))) for k, s in speakers.items()])


# -- dumps -----------------------------------------------------------------------------------------------------

def _needles(conn: Conn, profile_id, label: str) -> tuple[list[dict], list[str]]:
    """What a dump is searched for, and the profile's own names that are too common to search for. Everybody who may open the
    dump reads both, so an identifier from stricter material, or from another page, is not among them."""
    rows = all_rows(conn, """SELECT display_name AS value, NULL AS norm, NULL AS type FROM profile WHERE id = %(id)s
                             UNION ALL SELECT value, NULL, NULL FROM alias WHERE profile_id = %(id)s
                             UNION ALL SELECT a.value, a.norm, a.type FROM account a LEFT JOIN item f ON f.id = a.item_id
                                        WHERE a.profile_id = %(id)s AND (f.id IS NULL OR f.profile_id = %(id)s AND f.classification <= %(label)s::tlp)""",
                    {"id": profile_id, "label": label})
    needles, skipped = [], []
    for r in rows:
        if identifiers.handle(r["value"]) in identifiers.COMMON_HANDLES or (r["value"].isdigit() and len(r["value"]) < 6):
            skipped.append(r["value"])
            continue
        label = f"{views.type_label(r['type'])}: {r['value']}" if r["type"] else r["value"]
        needles += [{"value": v, "label": label} for v in dict.fromkeys((r["value"].strip(), r["norm"] or r["value"].strip()))]
    return needles, sorted(set(skipped))


def _store_matches(conn: Conn, dump: dict, result: dict) -> list[dict]:
    """One stored file for each file inside that holds rows nobody has been shown yet."""
    held: dict = {}
    for c in all_rows(conn, "SELECT derived, text_body FROM item WHERE parent_id = %s AND kind = 'DUMP_MATCH'", (dump["id"],)):
        lines, texts = held.setdefault(c["derived"].get("path"), (set(), set()))
        lines.update(c["derived"].get("lines", []))
        texts.update(c["text_body"].split("\n\n"))
    hashes: dict = {}                # of the files themselves, which may hold far more than the rows kept
    for f in result["listing"]:
        if isinstance(mark := f.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", mark):
            hashes.setdefault(f["path"], []).append(bytes.fromhex(mark))
    out = []
    for path, rows in result["files"].items():
        lines, texts = held.get(path, ((), ()))
        # One long line can hold several matches, and a later search may find one more on it.
        rows = [r for r in rows if (r.get("shared") or r["line"] not in lines) and r["text"] not in texts]
        if not rows:
            continue
        body = "\n\n".join(r["text"] for r in rows)
        with _bytes(body.encode("utf-8", "replace")) as received:
            blob = store.put(conn, received, where=store.POSSIBLES, media_type="text/plain", filename=_name(path.split("/")[-1] + ".txt"),
                             created_by=dump["created_by"])
        ours = _ours(conn, None, body) or any(_ours(conn, h, None) for h in hashes.get(path, ()))
        out.append({"path": path, "found": _digest(body), "ours": ours, "blob": blob, "lines": [r["line"] for r in rows],
                    "needles": sorted({r["needle"] for r in rows})})
    return out


def _keep_matches(conn: Conn, dump: dict, matches: list[dict]) -> list[tuple[dict, Digest]]:
    """One item for each file inside. What comes out of our own output is our own output."""
    made = []
    clock = _on_the_clock(conn)
    person = SimpleNamespace(id=dump["created_by"], name=dump["created_by_name"])
    for m in matches:
        found = m["found"]
        columns = {"profile_id": dump["profile_id"], "parent_id": dump["id"], "kind": "DUMP_MATCH", "title": _title(m["path"][-300:]),
                   "description": f"{len(m['lines'])} matching rows, for {', '.join(m['needles'])[:500]}", "blob_id": m["blob"]["id"],
                   "acquisition": "EXTRACTED", "captured_at": dump["captured_at"], "occurred_at": dump["occurred_at"],
                   "source_url": dump["source_url"], "provenance_class": dump["provenance_class"], "authority": dump["authority"],
                   "classification": dump["classification"], "origin": "CORREL8_EXPORT" if m["ours"] else dump["origin"],
                   "origin_group": dump["origin_group"], "retention_until": clock, "text_body": found.text, "simhash": found.simhash,
                   "text_key": found.key, "derived": {"path": m["path"], "lines": m["lines"]}, "processing": "DONE"}
        row = _insert(conn, person, columns, m["blob"])
        _keep_identifiers(conn, row, found.found)
        made.append((row, found))
    return made


def _dump_note(result: dict) -> str:
    notes = []
    locked = sum(f["note"] == "locked with a password" for f in result["listing"])
    if locked:
        notes.append(f"{locked} files inside are locked. Search again with the password.")
    if not result["matched"]:
        notes.append("Nothing in it matched this profile.")
    if result["truncated"]:
        notes.append("There were more matches than are kept. Search for something narrower.")
    return " ".join(notes)


def search_again(conn: Conn, user: User, item_id, password: str | None = None) -> dict:
    """A dump is searched again for what the profile knows by now. Any other file is read again only where reading it failed."""
    item = open_item(conn, user, item_id, write=True)
    dump = item["kind"] == "DUMP"
    _not_purged(item)
    if item["kind"] not in TASKS or not dump and item["processing"] == "DONE":
        raise conflict("Only a dump is searched again. Other files are read once, in full.")
    if password and not dump:
        raise invalid("A password is only used to open a dump. Leave it out.")
    if item["state"] == "RULED_OUT":
        raise conflict(f"This {'dump' if dump else 'file'} was ruled out. Return it to possible first.")
    if item["processing"] == "PENDING":
        raise conflict(f"It is being {'searched' if dump else 'read'} now. Wait until that is done.")
    if _evidence(conn, item)["deleted_at"]:
        raise conflict("The original was deleted under its retention rule, so it cannot be searched again. Add the file again.")
    conn.execute("UPDATE item SET processing = 'PENDING', derived = derived - 'note' WHERE id = %s", (item["id"],))
    _queue(conn, user, item, password)
    ledger.record(conn, user, "DUMP_SEARCHED_AGAIN" if dump else "ITEM_READ_AGAIN", "item", item["id"], item["profile_id"])
    return _card(conn, user, item["id"])


_LOST_SOON = dt.timedelta(days=7)


def drop_dump_originals(limit: int = 200) -> int:
    """For the daily job. An unsealed dump's original goes when its time is up, whatever the dump's state: what matched, the
    listing and the hash stay. `set_retention` is how somebody keeps one longer, and the owner of a linked one is told a week
    before. Each is put on record in its own transaction, and then the bytes of everything on record as deleted go."""
    with transaction() as conn:
        for r in all_rows(conn, """SELECT i.id, i.profile_id, i.retention_until FROM item i JOIN blob b ON b.id = i.blob_id
                                    WHERE i.kind = 'DUMP' AND i.state = 'LINKED' AND i.purged_at IS NULL AND b.deleted_at IS NULL
                                      AND i.retention_until BETWEEN now() AND now() + %s ORDER BY i.retention_until""", (_LOST_SOON,)):
            alerts.tell_owner(conn, r["profile_id"], "RETENTION_DUE", f"The original of a linked dump is deleted after {r['retention_until']:%Y-%m-%d}. "
                              "What matched stays. Open Evidence to keep the original longer, or seal it.", f"{r['id']}:{r['retention_until']:%Y-%m-%d}")
        due = [r["id"] for r in all_rows(conn, """
            SELECT i.id FROM item i JOIN blob b ON b.id = i.blob_id
             WHERE i.kind = 'DUMP' AND i.sealed_blob_id IS NULL AND i.purged_at IS NULL AND i.processing <> 'PENDING'
               AND i.retention_until <= now() AND b.deleted_at IS NULL ORDER BY i.retention_until LIMIT %s""", (limit,))]
    done = 0
    for item_id in due:
        with transaction() as conn:
            conn.execute("SELECT 1 FROM profile WHERE id = (SELECT profile_id FROM item WHERE id = %s) FOR NO KEY UPDATE", (item_id,))
            item = one(conn, """SELECT * FROM item WHERE id = %s AND sealed_blob_id IS NULL AND purged_at IS NULL AND processing <> 'PENDING'
                                   AND retention_until <= now() FOR NO KEY UPDATE""", (item_id,))
            if item is None:
                continue
            store.delete(conn, {"id": item["blob_id"]})
            conn.execute("UPDATE item SET retention_until = NULL WHERE id = %s AND state = 'LINKED'", (item_id,))     # its clock has run
            ledger.record(conn, ledger.SYSTEM, "DUMP_ORIGINAL_DELETED", "item", item_id, item["profile_id"])
            done += 1
    store.remove_deleted()
    return done


# -- judging ---------------------------------------------------------------------------------------------------

_MOVES = {"LINKED": "ITEM_LINKED", "RULED_OUT": "ITEM_RULED_OUT", "POSSIBLE": "ITEM_RETURNED_TO_POSSIBLE"}


def set_state(conn: Conn, user: User, item_id, state: str, *, reason: str, relevance: str | None = None) -> dict:
    """{item, lowered}: the labels of the claims that dropped, those this person may read."""
    item = _open_to_judge(conn, user, item_id)
    _not_purged(item)
    was, locked, asked = item["state"], item["sealed_blob_id"] is not None, state
    if not reason.strip():
        raise invalid("Say in a sentence why.")
    if state == "LINKED":
        if not relevance:
            raise invalid("Say how sure you are that it concerns this actor: low, moderate or high.")
        if was == "SEALED":
            raise conflict("It is already sealed, and sealed evidence counts as linked.")
        _whole(item)
        state = "SEALED" if locked else "LINKED"         # the locked copy never went away
    elif state == "POSSIBLE" and locked:
        raise conflict("Sealed evidence cannot go back to possible. Rule it out if it does not concern this actor.")
    elif state == was:
        raise conflict("It is already ruled out." if state == "RULED_OUT" else "It is already a possible.")
    conn.execute("""UPDATE item SET state = %(state)s, relevance = %(relevance)s, relevance_reason = %(reason)s,
                           retention_until = CASE WHEN %(state)s = 'SEALED' OR %(state)s = 'LINKED' AND kind <> 'DUMP' THEN NULL
                                                  ELSE coalesce(retention_until, %(clock)s) END WHERE id = %(id)s""",
                 {"state": state, "relevance": relevance if asked == "LINKED" else None, "reason": reason.strip(),
                  "clock": _on_the_clock(conn), "id": item["id"]})
    ledger.record(conn, user, _MOVES[asked], "item", item["id"], item["profile_id"], was=was, reason=reason.strip(), relevance=relevance)
    dropped = _judged(conn, user, item["id"], was, state)
    access.touched(conn, item["profile_id"])
    return {"item": _card(conn, user, item["id"]), "lowered": [r["label"] for r in all_rows(
        conn, f"""SELECT c.label FROM claim c JOIN profile p ON p.id = c.profile_id
                   WHERE c.id = ANY(%(ids)s) AND {claims.READABLE} AND {access.VISIBLE} ORDER BY c.label""",
        claims.readable_params(user, ids=dropped))]}


def _judged(conn: Conn, actor, item_id, was: str, state: str) -> list:
    """Hold claims and events to what still supports them, in the transaction that changed the item."""
    accepted = state in ACCEPTED
    if accepted == (was in ACCEPTED):
        return claims.recheck(conn, actor, _claims_on(conn, [item_id]), "its support changed")
    why = "a source was accepted" if accepted else "a source was ruled out" if state == "RULED_OUT" else "a source went back to possible"
    dropped = claims.item_changed(conn, actor, item_id, why, accepted=accepted)
    events.recheck(conn, actor, [item_id])
    return dropped if accepted else dropped + _end_comparisons(conn, actor, item_id, why)


def _comparisons_of(conn: Conn, item_id, who=None) -> list[dict]:
    """The saved typing comparisons, still accepted, that read this item: all of them, or those with `who` on either side."""
    return all_rows(conn, """SELECT i.id, i.profile_id, i.state FROM style_comparison c JOIN style_saved s ON s.comparison_id = c.id
                               JOIN item i ON i.id = s.item_id WHERE c.inputs ? %(item)s AND i.state = ANY(%(accepted)s)
                                AND (%(who)s::uuid IS NULL OR %(who)s IN (c.profile_id, c.other_id)) ORDER BY i.id""",
                    {"item": str(item_id), "accepted": list(ACCEPTED), "who": who})


def _end_comparisons(conn: Conn, actor, item_id, why: str, *, who=None,
                     because: str = "A text it compared is no longer accepted. Run the comparison again.") -> list:
    """A saved comparison is only as good as the texts it read. When one goes, so does the result, and what rested on it."""
    dropped = []
    for made in _comparisons_of(conn, item_id, who):
        conn.execute("""UPDATE item SET state = 'RULED_OUT', relevance = NULL, retention_until = coalesce(retention_until, %s),
                               relevance_reason = %s WHERE id = %s""", (_on_the_clock(conn), because, made["id"]))
        ledger.record(conn, actor, _MOVES["RULED_OUT"], "item", made["id"], made["profile_id"], was=made["state"], reason=why)
        dropped += claims.item_changed(conn, actor, made["id"], "the typing comparison under it was ended", accepted=False)
        events.recheck(conn, actor, [made["id"]])
    return dropped


def _whole(item: dict) -> None:
    if item["integrity_failed_at"]:
        raise conflict("The stored file no longer matches the hash taken when it arrived, so it cannot be used as evidence. Add the file again.")


def seal(conn: Conn, user: User, item_id, *, days: int | None = None, relevance: str | None = None, reason: str | None = None,
         accept_third_party_data: bool = False) -> dict:
    """Lock a copy, or lengthen the lock there is."""
    item = _open_to_judge(conn, user, item_id)
    _not_purged(item)
    _whole(item)
    least = policy.current(conn)["content"]["retention"]["sealed_days"]
    days = least if days is None else days
    if days < least:
        raise invalid(f"Evidence is sealed for at least {least} days here. Choose a longer time.")
    if item["kind"] == "DUMP" and not accept_third_party_data:
        raise conflict("Sealing a dump locks everything in it, other people's data included, and nobody can undo that before the lock "
                       "ends. Seal the matches instead, or confirm that you accept this.")
    if item["state"] == "RULED_OUT":
        raise conflict("This item was ruled out. Link it again before you seal it.")
    until = dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(days=days)
    if item["state"] == "SEALED":
        blob = store.get(conn, item["sealed_blob_id"])
        if until <= blob["locked_until"]:
            raise conflict(f"It is locked until {blob['locked_until']:%Y-%m-%d} already. A lock can only be made longer.")
        store.extend_lock(conn, blob, until)
        ledger.record(conn, user, "SEAL_LENGTHENED", "item", item["id"], item["profile_id"], until=until.isoformat())
        return _card(conn, user, item["id"])
    relevance, reason = relevance or item["relevance"], (reason or "").strip() or item["relevance_reason"]
    if not relevance or not reason:
        raise invalid("Say how sure you are that it concerns this actor, and why. Sealing accepts it as evidence.")
    copy = store.seal(conn, store.get(conn, item["blob_id"]), until=until, actor_id=user.id)
    conn.execute("""UPDATE item SET state = 'SEALED', sealed_blob_id = %s, sealed_at = now(), sealed_by = %s, relevance = %s,
                           relevance_reason = %s, retention_until = NULL WHERE id = %s""", (copy["id"], user.id, relevance, reason, item["id"]))
    ledger.record(conn, user, "ITEM_SEALED", "item", item["id"], item["profile_id"], sha256=bytes(copy["sha256"]).hex(),
                  until=until.isoformat(), **({"accepted_third_party_data": True} if item["kind"] == "DUMP" else {}))
    _judged(conn, user, item["id"], item["state"], "SEALED")
    access.touched(conn, item["profile_id"])
    return _card(conn, user, item["id"])


def edit(conn: Conn, user: User, item_id, fields: dict) -> dict:
    """`fields` holds only what was sent."""
    item = _open_to_judge(conn, user, item_id) if fields.get("classification") else open_item(conn, user, item_id, write=True)
    if set(fields) - {"pinned"}:
        _not_purged(item)
        if item["sealed_blob_id"]:
            raise conflict("Sealed evidence cannot be changed. It can still be pinned.")
    fields = {k: v for k, v in fields.items() if k == "occurred_at" or v is not None}
    if "title" in fields:
        fields["title"] = _title(fields["title"])
    if "occurred_at" in fields:
        fields["occurred_at"] = _utc(fields["occurred_at"])
    if label := fields.get("classification"):
        access.need_clearance(user, label)
        floor = value(conn, "SELECT classification FROM profile WHERE id = %s", (item["profile_id"],))
        if access.strictest(label, floor) != label:
            raise conflict("An item cannot be labelled lower than its profile. Lower the profile first.")
    changed = {k: v for k, v in fields.items() if v != item[k]}
    if not changed:
        return _card(conn, user, item["id"])
    conn.execute(f"UPDATE item SET {', '.join(f'{k} = %({k})s' for k in changed)} WHERE id = %(id)s", changed | {"id": item["id"]})
    if "classification" in changed:
        _label_what_rests_on(conn, item["id"], label)
    ledger.record(conn, user, "ITEM_CHANGED", "item", item["id"], item["profile_id"], fields=sorted(changed),
                  was=_told(item, changed), now=_told(changed, changed))
    if "classification" in changed and access.strictest(label, item["classification"]) == label:
        claims.supersede(conn, user, item_ids=[item["id"], *(r["id"] for r in all_rows(
            conn, "SELECT id FROM item WHERE parent_id = %s", (item["id"],)))], why="a source was given a stricter label")
    if set(changed) - {"pinned"}:
        access.touched(conn, item["profile_id"])
    return _card(conn, user, item["id"])


def _told(values: dict, keys) -> dict:
    """What the ledger keeps of a change. A description goes when the item is purged, so only its hash is kept for good."""
    return {k: hashlib.sha256(values[k].encode("utf-8", "replace")).hexdigest() if k == "description" else values[k] for k in sorted(keys)}


def _label_what_rests_on(conn: Conn, item_id, label: str) -> None:
    """What was taken from an item, and what is said on the strength of it, is at least as secret."""
    for sql in ("UPDATE item SET classification = %(l)s::tlp WHERE parent_id = %(id)s AND classification < %(l)s::tlp",
                """UPDATE claim SET classification = %(l)s::tlp WHERE classification < %(l)s::tlp AND id IN (
                          SELECT ci.claim_id FROM claim_item ci JOIN item i ON i.id = ci.item_id WHERE %(id)s IN (i.id, i.parent_id))""",
                """UPDATE event SET classification = %(l)s::tlp WHERE classification < %(l)s::tlp AND id IN (
                          SELECT ei.event_id FROM event_item ei JOIN item i ON i.id = ei.item_id WHERE %(id)s IN (i.id, i.parent_id))"""):
        conn.execute(sql, {"l": label, "id": item_id})


# -- letting go ------------------------------------------------------------------------------------------------

def set_retention(conn: Conn, user: User, item_id, until: dt.datetime, reason: str) -> dict:
    item = open_item(conn, user, item_id, write=True)
    _not_purged(item)
    until = _utc(until)
    if item["state"] == "SEALED" or item["state"] == "LINKED" and item["kind"] != "DUMP":
        raise conflict("Only possibles, ruled-out items and the originals of dumps are on a clock. Linked and sealed evidence is kept.")
    if not reason.strip():
        raise invalid("Say why it is kept until then.")
    if not dt.timedelta(0) < until - dt.datetime.now(dt.UTC) <= dt.timedelta(days=3650):
        raise invalid("Choose a day in the future, at most ten years away.")
    conn.execute("UPDATE item SET retention_until = %s, retention_reason = %s WHERE id = %s", (until, reason.strip(), item["id"]))
    ledger.record(conn, user, "ITEM_RETENTION_SET", "item", item["id"], item["profile_id"], until=until.isoformat(), reason=reason.strip())
    return _card(conn, user, item["id"])


def purge(conn: Conn, user: User, item_ids: list, reason: str) -> dict:
    """Delete the stored bytes and everything read from them. Title, hash and history stay."""
    access.need_writer(user)
    if not reason.strip():
        raise invalid("Say why they are deleted.")
    refused, gone = [], []
    order = {r["id"]: r["profile_id"] for r in all_rows(conn, "SELECT id, profile_id FROM item WHERE id = ANY(%s)", (item_ids,))}
    for item_id in sorted(dict.fromkeys(item_ids), key=lambda i: (str(order.get(i, "")), str(i))):
        try:
            item = open_item(conn, user, item_id, write=True)
            blobs = _purgeable(conn, item)
        except Refused as exc:
            refused.append({"id": item_id, "why": exc.message})
            continue
        gone.append((item, blobs))
    for item, blobs in gone:
        i = item["id"]
        for table in ("chat_message", "chat_speaker", "item_identifier"):
            conn.execute(f"DELETE FROM {table} WHERE item_id = %s", (i,))
        # Which lines were taken says nothing about them, and keeps a new search from bringing them back.
        kept = {k: item["derived"][k] for k in ("path", "lines") if item["kind"] == "DUMP_MATCH" and k in item["derived"]}
        conn.execute("""UPDATE item SET purged_at = now(), text_body = '', description = '', simhash = NULL, text_key = NULL, derived = %s,
                               pinned = false WHERE id = %s""", (Jsonb(kept), i))
        for blob in blobs:
            store.delete(conn, blob)
    for item, _ in gone:
        ledger.record(conn, user, "ITEM_PURGED", "item", item["id"], item["profile_id"], reason=reason.strip())
    if gone:                      # once this is committed: what storage deletes cannot be rolled back
        jobs.enqueue(conn, "remove_files", {}, user=user)
    return {"purged": len(gone), "refused": refused}


@jobs.handler("remove_files")
def remove_files(payload: dict) -> None:
    """The bytes of everything on record as deleted. What is left over after this is tried again every day."""
    store.remove_deleted()


def _purgeable(conn: Conn, item: dict) -> list[dict]:
    """The files to delete, or a refusal that says what stands in the way."""
    if item["purged_at"]:
        raise conflict("It was deleted before.")
    if item["state"] == "SEALED":
        raise conflict("It is sealed evidence.")
    if item["state"] == "LINKED":
        raise conflict("It is linked as evidence. Rule it out first.")
    if item["processing"] == "PENDING":
        raise conflict("It is being read now. Try again in a minute.")
    blobs = all_rows(conn, "SELECT * FROM blob WHERE id = ANY(%s)",
                     ([b for b in (item["blob_id"], item["sealed_blob_id"], item["display_blob_id"]) if b],))
    for b in blobs:
        if b["locked_until"] and b["locked_until"] > dt.datetime.now(dt.UTC):
            raise conflict(f"It was sealed before it was ruled out, and that copy is locked until {b['locked_until']:%Y-%m-%d}.")
    return blobs


# -- integrity and originals -----------------------------------------------------------------------------------

def verify(conn: Conn, actor, item: dict) -> bool:
    """Hash the stored file again. A mismatch is marked and the owner and administrators are told. `store.Away` when storage
    cannot say, and then nothing is marked."""
    if not store.matches(_evidence(conn, item)):
        if not broken(conn, actor, item["id"]):
            raise Refused(410, store.DELETED)
        return False
    conn.execute("UPDATE item SET integrity_failed_at = NULL WHERE id = %s AND integrity_failed_at IS NOT NULL", (item["id"],))
    ledger.record(conn, actor, "ITEM_VERIFIED", "item", item["id"], item["profile_id"], matches=True)
    return True


def broken(conn: Conn, actor, item_id) -> bool:
    """Mark a file that does not match its hash. False when it was deleted meanwhile, which is no damage. Call it in a
    transaction that commits: a refusal would take the mark back with it."""
    item = one(conn, "SELECT * FROM item WHERE id = %s FOR NO KEY UPDATE", (item_id,))
    if _evidence(conn, item)["deleted_at"]:
        return False
    conn.execute("UPDATE item SET integrity_failed_at = coalesce(integrity_failed_at, now()) WHERE id = %s", (item_id,))
    alerts.tell_owner(conn, item["profile_id"], "INTEGRITY_FAILED", "A file on this profile no longer matches the hash taken when it arrived. "
                      "Exports of the profile stop until an administrator has looked into it.", str(item_id))
    alerts.tell_admins(conn, "INTEGRITY_FAILED", f"Stored file of item {item_id} no longer matches the hash taken when it arrived. Check the "
                       "storage server and its access log.", item["profile_id"])
    ledger.record(conn, actor, "ITEM_INTEGRITY_FAILED", "item", item_id, item["profile_id"])
    return True


def original(conn: Conn, user: User, item_id) -> tuple[BinaryIO, str]:
    """(the file, open and with no name left on disk, filename). Raises `crypto.Tampered` when the bytes changed."""
    item = open_item(conn, user, item_id)
    blob = _evidence(conn, item)
    file = store.handle(blob)
    ledger.record(conn, user, "ITEM_DOWNLOADED", "item", item["id"], item["profile_id"], sha256=bytes(blob["sha256"]).hex())
    return file, _name(blob["filename"]) or f"{_name(item['title']) or 'item'}.txt"


def image(conn: Conn, user: User, item_id) -> bytes:
    """The re-encoded copy, never the original."""
    item = open_item(conn, user, item_id)
    if item["display_blob_id"] is None or item["purged_at"]:
        raise not_found("That picture")
    with store.handle(store.get(conn, item["display_blob_id"])) as f:
        data = f.read()
    # Once per person in ten minutes, as opening a profile is: a list draws the same avatar again and again.
    if value(conn, """SELECT 1 FROM ledger WHERE object_id = %s AND action = 'ITEM_IMAGE_SHOWN' AND actor_id = %s
                         AND at > now() - interval '10 minutes' LIMIT 1""", (item["id"], user.id)) is None:
        ledger.record(conn, user, "ITEM_IMAGE_SHOWN", "item", item["id"], item["profile_id"])
    return data


# -- lists and details ----------------------------------------------------------------------------------------

def cards(conn: Conn, user: User, where: str, params: dict, page, *, order: str = "i.created_at DESC, i.id") -> dict:
    """Page<ItemCard & {profile}>. `where` is SQL over `item i` and `profile p`, with its values in `params`."""
    found = f"p.merged_into_id IS NULL AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE} AND ({where})"
    p = access.params(user, **params, limit=page.limit, offset=page.offset)
    rows = all_rows(conn, f"""SELECT i.*, u.name AS created_by_name, p.kind AS p_kind, p.display_name AS p_name, p.classification AS p_label
                                FROM item i JOIN app_user u ON u.id = i.created_by JOIN profile p ON p.id = i.profile_id
                               WHERE {found} ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s""", p)
    total = value(conn, f"SELECT count(*) FROM item i JOIN profile p ON p.id = i.profile_id WHERE {found}", p)
    return {"total": total, "rows": [card | {"profile": {"id": r["profile_id"], "kind": r["p_kind"], "display_name": r["p_name"],
                                                         "classification": r["p_label"]}}
                                     for r, card in zip(rows, views.item_cards(conn, rows, user), strict=True)]}


def listing(conn: Conn, user: User, page, *, state=None, kind=None, profile_id=None, q=None, mine=False, expiring=False) -> dict:
    where, params = ["true"], {}
    for name, given in (("state", state), ("kind", kind), ("profile_id", profile_id)):
        if given:
            where.append(f"i.{name} = %(f_{name})s")
            params[f"f_{name}"] = given
    if q and q.strip():
        where.append("(i.search @@ websearch_to_tsquery('simple', %(q)s) OR i.title ILIKE %(like)s)")
        params |= {"q": q.strip(), "like": "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"}
    if mine:
        where.append("i.created_by = %(uid)s")
    if expiring:
        where.append("(i.state IN ('POSSIBLE', 'RULED_OUT') OR i.kind = 'DUMP' AND i.state = 'LINKED') "
                     "AND i.retention_until <= now() + interval '14 days'")
    if expiring or state == "POSSIBLE":
        where.append("i.purged_at IS NULL")
    out = cards(conn, user, " AND ".join(where), params, page, order="i.retention_until, i.id" if expiring else "i.created_at, i.id" if state == "POSSIBLE" else "i.created_at DESC, i.id")
    if out["rows"]:                  # titles and excerpts of evidence are on them, so a page of these is a reading of it
        ledger.record(conn, user, "EVIDENCE_SEARCHED", profile_id=profile_id, shown=len(out["rows"]), total=out["total"],
                      **{k: v for k, v in (("state", state), ("kind", kind)) if v})
    return out


def _speakers(conn: Conn, user: User, item_id) -> list[dict]:
    rows = all_rows(conn, "SELECT * FROM chat_speaker WHERE item_id = %s ORDER BY message_count DESC, speaker_key", (item_id,))
    known = views.refs(conn, user, [r["profile_id"] for r in rows])
    return [{"key": r["speaker_key"], "name": r["speaker"], "messages": r["message_count"], "first_at": r["first_at"], "last_at": r["last_at"],
             "incidental": r["incidental"], "profile": known.get(r["profile_id"])} for r in rows]


def _found(conn: Conn, user: User, item: dict) -> list[dict]:
    rows = all_rows(conn, """SELECT f.*, EXISTS (SELECT 1 FROM account a WHERE a.profile_id = %(p)s AND a.type = f.type AND a.norm = f.norm
                                                          AND """ + access.ACCOUNT_SEEN + """) AS held
                               FROM item_identifier f WHERE f.item_id = %(i)s ORDER BY f.strong DESC, f.type, f.norm""",
                    access.params(user, p=item["profile_id"], i=item["id"]))
    others = views.holders(conn, user, [(r["type"], r["norm"]) for r in rows], other_than=item["profile_id"])
    return [{"type": r["type"], "type_label": views.type_label(r["type"]), "value": r["value"], "norm": r["norm"], "strong": r["strong"],
             "on_profile": r["held"], "also_on": others[r["type"], r["norm"]]} for r in rows]


def detail(conn: Conn, user: User, item_id) -> dict:
    """ItemDetail. Opening an item is recorded. Asking again while it is being read is the page waiting, not another look."""
    item = open_item(conn, user, item_id)
    from correl8 import profiles
    intake, owner = store.get(conn, item["blob_id"]), access.open_profile(conn, user, item["profile_id"])
    locked = store.get(conn, item["sealed_blob_id"]) if item["sealed_blob_id"] else None
    d = item["derived"]
    speakers = _speakers(conn, user, item["id"]) if "chat" in d else []
    used = all_rows(conn, f"""SELECT c.id AS claim_id, c.label, c.section, ci.role FROM claim_item ci JOIN claim c ON c.id = ci.claim_id
                               WHERE ci.item_id = %(item)s AND c.withdrawn_at IS NULL AND {claims.READABLE} ORDER BY c.created_at""",
                    claims.readable_params(user, item=item["id"]))
    card, found = views.item_cards(conn, [item], user)[0], _found(conn, user, item)
    if item["processing"] != "PENDING" or value(conn, """SELECT 1 FROM ledger WHERE object_id = %s AND action = 'ITEM_OPENED' AND actor_id = %s
                                                            AND at > now() - interval '15 minutes' LIMIT 1""", (item["id"], user.id)) is None:
        ledger.record(conn, user, "ITEM_OPENED", "item", item["id"], item["profile_id"])
    custody = all_rows(conn, "SELECT * FROM ledger WHERE object_id = %s ORDER BY seq DESC LIMIT 200", (item["id"],))
    return {
        **card, "profile": views.refs(conn, user, [item["profile_id"]])[item["profile_id"]],
        "description": item["description"], "text": item["text_body"][:SHOWN_TEXT], "text_truncated": len(item["text_body"]) > SHOWN_TEXT,
        "sha256": intake["sha256"], "blake3": intake["blake3"], "size": intake["size"], "media_type": intake["media_type"],
        "filename": intake["filename"], "acquisition": item["acquisition"], "provenance_class": item["provenance_class"],
        "authority": item["authority"], "written_by_subject": item["written_by_subject"],
        "can_write": profiles._may_write(conn, user, owner),
        "sealed_by": views.person(item["sealed_by"], value(conn, "SELECT name FROM app_user WHERE id = %s", (item["sealed_by"],))),
        "locked_until": locked["locked_until"] if locked else None, "found": found, "image": d.get("image"),
        "chat": {**d["chat"], "messages": sum(s["messages"] for s in speakers), "speakers": speakers} if "chat" in d else None,
        "dump": {"files": [{"path": f["path"], "lines": f.get("lines"), "matches": f.get("matches"), "note": f["note"]}
                           for f in d["listing"][:SHOWN_LISTING]],
                 **{k: d[k] for k in ("lines", "matched", "needles", "skipped")},
                 "truncated": d["truncated"] or len(d["listing"]) > SHOWN_LISTING,
                 "original_deleted": intake["deleted_at"] is not None} if "listing" in d else None,
        "used_by": used, "events": events.titles_for_item(conn, user, item["id"]), "custody": profiles.ledger_words(conn, user, custody)}


def messages(conn: Conn, user: User, item_id, page, *, speaker: str | None = None, q: str | None = None) -> dict:
    item = open_item(conn, user, item_id)
    p = {"id": item["id"], "speaker": speaker, "limit": page.limit, "offset": page.offset,
         "like": "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%" if q and q.strip() else None}
    where = "m.item_id = %(id)s AND (%(speaker)s::text IS NULL OR m.speaker_key = %(speaker)s) AND (%(like)s::text IS NULL OR m.body ILIKE %(like)s)"
    rows = all_rows(conn, f"""SELECT m.seq, m.speaker_key, m.speaker, m.sent_at AS at, m.body, m.reply_to, s.incidental
                                FROM chat_message m JOIN chat_speaker s ON s.item_id = m.item_id AND s.speaker_key = m.speaker_key
                               WHERE {where} ORDER BY m.seq LIMIT %(limit)s OFFSET %(offset)s""", p)
    total = value(conn, f"SELECT count(*) FROM chat_message m WHERE {where}", p)
    ledger.record(conn, user, "CHAT_READ", "item", item["id"], item["profile_id"], offset=page.offset, messages=len(rows))
    return {"rows": rows, "total": total}


def set_speaker(conn: Conn, user: User, item_id, *, key: str, profile_id, incidental: bool) -> dict:
    """Who an analyst says a speaker is, and whether their words are there only by accident. Words that are no longer taken for
    a profile's own end the saved comparisons that read them as such."""
    item = _open_to_judge(conn, user, item_id)
    if profile_id:
        access.open_profile(conn, user, profile_id)
    was = one(conn, "SELECT profile_id, incidental FROM chat_speaker WHERE item_id = %s AND speaker_key = %s FOR UPDATE", (item["id"], key))
    if was is None:
        raise not_found("That speaker")
    conn.execute("UPDATE chat_speaker SET profile_id = %s, incidental = %s WHERE item_id = %s AND speaker_key = %s",
                 (profile_id, incidental, item["id"], key))
    ledger.record(conn, user, "CHAT_SPEAKER_SET", "item", item["id"], item["profile_id"], speaker=key,
                  is_profile=str(profile_id) if profile_id else None, incidental=incidental)
    if was["profile_id"] and not was["incidental"] and (incidental or str(was["profile_id"]) != str(profile_id or "")):
        _end_comparisons(conn, user, item["id"], "a speaker it read is no longer taken for this actor", who=was["profile_id"],
                         because="A speaker it read is no longer taken for this actor. Run the comparison again.")
    return next(s for s in _speakers(conn, user, item["id"]) if s["key"] == key)
