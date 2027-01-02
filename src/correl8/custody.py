"""The history of one exhibit from the door to the courtroom, and the schedule of everything held on a subject.

An exhibit's own ledger rows say who took it in, opened it, judged it and sealed it. Where it went afterwards is in the rows
of the reports and packs that carry it: made by whom, downloaded by whom. This module reads both as one record, pages it
without losing its beginning, and hands it over as a PDF or a CSV with the hash of every row.
"""
from __future__ import annotations

import datetime as dt
import re

from correl8 import access, exports, ledger, store, when
from correl8.accounts import User
from correl8.db import Conn, all_rows, one, value
from correl8.vocab import LABELS

#: What of a report's ledger rows belongs in the custody of an exhibit it carries.
_OF_REPORTS = ("REPORT_MADE", "REPORT_DOWNLOADED")
#: Rows `l` that are about an item without naming it as their object: its file was put back or got a new key, or its picture went to another firm.
ABOUT = """(l.object_type = 'blob' AND l.object_id IN (SELECT b FROM item h, unnest(ARRAY[h.blob_id, h.sealed_blob_id]) b WHERE h.id = {0})
            OR l.action = 'SHARE_RELEASED' AND l.detail->'items' ? ({0})::text)"""
#: Rows shown with an item: the newest, and always the first ones, which say who took it in.
NEWEST, FIRST = 100, 5
#: What of a ledger row's detail says something about the exhibit itself, in the order a person reads it.
_DETAIL = ("reason", "cause", "was", "now", "relevance", "until", "matches", "kind", "name_received", "size", "sha256", "purge_after", "deleted_by")


def _carriers(conn: Conn, user: User, item_id) -> dict:
    """{report id: {type, number}} for the reports and packs that hold this item and that this reader may open. One the
    reader may not open is absent, as it is from the list of reports: that it exists is not theirs to know."""
    from correl8 import reports
    return {r["id"]: r for r in all_rows(conn, f"""SELECT r.id, r.type, v.number FROM report_holds h JOIN report r ON r.id = h.report_id
                                                    JOIN profile_version v ON v.id = r.version_id JOIN profile p ON p.id = r.profile_id
                                                   WHERE h.object_id = %(item)s AND {reports._READABLE}""", reports._params(user, item=item_id))}


def _where(item_id, carriers: dict) -> tuple[str, dict]:
    return (f"(l.object_id = %(item)s OR {ABOUT.format('%(item)s::uuid')} OR l.object_id = ANY(%(reports)s::uuid[]) AND l.action = ANY(%(of)s))",
            {"item": item_id, "reports": list(carriers), "of": list(_OF_REPORTS)})


def _worded(conn: Conn, user: User, rows: list[dict], carriers: dict) -> list[dict]:
    """CustodyRow[]: a LedgerRow, the hash of the row, and the report it is about where it is one."""
    from correl8 import profiles
    out = profiles.ledger_words(conn, user, rows)
    for shaped, raw in zip(out, rows, strict=True):
        carrier = carriers.get(raw["object_id"]) if raw["object_type"] == "report" else None
        shaped["hash"] = bytes(raw["hash"]).hex()
        shaped["report"] = carrier and {"id": carrier["id"], "type": carrier["type"], "version": carrier["number"]}
        if carrier:
            what = f"{LABELS['report_type'].get(carrier['type'], 'Report')} of version {carrier['number']}"
            # A pack carries the file itself. Any other report names it, counts it or prints its hash.
            made = "Included in" if carrier["type"] == "EVIDENCE_PACK" else "Cited in"
            shaped["label"] = f"{made}: {what}" if raw["action"] == "REPORT_MADE" else f"Downloaded: {what}"
            shaped["detail"] = {k: raw["detail"][k] for k in ("sha256", "superseded") if raw["detail"].get(k)}
    return out


def page(conn: Conn, user: User, item: dict, *, limit: int, offset: int = 0, newest_first: bool = False) -> dict:
    """Page<CustodyRow> of an item the caller has opened for this reader."""
    carriers = _carriers(conn, user, item["id"])
    where, params = _where(item["id"], carriers)
    rows = all_rows(conn, f"SELECT l.* FROM ledger l WHERE {where} ORDER BY l.seq {'DESC' if newest_first else ''} LIMIT %(limit)s OFFSET %(offset)s",
                    params | {"limit": limit, "offset": offset})
    return {"rows": _worded(conn, user, rows, carriers), "total": value(conn, f"SELECT count(*) FROM ledger l WHERE {where}", params)}


