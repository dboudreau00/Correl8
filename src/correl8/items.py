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
from psycopg.pq import TransactionStatus

from correl8 import (
    access,
    alerts,
    claims,
    crypto,
    custody,
    events,
    forums,
    identifiers,
    jobs,
    ledger,
    payments,
    policy,
    sandbox,
    store,
    views,
)
from correl8.accounts import TLP, User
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
        raise conflict("That item was deleted. Only its title, hash and history remain.")


def _evidence(conn: Conn, item: dict) -> dict:
    """The stored file to trust: the locked copy when there is one."""
    return store.get(conn, item["sealed_blob_id"] or item["blob_id"])


#: On a link whose page was not fetched. The record of the address is all there is.
_CUT = "It is longer than is read here, so its end was not searched. The original holds all of it."
NOT_CAPTURED = "Only the address and the time were recorded. The page itself was not captured."


def _with_time(when: dt.datetime | None, offset: int | None) -> dict:
    """The column that says a date of material carries a time of day, read at this many minutes east of UTC."""
    if offset is None:
        return {}
    if when is None:
        raise invalid("A UTC offset belongs to a time. Give the date and the time as well.")
    if not -840 <= offset <= 840:
        raise invalid("A UTC offset lies between -14:00 and +14:00.")
    return {"occurred_offset": offset}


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


def _refuse_copy(conn: Conn, user: User, profile_id, sha256: bytes, where: str = "This profile") -> None:
    """One this reader may not open is not mentioned, and does not stand in the way."""
    with _trash_seen(conn):
        same = one(conn, """SELECT i.id, i.title, i.state, i.processing, i.trashed_at, i.integrity_failed_at FROM item i JOIN blob b ON b.id = i.blob_id
                             WHERE b.sha256 = %s AND i.profile_id = %s AND i.purged_at IS NULL AND i.classification <= %s::tlp
                             ORDER BY i.trashed_at IS NOT NULL, i.state = 'RULED_OUT', i.created_at LIMIT 1""", (sha256, profile_id, user.clearance))
    if same and same["trashed_at"]:
        raise conflict(f"{where} has that file in its trash, as “{same['title']}”. Restore it from the trash on the Evidence tab.")
    if same:
        raise _existing(same, f"{where} already has that file", " and have it read again" if same["processing"] == "FAILED" else
                        ". Its stored file is damaged: an administrator can put this copy back there with Repair" if same["integrity_failed_at"] else "")


def _refuse_address(conn: Conn, user: User, profile_id, url: str) -> None:
    with _trash_seen(conn):
        same = one(conn, """SELECT id, title, state, trashed_at FROM item WHERE kind = 'LINK' AND source_url = %s AND profile_id = %s AND purged_at IS NULL
                               AND classification <= %s::tlp ORDER BY trashed_at IS NOT NULL, state = 'RULED_OUT', created_at LIMIT 1""",
                   (url, profile_id, user.clearance))
    if same and same["trashed_at"]:
        raise conflict(f"This profile has that address in its trash, as “{same['title']}”. Restore it from the trash on the Evidence tab.")
    if same:
        raise _existing(same, "This profile already has that address")


def _existing(same: dict, said: str, then: str = "") -> Refused:
    """A refusal that names the item there is, which the caller has checked this reader may open."""
    out = same["state"] == "RULED_OUT"
    refused = conflict(f"{said}, {'ruled out, ' if out else ''}as “{same['title']}”. Open it there"
                       + (" and return it to possible if it does belong here." if out else f"{then}."))
    refused.more = {"existing": {k: same[k] for k in ("id", "title", "state")}}
    return refused


def _take(conn: Conn, user: User, profile_id, received, *, kind: str, title: str, media_type: str, filename: str | None = None,
          classification: str | None = None, source_url: str | None = None, provenance_class: str | None = None,
          authority: str | None = None, unique: bool = True, blob: dict | None = None, address: str | None = None,
          received_as: str | None = None, **columns) -> dict:
    """Store the bytes, then the row, then the ledger entry that holds their hash. `blob` is given when they are stored,
    `address` when the profile may not have that one yet, and `received_as` is the name the file came under, untouched."""
    _provenance(kind, provenance_class, authority)
    source_url = _link(source_url) if source_url else None
    if classification:
        access.need_clearance(user, classification)
    if unique:
        _refuse_copy(conn, user, profile_id, received.sha256)
    if address:
        _refuse_address(conn, user, profile_id, address)
    if not re.fullmatch(r"[\w.+-]{1,80}/[\w.+-]{1,100}", media_type or ""):
        media_type = "application/octet-stream"
    if columns.get("origin", "EXTERNAL") == "EXTERNAL" and _ours(conn, received.sha256, _words(received)):
        columns["origin"] = "CORREL8_EXPORT"            # our own output, come back
    blob = blob or store.put(conn, received, where=store.POSSIBLES, media_type=media_type, filename=filename, created_by=user.id)
    p = access.open_profile(conn, user, profile_id, write=True)
    if unique:
        _refuse_copy(conn, user, profile_id, received.sha256)
    if address:
        _refuse_address(conn, user, profile_id, address)
    row = _insert(conn, user, {
        "profile_id": p["id"], "kind": kind, "title": _title(title), "blob_id": blob["id"], "source_url": source_url,
        "classification": access.strictest(classification or p["classification"], p["classification"]),
        "provenance_class": provenance_class, "authority": (authority or "").strip() or None,
        "origin_group": _same_file(conn, received.sha256) or uuid.uuid4(),
        "retention_until": _on_the_clock(conn)} | columns, blob, received_as)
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


def as_received(raw: str | None) -> str | None:
    """The name a file came under, for the record: all of it that matters, with what cannot be seen made visible. A name can
    be the only link to a path on a device, so it is kept beside the cleaned one that storage and downloads use."""
    if not raw:
        return None
    return "".join(c if c.isprintable() else (f"\\u{ord(c):04x}" if ord(c) < 0x10000 else f"\\U{ord(c):08x}") for c in raw[:500])


def _insert(conn: Conn, actor, columns: dict, blob: dict, received_as: str | None = None) -> dict:
    columns = {"created_by": actor.id} | columns
    item_id = value(conn, f"INSERT INTO item ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) RETURNING id",
                    tuple(Jsonb(v) if isinstance(v, dict) else v for v in columns.values()))
    ledger.record(conn, actor, "ITEM_ADDED", "item", item_id, columns["profile_id"], kind=columns["kind"],
                  sha256=bytes(blob["sha256"]).hex(), blake3=bytes(blob["blake3"]).hex(), size=blob["size"],
                  **({"name_received": as_received(received_as)} if received_as else {}),
                  **({"from_item": str(columns["parent_id"])} if columns.get("parent_id") else {}),
                  **({"branding": columns["branding"]} if columns.get("branding") else {}))
    return _row(conn, item_id)


def _on_the_clock(conn: Conn) -> dt.datetime:
    return dt.datetime.now(dt.UTC) + dt.timedelta(days=policy.current(conn)["content"]["retention"]["possible_days"])


def add_file(conn: Conn, user: User, profile_id, received, *, kind: str, media_type: str, filename: str | None, title: str | None = None,
             description: str = "", occurred_at: dt.datetime | None = None, source_url: str | None = None,
             classification: str | None = None, provenance_class: str | None = None, authority: str | None = None,
             password: str | None = None, acquisition: str = "MANUAL_UPLOAD", origin_group=None, blob: dict | None = None,
             branding: str | None = None, occurred_offset: int | None = None, exhibit_ref: str = "") -> dict:
    """A possible, queued to be read. The caller owns `received` and removes it. Gives the item row. `origin_group` is for
    a caller who knows it is the same source as another item, and `blob` for one that has stored the file already."""
    if kind not in TASKS:
        raise invalid("A file is added as an image, a chat, a dump or a file.")
    if password and kind != "DUMP":
        raise invalid("A password is only used to open a dump. Leave it out, or add the file as a dump.")
    _only_pictures(kind, branding)
    may_add(conn, user, profile_id)
    name = _name(filename)
    row = _take(conn, user, profile_id, received, kind=kind, title=title or name or "Untitled", media_type=media_type, filename=name,
                classification=classification, source_url=source_url, provenance_class=provenance_class, authority=authority,
                description=description, occurred_at=_utc(occurred_at), acquisition=acquisition, blob=blob, received_as=filename,
                **_with_time(occurred_at, occurred_offset), **({"exhibit_ref": exhibit_ref.strip()} if exhibit_ref else {}),
                **({"origin_group": origin_group} if origin_group else {}), **({"branding": branding} if branding else {}))
    _queue(conn, user, row, password)
    if not origin_group:
        _join_page(conn, user, row["id"])
    return row


def _only_pictures(kind: str, branding: str | None) -> None:
    if branding and kind != "IMAGE":
        raise invalid("Only a picture can show branding. Leave the branding kind out, or add the file as an image.")


@contextmanager
def _bytes(data: bytes):
    received = store.receive(io.BytesIO(data))
    try:
        yield received
    finally:
        os.unlink(received.path)


def _first_line(text: str) -> str:
    return next((line.strip()[:80] for line in text.splitlines() if line.strip()), "")


def add_text(conn: Conn, user: User, profile_id, *, title: str | None = None, body: str, occurred_at: dt.datetime | None = None,
             written_by_subject: bool = False, provenance_class: str | None = None, authority: str | None = None,
             classification: str | None = None, source_url: str | None = None, description: str = "", kind: str = "TEXT", imported: bool = False,
             occurred_offset: int | None = None, exhibit_ref: str = "", ready: tuple[Digest, dict] | None = None) -> dict:
    """Pasted text, kept as a file like everything else. Nothing has to be opened, so it is read at once. Without a title it
    goes by its first line. `imported` says that it was pasted to start an import, and `ready` is what `ready_text` gave for it."""
    body = body.replace("\x00", "")
    if not body.strip():
        raise invalid("There is no text in it.")
    may_add(conn, user, profile_id, file=False)
    found, blob = ready or (_digest(body), None)
    with _bytes(body.encode("utf-8", "replace")) as received:
        row = _take(conn, user, profile_id, received, kind=kind, title=title or _first_line(body), media_type="text/plain", acquisition="PASTED",
                    occurred_at=_utc(occurred_at), written_by_subject=written_by_subject, provenance_class=provenance_class,
                    authority=authority, classification=classification, source_url=source_url, description=description, blob=blob,
                    **_with_time(occurred_at, occurred_offset), **({"exhibit_ref": exhibit_ref.strip()} if exhibit_ref else {}))
    _keep_reading(conn, row, found, imported=imported)
    _join_copies(conn, user, row, found)
    _join_page(conn, user, row["id"])
    return _row(conn, row["id"])


def ready_text(conn: Conn, user: User, body: str, source_url: str | None = None) -> tuple[Digest, dict]:
    """The slow part of `add_text`, for somebody who writes to the ledger before it: the text read, and stored."""
    if source_url:
        _link(source_url)           # refused before anything is stored
    with _bytes(body.encode("utf-8", "replace")) as received:
        return _digest(body), store.put(conn, received, where=store.POSSIBLES, media_type="text/plain", filename=None, created_by=user.id)


def add_link(conn: Conn, user: User, profile_id, *, url: str, title: str | None = None, note: str = "", force: bool = False) -> dict:
    """The address, the time and the note, as a small JSON record that can be hashed and sealed. `force` adds an address the
    profile has already, because a page can be worth recording twice."""
    url, now = _link(url), dt.datetime.now(dt.UTC)
    may_add(conn, user, profile_id, file=False)
    parts = urlsplit(url)
    record = json.dumps({"url": url, "captured_at": now.isoformat(), "note": note}, ensure_ascii=False, indent=1)
    with _bytes(record.encode("utf-8", "replace")) as received:
        row = _take(conn, user, profile_id, received, kind="LINK", title=title or f"{parts.hostname}{parts.path}".rstrip("/"),
                    media_type="application/json", source_url=url, description=note, acquisition="PASTED", captured_at=now,
                    address=None if force else url)
    from correl8 import capture
    # Said on the item and in every register: a sealed address is not a sealed page.
    _keep_reading(conn, row, _digest(f"{url}\n{note}".strip(), prose=False), {"page_captured": False} | ({} if capture.enabled() else {"note": NOT_CAPTURED}))
    _join_page(conn, user, row["id"])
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
    notes: tuple = ()           # what was not read or not kept, in words


