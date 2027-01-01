"""Rows as the contract shapes them, for what more than one module returns. Nothing here decides who may see a thing:
callers pass rows the reader may open, and anything that names another profile is checked here."""
from __future__ import annotations

from correl8 import access
from correl8.accounts import User
from correl8.db import Conn, all_rows
from correl8.identifiers import TYPES

#: For queries that feed `item_cards`.
ITEM = """SELECT i.*, u.name AS created_by_name FROM item i JOIN app_user u ON u.id = i.created_by"""


def person(id_, name: str | None) -> dict | None:
    return {"id": id_, "name": name or ""} if id_ else None


def profile_ref(row: dict) -> dict:
    return {k: row[k] for k in ("id", "kind", "display_name", "classification")}


def refs(conn: Conn, user: User, ids) -> dict:
    """{id: ProfileRef} for those of `ids` this reader may open. The rest are left out, and the caller says nothing."""
    wanted = list({i for i in ids if i})
    if not wanted:
        return {}
    rows = all_rows(conn, f"SELECT p.id, p.kind, p.display_name, p.classification FROM profile p WHERE p.id = ANY(%(ids)s) AND {access.VISIBLE}",
                    access.params(user, ids=wanted))
    return {r["id"]: profile_ref(r) for r in rows}


def holders(conn: Conn, user: User, pairs, *, other_than=None) -> dict:
    """{(type, norm): [ProfileRef]} of readable, unmerged profiles that hold each identifier as their own. Those that only say
    whose it is are in `ownership.marked`."""
    pairs = list({(t, n) for t, n in pairs})
    out: dict = {p: [] for p in pairs}
    if pairs:
        for r in all_rows(conn, f"""SELECT a.type, a.norm, p.id, p.kind, p.display_name, p.classification
                                      FROM unnest(%(t)s::text[], %(n)s::text[]) AS w(type, norm)
                                      JOIN account a ON a.type = w.type AND a.norm = w.norm JOIN profile p ON p.id = a.profile_id
                                     WHERE p.merged_into_id IS NULL AND a.held_by = 'ACTOR' AND p.id IS DISTINCT FROM %(x)s::uuid AND {access.VISIBLE}
                                       AND {access.ACCOUNT_SEEN}
                                     ORDER BY p.display_name""",
                          access.params(user, t=[p[0] for p in pairs], n=[p[1] for p in pairs], x=other_than)):
            out[(r["type"], r["norm"])].append(profile_ref(r))
    return out


def type_label(type_: str) -> str:
    return TYPES[type_].display_name if type_ in TYPES else type_


def item_cards(conn: Conn, rows: list[dict], user: User | None = None) -> list[dict]:
    """ItemCard for rows of `ITEM`, which `user` may open. Other items are counted only where that reader may open them
    too: a count that included the rest would say that a closed case holds the same file. Without a `user` only items on the
    same page with no stricter a label are counted, which anybody reading this one may open."""
    ids = [r["id"] for r in rows]
    if not ids:
        return []
    seen = f"s.classification <= %(clearance)s::tlp AND {access.VISIBLE}" if user else \
        "s.profile_id = i.profile_id AND s.classification <= i.classification"
    counts = {r["id"]: r for r in all_rows(conn, f"""
        SELECT i.id, (SELECT count(*) FROM item s JOIN profile p ON p.id = s.profile_id WHERE s.parent_id = i.id AND {seen}) AS children,
               (SELECT count(*) FROM item_identifier f WHERE f.item_id = i.id) AS identifiers,
               (SELECT count(*) FROM item s JOIN profile p ON p.id = s.profile_id
                 WHERE s.origin_group = i.origin_group AND s.id <> i.id AND {seen}) AS shared
               , (SELECT b.deleted_at IS NOT NULL FROM blob b WHERE b.id = coalesce(i.sealed_blob_id, i.blob_id)) AS original_deleted
          FROM item i WHERE i.id = ANY(%(ids)s)""", access.params(user, ids=ids) if user else {"ids": ids})}
    out = []
    for r in rows:
        n, gone = counts[r["id"]], r["purged_at"] is not None
        out.append({
            **{k: r[k] for k in ("id", "profile_id", "parent_id", "kind", "state", "title", "source_url", "relevance", "relevance_reason",
                                 "classification", "pinned", "branding", "processing", "captured_at", "occurred_at", "sealed_at", "purged_at", "created_at")},
            "excerpt": "" if gone else " ".join((r["text_body"] or r["description"])[:600].split())[:240],
            "processing_note": (r["derived"] or {}).get("note", ""),
            "has_image": r["display_blob_id"] is not None and not gone,
            "children": n["children"], "identifiers": n["identifiers"], "sources_shared_with": n["shared"],
            # What was linked as a dump is on the clock as well: its original goes, and the matches stay.
            "retention_until": r["retention_until"] if not gone and r["state"] != "SEALED" else None,
            "integrity_failed": r["integrity_failed_at"] is not None, "created_by": person(r["created_by"], r["created_by_name"]),
            # The force's own number for it, the offset its time of day was read at, and whether the clock took its original.
            "exhibit_ref": r.get("exhibit_ref") or "", "occurred_offset": r.get("occurred_offset"),
            "original_deleted": bool(n["original_deleted"]) and not gone})
    return out


def claim(row: dict) -> dict:
    """Claim, from a row that `claims.for_profile` or `claims.with_ceilings` prepared."""
    return {
        **{k: row[k] for k in ("id", "section", "label", "value", "stance", "key_judgement", "confidence", "reliability", "credibility",
                               "basis", "rationale", "graded_at", "cap", "cap_reasons", "to_raise", "may_raise", "lowered_from",
                               "lowered_reason", "has_open_contradiction", "contradiction_note", "stale", "last_reviewed_at", "observed_at",
                               "valid_from", "valid_to", "classification", "techniques", "hidden_items", "created_at")},
        "graded_by": person(row["graded_by"], row.get("graded_by_name")),
        "second_review": person(row["second_review_by"], row.get("second_review_name")),
        # original_deleted: the clock took the file this claim names, and its hash, listing and matches are what is left.
        "items": [{k: i[k] for k in ("id", "title", "kind", "state", "role", "note")} | {"original_deleted": bool(i.get("original_deleted"))}
                  for i in row["items"]]}


def ledger_rows(conn: Conn, user: User, rows: list[dict]) -> list[dict]:
    """LedgerRow. A profile the reader may not open is left out of the row, not the row out of the list."""
    from correl8 import audit
    from correl8.vocab import ACTIONS
    known = refs(conn, user, [r["profile_id"] for r in rows])
    # `audit.dressed` adds who exactly, what the object is called and, for auditors, where from: each as far as this reader may know.
    return audit.dressed(conn, user, [{"seq": r["seq"], "at": r["at"], "actor": r["actor_name"], "action": r["action"],
             "label": ACTIONS.get(r["action"], r["action"].replace("_", " ").capitalize()), "object_type": r["object_type"],
             "object_id": r["object_id"], "profile": known.get(r["profile_id"]), "detail": r["detail"]} for r in rows], rows)