def for_detail(conn: Conn, user: User, item: dict) -> dict:
    """What an opened item shows: the newest rows, how many there are in all, and the first rows whenever the newest do not
    reach back to them. So the people who took an exhibit in never scroll out of its record."""
    newest = page(conn, user, item, limit=NEWEST, newest_first=True)
    first = page(conn, user, item, limit=FIRST)["rows"] if newest["total"] > NEWEST else []
    return {"custody": newest["rows"], "custody_total": newest["total"], "custody_first": first}


def intake(conn: Conn, item_id) -> dict | None:
    """The ledger row written when the item was taken in: the root of its custody."""
    return one(conn, "SELECT seq, at, actor_name, hash, detail FROM ledger WHERE object_id = %s AND action = 'ITEM_ADDED' ORDER BY seq LIMIT 1", (item_id,))


def receipt(conn: Conn, item: dict, blob: dict) -> str:
    """Plain text for whoever handed the material over, and for the exhibit book: what was received, its hashes, when, and
    the ledger row that holds them."""
    row = intake(conn, item["id"])
    lines = ["Correl8 intake receipt", f"Item: {item['title']}", f"Item id: {item['id']}"]
    if item.get("exhibit_ref"):
        lines.append(f"Exhibit reference: {item['exhibit_ref']}")
    name = row and row["detail"].get("name_received") or blob["filename"]
    if name:
        lines.append(f"Name as received: {name}")
    lines += [f"Size: {blob['size']} bytes", f"SHA-256: {bytes(blob['sha256']).hex()}", f"BLAKE3: {bytes(blob['blake3']).hex()}"]
    if row:
        lines += [f"Taken in: {row['at'].astimezone(dt.UTC):%Y-%m-%d %H:%M:%S} UTC by {row['actor_name']}",
                  f"Ledger row: {row['seq']}", f"Row hash: {bytes(row['hash']).hex()}"]
    return "\n".join(lines) + "\n"


def _plainly(said) -> str:
    if isinstance(said, dict):
        return "(" + ", ".join(f"{k} {_plainly(v)}" for k, v in said.items()) + ")"
    return "nothing" if said is None else ("yes" if said else "no") if isinstance(said, bool) else str(said)


_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(:\d{2}(\.\d+)?)?(Z|[+-]00:?00)$")


def _shown(said) -> str:
    """A value as a person writes it: a time without its seconds, nothing as the word."""
    if said is None or said == "":
        return "nothing"
    found = _STAMP.match(said) if isinstance(said, str) else None
    return f"{found[1]} {found[2]} UTC" if found else _plainly(said)


def _said(row: dict) -> str:
    detail, out = row["detail"], []
    was, now = detail.get("was"), detail.get("now")
    if isinstance(was, dict) and isinstance(now, dict):        # a change, said as one: what it was and what it is
        out = [f"{k.replace('_', ' ')} changed from {_shown(was.get(k))} to {_shown(now.get(k))}" for k in now]
    return "; ".join(out + [f"{k.replace('_', ' ')}: {_shown(detail[k])}" for k in _DETAIL
                            if detail.get(k) is not None and not (out and k in ("was", "now"))])


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-") or "item"


def _anchor(conn: Conn) -> dict | None:
    return one(conn, "SELECT seq, created_at FROM ledger_anchor ORDER BY seq DESC LIMIT 1")


def record(conn: Conn, user: User, item: dict, fmt: str) -> tuple[bytes, str, str]:
    """(file, name, media type): the custody record of one exhibit, every row of it, as a CSV or a PDF. The caller has opened
    the item for this reader. It is written to the ledger as an export, and known again if it comes back as an upload."""
    from correl8 import reports
    whole = page(conn, user, item, limit=100_000)
    blob = store.get(conn, item["blob_id"])
    locked = store.get(conn, item["sealed_blob_id"]) if item["sealed_blob_id"] else None
    name = f"custody-{_slug(item['exhibit_ref'] or item['title'])}.{fmt}"
    if fmt == "csv":
        body = exports.csv_bytes(["Ledger row", "Time (UTC)", "Exhibit", "By", "Action", "Detail", "Row hash"],
                                 [[r["seq"], r["at"], reports.show(item["exhibit_ref"] or item["title"]), reports.show(r["actor"]), r["label"],
                                   reports.show(_said(r)), r["hash"]] for r in whole["rows"]])
        media = "text/csv; charset=utf-8"
    else:
        p = access.open_profile(conn, user, item["profile_id"])
        first = intake(conn, item["id"])
        body = reports._pdf(reports._env().get_template("custody.html").render(
            i=item, p=p, blob=blob, locked=locked, rows=[r | {"said": _said(r)} for r in whole["rows"]], total=whole["total"],
            name_received=first and first["detail"].get("name_received"), anchor=_anchor(conn), by=user.name, now=dt.datetime.now(dt.UTC),
            head=one(conn, "SELECT seq, hash FROM ledger ORDER BY seq DESC LIMIT 1"), when=when.moment(item["occurred_at"], item["occurred_offset"])))
        media = "application/pdf"
    exports.remember(conn, {name: body})
    ledger.record(conn, user, "CUSTODY_EXPORTED", "item", item["id"], item["profile_id"], format=fmt, rows=whole["total"])
    return body, name, media