def _digest(text: str, *, prose: bool = True) -> Digest:
    notes = [_CUT] if len(text) > MAX_TEXT else []
    text = text[:MAX_TEXT]
    # An index entry has a size limit, and nothing that long is an identifier.
    found, more = identifiers.extract_all(text)
    if more:
        notes.append(f"It holds more identifiers than are listed here, of this kind: {', '.join(more)}.")
    return Digest(text, simhash(text) if prose else None, text_key(text) if prose else None, [f for f in found if len(f.norm.encode()) <= 1000], tuple(notes))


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
    and its matches, a link and its captured page, or what else there is from that page. Call it after the ledger row, whose
    lock lets one writer at a time look, so that two copies arriving together still find each other."""
    item = one(conn, "SELECT id, profile_id, parent_id, kind, acquisition, blob_id, origin, origin_group, source_url FROM item WHERE id = %s", (item["id"],))
    if item["origin"] != "EXTERNAL" or (group := _copied_from(conn, item, found)) is None:
        return
    root = item["parent_id"] or item["id"]
    captured = item["acquisition"] == "LINK_CAPTURE"
    with_it = [r["id"] for r in all_rows(conn, "SELECT id FROM item WHERE origin_group = %s", (item["origin_group"],))]
    strangers = value(conn, """SELECT 1 FROM item WHERE origin_group = %(g)s AND (profile_id <> %(p)s OR NOT (
                                      id = %(root)s OR parent_id IS NOT DISTINCT FROM %(root)s OR coalesce(source_url = %(url)s, false)
                                      OR %(captured)s AND (kind = 'LINK' OR acquisition = 'LINK_CAPTURE'))) LIMIT 1""",
                      {"g": item["origin_group"], "p": item["profile_id"], "root": root, "captured": captured, "url": item["source_url"]})
    regroup(conn, actor, [item["id"]] if strangers else with_it, group)


def _join_page(conn: Conn, actor, item_id) -> None:
    """Two items from one address are one source, whatever each shows of the page. What this one is counted with on its own profile
    goes along. Call it when the item is new or gets its address, after the ledger row: an analyst may take them apart again."""
    item = one(conn, "SELECT id, profile_id, parent_id, origin, origin_group, source_url FROM item WHERE id = %s", (item_id,))
    if item["origin"] != "EXTERNAL" or not item["source_url"]:
        return
    groups = [r["origin_group"] for r in all_rows(conn, """
        SELECT origin_group FROM item WHERE source_url = %(url)s AND id <> %(id)s AND parent_id IS DISTINCT FROM %(id)s AND origin = 'EXTERNAL'
         ORDER BY profile_id <> %(home)s, created_at, id""", {"url": item["source_url"], "id": item["id"], "home": item["profile_id"]})]
    if groups and item["origin_group"] not in groups:
        regroup(conn, actor, [r["id"] for r in all_rows(conn, "SELECT id FROM item WHERE origin_group = %s AND profile_id = %s",
                                                        (item["origin_group"], item["profile_id"]))], groups[0])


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
    """Only the reading asked for last counts, so each has a mark of its own, which the item keeps until it is read."""
    payload = {"item_id": str(item["id"]), "reading": str(uuid.uuid4())}
    conn.execute("UPDATE item SET derived = derived || %s WHERE id = %s", (Jsonb({"reading": payload["reading"]}), item["id"]))
    if password:
        # Wrapped like a file key, and erased from the row as soon as the job is over.
        secret, kek_id = crypto.wrap(password.encode(), _PASSWORD)
        payload |= {"secret": secret.hex(), "kek": kek_id, "ticket": str(uuid.uuid4())}
    jobs.enqueue(conn, "read_item", payload, user=user, profile_id=item["profile_id"])


def _forget_password(conn: Conn, payload: dict) -> None:
    if "ticket" in payload:
        conn.execute("UPDATE job SET payload = payload - 'secret' - 'kek' WHERE kind = 'read_item' AND payload->>'ticket' = %s",
                     (payload["ticket"],))


def _overtaken(payload: dict, item: dict) -> bool:
    """Whether another reading was asked for after this one. It is queued, and what this one found may be gone already."""
    return payload.get("reading") != item["derived"].get("reading")


def _could_not_read(payload: dict, message: str) -> None:
    with transaction() as conn:
        _forget_password(conn, payload)
        item = _pending(conn, payload["item_id"])
        if item and not _overtaken(payload, item):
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


def _reader_stopped(payload: dict) -> None:
    """The worker that was reading it died. The job is in the queue again, and the item says so instead of reading on in silence."""
    with transaction() as conn:
        conn.execute("""UPDATE item SET derived = derived || %s WHERE id = %s AND processing = 'PENDING' AND purged_at IS NULL""",
                     (Jsonb({"note": "The reader stopped before it had finished. It is being read again from the start."}), payload["item_id"]))


@jobs.handler("read_item", failed=_could_not_read, restarted=_reader_stopped)
def read_item(payload: dict) -> None:
    try:
        _read(payload)
    except (store.Away, sandbox.Unavailable):
        _waiting(payload)
        raise


def _read(payload: dict) -> None:
    with transaction() as conn:
        item = one(conn, "SELECT * FROM item WHERE id = %s AND processing = 'PENDING' AND purged_at IS NULL", (payload["item_id"],))
        if item is None or _overtaken(payload, item):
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
        more = {"image": {k: result[k] for k in ("width", "height", "format", "exif", "ocr_state")} | {k: result[k] for k in ("frames", "ground", "exif_fields") if k in result},
                "dhash": result["dhash"]}
        said = [f"It has {result['frames']:,} frames or pages. Only the first is shown here. The original holds them all."] if result.get("frames", 1) > 1 else []
        if result.get("exif_fields", 0) > len(result["exif"]):
            said.append(f"It has {result['exif_fields']:,} fields of metadata. The first {len(result['exif']):,} are shown.")
        more |= {"note": " ".join(said)} if said else {}
    else:
        text = result["text"]
        note = _OTHER_KIND.get(result.get("looks_like")) or ("" if text.strip() else "No text could be read from it. The file itself is kept.")
        if result.get("cut") is True:
            note = f"{note} {_CUT}".strip()
        more = {"format": result["kind"], "looks_like": result.get("looks_like")} | ({"note": note} if note else {})
    found = _digest(text)
    item = _pending(conn, item["id"])
    if item is None or _overtaken(payload, item):             # another run finished first, or it is to be read once more
        raise Rollback
    _forget_password(conn, payload)
    if item["kind"] == "DUMP":
        unread = _not_searched(result)
        derived = {"listing": sorted(result["listing"], key=lambda f: not f.get("matches"))[:MAX_LISTING], "lines": result["lines"],
                   "matched": result["matched"], "needles": result["needles"], "skipped": skipped + result["skipped"],
                   "truncated": result["truncated"] or len(result["listing"]) > MAX_LISTING, "note": unread or _dump_note(result)}
        conn.execute("UPDATE item SET processing = %s, derived = %s WHERE id = %s", ("FAILED" if unread else "DONE", Jsonb(derived), item["id"]))
        if unread:              # a search that read nothing is not a search that found nothing
            ledger.record(conn, ledger.SYSTEM, "ITEM_READ_FAILED", "item", item["id"], item["profile_id"], reason=unread)
            return
        made = _keep_matches(conn, item, matches)
    else:
        if item["kind"] == "CHAT":
            _keep_chat(conn, item["id"], result["messages"])
        elif display:
            conn.execute("UPDATE item SET display_blob_id = %s, dhash = %s WHERE id = %s",
                         (display["id"], int.from_bytes(bytes.fromhex(result["dhash"]), "big", signed=True), item["id"]))
        _keep_reading(conn, item, found, more)
        made = [(item, found)]
    ended = item["retention_until"] if item["kind"] in ("IMAGE", "CHAT") and item["state"] == "LINKED" else None
    if ended:               # it was linked as a dump, and is none
        conn.execute("UPDATE item SET retention_until = NULL WHERE id = %s", (item["id"],))
    ledger.record(conn, ledger.SYSTEM, "ITEM_READ", "item", item["id"], item["profile_id"], **({"clock_ended": ended} if ended else {}),
                  **({"matched": result["matched"], "lines": result["lines"], "new_items": len(matches)} if item["kind"] == "DUMP" else {}))
    for row, words in made:
        _join_copies(conn, ledger.SYSTEM, row, words)
    if item["kind"] == "IMAGE":              # after the ledger row as well, so that two arriving together find each other
        alerts.shared_branding(conn, item["id"])


#: Said of a file whose reader saw that it is something else (sandbox/text.py). Which it is, a person decides.
_OTHER_KIND = {"IMAGE": "This is a picture. Change its kind to Image to see it.",
               "CHAT": "This looks like a Telegram export. Change its kind to Chat to read who said what.",
               "DUMP": "This is an archive. Change its kind to Dump to search the files inside."}


def _keep_reading(conn: Conn, item: dict, found: Digest, derived: dict | None = None, imported: bool = False) -> None:
    """Text, identifiers, and the alerts about them."""
    conn.execute("UPDATE item SET text_body = %s, simhash = %s, text_key = %s, derived = %s, processing = 'DONE' WHERE id = %s",
                 (found.text, found.simhash, found.key, Jsonb(derived or {}), item["id"]))
    _keep_identifiers(conn, item, found.found, imported)


def _keep_identifiers(conn: Conn, item: dict, found: list, imported: bool = False) -> None:
    if not found:
        return
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO item_identifier (item_id, type, value, norm, strong) VALUES (%s, %s, %s, %s, %s)
                           ON CONFLICT DO NOTHING""", [(item["id"], f.type, f.value[:2000], f.norm, f.strong) for f in found])
    _tell_holders(conn, item, {(f.type, f.norm): f.value for f in found if f.strong}, imported)


def _tell_holders(conn: Conn, item: dict, strong: dict, imported: bool = False) -> None:
    """An alert for each of these identifiers, {(type, norm): value}, that another profile holds."""
    if not strong:
        return
    for r in all_rows(conn, """SELECT DISTINCT a.type, a.norm FROM unnest(%s::text[], %s::text[]) AS w(type, norm)
                                 JOIN account a ON a.type = w.type AND a.norm = w.norm JOIN profile p ON p.id = a.profile_id
                                WHERE a.strong AND a.profile_id <> %s AND p.merged_into_id IS NULL""",
                      ([t for t, _ in strong], [n for _, n in strong], item["profile_id"])):
        # Told only to owners cleared for the item: the value, and that it is there at all, come from it.
        alerts.shared_identifier(conn, item["profile_id"], r["type"], r["norm"],
                                 f"{views.type_label(r['type'])} {strong[r['type'], r['norm']][:24]}", classification=item["classification"],
                                 item_id=item["id"], imported=imported)


def _keep_chat(conn: Conn, item_id, messages: list[dict]) -> None:
    refs, speakers = {}, {}
    with conn.cursor() as cur, cur.copy(
            "COPY chat_message (item_id, seq, speaker, speaker_key, sent_at, body, clean, reply_to, forwarded_from) FROM STDIN") as copy:
        for m in messages:
            reply = refs.get(str(m["reply"])) if m["reply"] is not None else None
            copy.write_row((item_id, m["seq"], m["speaker"], m["key"], m["at"], m["body"], m["clean"], reply, m.get("forwarded_from")))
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
                                        WHERE a.profile_id = %(id)s AND a.held_by = 'ACTOR' AND (f.id IS NULL OR f.profile_id = %(id)s AND f.classification <= %(label)s::tlp)""",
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
    labels = {r["path"]: r["label"] for r in all_rows(conn, """SELECT derived->>'path' AS path, max(classification) AS label FROM item
                                                                WHERE parent_id = %s AND kind = 'DUMP_MATCH' GROUP BY 1""", (dump["id"],))}
    person = SimpleNamespace(id=dump["created_by"], name=dump["created_by_name"])
    for m in matches:
        found = m["found"]
        columns = {"profile_id": dump["profile_id"], "parent_id": dump["id"], "kind": "DUMP_MATCH", "title": _title(m["path"][-300:]),
                   "description": f"{len(m['lines'])} matching rows, for {', '.join(m['needles'])[:500]}", "blob_id": m["blob"]["id"],
                   "acquisition": "EXTRACTED", "captured_at": dump["captured_at"], "occurred_at": dump["occurred_at"],
                   "source_url": dump["source_url"], "provenance_class": dump["provenance_class"], "authority": dump["authority"],
                   # Somebody may have given what was found in this file before a stricter label.
                   "classification": access.strictest(dump["classification"], labels.get(m["path"], "CLEAR")),
                   "origin": "CORREL8_EXPORT" if m["ours"] else dump["origin"],
                   "origin_group": dump["origin_group"], "retention_until": clock, "text_body": found.text, "simhash": found.simhash,
                   "text_key": found.key, "derived": {"path": m["path"], "lines": m["lines"]}, "processing": "DONE"}
        row = _insert(conn, person, columns, m["blob"])
        _keep_identifiers(conn, row, found.found)
        made.append((row, found))
    return made


def _not_searched(result: dict) -> str | None:
    """Why a dump counts as not read: not one line of it was. None when something was searched."""
    files = result["listing"]
    if result["lines"] or not files or not all(f.get("note") for f in files):
        return None
    if all(f["note"] == "locked with a password" for f in files):
        return "Everything inside is locked with a password, so nothing was searched. Search again with the password. The file itself is kept."
    if any(f["note"].startswith("damaged archive") for f in files):
        return "The archive is damaged and could not be opened, so nothing in it was searched. The file itself is kept."
    reasons = ", ".join(sorted({f["note"] for f in files}))[:300]
    return f"Nothing inside could be read, so nothing was searched ({reasons}). The file itself is kept."


def _dump_note(result: dict) -> str:
    notes = []
    files = result["listing"]
    unread = sum(bool(f.get("note")) for f in files)
    locked = sum(f["note"] == "locked with a password" for f in files)
    if unread:
        notes.append(f"{unread} of {len(files)} files inside could not be read. The list below says why for each.")
    if locked:
        notes.append(f"{locked} files inside are locked. Search again with the password.")
    if not files:
        notes.append("There are no files in it.")
    elif not result["matched"]:
        notes.append("Nothing in what was read matched this profile." if unread else "Nothing in it matched this profile.")
    if result["truncated"]:
        notes.append("There were more matches than are kept. Search for something narrower.")
    return " ".join(notes)


def search_again(conn: Conn, user: User, item_id, password: str | None = None) -> dict:
    """A dump is searched again for what the profile knows by now. Any other file is read again only where reading it failed."""
    item = open_item(conn, user, item_id, write=True)
    dump = item["kind"] == "DUMP"
    _not_purged(item)
    if item["kind"] not in TASKS or not dump and item["processing"] == "DONE":        # one that waits and has no reader may be asked for again
        raise conflict("Only a dump is searched again. Other files are read once, in full.")
    if password and not dump:
        raise invalid("A password is only used to open a dump. Leave it out.")
    if item["state"] == "RULED_OUT":
        raise conflict(f"This {'dump' if dump else 'file'} was ruled out. Return it to possible first.")
    if item["processing"] == "PENDING" and _being_read(conn, item):
        raise conflict(f"It is being {'searched' if dump else 'read'} now. Wait until that is done.")
    if _evidence(conn, item)["deleted_at"]:
        raise conflict("The original was deleted when its time was up, so it cannot be searched again. Add the file again.")
    conn.execute("UPDATE item SET processing = 'PENDING', derived = derived - 'note' WHERE id = %s", (item["id"],))
    _queue(conn, user, item, password)
    ledger.record(conn, user, "DUMP_SEARCHED_AGAIN" if dump else "ITEM_READ_AGAIN", "item", item["id"], item["profile_id"])
    return _card(conn, user, item["id"])


def _being_read(conn: Conn, item: dict) -> bool:
    """Whether a job for the reading this item waits for is queued, or is running with a worker behind it for less than ten
    minutes. Past that, with no job at all, or with its worker gone, a person may ask for it again."""
    return value(conn, f"""SELECT 1 FROM job WHERE kind = 'read_item' AND payload->>'item_id' = %s AND payload->>'reading' = %s
                              AND (state = 'QUEUED' OR state = 'RUNNING' AND started_at > now() - interval '{jobs.LONG}') LIMIT 1""",
                 (str(item["id"]), item["derived"].get("reading") or "")) is not None and not _reader_gone(conn, item)


#: Said of a file whose reader died, until a worker takes the job again and says so itself.
READER_GONE = "The reader has stopped. The file is read again as soon as a worker runs. Tell an administrator if this stays."


def _reader_gone(conn: Conn, item: dict) -> bool:
    """Whether the job that reads this item is marked as running and no worker holds it: the lock a worker keeps on its job is
    free. Asked by the page that waits, so that "Reading..." does not stand there when nothing reads."""
    if item["processing"] != "PENDING":
        return False
    return bool(value(conn, f"""SELECT pg_try_advisory_xact_lock({jobs._HELD}) FROM job WHERE kind = 'read_item' AND state = 'RUNNING'
                                  AND payload->>'item_id' = %s AND payload->>'reading' = %s LIMIT 1""",
                      (str(item["id"]), item["derived"].get("reading") or "")))


_LOST_SOON = dt.timedelta(days=7)
#: An item `i` that something rests on, for the jobs that delete by themselves. `held` says the same to a person, by name.
_LIVE_VERSION = """v.purpose <> 'WORKING' AND coalesce((SELECT r.decision FROM review r WHERE r.version_id = v.id
                                                        ORDER BY r.created_at DESC, r.id LIMIT 1), '') <> 'RETURNED'"""
CITED = f"""(EXISTS (SELECT 1 FROM claim_item x JOIN claim c ON c.id = x.claim_id WHERE x.item_id = i.id AND c.withdrawn_at IS NULL)
    OR EXISTS (SELECT 1 FROM event_item x JOIN event e ON e.id = x.event_id WHERE x.item_id = i.id AND e.removed_at IS NULL)
    OR EXISTS (SELECT 1 FROM hypothesis_item x JOIN hypothesis h ON h.id = x.hypothesis_id WHERE x.item_id = i.id AND h.removed_at IS NULL)
    OR EXISTS (SELECT 1 FROM indicator_excerpt x JOIN indicator d ON d.id = x.indicator_id WHERE x.item_id = i.id AND d.removed_at IS NULL)
    OR EXISTS (SELECT 1 FROM report_holds h JOIN report r ON r.id = h.report_id WHERE h.object_id = i.id AND r.type <> 'WORKING')
    OR EXISTS (SELECT 1 FROM version_holds h JOIN profile_version v ON v.id = h.version_id WHERE h.object_id = i.id AND {_LIVE_VERSION}))"""
#: A name or a tie that was added from a share rests on the text that says who told us, and neither has a list of its texts. Ends with the item's id.
_ADDED_FROM = """EXISTS (SELECT 1 FROM share_receipt sr JOIN share_told st ON st.thread_id = sr.thread_id AND st.origin && sr.origin
                  WHERE (EXISTS (SELECT 1 FROM alias x WHERE x.id = st.object_id) OR EXISTS (SELECT 1 FROM relationship x WHERE x.id = st.object_id))
                    AND sr.item_id ="""
#: The same, and what else keeps an item: a payment, an identifier read from it, a group map under review, the profile's picture.
RESTED_ON = f"""({CITED}
    OR EXISTS (SELECT 1 FROM payment_item x JOIN payment y ON y.id = x.payment_id WHERE x.item_id = i.id AND y.removed_at IS NULL)
    OR EXISTS (SELECT 1 FROM account a WHERE a.item_id = i.id)
    OR EXISTS (SELECT 1 FROM forum_sighting s WHERE s.item_id = i.id AND s.removed_at IS NULL)
    OR EXISTS (SELECT 1 FROM forum_link s WHERE s.item_id = i.id AND s.removed_at IS NULL)
    OR {_ADDED_FROM} i.id)
    OR EXISTS (SELECT 1 FROM import_batch b WHERE b.item_id = i.id AND b.state = 'REVIEW')
    OR EXISTS (SELECT 1 FROM profile p WHERE p.avatar_item_id = i.id))"""
#: The original of an unsealed dump, or of what was linked as one, that is still there: what the clock may take.
_ON_THE_CLOCK = """(i.kind = 'DUMP' OR i.state = 'LINKED') AND i.sealed_blob_id IS NULL AND i.purged_at IS NULL AND i.processing <> 'PENDING'
                   AND b.deleted_at IS NULL"""


def _said_before(conn: Conn, kind: str, item_id, mark: str) -> bool:
    """Whether this was said about this item already, read or not: an alert that comes back every morning is soon not read."""
    return value(conn, "SELECT 1 FROM alert WHERE kind = %s AND item_id = %s AND right(dedupe, %s) = %s LIMIT 1",
                 (kind, item_id, len(mark), mark)) is not None


def _warn_of_the_clock(conn: Conn) -> None:
    """A week before an original goes, its owner and the administrators hear of it, and the item keeps the time that was said.
    What a claim, an event, an explanation, a version or a report rests on is not going: they are told that instead, once."""
    for r in all_rows(conn, f"""SELECT i.id, i.profile_id, i.retention_until, i.retention_warned_at, {RESTED_ON} AS held
                                 FROM item i JOIN blob b ON b.id = i.blob_id
                                WHERE {_ON_THE_CLOCK} AND i.retention_until <= now() + %s ORDER BY i.retention_until, i.id
                                  FOR NO KEY UPDATE OF i SKIP LOCKED""", (_LOST_SOON,)):
        day = f"{r['retention_until']:%Y-%m-%d}"
        if r["held"]:
            if not _said_before(conn, "RETENTION_HELD", r["id"], f":kept:{day}"):
                alerts.tell_owner(conn, r["profile_id"], "RETENTION_HELD", f"The original of a dump reached its date ({day}) and is kept, because "
                                  "a claim, an event, an explanation or a report rests on it. Seal it, or take it off what rests on it.",
                                  f"{r['id']}:kept:{day}", item_id=r["id"])
                alerts.tell_admins(conn, "RETENTION_HELD", f"The original of dump {r['id']} reached its date ({day}) and is kept, because "
                                   "something rests on it. Its owner was told.", r["profile_id"])
        elif r["retention_warned_at"] is None:
            alerts.tell_owner(conn, r["profile_id"], "RETENTION_DUE", f"The original of a dump is deleted after {day}, and not before "
                              f"{dt.datetime.now(dt.UTC) + _LOST_SOON:%Y-%m-%d}. What matched, the listing and the hash stay. Open Evidence to keep "
                              "the original longer, or seal it.", f"{r['id']}:{day}", item_id=r["id"])
            alerts.tell_admins(conn, "RETENTION_DUE", f"The original of dump {r['id']} is deleted after {day}. Its owner was told. What matched, "
                               "the listing and the hash stay.", r["profile_id"])
            conn.execute("UPDATE item SET retention_warned_at = now() WHERE id = %s", (r["id"],))


def drop_dump_originals(limit: int = 200) -> int:
    """For the daily job. An unsealed dump's original goes when its time is up, whatever the dump's state, and so does that of
    a file that was linked as a dump and is called something else now: what matched, the listing and the hash stay. It never
    goes unless its owner and the administrators were warned at least a week before, so a worker that was away for a month
    deletes nothing on its first day back, and it never goes while anything rests on it. `set_retention` is how somebody keeps
    one longer. Each is put on record in its own transaction, and then the bytes of everything on record as deleted go."""
    with transaction() as conn:
        _warn_of_the_clock(conn)
        due = [r["id"] for r in all_rows(conn, f"""
            SELECT i.id FROM item i JOIN blob b ON b.id = i.blob_id
             WHERE {_ON_THE_CLOCK} AND i.retention_until <= now() AND i.retention_warned_at <= now() - %s AND NOT {RESTED_ON}
             ORDER BY i.retention_until LIMIT %s""", (_LOST_SOON, limit))]
    done = 0
    for item_id in due:
        with transaction() as conn:
            conn.execute("SELECT 1 FROM profile WHERE id = (SELECT profile_id FROM item WHERE id = %s) FOR NO KEY UPDATE", (item_id,))
            item = one(conn, f"""SELECT i.* FROM item i JOIN blob b ON b.id = i.blob_id
                                  WHERE i.id = %s AND {_ON_THE_CLOCK} AND i.retention_until <= now() AND i.retention_warned_at <= now() - %s
                                    AND NOT {RESTED_ON} FOR NO KEY UPDATE OF i""", (item_id, _LOST_SOON))
            if item is None:
                continue
            store.delete(conn, {"id": item["blob_id"]})
            conn.execute("UPDATE item SET retention_until = NULL WHERE id = %s AND state = 'LINKED'", (item_id,))     # its clock has run
            ledger.record(conn, ledger.SYSTEM, "DUMP_ORIGINAL_DELETED", "item", item_id, item["profile_id"],
                          warned=item["retention_warned_at"].isoformat(), due=item["retention_until"].isoformat())
            claims.supersede(conn, ledger.SYSTEM, item_ids=[item_id], why="the original of a dump was deleted when its time was up")
            done += 1
    store.remove_deleted()
    return done


# -- judging ---------------------------------------------------------------------------------------------------

def _dump_clock(conn: Conn, since: dt.datetime) -> dt.datetime:
    """When the original goes of a file linked before it was called a dump: as if it had been one all along, with a week's notice."""
    return max(_on_the_clock(conn) - (dt.datetime.now(dt.UTC) - since), dt.datetime.now(dt.UTC) + _LOST_SOON)