_SCHEDULE = ("No.", "Exhibit reference", "Title", "Kind", "State", "How sure it concerns the subject", "Reason", "Classification", "Source",
             "Obtained as", "Authority", "Taken in (UTC)", "Taken in by", "Date of the material", "Sealed (UTC)", "Locked until (UTC)",
             "Cited by a claim, event, version or report", "File", "Bytes", "SHA-256", "BLAKE3")


def schedule(conn: Conn, user: User, profile_id, fmt: str) -> tuple[bytes, str, str]:
    """(file, name, media type): the disclosure schedule of a profile. Every item on it that its maker may open, used or not:
    linked, sealed, possible, ruled out and deleted, each with its state, the reason for it and its hashes. What is in the
    trash is out of sight here as everywhere, and is listed as deleted once it is purged."""
    from correl8 import items, reports
    p = access.open_profile(conn, user, profile_id)
    rows = all_rows(conn, f"""SELECT i.*, u.name AS by_name, b.sha256, b.blake3, b.size, s.locked_until,
                                     coalesce(s.deleted_at, b.deleted_at) IS NOT NULL AS original_deleted, {items.CITED} AS cited
                                FROM item i JOIN app_user u ON u.id = i.created_by JOIN blob b ON b.id = i.blob_id LEFT JOIN blob s ON s.id = i.sealed_blob_id
                               WHERE i.profile_id = %s AND i.classification <= %s::tlp ORDER BY i.created_at, i.id""", (p["id"], user.clearance))

    with items._trash_seen(conn):
        waiting = one(conn, """SELECT count(*) AS n, max(purge_after) AS last FROM item WHERE profile_id = %s AND classification <= %s::tlp
                                 AND trashed_at IS NOT NULL AND purged_at IS NULL""", (p["id"], user.clearance))

    def state(i: dict) -> str:
        return "Deleted" if i["purged_at"] else LABELS["item_state"].get(i["state"], i["state"])

    def file(i: dict) -> str:
        return (f"Deleted {i['purged_at']:%Y-%m-%d}. Title, hash and history are kept" if i["purged_at"] else
                "Original deleted when its time was up. Matches, listing and hash are kept" if i["original_deleted"] else
                "Does not match its hash" if i["integrity_failed_at"] else "Held")

    table = [[n, i["exhibit_ref"], reports.show(i["title"]), LABELS["item_kind"].get(i["kind"], i["kind"]), state(i),
              LABELS["confidence"].get(i["relevance"], "") if i["relevance"] else "", reports.show(i["relevance_reason"]), i["classification"],
              reports.show(i["source_url"] or ""), LABELS["provenance"].get(i["provenance_class"], "") if i["provenance_class"] else "",
              reports.show(i["authority"] or ""), i["created_at"], reports.show(i["by_name"]), when.moment(i["occurred_at"], i["occurred_offset"]),
              i["sealed_at"], i["locked_until"], i["cited"], file(i), i["size"], bytes(i["sha256"]).hex(), bytes(i["blake3"]).hex()]
             for n, i in enumerate(rows, 1)]
    name = f"{_slug(p['display_name'])}-disclosure-schedule.{fmt}"
    in_trash = (f"{waiting['n']} more {'is' if waiting['n'] == 1 else 'are'} in the trash and not listed: deleted, still held, and purged by "
                f"{waiting['last']:%Y-%m-%d} unless restored" if waiting["n"] else "")
    if fmt == "csv":
        last = [["", "", in_trash] + [""] * (len(_SCHEDULE) - 3)] if in_trash else []
        body, media = exports.csv_bytes(_SCHEDULE, table + last), "text/csv; charset=utf-8"
    else:
        body = reports._pdf(reports._env().get_template("schedule.html").render(
            p=p, rows=[dict(zip(("n", "ref", "title", "kind", "state", "sure", "reason", "label", "source", "obtained", "authority", "taken", "by",
                                 "when", "sealed", "locked", "cited", "file", "size", "sha256", "blake3"), row, strict=True)) for row in table],
            by=user.name, now=dt.datetime.now(dt.UTC), in_trash=in_trash))
        media = "application/pdf"
    exports.remember(conn, {name: body})
    ledger.record(conn, user, "DISCLOSURE_SCHEDULE_EXPORTED", "profile", p["id"], p["id"], format=fmt, items=len(rows), in_trash=waiting["n"])
    return body, name, media


__all__ = ["for_detail", "intake", "page", "receipt", "record", "schedule"]