def _was_dump(conn: Conn, item: dict) -> bool:
    return value(conn, "SELECT 1 FROM ledger WHERE object_id = %s AND action = 'ITEM_CHANGED' AND detail->'was'->>'kind' = 'DUMP' LIMIT 1",
                 (item["id"],)) is not None


def _still_dump(conn: Conn, item: dict) -> bool:
    """A dump, or one under another name: it was added as one, and is an archive or has not been read as anything else yet."""
    return item["kind"] == "DUMP" or item["kind"] in TASKS and (
        item["processing"] != "DONE" or item["derived"].get("looks_like") == "DUMP") and _was_dump(conn, item)


def _may_hold_others(conn: Conn, item: dict) -> bool:
    """Whether the file may be a collection of other people's data. One that nobody could read yet may be anything."""
    return item["kind"] in TASKS and (item["kind"] == "DUMP" or item["processing"] != "DONE" or item["kind"] == "FILE" and (
        item["derived"].get("looks_like") == "DUMP" or _was_dump(conn, item)))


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
    if state == "SEALED":
        until = None
    elif state != "LINKED" or _still_dump(conn, item):
        until = item["retention_until"] or _on_the_clock(conn)
    else:                                   # accepting it once more does not change how long it is kept
        until = item["retention_until"] if was == "LINKED" else None
    conn.execute("UPDATE item SET state = %s, relevance = %s, relevance_reason = %s, retention_until = %s WHERE id = %s",
                 (state, relevance if asked == "LINKED" else None, reason.strip(), until, item["id"]))
    ledger.record(conn, user, _MOVES[asked], "item", item["id"], item["profile_id"], was=was, reason=reason.strip(), relevance=relevance)
    dropped = _judged(conn, user, item["id"], was, state)
    access.touched(conn, item["profile_id"])
    return {"item": _card(conn, user, item["id"]), "lowered": _labels(conn, user, dropped)}


def _labels(conn: Conn, user: User, claim_ids: list) -> list[str]:
    """What those of these claims that this person may read are called."""
    return [r["label"] for r in all_rows(conn, f"""SELECT c.label FROM claim c JOIN profile p ON p.id = c.profile_id
                                                    WHERE c.id = ANY(%(ids)s) AND {claims.READABLE} AND {access.VISIBLE} ORDER BY c.label""",
                                         claims.readable_params(user, ids=claim_ids))]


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
    return _end_saved(conn, actor, _comparisons_of(conn, item_id, who), why, because)


def end_parted(conn: Conn, actor, item_ids, why: str) -> list:
    """The same for those that read one of these for an actor whose words it no longer holds."""
    from correl8 import style
    return _end_saved(conn, actor, style.parted(conn, item_ids), why, "Words it read are no longer taken for this actor's. Run the comparison again.")


def _end_saved(conn: Conn, actor, saved: list[dict], why: str, because: str) -> list:
    dropped = []
    for made in saved:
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
    others = _may_hold_others(conn, item)
    if others and not accept_third_party_data:
        raise Refused(409, "Sealing a dump locks everything in it, other people's data included, and nobody can undo that before the lock "
                      "ends. Seal the matches instead, or confirm that you accept this." if item["kind"] == "DUMP" else
                      "This file is or may be an archive. Sealing locks everything in it, other people's data included, and nobody can undo "
                      "that before the lock ends. " + ("It has not been read yet: wait until it is" if item["processing"] != "DONE" else
                      "Change its kind to Dump and seal the matches instead") + ", or confirm that you accept this.", code="third_party_data")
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
    if store.get(conn, item["blob_id"])["deleted_at"]:
        raise conflict("The original was deleted when its time was up, so there is nothing left to seal. What matched is kept: seal the matches.")
    copy = store.seal(conn, store.get(conn, item["blob_id"]), until=until, actor_id=user.id)
    conn.execute("""UPDATE item SET state = 'SEALED', sealed_blob_id = %s, sealed_at = now(), sealed_by = %s, relevance = %s,
                           relevance_reason = %s, retention_until = NULL WHERE id = %s""", (copy["id"], user.id, relevance, reason, item["id"]))
    ledger.record(conn, user, "ITEM_SEALED", "item", item["id"], item["profile_id"], sha256=bytes(copy["sha256"]).hex(),
                  until=until.isoformat(), **({"accepted_third_party_data": True} if others else {}))
    _judged(conn, user, item["id"], item["state"], "SEALED")
    access.touched(conn, item["profile_id"])
    return _card(conn, user, item["id"])


def seal_cited(user: User, version_id, limit: int = 40) -> dict:
    """{sealed, left: [{id, title, why}], remaining}. Seal what a version cites and is only linked, in one step, so that what a
    report rests on cannot be deleted or lost to a clock. Each item is sealed in a transaction of its own, as if its owner had
    pressed Seal on each: one that cannot be sealed is said and does not stop the others. A dump keeps its own confirmation,
    because sealing it locks other people's data. At most `limit` in one call; `remaining` says how many are left for the next."""
    from correl8 import versions
    access.need_writer(user)
    with transaction() as conn:
        v = versions.open_version(conn, user, version_id)
        if v["state"] not in ("IN_REVIEW", "COMPLETE"):
            raise conflict("Only a version that is in review or complete has its evidence sealed this way.")
        cited = [e["id"] for e in versions.content_of(conn, v)["exhibits"]]
        rows = all_rows(conn, """SELECT id, title FROM item WHERE id = ANY(%s::uuid[]) AND profile_id = %s AND state = 'LINKED' AND purged_at IS NULL
                                    AND classification <= %s::tlp ORDER BY captured_at, id""", (cited, v["profile_id"], user.clearance))
    sealed, left = 0, []
    for r in rows[:limit]:
        try:
            with transaction() as conn:
                seal(conn, user, r["id"])
            sealed += 1
        except crypto.Tampered:
            with transaction() as conn:
                broken(conn, user, r["id"])
            left.append({"id": r["id"], "title": r["title"], "why": "The stored file no longer matches the hash taken when it arrived."})
        except (Refused, store.Away) as exc:
            left.append({"id": r["id"], "title": r["title"], "why": getattr(exc, "message", None) or str(exc)})
    return {"sealed": sealed, "left": left, "remaining": max(0, len(rows) - limit)}


#: What sending null empties. Of anything else, null says nothing.
_EMPTIED = ("occurred_at", "branding", "provenance_class", "authority", "source_url", "occurred_offset")


def edit(conn: Conn, user: User, item_id, fields: dict) -> dict:
    """`fields` holds only what was sent. A new `kind` has the file read again."""
    reaches = any(fields.get(k) for k in ("classification", "kind", "source_url")) or fields.get("written_by_subject") is False
    item = _open_to_judge(conn, user, item_id) if reaches else open_item(conn, user, item_id, write=True)
    if set(fields) - {"pinned"}:
        _not_purged(item)
        if item["sealed_blob_id"] and set(fields) - {"pinned", "branding", "exhibit_ref"}:
            raise conflict("Sealed evidence cannot be changed. It can still be pinned, a picture can be given a branding kind, and an exhibit "
                           "reference can be set.")
    fields = {k: v for k, v in fields.items() if k in _EMPTIED or v is not None}
    if "occurred_at" in fields or "occurred_offset" in fields:          # a new date without a time of day loses the offset of the old one
        when = fields.get("occurred_at", item["occurred_at"])
        fields["occurred_offset"] = _with_time(when, fields.get("occurred_offset")).get("occurred_offset") if when else None
    kind = fields.get("kind", item["kind"])
    if kind != item["kind"]:
        _need_rereadable(conn, user, item)
        if kind != "IMAGE":
            fields.setdefault("branding", None)
    _only_pictures(kind, fields.get("branding"))
    _origin_fields(item, kind, fields)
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
    cleared = _clear_reading(conn, item, kind) if "kind" in changed else {"columns": {}, "matches": []}
    columns = changed | cleared["columns"]
    conn.execute(f"UPDATE item SET {', '.join(f'{k} = %({k})s' for k in columns)} WHERE id = %(id)s", columns | {"id": item["id"]})
    if "classification" in changed:
        _label_what_rests_on(conn, item["id"], label)
    if "kind" in changed:
        _queue(conn, user, item | changed, None)
        if cleared["files"]:
            jobs.enqueue(conn, "remove_files", {}, user=user)
    told = changed | {k: v for k, v in columns.items() if k == "retention_until" and v != item[k]}
    ledger.record(conn, user, "ITEM_CHANGED", "item", item["id"], item["profile_id"], fields=sorted(changed),
                  was=_told(item, told), now=_told(told, told),
                  then={"classification": access.strictest(item["classification"], changed.get("classification") or "CLEAR"), "closed": False}, **({"avatar_cleared": True} if cleared.get("avatar") else {}))
    for m in cleared["matches"]:
        ledger.record(conn, user, "ITEM_PURGED", "item", m["id"], m["profile_id"], reason="The dump it was taken from is read as something else now.")
    if "kind" in changed:
        _end_comparisons(conn, user, item["id"], "a text it read is being read again",
                         because="A text it compared is being read again. Run the comparison again.")
        claims.supersede(conn, user, item_ids=[item["id"], *(m["id"] for m in cleared["matches"])], why="a source is being read again")
    if changed.get("written_by_subject") is False:
        end_parted(conn, user, [item["id"]], "a text it read is no longer taken for this actor's")
    if changed.get("source_url"):
        _join_page(conn, user, item["id"])
    if "classification" in changed and access.strictest(label, item["classification"]) == label:
        claims.supersede(conn, user, item_ids=[item["id"], *(r["id"] for r in all_rows(
            conn, "SELECT id FROM item WHERE parent_id = %s", (item["id"],)))], why="a source was given a stricter label")
    if changed.get("branding") and not item["branding"] and "kind" not in changed:        # not each time it is called something else
        alerts.shared_branding(conn, item["id"])
    if set(changed) - {"pinned"}:
        access.touched(conn, item["profile_id"])
    return _card(conn, user, item["id"])


def _origin_fields(item: dict, kind: str, fields: dict) -> None:
    """How an item was come by, put right. Checked as it would be for a new one."""
    asked = {"kind", "provenance_class", "authority", "source_url"} & set(fields)
    if asked and item["kind"] == "ANALYSIS":
        raise invalid("Correl8 made this itself, so it has no origin to change.")
    if "authority" in fields:
        fields["authority"] = (fields["authority"] or "").strip() or None
    if "source_url" in fields:
        fields["source_url"] = _link(fields["source_url"]) if fields["source_url"] else None
        if fields["source_url"] != item["source_url"] and (item["kind"] == "LINK" or item["acquisition"] == "LINK_CAPTURE"):
            raise conflict("The address is part of what was recorded here. Add the right address as another link.")
    if asked - {"source_url"}:
        _provenance(kind, *(fields.get(k, item[k]) for k in ("provenance_class", "authority")))


# -- reading it as something else -----------------------------------------------------------------------------

def _need_rereadable(conn: Conn, user: User, item: dict) -> None:
    """Whether the file may be given another kind: what the old reading made goes, so nothing may rest on it."""
    if item["kind"] not in TASKS:
        raise invalid("Only an uploaded file is read by its kind. This one has no other way to be read.")
    if item["state"] == "RULED_OUT":
        raise conflict("This file was ruled out. Return it to possible first.")
    if _evidence(conn, item)["deleted_at"]:
        raise conflict("The original was deleted under its retention rule, so it cannot be read again. Add the file again.")
    said = {"claim": "The claim “{}” uses it. Remove it there first.",
            "indicator": "The behaviour indicator “{}” quotes it. Remove the indicator first.",
            "event": "The event “{}” uses it. Take it off the event first.",
            "hypothesis": "It was weighed for the hypothesis “{}”. Take that answer back first.",
            "payment": "A payment of {} rests on it. Take it off the payment first.",
            "forum": "What {} showed was seen in it. Take that sighting back first.",
            "speaker": "Somebody has said who “{}” is, or set those words aside. Take that back first.",
            "match": "The match “{}” was judged. Return it to possible first.",
            "cited": "A version or a report cites the match “{}”, so it is kept, and the file is read as the dump it was.",
            "account": "The identifier “{}” was read from a match in it. Remove the identifier first.",
            "import": "The group map read from it is still under review. Apply or discard it first."}
    rests = all_rows(conn, f"""WITH t AS (SELECT * FROM item WHERE %(item)s IN (id, parent_id))
        SELECT 'claim' AS what, c.label AS name, t.classification <= %(clearance)s::tlp AND {claims.READABLE} AS seen
          FROM t JOIN claim_item ci ON ci.item_id = t.id JOIN claim c ON c.id = ci.claim_id WHERE c.withdrawn_at IS NULL
        UNION {_QUOTED}
        UNION SELECT 'event', e.title, t.classification <= %(clearance)s::tlp AND {events.VISIBLE}
          FROM t JOIN event_item ei ON ei.item_id = t.id JOIN event e ON e.id = ei.event_id WHERE e.removed_at IS NULL
        UNION SELECT 'hypothesis', h.statement, t.classification <= %(clearance)s::tlp AND (NOT h.names_person OR 'IDENTITY' = ANY(%(sections)s))
          FROM t JOIN hypothesis_item x ON x.item_id = t.id JOIN hypothesis h ON h.id = x.hypothesis_id WHERE h.removed_at IS NULL
        UNION SELECT 'payment', coalesce(x.amount::text || ' ' || x.asset, 'an amount not known'), x.classification <= %(clearance)s::tlp
          FROM t JOIN payment_item pi ON pi.item_id = t.id JOIN payment x ON x.id = pi.payment_id WHERE x.removed_at IS NULL
        UNION SELECT 'forum', a.forum, s.classification <= %(clearance)s::tlp
          FROM t JOIN forum_sighting s ON s.item_id = t.id JOIN forum_account a ON a.id = s.account_id WHERE s.removed_at IS NULL
        UNION SELECT 'forum', a.forum, t.classification <= %(clearance)s::tlp
          FROM t JOIN forum_link s ON s.item_id = t.id JOIN forum_account a ON a.id = s.account_id WHERE s.removed_at IS NULL
        UNION SELECT 'speaker', s.speaker, s.profile_id IS NULL OR EXISTS (SELECT 1 FROM profile p WHERE p.id = s.profile_id AND {access.VISIBLE})
          FROM chat_speaker s WHERE s.item_id = %(item)s AND (s.profile_id IS NOT NULL OR s.incidental)
        UNION SELECT 'account', a.value, t.classification <= %(clearance)s::tlp AND {access.VISIBLE}
          FROM t JOIN account a ON a.item_id = t.id JOIN profile p ON p.id = a.profile_id WHERE t.id <> %(item)s
        UNION SELECT 'match', t.title, t.classification <= %(clearance)s::tlp
          FROM t WHERE t.id <> %(item)s AND (t.state <> 'POSSIBLE' OR t.classification > %(clearance)s::tlp) AND t.purged_at IS NULL
        UNION SELECT 'cited', i.title, i.classification <= %(clearance)s::tlp
          FROM item i WHERE i.parent_id = %(item)s AND i.state = 'POSSIBLE' AND i.purged_at IS NULL AND {CITED}
        UNION {_UNDER_REVIEW}
        ORDER BY what, name""", claims.readable_params(user, item=item["id"]))
    _refuse_while(rests, said, "The kind stays as it is, because something rests on how the file was read.")


#: The behaviour indicators that quote one of the items `t`.
_QUOTED = f"""SELECT 'indicator' AS what, d.statement AS name, t.classification <= %(clearance)s::tlp AND {claims.READABLE} AS seen
          FROM t JOIN indicator_excerpt x ON x.item_id = t.id JOIN indicator d ON d.id = x.indicator_id JOIN claim c ON c.id = d.claim_id
         WHERE d.removed_at IS NULL"""
#: The group maps read from one of them that somebody is still deciding on.
_UNDER_REVIEW = """SELECT 'import', '', t.classification <= %(clearance)s::tlp FROM t JOIN import_batch b ON b.item_id = t.id WHERE b.state = 'REVIEW'"""


def _refuse_while(rests: list[dict], said: dict, message: str) -> None:
    """Refuse while there are `rests`, {what, name, seen}, and name those the reader may open."""
    if rests:
        reasons = [said[r["what"]].format(r["name"][:120]) for r in rests if r["seen"]][:20]
        if not all(r["seen"] for r in rests):
            reasons.append("Something you cannot open also rests on it. Ask somebody cleared for it to do this.")
        raise conflict(message, reasons)


def _clear_reading(conn: Conn, item: dict, kind: str) -> dict:
    """Take away what the last reading made, matches nobody judged included. Gives the columns to set on the item itself, the
    matches that went, whether there are files to remove, and whether it was the profile's picture."""
    matches = all_rows(conn, f"{views.ITEM} WHERE i.parent_id = %s AND i.purged_at IS NULL ORDER BY i.id FOR NO KEY UPDATE OF i", (item["id"],))
    files = [{"id": i} for m in matches for i in (m["blob_id"], m["display_blob_id"]) if i] + [{"id": i} for i in (item["display_blob_id"],) if i]
    for m in matches:
        # Without its lines, so that the same rows are found again if it turns out a dump after all, and then get its label.
        _empty(conn, m["id"], {"path": m["derived"].get("path")})
    _forget_reading(conn, item["id"])
    for blob in files:
        store.delete(conn, blob)
    # A reading that is still queued is dropped when its turn comes, and its password is not needed any more.
    conn.execute("UPDATE job SET payload = payload - 'secret' - 'kek' WHERE kind = 'read_item' AND payload->>'item_id' = %s", (str(item["id"]),))
    avatar = value(conn, "UPDATE profile SET avatar_item_id = NULL WHERE avatar_item_id = %s RETURNING 1", (item["id"],))
    clock = {"retention_until": item["retention_until"] or _dump_clock(conn, item["created_at"])} if kind == "DUMP" else {}
    return {"matches": matches, "files": bool(files), "avatar": avatar is not None,
            "columns": clock | {"processing": "PENDING", "text_body": "", "simhash": None, "text_key": None, "dhash": None, "display_blob_id": None,
                                "derived": Jsonb({})}}


def _forget_reading(conn: Conn, item_id) -> None:
    for table in ("chat_message", "chat_speaker", "item_identifier"):
        conn.execute(f"DELETE FROM {table} WHERE item_id = %s", (item_id,))


def _empty(conn: Conn, item_id, kept: dict) -> None:
    """Everything read from an item goes, but for `kept`. Title, hash and history stay."""
    _forget_reading(conn, item_id)
    conn.execute("""UPDATE item SET purged_at = now(), text_body = '', description = '', simhash = NULL, text_key = NULL, dhash = NULL, derived = %s,
                           pinned = false WHERE id = %s""", (Jsonb(kept), item_id))


# -- to another profile ---------------------------------------------------------------------------------------

def move(conn: Conn, user: User, item_id, profile_id, reason: str) -> dict:
    """{item, lowered, identifiers_removed}. An item and its matches go to the profile they belong to. Whether they concern that
    actor has not been judged, so they arrive as possibles, and what rested on them where they were loses them, as that profile
    loses the identifiers it had from them. Sealed evidence stays."""
    from correl8 import profiles
    item = open_item(conn, user, item_id)
    access.need_writer(user)
    to = access.open_profile(conn, user, profile_id)
    if to["id"] == item["profile_id"]:
        raise invalid("It is on that profile already. Choose another one.")
    if not reason.strip():
        raise invalid("Say in a sentence why it belongs there.")
    ids = [r["id"] for r in all_rows(conn, "SELECT id FROM item WHERE %(i)s IN (id, parent_id)", {"i": item["id"]})]
    read_by = all_rows(conn, """SELECT s.item_id FROM style_saved s JOIN style_comparison c ON c.id = s.comparison_id
                                 WHERE c.inputs ?| %s::text[]""", ([str(i) for i in ids],))
    named = all_rows(conn, "SELECT id FROM claim WHERE profile_id = %s AND section = 'IDENTITY' AND withdrawn_at IS NULL", (item["profile_id"],))
    claims.lock_reach(conn, claim_ids=[r["id"] for r in named], item_ids=[*ids, *(r["item_id"] for r in read_by)], profile_ids=[to["id"]])
    item = open_item(conn, user, item_id, write=True)
    home, to = (access.open_profile(conn, user, i, write=True) for i in (item["profile_id"], to["id"]))
    moving = all_rows(conn, f"{views.ITEM} WHERE %(i)s IN (i.id, i.parent_id) ORDER BY i.id FOR NO KEY UPDATE OF i", {"i": item["id"]})
    _need_movable(conn, user, item)
    if profiles.opens_wider(conn, to, home):
        raise conflict(f"{home['display_name']} is restricted, and {to['display_name']} is open to more people. Restrict {to['display_name']} to "
                       "the same people first, or add the file there yourself if its readers may see it.")
    _refuse_copy(conn, user, to["id"], store.get(conn, item["blob_id"])["sha256"], to["display_name"])

    ids, live = [m["id"] for m in moving], [m for m in moving if not m["purged_at"]]
    conn.execute("""UPDATE item SET profile_id = %(to)s, classification = greatest(classification, %(label)s::tlp), written_by_subject = false
                     WHERE id = ANY(%(ids)s)""", {"to": to["id"], "label": access.strictest(to["classification"], home["classification"]), "ids": ids})
    conn.execute("""UPDATE item SET state = 'POSSIBLE', relevance = NULL, relevance_reason = '', retention_warned_at = NULL, retention_until = coalesce(retention_until, %s)
                     WHERE id = ANY(%s)""", (_on_the_clock(conn), [m["id"] for m in live]))
    conn.execute("UPDATE import_batch SET profile_id = %s WHERE item_id = ANY(%s)", (to["id"], ids))
    avatar = value(conn, "UPDATE profile SET avatar_item_id = NULL WHERE id = %s AND avatar_item_id = ANY(%s) RETURNING 1", (home["id"], ids))
    gone = all_rows(conn, """DELETE FROM account a USING item i WHERE i.id = a.item_id AND a.profile_id = %s AND a.item_id = ANY(%s)
                             RETURNING a.id, a.type, a.value, a.strong, a.item_id, i.classification""", (home["id"], ids))
    now = {r["id"]: r for r in all_rows(conn, "SELECT * FROM item WHERE id = ANY(%s)", (ids,))}
    for m in moving:
        new = now[m["id"]]
        changed = [k for k in ("state", "classification", "written_by_subject", "relevance", "retention_until") if new[k] != m[k]]
        about = {"was": {k: m[k] for k in changed}, "now": {k: new[k] for k in changed}, "reason": reason.strip()}
        ledger.record(conn, user, "ITEM_MOVED", "item", m["id"], home["id"], new_profile=str(to["id"]), **about,
                      **({"avatar_cleared": True} if avatar and m["id"] == item["id"] else {}))
        ledger.record(conn, user, "ITEM_MOVED", "item", m["id"], to["id"], source_profile=str(home["id"]), **about)
    why, dropped = "a source was moved to another profile", []
    for m in live:
        if m["state"] in ACCEPTED:
            dropped += claims.item_changed(conn, user, m["id"], why, accepted=False)
            events.recheck(conn, user, [m["id"]])
            dropped += _end_comparisons(conn, user, m["id"], why)
    _take_off_claims(conn, user, ids, why)
    payments.let_go(conn, user, ids, why)
    forums.let_go(conn, user, ids, why)
    for a in gone:
        ledger.record(conn, user, "ACCOUNT_REMOVED", "account", a["id"], home["id"], type=a["type"], value=a["value"], item=str(a["item_id"]), reason=why)
    if any(a["strong"] for a in gone):
        dropped += claims.recheck_profile(conn, user, home["id"], "a strong identifier was removed", "IDENTITY")
    for m in moving:
        if now[m["id"]]["classification"] != m["classification"]:
            _label_what_rests_on(conn, m["id"], now[m["id"]]["classification"])
    profiles._drop_stances(conn, user, [home["id"]])
    claims.supersede(conn, user, item_ids=ids, why=why)
    for m in all_rows(conn, "SELECT id, profile_id, classification, branding FROM item WHERE id = ANY(%s) ORDER BY id", ([m["id"] for m in live],)):
        _tell_holders(conn, m, {(r["type"], r["norm"]): r["value"] for r in all_rows(
            conn, "SELECT type, norm, value FROM item_identifier WHERE item_id = %s AND strong", (m["id"],))})
        if m["branding"]:
            alerts.shared_branding(conn, m["id"])
    for p in (home, to):
        access.touched(conn, p["id"])
    return {"item": _card(conn, user, item["id"]), "lowered": _labels(conn, user, list(dict.fromkeys(dropped))),
            "identifiers_removed": sorted(a["value"] for a in gone if TLP.index(a["classification"]) <= TLP.index(user.clearance))}


def _need_movable(conn: Conn, user: User, item: dict) -> None:
    _not_purged(item)
    if item["parent_id"]:
        raise conflict("A dump match moves with its dump. Move the dump instead.")
    if item["kind"] == "ANALYSIS":
        raise conflict("Correl8 made this from the material of this profile, so it stays here.")
    if item["sealed_blob_id"]:
        raise conflict("Sealed evidence cannot be moved. Rule it out here if it does not concern this actor, then add the file to the other profile.")
    if item["processing"] == "PENDING":
        raise conflict("It is being read now. Try again in a minute.")
    _refuse_while(all_rows(conn, f"""WITH t AS (SELECT * FROM item WHERE %(item)s IN (id, parent_id))
        {_QUOTED}
        UNION SELECT 'match', t.title, t.classification <= %(clearance)s::tlp FROM t WHERE t.sealed_blob_id IS NOT NULL AND t.purged_at IS NULL
        UNION {_UNDER_REVIEW}
        ORDER BY what, name""", claims.readable_params(user, item=item["id"])),
        {"indicator": "The behaviour indicator “{}” quotes it. Remove the indicator first.",
         "match": "The match “{}” was sealed, and sealed evidence cannot be moved.",
         "import": "The group map read from it is still under review. Apply or discard it first."},
        "Nothing was moved, because something holds it on this profile.")


def _take_off_claims(conn: Conn, user: User, item_ids: list, why: str) -> None:
    """A claim rests on the material of its own profile, so what has left is no longer under it, accepted or not."""
    for r in all_rows(conn, """DELETE FROM claim_item ci USING claim c WHERE c.id = ci.claim_id AND ci.item_id = ANY(%s) AND c.withdrawn_at IS NULL
                                RETURNING ci.claim_id, ci.item_id, ci.role, c.profile_id""", (item_ids,)):
        claims._clear_review(conn, r["claim_id"])
        ledger.record(conn, user, "CLAIM_ITEM_REMOVED", "claim", r["claim_id"], r["profile_id"], item=str(r["item_id"]), reason=why)


def _told(values: dict, keys) -> dict:
    """What the ledger keeps of a change. A description goes when the item is purged, so only its hash is kept for good."""
    return {k: hashlib.sha256(values[k].encode("utf-8", "replace")).hexdigest() if k == "description" else values[k] for k in sorted(keys)}


def _label_what_rests_on(conn: Conn, item_id, label: str) -> None:
    """What was taken from an item, and what is said on the strength of it, is at least as secret."""
    for sql in ("UPDATE item SET classification = %(l)s::tlp WHERE parent_id = %(id)s AND classification < %(l)s::tlp",
                """UPDATE claim SET classification = %(l)s::tlp WHERE classification < %(l)s::tlp AND id IN (
                          SELECT ci.claim_id FROM claim_item ci JOIN item i ON i.id = ci.item_id WHERE %(id)s IN (i.id, i.parent_id))""",
                """UPDATE event SET classification = %(l)s::tlp WHERE classification < %(l)s::tlp AND id IN (
                          SELECT ei.event_id FROM event_item ei JOIN item i ON i.id = ei.item_id WHERE %(id)s IN (i.id, i.parent_id))""",
                """UPDATE payment SET classification = %(l)s::tlp WHERE classification < %(l)s::tlp AND id IN (
                          SELECT pi.payment_id FROM payment_item pi JOIN item i ON i.id = pi.item_id WHERE %(id)s IN (i.id, i.parent_id))""",
                """UPDATE forum_sighting SET classification = %(l)s::tlp WHERE classification < %(l)s::tlp AND item_id IN (
                          SELECT i.id FROM item i WHERE %(id)s IN (i.id, i.parent_id))""",
                """UPDATE relationship SET classification = %(l)s::tlp WHERE classification < %(l)s::tlp AND import_id IN (
                          SELECT b.id FROM import_batch b JOIN item i ON i.id = b.item_id WHERE %(id)s IN (i.id, i.parent_id))"""):
        conn.execute(sql, {"l": label, "id": item_id})


# -- letting go ------------------------------------------------------------------------------------------------

def set_retention(conn: Conn, user: User, item_id, until: dt.datetime, reason: str) -> dict:
    item = open_item(conn, user, item_id, write=True)
    _not_purged(item)
    until = _utc(until)
    if item["state"] == "SEALED" or item["state"] == "LINKED" and item["kind"] != "DUMP" and not item["retention_until"]:
        raise conflict("Only possibles, ruled-out items and the originals of dumps are on a clock. Linked and sealed evidence is kept.")
    if store.get(conn, item["blob_id"])["deleted_at"]:
        raise conflict("The original was deleted when its time was up, so there is no file left to keep longer. What matched stays as it is.")
    if not reason.strip():
        raise invalid("Say why it is kept until then.")
    if not dt.timedelta(0) < until - dt.datetime.now(dt.UTC) <= dt.timedelta(days=3650):
        raise invalid("Choose a day in the future, at most ten years away.")
    # A new date is a new clock: whoever is warned is warned about this one.
    conn.execute("UPDATE item SET retention_until = %s, retention_reason = %s, retention_warned_at = NULL WHERE id = %s",
                 (until, reason.strip(), item["id"]))
    ledger.record(conn, user, "ITEM_RETENTION_SET", "item", item["id"], item["profile_id"], until=until.isoformat(), reason=reason.strip())
    return _card(conn, user, item["id"])


@contextmanager
def _trash_seen(conn: Conn):
    """Inside, this transaction sees what is in the trash. Everywhere else the database leaves it out (migration 0022)."""
    was = value(conn, "SELECT coalesce(current_setting('correl8.trash', true), '')")
    conn.execute("SELECT set_config('correl8.trash', 'on', true)")
    try:
        yield
    except BaseException:
        if conn.info.transaction_status != TransactionStatus.INERROR:       # a failed transaction ends, and the setting with it
            conn.execute("SELECT set_config('correl8.trash', %s, true)", (was,))
        raise
    else:
        conn.execute("SELECT set_config('correl8.trash', %s, true)", (was,))


def may_purge_now(user: User) -> bool:
    """Who may destroy what is in the trash before its 30 days are over: the master administrator. The one place that decides it."""
    return user.master


def trash_days(conn: Conn) -> int:
    return policy.current(conn)["content"]["retention"].get("trash_days", policy.TRASH_DAYS)


_HELD_BY = {"taken": "“{}” was taken from it and is evidence here. Return that to possible first.", "report": "{} cites it.",
            "version": "Version {} of this profile cites it.",
            "claim": "The claim “{}” lists it. Take it off the claim first.",
            "indicator": "The behaviour indicator “{}” quotes it. Remove the indicator first.",
            "event": "The event “{}” uses it. Take it off the event first.",
            "hypothesis": "It was weighed for the explanation “{}”. Take that answer back first.",
            "shared": "A name or a connection on a profile was added from it.",
            "account": "The identifier “{}” was read from it. Remove the identifier first, or keep the item.",
            "payment": "A payment of {} rests on it. Take it off the payment first.",
            "forum": "What {} showed was seen in it. Take that sighting back first.",
            "import": "The group map read from it is still under review. Apply or discard it first.",
            "avatar": "It is the profile's picture. Choose another picture first."}


def held(conn: Conn, user: User, item: dict) -> list[dict]:
    """What rests on an item, as {what, name, seen}: while there is any, nobody deletes it. `seen` says whether this reader may
    be told the name. A report is permanent, so an exhibit it cites is kept for good. A working export is a draft and holds nothing."""
    from correl8 import reports
    from correl8.vocab import LABELS
    rows = all_rows(conn, f"""WITH t AS (SELECT * FROM item WHERE id = %(item)s)
        SELECT 'report' AS what, v.number || '|' || r.type AS name, {reports._READABLE} AS seen
          FROM report_holds h JOIN report r ON r.id = h.report_id JOIN profile_version v ON v.id = r.version_id JOIN profile p ON p.id = r.profile_id
         WHERE h.object_id = %(item)s AND r.type <> 'WORKING'
        UNION SELECT 'version', v.number::text, v.classification <= %(clearance)s::tlp AND NOT v.sections && %(shut)s::text[]
          FROM version_holds h JOIN profile_version v ON v.id = h.version_id WHERE h.object_id = %(item)s AND {_LIVE_VERSION}
        UNION SELECT 'claim', c.label, {claims.READABLE}
          FROM t JOIN claim_item ci ON ci.item_id = t.id JOIN claim c ON c.id = ci.claim_id WHERE c.withdrawn_at IS NULL
        UNION {_QUOTED}
        UNION SELECT 'event', e.title, {events.VISIBLE}
          FROM t JOIN event_item ei ON ei.item_id = t.id JOIN event e ON e.id = ei.event_id WHERE e.removed_at IS NULL
        UNION SELECT 'hypothesis', h.statement, NOT h.names_person OR 'IDENTITY' = ANY(%(sections)s)
          FROM t JOIN hypothesis_item x ON x.item_id = t.id JOIN hypothesis h ON h.id = x.hypothesis_id WHERE h.removed_at IS NULL
        UNION SELECT 'shared', '', true FROM t WHERE {_ADDED_FROM} t.id)
        UNION SELECT 'account', a.value, {access.VISIBLE} FROM t JOIN account a ON a.item_id = t.id JOIN profile p ON p.id = a.profile_id
        UNION SELECT 'payment', coalesce(x.amount::text || ' ' || x.asset, 'an amount not known'), x.classification <= %(clearance)s::tlp
          FROM t JOIN payment_item pi ON pi.item_id = t.id JOIN payment x ON x.id = pi.payment_id WHERE x.removed_at IS NULL
        UNION SELECT 'forum', a.forum, s.classification <= %(clearance)s::tlp
          FROM t JOIN forum_sighting s ON s.item_id = t.id JOIN forum_account a ON a.id = s.account_id WHERE s.removed_at IS NULL
        UNION SELECT 'forum', a.forum, t.classification <= %(clearance)s::tlp
          FROM t JOIN forum_link s ON s.item_id = t.id JOIN forum_account a ON a.id = s.account_id WHERE s.removed_at IS NULL
        UNION {_UNDER_REVIEW}
        UNION SELECT 'taken', m.title, m.classification <= %(clearance)s::tlp FROM item m
               WHERE m.parent_id = %(item)s AND m.purged_at IS NULL AND m.state IN ('LINKED', 'SEALED')
        UNION SELECT 'avatar', '', true FROM profile p WHERE p.avatar_item_id = %(item)s
        ORDER BY what, name""", reports._params(user) | claims.readable_params(user, item=item["id"]))
    for r in rows:
        if r["what"] == "report":
            number, _, type_ = r["name"].partition("|")
            r["name"] = f"{LABELS['report_type'].get(type_, 'A report')} of version {number}"
    return rows


def _purgeable(conn: Conn, user: User | None, item: dict) -> list[dict]:
    """The files that would go, or a refusal that says what stands in the way. This is the one function that decides WHAT may
    be deleted, for the trash, for purging from it, and for the daily job (`user` None: nobody is told a name)."""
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
    if user is None:
        if value(conn, f"SELECT 1 FROM item i WHERE i.id = %s AND {RESTED_ON}", (item["id"],)):
            raise conflict("Something rests on it, so it is kept.")
    else:
        rests = held(conn, user, item)
        _refuse_while(rests, _HELD_BY, "It is kept, because something rests on it." + (
            " A finished report is permanent, so what it cites is kept for good." if any(r["what"] == "report" for r in rests) else ""))
    return blobs


def _each(conn: Conn, user: User, item_ids: list, check) -> tuple[list, list]:
    """(what `check(item)` gave for each item it let through, as (item, result), and the refusals as {id, why}). Items are
    opened for writing in the order of their profiles, as everywhere."""
    refused, passed = [], []
    order = {r["id"]: r["profile_id"] for r in all_rows(conn, "SELECT id, profile_id FROM item WHERE id = ANY(%s)", (item_ids,))}
    for item_id in sorted(dict.fromkeys(item_ids), key=lambda i: (str(order.get(i, "")), str(i))):
        try:
            item = open_item(conn, user, item_id, write=True)
            passed.append((item, check(item)))
        except Refused as exc:
            refused.append({"id": item_id, "why": " ".join([exc.message, *exc.reasons])})
    return passed, refused


def trash(conn: Conn, user: User, item_ids: list, reason: str) -> dict:
    """{trashed, refused, purge_after}. Deleting puts an item out of sight for `trash_days`, and only then is it purged: until
    then it can be restored exactly as it was, because only what nothing rests on can go there."""
    access.need_writer(user)
    if not reason.strip():
        raise invalid("Say why they are deleted.")
    going, refused = _each(conn, user, item_ids, lambda item: _purgeable(conn, user, item))
    days = trash_days(conn)
    after = dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(days=days)
    with _trash_seen(conn):
        for item, _ in going:
            # Other people's data is not kept longer for having been deleted: a dump goes no later than its own clock says.
            mine = min(after, max(item["retention_until"], after - dt.timedelta(days=days - 1))) if item["kind"] == "DUMP" and item["retention_until"] else after
            conn.execute("""UPDATE item SET trashed_at = now(), trashed_by = %s, trash_reason = %s, purge_after = %s, trash_warned_at = NULL
                             WHERE id = %s""", (user.id, reason.strip(), mine, item["id"]))
            item["purge_after"] = mine
    for item, _ in going:
        ledger.record(conn, user, "ITEM_TRASHED", "item", item["id"], item["profile_id"], reason=reason.strip(),
                      purge_after=item["purge_after"].isoformat())
    _note_refused(conn, user, refused, "delete")
    return {"trashed": len(going), "refused": refused, "purge_after": min(i["purge_after"] for i, _ in going) if going else None}


def _note_refused(conn: Conn, user: User, refused: list[dict], asked: str) -> None:
    """A deletion that was refused is on record too, with the item and not with the reasons, which may name what others may not open.
    Last, when every item has been opened: the ledger comes after them."""
    with _trash_seen(conn):
        there = {str(r["id"]): r["profile_id"] for r in all_rows(conn, "SELECT id, profile_id FROM item WHERE id = ANY(%s::uuid[])",
                                                                  ([str(r["id"]) for r in refused],))}
    for r in refused:
        if str(r["id"]) in there:
            ledger.record(conn, user, "ITEM_DELETE_REFUSED", "item", r["id"], there[str(r["id"])], asked=asked)


def _in_trash(item: dict) -> None:
    if not item["trashed_at"] or item["purged_at"]:
        raise conflict("It is not in the trash.")


def restore(conn: Conn, user: User, item_ids: list) -> dict:
    """{restored, refused}. Back where it was, as it was: nothing was lowered when it went, so nothing is raised now."""
    access.need_writer(user)
    with _trash_seen(conn):
        back, refused = _each(conn, user, item_ids, _in_trash)
        for item, _ in back:
            conn.execute("""UPDATE item SET trashed_at = NULL, trashed_by = NULL, trash_reason = NULL, purge_after = NULL, trash_warned_at = NULL
                             WHERE id = %s""", (item["id"],))
    for item, _ in back:
        ledger.record(conn, user, "ITEM_RESTORED", "item", item["id"], item["profile_id"], trashed=item["trashed_at"].isoformat())
    return {"restored": len(back), "refused": refused}


def _purge(conn: Conn, actor, item: dict, blobs: list[dict], **about) -> None:
    """The stored bytes and everything read from them go. Title, hash and history stay."""
    # Which lines were taken says nothing about them, and keeps a new search from bringing them back.
    _empty(conn, item["id"], {k: item["derived"][k] for k in ("path", "lines") if item["kind"] == "DUMP_MATCH" and k in item["derived"]})
    for blob in blobs:
        store.delete(conn, blob)
    ledger.record(conn, actor, "ITEM_PURGED", "item", item["id"], item["profile_id"], **about)


def purge(conn: Conn, user: User, item_ids: list, reason: str) -> dict:
    """{purged, refused}. Purge now, for what must not be kept for the rest of its time in the trash, such as prohibited
    content. Only what is in the trash, only for `may_purge_now`, and the route asks for a fresh code."""
    if not may_purge_now(user):
        raise Refused(403, "Only the master administrator can purge what is in the trash before its time. It is purged by itself on the date shown.")
    if not reason.strip():
        raise invalid("Say why they cannot wait in the trash.")

    def check(item: dict) -> list[dict]:
        _in_trash(item)
        return _purgeable(conn, user, item)

    with _trash_seen(conn):
        gone, refused = _each(conn, user, item_ids, check)
        for item, blobs in gone:
            _purge(conn, user, item, blobs, reason=reason.strip(), cause="purged from the trash before its time",
                   trashed_reason=item["trash_reason"], trashed=item["trashed_at"].isoformat())
    _note_refused(conn, user, refused, "purge now")
    if gone:                      # once this is committed: what storage deletes cannot be rolled back
        jobs.enqueue(conn, "remove_files", {}, user=user)
    return {"purged": len(gone), "refused": refused}


def _tell(conn: Conn, user_id, profile_id, kind: str, message: str, dedupe: str) -> None:
    conn.execute("""INSERT INTO alert (user_id, profile_id, kind, message, dedupe) VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (user_id, dedupe) WHERE read_at IS NULL DO NOTHING""", (user_id, profile_id, kind, message, f"{kind}:{dedupe}"))


def _in_the_trash(since: dt.datetime) -> str:
    days = (dt.datetime.now(dt.UTC) - since).days
    return f"{days} {'day' if days == 1 else 'days'} in the trash"


def purge_trash(limit: int = 500) -> int:
    """For the daily job. What has been in the trash for its time is purged, a day after the person who deleted it and the
    owner of its profile were told. The alert names nothing: the trash list does, for whoever may open it."""
    with transaction() as conn, _trash_seen(conn):
        for r in all_rows(conn, """SELECT i.id, i.profile_id, i.trashed_by, i.purge_after, p.owner_id FROM item i JOIN profile p ON p.id = i.profile_id
                                    WHERE i.trashed_at IS NOT NULL AND i.purged_at IS NULL AND i.trash_warned_at IS NULL
                                      AND i.purge_after <= now() + interval '1 day' ORDER BY i.purge_after, i.id FOR NO KEY UPDATE OF i SKIP LOCKED"""):
            for person in {r["trashed_by"], r["owner_id"]}:
                _tell(conn, person, r["profile_id"], "TRASH_PURGE", f"An item in the trash of this profile is purged after {r['purge_after']:%Y-%m-%d}: "
                      "its file is destroyed, and its title, hash and history stay. Restore it from the trash on the Evidence tab if it should be kept.",
                      str(r["id"]))
            conn.execute("UPDATE item SET trash_warned_at = now() WHERE id = %s", (r["id"],))
        due = [r["id"] for r in all_rows(conn, """SELECT id FROM item WHERE trashed_at IS NOT NULL AND purged_at IS NULL AND purge_after <= now()
                                                     AND trash_warned_at <= now() - interval '20 hours' ORDER BY purge_after, id LIMIT %s""", (limit,))]
    done = 0
    for item_id in due:
        with transaction() as conn, _trash_seen(conn):
            conn.execute("SELECT 1 FROM profile WHERE id = (SELECT profile_id FROM item WHERE id = %s) FOR NO KEY UPDATE", (item_id,))
            item = one(conn, f"""{views.ITEM} WHERE i.id = %s AND i.trashed_at IS NOT NULL AND i.purged_at IS NULL AND i.purge_after <= now()
                                  FOR NO KEY UPDATE OF i""", (item_id,))
            if item is None:
                continue
            try:
                blobs = _purgeable(conn, None, item)
            except Refused as exc:      # it cannot have come to be held while out of sight, so this is worth an administrator's look
                alerts.tell_admins(conn, "TRASH_PURGE", f"Item {item_id} stayed in the trash after its date: {exc.message}", item["profile_id"])
                continue
            by = value(conn, "SELECT name FROM app_user WHERE id = %s", (item["trashed_by"],))
            _purge(conn, ledger.SYSTEM, item, blobs, reason=item["trash_reason"], cause=_in_the_trash(item["trashed_at"]), deleted_by=by,
                   trashed=item["trashed_at"].isoformat())
            done += 1
    store.remove_deleted()
    return done


def trash_list(conn: Conn, user: User, page, *, profile_id=None) -> dict:
    """Page<TrashRow> and what the reader may do there, for whoever could open the items before they went."""
    with _trash_seen(conn):
        out = cards(conn, user, "i.trashed_at IS NOT NULL AND i.purged_at IS NULL AND (%(t_profile)s::uuid IS NULL OR i.profile_id = %(t_profile)s)",
                    {"t_profile": profile_id}, page, order="i.purge_after, i.id")
        more = {r["id"]: r for r in all_rows(conn, """SELECT i.id, i.trashed_at, i.trash_reason, i.purge_after, i.trashed_by, u.name FROM item i
                                                      JOIN app_user u ON u.id = i.trashed_by WHERE i.id = ANY(%s)""", ([r["id"] for r in out["rows"]],))}
    for r in out["rows"]:
        m = more[r["id"]]
        r |= {"trashed_at": m["trashed_at"], "trashed_by": views.person(m["trashed_by"], m["name"]), "trash_reason": m["trash_reason"],
              "purge_after": m["purge_after"]}
    if out["rows"]:
        ledger.record(conn, user, "EVIDENCE_SEARCHED", profile_id=profile_id, shown=len(out["rows"]), total=out["total"], trash=True)
    return out | {"days": trash_days(conn), "can_purge_now": may_purge_now(user)}


@jobs.handler("remove_files")
def remove_files(payload: dict) -> None:
    """The bytes of everything on record as deleted. What is left over after this is tried again every day."""
    store.remove_deleted()


# -- integrity and originals -----------------------------------------------------------------------------------

def verify(conn: Conn, actor, item: dict) -> bool:
    """Hash the stored file again. A mismatch is marked and the owner and administrators are told. `store.Away` when storage
    cannot say, and then nothing is marked."""
    if not store.matches(_evidence(conn, item)):
        if not broken(conn, actor, item["id"]):
            raise gone(item)
        return False
    conn.execute("UPDATE item SET integrity_failed_at = NULL WHERE id = %s AND integrity_failed_at IS NOT NULL", (item["id"],))
    ledger.record(conn, actor, "ITEM_VERIFIED", "item", item["id"], item["profile_id"], matches=True)
    return True


def gone(item: dict) -> Refused:
    """Why there is no file to hand out, by what happened to it. Its hash and its history are still there."""
    if item["purged_at"]:
        return Refused(410, f"That item was deleted on {item['purged_at']:%Y-%m-%d}, by a person or after its time in the trash. Its history "
                       "says who and why. The title, the hash and the history stay.")
    return Refused(410, "The original of this dump was deleted when its time was up. What matched, the listing and the hash stay.")


def repair(conn: Conn, user: User, item_id, received) -> dict:
    """Put a lost or damaged file back from a copy. Only bytes with both hashes taken on arrival are accepted, they go back
    under the same key in the same place, and no record of the file changes. For the copy that is not locked: a locked one
    cannot be deleted, and is put back from a backup."""
    access.need_admin(user)
    item = open_item(conn, user, item_id, write=True)
    _not_purged(item)
    blob = store.get(conn, item["blob_id"])
    if blob["deleted_at"]:
        raise gone(item)
    if (received.sha256, received.blake3, received.size) != (bytes(blob["sha256"]), bytes(blob["blake3"]), blob["size"]):
        raise conflict(f"That is not the file that was taken in. Its SHA-256 is {received.sha256.hex()}, and the record says "
                       f"{bytes(blob['sha256']).hex()}. Nothing was changed.")
    if store.matches(blob):
        raise conflict("The stored file is there and matches its hash, so there is nothing to put back. Check the file again to clear the mark.")
    store.put_copy_back(blob, received)
    whole = store.matches(_evidence(conn, item))
    if whole:
        conn.execute("UPDATE item SET integrity_failed_at = NULL WHERE id = %s", (item["id"],))
    ledger.record(conn, user, "ITEM_FILE_RESTORED", "item", item["id"], item["profile_id"], sha256=received.sha256.hex(), size=received.size,
                  **({} if whole else {"sealed_copy_still_damaged": True}))
    if not whole:
        alerts.tell_admins(conn, "INTEGRITY_FAILED", f"Item {item['id']}: the file as it arrived is back. The locked copy is still damaged, "
                           "and that one is put back from a backup.", item["profile_id"])
    return _card(conn, user, item["id"])


#: Every stored file a record still points at: what arrived, the locked copy, and each report.
_EVERY_FILE = """SELECT 'item' AS what, i.id, i.profile_id, x.blob_id, x.blob_id = coalesce(i.sealed_blob_id, i.blob_id) AS evidence
                   FROM item i CROSS JOIN LATERAL (VALUES (i.blob_id), (i.sealed_blob_id)) x(blob_id)
                   JOIN blob b ON b.id = x.blob_id AND b.deleted_at IS NULL WHERE i.purged_at IS NULL
                 UNION ALL SELECT 'report', r.id, r.profile_id, r.blob_id, true FROM report r JOIN blob b ON b.id = r.blob_id AND b.deleted_at IS NULL"""


def verify_all(actor) -> dict:
    """Hash every stored file again, not the day's sample: what arrived, every locked copy and every report, the trash included.
    {files, matched, failed, unreachable}, and a ledger row that says so for the day it was done. One file at a time, each in
    its own transaction, so that one that cannot be read holds nothing else back."""
    with transaction() as conn, _trash_seen(conn):
        targets = all_rows(conn, f"SELECT * FROM ({_EVERY_FILE}) t ORDER BY t.profile_id, t.id, t.blob_id")
    counts, failed = {"files": len(targets), "matched": 0, "failed": 0, "unreachable": 0}, []
    for t in targets:
        try:
            with transaction() as conn, _trash_seen(conn):
                blob = store.get(conn, t["blob_id"])
                if blob["deleted_at"]:
                    counts["files"] -= 1
                    continue
                good = store.matches(blob)
                if good:
                    conn.execute("INSERT INTO integrity_check (blob_id) VALUES (%s) ON CONFLICT (blob_id) DO UPDATE SET checked_at = now()", (t["blob_id"],))
                elif t["what"] == "item" and t["evidence"]:
                    broken(conn, actor, t["id"])
                counts["matched" if good else "failed"] += 1
                if not good:
                    failed.append({"what": t["what"], "id": str(t["id"]), "blob": str(t["blob_id"])})
        except (store.Away, Refused):
            counts["unreachable"] += 1
    with transaction() as conn:
        ledger.record(conn, actor, "EVIDENCE_VERIFIED_ALL", **counts, failed_files=failed[:200])
        if counts["failed"] or counts["unreachable"]:
            alerts.tell_admins(conn, "INTEGRITY_FAILED", f"The check of every stored file found {counts['failed']} that no longer match their hash and "
                               f"{counts['unreachable']} that could not be reached, of {counts['files']}. The Activity page has the row with the list.")
    return counts | {"failed_files": failed}


@jobs.handler("verify_all")
def _verify_all(payload: dict) -> None:
    verify_all(ledger.Actor(payload.get("actor_id"), payload.get("actor_name") or "system"))


def ask_verify_all(conn: Conn, user: User) -> dict:
    access.need_admin(user)
    if value(conn, "SELECT 1 FROM job WHERE kind = 'verify_all' AND state IN ('QUEUED', 'RUNNING') LIMIT 1"):
        raise conflict("Every file is being checked already. The result appears here when it is done.")
    jobs.enqueue(conn, "verify_all", {"actor_id": str(user.id), "actor_name": user.name}, user=user)
    ledger.record(conn, user, "EVIDENCE_VERIFY_ASKED")
    return last_check(conn, user)


def last_check(conn: Conn, user: User) -> dict:
    """EvidenceCheck: the last time every file was checked, and whether that is going on now."""
    access.need_admin(user)
    row = one(conn, "SELECT at, actor_name, detail FROM ledger WHERE action = 'EVIDENCE_VERIFIED_ALL' ORDER BY seq DESC LIMIT 1")
    running = value(conn, "SELECT 1 FROM job WHERE kind = 'verify_all' AND state IN ('QUEUED', 'RUNNING') LIMIT 1") is not None
    return {"running": running, "last": row and {"at": row["at"], "by": row["actor_name"],
                                                  **{k: row["detail"].get(k, 0) for k in ("files", "matched", "failed", "unreachable")}}}


def broken(conn: Conn, actor, item_id) -> bool:
    """Mark a file that does not match its hash. False when it was deleted meanwhile, which is no damage. Call it in a
    transaction that commits: a refusal would take the mark back with it."""
    item = one(conn, "SELECT * FROM item WHERE id = %s FOR NO KEY UPDATE", (item_id,))
    if _evidence(conn, item)["deleted_at"]:
        return False
    conn.execute("UPDATE item SET integrity_failed_at = coalesce(integrity_failed_at, now()) WHERE id = %s", (item_id,))
    alerts.tell_owner(conn, item["profile_id"], "INTEGRITY_FAILED", "A file on this profile no longer matches the hash taken when it arrived. "
                      "Exports of the profile stop until an administrator has looked into it.", str(item_id), item_id=item_id)
    alerts.tell_admins(conn, "INTEGRITY_FAILED", f"Stored file of item {item_id} no longer matches the hash taken when it arrived. Check the "
                       "storage server and its access log.", item["profile_id"])
    ledger.record(conn, actor, "ITEM_INTEGRITY_FAILED", "item", item_id, item["profile_id"])
    return True


def original(conn: Conn, user: User, item_id) -> tuple[BinaryIO, str]:
    """(the file, open and with no name left on disk, filename). Raises `crypto.Tampered` when the bytes changed."""
    item = open_item(conn, user, item_id)
    blob = _evidence(conn, item)
    if blob["deleted_at"]:
        raise gone(item)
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
                         AND at BETWEEN now() - interval '10 minutes' AND clock_timestamp() LIMIT 1""", (item["id"], user.id)) is None:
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


def listing(conn: Conn, user: User, page, *, state=None, kind=None, profile_id=None, q=None, mine=False, expiring=False,
            branding=None, added_from: dt.datetime | None = None, added_to: dt.datetime | None = None) -> dict:
    """Added from a moment on, and before another."""
    where, params = ["true"], {}
    for name, given in (("state", state), ("kind", kind), ("profile_id", profile_id)):
        if given:
            where.append(f"i.{name} = %(f_{name})s")
            params[f"f_{name}"] = given
    if branding:
        where.append("i.branding IS NOT NULL" if branding == "any" else "i.branding = %(f_branding)s")
        params["f_branding"] = branding
    if q and q.strip():
        where.append("(i.search @@ websearch_to_tsquery('simple', %(q)s) OR i.title ILIKE %(like)s OR i.exhibit_ref ILIKE %(like)s)")
        params |= {"q": q.strip(), "like": "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"}
    if mine:
        where.append("i.created_by = %(uid)s")
    for name, sign, given in (("added_from", ">=", added_from), ("added_to", "<", added_to)):
        if given:
            where.append(f"i.created_at {sign} %({name})s")
            params[name] = given
    if expiring:
        # What somebody has to decide on, or loses: not an item whose original went already.
        where.append("""i.state <> 'SEALED' AND i.retention_until <= now() + interval '14 days'
                        AND NOT EXISTS (SELECT 1 FROM blob b WHERE b.id = i.blob_id AND b.deleted_at IS NOT NULL)""")
    if expiring or state == "POSSIBLE":
        where.append("i.purged_at IS NULL")
    out = cards(conn, user, " AND ".join(where), params, page, order="i.retention_until, i.id" if expiring else "i.created_at, i.id" if state == "POSSIBLE" else "i.created_at DESC, i.id")
    if out["rows"]:                  # titles and excerpts of evidence are on them, so a page of these is a reading of it
        ledger.record(conn, user, "EVIDENCE_SEARCHED", profile_id=profile_id, shown=len(out["rows"]), total=out["total"],
                      **{k: v for k, v in (("state", state), ("kind", kind), ("branding", branding)) if v})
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


def processing(conn: Conn, user: User, item_id) -> dict:
    """How far the reader is. Nothing of the evidence is in it, so asking is not put on record as opening the item."""
    item = open_item(conn, user, item_id)
    return {"processing": item["processing"], "processing_note": READER_GONE if _reader_gone(conn, item) else item["derived"].get("note", "")}


def detail(conn: Conn, user: User, item_id) -> dict:
    """ItemDetail. Opening an item is recorded. Asking again while it is being read is the page waiting, not another look."""
    item = open_item(conn, user, item_id)
    from correl8 import links, profiles
    intake, owner = store.get(conn, item["blob_id"]), access.open_profile(conn, user, item["profile_id"])
    locked = store.get(conn, item["sealed_blob_id"]) if item["sealed_blob_id"] else None
    d = item["derived"]
    speakers = _speakers(conn, user, item["id"]) if "chat" in d else []
    used = all_rows(conn, f"""SELECT c.id AS claim_id, c.label, c.section, ci.role FROM claim_item ci JOIN claim c ON c.id = ci.claim_id
                               WHERE ci.item_id = %(item)s AND c.withdrawn_at IS NULL AND {claims.READABLE} ORDER BY c.created_at""",
                    claims.readable_params(user, item=item["id"]))
    card, found = views.item_cards(conn, [item], user)[0], _found(conn, user, item)
    if item["processing"] != "PENDING" or value(conn, """SELECT 1 FROM ledger WHERE object_id = %s AND action = 'ITEM_OPENED' AND actor_id = %s
                                                            AND at BETWEEN now() - interval '15 minutes' AND clock_timestamp() LIMIT 1""", (item["id"], user.id)) is None:
        ledger.record(conn, user, "ITEM_OPENED", "item", item["id"], item["profile_id"])
    taken_in = custody.intake(conn, item["id"])
    received_as = taken_in and taken_in["detail"].get("name_received")
    return {
        **card, **({"processing_note": READER_GONE} if _reader_gone(conn, item) else {}),
        "profile": views.refs(conn, user, [item["profile_id"]])[item["profile_id"]],
        "description": item["description"], "text": item["text_body"][:SHOWN_TEXT], "text_truncated": len(item["text_body"]) > SHOWN_TEXT,
        "sha256": intake["sha256"], "blake3": intake["blake3"], "size": intake["size"], "media_type": intake["media_type"],
        "filename": intake["filename"], "name_received": received_as if received_as != intake["filename"] else None,
        "receipt": custody.receipt(conn, item, intake), "original_deleted": intake["deleted_at"] is not None,
        "acquisition": item["acquisition"], "provenance_class": item["provenance_class"],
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
        "checks": links.of(conn, item["id"]), "used_by": used, "events": events.titles_for_item(conn, user, item["id"]), **custody.for_detail(conn, user, item)}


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
    ledger.record(conn, user, "CHAT_SPEAKER_SET", "item", item["id"], item["profile_id"], speaker=key, was_profile=str(was["profile_id"]) if was["profile_id"] else None,
                  is_profile=str(profile_id) if profile_id else None, incidental=incidental)
    if was["profile_id"] and not was["incidental"] and (incidental or str(was["profile_id"]) != str(profile_id or "")):
        _end_comparisons(conn, user, item["id"], "a speaker it read is no longer taken for this actor", who=was["profile_id"],
                         because="A speaker it read is no longer taken for this actor. Run the comparison again.")
    return next(s for s in _speakers(conn, user, item["id"]) if s["key"] == key)
