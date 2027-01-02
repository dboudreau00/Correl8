"""Accounts on forums: what a forum showed, on which day and in which evidence. docs/design/forums.md says why it is so.

Whoever runs a forum can change a user ID, a name, a join date and a post. So a sighting is never changed, an ID that changed is
two sightings and a reason, and nothing the forum controls can carry more than a low grade. An ID or a name that another profile
was seen with is a possible, and no alert, no tie and no grade comes of it.
"""
from __future__ import annotations

import datetime as dt
import unicodedata
from urllib.parse import urlsplit

from correl8 import access, claims, ledger, views
from correl8 import identifiers as ids
from correl8.accounts import TLP, User
from correl8.db import Conn, Jsonb, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.vocab import LABELS

MOST = 2000          # sightings of one account on a page or in a version, the newest. How many more there are is said
#: Reasons that a changed account is still the same one. Nobody who runs the forum can make these up; the rest they can.
OUTSIDE = ("SIGNED_KEY", "WALLET", "CONTACT", "PROVIDER", "SEIZED")
INSIDE = ("CAPTURES", "JOINED", "POSTS", "KEY_SHOWN", "STYLE", "STAFF")
#: What is compared from one sighting to the next, in the order it is said.
_TELLING = (("uid", "user ID"), ("handle", "name"), ("key_fpr", "PGP key"), ("joined_on", "join date"))

#: Sightings `s` of accounts `x` on profile `p` that this reader may see, and those that count.
SEEN = f"x.removed_at IS NULL AND s.removed_at IS NULL AND s.classification <= %(clearance)s::tlp AND p.merged_into_id IS NULL AND {access.VISIBLE}"
COUNTS = """EXISTS (SELECT 1 FROM item ci WHERE ci.id = s.item_id AND ci.profile_id = x.profile_id AND ci.state IN ('LINKED', 'SEALED')
              AND ci.origin <> 'CORREL8_EXPORT')"""
_ROW = f"""SELECT s.*, {COUNTS} AS counts, x.profile_id, x.forum, x.forum_norm, u.name AS created_by_name, i.title AS item_title, i.kind AS item_kind,
                  i.state AS item_state, i.classification AS item_label
             FROM forum_sighting s JOIN forum_account x ON x.id = s.account_id JOIN profile p ON p.id = x.profile_id
             JOIN app_user u ON u.id = s.created_by LEFT JOIN item i ON i.id = s.item_id AND i.profile_id = x.profile_id"""
FACTS = ("seen_at", "precision", "uid", "uid_norm", "handle", "handle_norm", "url", "status", "rank", "posts", "joined_on", "key_fpr", "note")


# -- as compared ------------------------------------------------------------------------------------------------

key = ids.forum_key


def user_id(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").split()).lower()


# -- reading ----------------------------------------------------------------------------------------------------

def _sighting(r: dict) -> dict:
    return {**{k: r[k] for k in ("id", "seen_at", "precision", "uid", "handle", "url", "status", "rank", "posts", "joined_on", "key_fpr", "note", "classification",
                                 "counts", "created_at")},
            "item": r["item_title"] is not None and {"id": r["item_id"], "title": r["item_title"], "kind": r["item_kind"], "state": r["item_state"]} or None,
            "created_by": views.person(r["created_by"], r["created_by_name"])}


def changes(rows: list[dict], links: list[dict]) -> list[dict]:
    """What differs from one sighting to the next, oldest first, each with the row of `links` that gives a reason, if any. What a page did not show is not
    a change. A reason covers what its author was shown and nothing else: the same field, from the same value to the same one, between its two sightings.
    So one that is taken back, or turns up late, neither widens a reason nor loses it."""
    out, last = [], {}
    place = {str(r["id"]): n for n, r in enumerate(rows)}
    spans = [(place[str(x["before_id"])], place[str(x["after_id"])], x) for x in links if str(x["before_id"]) in place and str(x["after_id"]) in place]
    for n, r in enumerate(rows):
        told: dict = {}
        for k, name in _TELLING:
            if r[k] and k in last and _same(k, last[k][k]) != _same(k, r[k]):
                was = last[k]
                why = next((x for a, b, x in spans if a <= place[str(was["id"])] and n <= b and any(
                    w["name"] == name and _same(k, w["was"]) == _same(k, was[k]) and _same(k, w["now"]) == _same(k, r[k]) for w in x["what"])), None)
                told.setdefault((was["id"], why and why["id"]), (was, why, []))[2].append({"name": name, "was": str(was[k]), "now": str(r[k])})
        for was, why, what in told.values():
            out.append({"before": was["id"], "after": r["id"], "from": was["seen_at"], "to": r["seen_at"], "ordered": _ordered(was, r), "what": what, "link": why})
        last |= {k: r for k, _ in _TELLING if r[k]}
    return out


def _ordered(a: dict, b: dict) -> bool:
    """Whether it is known which of two sightings came first. Of two on one day it is only when both have a time."""
    return str(a["seen_at"])[:10] != str(b["seen_at"])[:10] or a["precision"] == b["precision"] == "TIME" and a["seen_at"] != b["seen_at"]


def _same(k: str, v) -> str:
    return user_id(v) if k == "uid" else ids.handle(v) if k == "handle" else str(v)


def _firm(c: dict) -> bool:
    """Whether somebody outside the forum vouches for this change, on evidence."""
    return bool(c["link"]) and c["link"]["confidence"] != "LOW" and bool(set(c["link"]["basis"]) & set(OUTSIDE))


def doubts(rows: list[dict], moved: list[dict], remarks: int) -> list[str]:
    """What the other side would say, in words, so that nobody hears it there first."""
    out = []
    if bare := [name for _, name in _TELLING if name != "PGP key" and any(c["link"] is None and any(w["name"] == name for w in c["what"]) for c in moved)]:
        out.append(f"The {' and the '.join([', the '.join(bare[:-1]), bare[-1]] if bare[1:] else bare)} changed, and nothing on record says why this is still the same account.")
    if any(any(w["name"] == "PGP key" for w in c["what"]) and not _firm(c) for c in moved):
        out.append("The PGP key changed. The account may have been sold or taken over.")
    if not all(c["ordered"] for c in moved):
        out.append("What was seen on one day differs, and the order is not known.")
    if remarks:
        out.append("Staff of this forum are on record for changing or selling accounts.")
    if rows and not (moved and all(map(_firm, moved))):
        out.append("All of this is what the forum showed, and whoever runs it can change it.")
    return out


def _links(conn: Conn, account_ids: list, top: str) -> dict:
    """{account: reasons}, the newest first. One that rests on evidence above `top` is absent. Without accepted evidence on the account's own page a reason
    carries a low grade, whatever its author gave it: nothing is rewritten for that, and it counts again when the evidence does."""
    out: dict = {}
    for r in all_rows(conn, """SELECT k.*, u.name AS created_by_name, i.title AS item_title, i.kind AS item_kind, i.state AS item_state,
                                      greatest(b.classification, a.classification, i.classification) AS label,
                                      coalesce(i.state IN ('LINKED', 'SEALED') AND i.origin <> 'CORREL8_EXPORT' AND i.profile_id = x.profile_id, false) AS held
                                 FROM forum_link k JOIN app_user u ON u.id = k.created_by JOIN forum_account x ON x.id = k.account_id
                                 JOIN forum_sighting b ON b.id = k.before_id JOIN forum_sighting a ON a.id = k.after_id LEFT JOIN item i ON i.id = k.item_id
                                WHERE k.account_id = ANY(%s) AND k.removed_at IS NULL AND (i.id IS NULL OR i.classification <= %s::tlp)
                                ORDER BY k.created_at DESC, k.id""", (account_ids, top)):
        out.setdefault(r["account_id"], []).append(r | {"given": r["confidence"], "confidence": r["confidence"] if r["held"] else "LOW"})
    return out


def _remarks(conn: Conn, user: User, norms) -> dict:
    """{forum: [{id, reason, classification, by, at}]} of what is known of its staff, as far as this reader is cleared."""
    out: dict = {}
    for r in all_rows(conn, """SELECT m.*, u.name FROM forum_remark m JOIN app_user u ON u.id = m.created_by
                                WHERE m.forum_norm = ANY(%s) AND m.removed_at IS NULL AND m.classification <= %s::tlp ORDER BY m.created_at, m.id""",
                      (list(norms), user.clearance)):
        out.setdefault(r["forum_norm"], []).append({**{k: r[k] for k in ("id", "reason", "classification")}, "by": views.person(r["created_by"], r["name"]),
                                                    "at": r["created_at"]})
    return out


def _elsewhere(conn: Conn, user: User, account_ids: list) -> dict:
    """{account: [{profile, what, seen_at}]}: other profiles seen on the same forum under the same ID or name. Possibles, and no more."""
    out: dict = {}
    for r in all_rows(conn, f"""SELECT m.account_id AS mine, p.id, p.kind, p.display_name, p.classification, bool_or(m.uid_norm <> '' AND m.uid_norm = s.uid_norm) AS by_id,
                                       bool_or(m.handle_norm <> '' AND m.handle_norm = s.handle_norm) AS by_name, max(s.seen_at) AS seen_at
                                  FROM forum_sighting m JOIN forum_account a ON a.id = m.account_id
                                  JOIN forum_account x ON x.forum_norm = a.forum_norm AND x.profile_id <> a.profile_id JOIN forum_sighting s ON s.account_id = x.id
                                       AND (m.uid_norm <> '' AND m.uid_norm = s.uid_norm OR m.handle_norm <> '' AND m.handle_norm = s.handle_norm)
                                  JOIN profile p ON p.id = x.profile_id
                                 WHERE m.account_id = ANY(%(ids)s) AND m.removed_at IS NULL AND m.classification <= %(clearance)s::tlp AND {SEEN}
                                 GROUP BY 1, p.id ORDER BY p.display_name, p.id LIMIT 500""", access.params(user, ids=account_ids)) if account_ids else []:
        what = [w for w, hit in (("user ID", r["by_id"]), ("name", r["by_name"])) if hit]
        out.setdefault(r["mine"], []).append({"profile": views.profile_ref(r), "what": what, "seen_at": r["seen_at"]})
    # And those that have the ID as an identifier with this forum, which is compared alike.
    for r in all_rows(conn, f"""SELECT m.account_id AS mine, p.id, p.kind, p.display_name, p.classification, max(coalesce(a.last_seen::timestamptz, a.created_at)) AS seen_at
                                  FROM forum_sighting m JOIN forum_account x ON x.id = m.account_id
                                  JOIN account a ON a.type = 'FORUM_UID' AND a.norm = x.forum_norm || ' ' || m.uid_norm AND a.held_by = 'ACTOR' AND a.profile_id <> x.profile_id
                                  JOIN profile p ON p.id = a.profile_id LEFT JOIN item i ON i.id = a.item_id
                                 WHERE m.account_id = ANY(%(ids)s) AND m.uid_norm <> '' AND m.removed_at IS NULL AND m.classification <= %(clearance)s::tlp
                                   AND (i.id IS NULL OR i.classification <= %(clearance)s::tlp) AND p.merged_into_id IS NULL AND {access.VISIBLE}
                                 GROUP BY 1, p.id ORDER BY p.display_name, p.id LIMIT 500""", access.params(user, ids=account_ids)) if account_ids else []:
        known = out.setdefault(r["mine"], [])
        if not any(str(o["profile"]["id"]) == str(r["id"]) and "user ID" in o["what"] for o in known):
            known.append({"profile": views.profile_ref(r), "what": ["user ID"], "seen_at": r["seen_at"]})
    return out


def _accounts(conn: Conn, user: User, where: str, **more) -> list[dict]:
    """ForumAccount[]. One whose sightings are all closed to this reader is absent: nothing says that it is there."""
    rows = all_rows(conn, f"""SELECT * FROM ({_ROW.replace("SELECT s.*,", "SELECT s.*, row_number() OVER w AS nth, count(*) OVER (PARTITION BY x.id) AS of_all,", 1)}
                               WHERE {where} AND {SEEN} WINDOW w AS (PARTITION BY x.id ORDER BY s.seen_at DESC, s.created_at DESC, s.id DESC)) y
                               WHERE nth <= {MOST} ORDER BY seen_at, created_at, id""", access.params(user, **more))
    by: dict = {}
    for r in rows:
        by.setdefault(r["account_id"], []).append(r)
    heads = {r["id"]: r for r in all_rows(conn, "SELECT * FROM forum_account WHERE id = ANY(%s)", (list(by),))}
    # A note on the account was written with its first sighting, and is as closed as that.
    noted = {r["account_id"] for r in all_rows(conn, """SELECT DISTINCT ON (account_id) account_id, classification <= %s::tlp AS open FROM forum_sighting
                                                         WHERE account_id = ANY(%s) ORDER BY account_id, created_at, id""", (user.clearance, list(by))) if r["open"]}
    links = _links(conn, list(by), user.clearance)
    remarks, others = _remarks(conn, user, {h["forum_norm"] for h in heads.values()}), _elsewhere(conn, user, list(by))
    out = []
    for id_, seen in by.items():
        h, said = heads[id_], remarks.get(heads[id_]["forum_norm"], [])
        moved = [c | {"link": _reason(c["link"])} for c in changes(seen, links.get(id_, []))]
        out.append({"id": id_, "forum": h["forum"], "note": h["note"] if id_ in noted else "", "earlier": seen[0]["of_all"] - len(seen), "created_at": h["created_at"], "sightings": [_sighting(r) for r in reversed(seen)], "changes": moved[::-1],
                    "doubts": doubts(seen, moved, len(said)), "remarks": said, "possible": others.get(id_, [])})
    return sorted(out, key=lambda a: (a["forum"].lower(), a["created_at"]))


def _reason(x: dict | None) -> dict | None:
    return x and {**{k: x[k] for k in ("id", "basis", "confidence", "given", "reason")}, "by": views.person(x["created_by"], x["created_by_name"]), "at": x["created_at"],
                  "item": {"id": x["item_id"], "title": x["item_title"], "kind": x["item_kind"], "state": x["item_state"]} if x["item_id"] else None}


def for_profile(conn: Conn, user: User, profile_id) -> list[dict]:
    """ForumAccount[] of a page the caller has opened."""
    return _accounts(conn, user, "x.profile_id = %(pid)s", pid=profile_id)


def names(conn: Conn, user: User) -> list[str]:
    """Forums this reader has seen named, to choose from."""
    return [r["forum"] for r in all_rows(conn, f"""SELECT DISTINCT ON (x.forum_norm) x.forum FROM forum_account x JOIN forum_sighting s ON s.account_id = x.id
                                                     JOIN profile p ON p.id = x.profile_id WHERE {SEEN} ORDER BY x.forum_norm, x.created_at LIMIT 500""", access.params(user))]


def find(conn: Conn, user: User, words: list[str]) -> list[dict]:
    """[{profile, forum, uid, handle, seen_at}] for user IDs, names or addresses of profiles on a forum, newest first."""
    wanted = list({w for t in words[:500] for w in (user_id(t), ids.handle(t)) if w})
    return [{"profile": views.profile_ref(r), **{k: r[k] for k in ("forum", "uid", "handle", "seen_at")}} for r in all_rows(conn, f"""
        SELECT DISTINCT ON (x.id, s.uid_norm, s.handle_norm) p.id, p.kind, p.display_name, p.classification, x.forum, s.uid, s.handle, s.seen_at
          FROM forum_sighting s JOIN forum_account x ON x.id = s.account_id JOIN profile p ON p.id = x.profile_id
         WHERE (s.uid_norm = ANY(%(w)s) OR s.handle_norm = ANY(%(w)s) OR s.url = ANY(%(raw)s)) AND {SEEN}
         ORDER BY x.id, s.uid_norm, s.handle_norm, s.seen_at DESC LIMIT 100""", access.params(user, w=wanted, raw=[t.strip() for t in words[:500]]))] if wanted else []


# -- writing ----------------------------------------------------------------------------------------------------

def _when(at: dt.datetime, precision: str) -> dt.datetime:
    at = (at if at.tzinfo else at.replace(tzinfo=dt.UTC)).astimezone(dt.UTC)
    if not 1990 <= at.year or at > dt.datetime.now(dt.UTC) + dt.timedelta(days=1):
        raise invalid("Give the day the forum showed this. It cannot be in the future.")
    return at if precision == "TIME" else at.replace(hour=0, minute=0, second=0, microsecond=0)


def _facts(given: dict) -> dict:
    out = {k: " ".join((given.get(k) or "").split())[:n] for k, n in (("uid", 200), ("handle", 200), ("rank", 200))}
    out |= {"uid_norm": user_id(out["uid"]), "handle_norm": ids.handle(out["handle"]), "url": (given.get("url") or "").strip(), "note": (given.get("note") or "").strip(),
            "status": given.get("status") or "UNKNOWN", "posts": given.get("posts"), "joined_on": given.get("joined_on"), "precision": given.get("precision") or "DAY"}
    if out["handle"] and not out["handle_norm"]:
        raise invalid("That name holds nothing that can be compared.")
    if not (out["uid"] or out["handle"] or out["url"]):
        raise invalid("Give what the forum showed: a user ID, a name, or the address of the page.")
    if out["url"]:
        try:
            parts = urlsplit(out["url"])
        except ValueError:
            parts = None
        if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
            raise invalid("The address of the page starts with http:// or https://.")
    if given.get("key_fpr") and not (found := ids.make("PGP_FPR", given["key_fpr"])):
        raise invalid("A PGP fingerprint has 40 or 64 digits and letters a to f. Check that all of it was copied.")
    out["key_fpr"] = found.norm if given.get("key_fpr") else ""
    if out["status"] not in LABELS["forum_status"]:
        raise invalid("Choose what the forum said of the account.")
    out["seen_at"] = _when(given["seen_at"], out["precision"])
    if out["joined_on"] and out["joined_on"] > dt.datetime.now(dt.UTC).date():
        raise invalid("A join date cannot be in the future.")
    return out


def _evidence(conn: Conn, user: User, home: dict, item_id) -> str:
    """Checks the item, and gives its label."""
    if item_id is None:
        return "CLEAR"
    row = one(conn, """SELECT title, state, origin, classification FROM item WHERE id = %s AND profile_id = %s AND purged_at IS NULL AND classification <= %s::tlp""",
              (item_id, home["id"], user.clearance))
    if row is None:
        raise not_found("That item")
    if row["origin"] == "CORREL8_EXPORT":
        raise conflict(f"“{row['title']}” was exported by Correl8. Its own output cannot be used as evidence.")
    if row["state"] == "RULED_OUT":
        raise conflict(f"“{row['title']}” was ruled out for {home['display_name']}. Choose another item, or return it to possible first.")
    return row["classification"]


def _write(conn: Conn, user: User, home: dict, account: dict, given: dict, item_id, classification: str | None) -> dict:
    facts = _facts(given)
    label = access.strictest(classification or home["classification"], home["classification"], _evidence(conn, user, home, item_id))
    access.need_clearance(user, label)
    if value(conn, """SELECT 1 FROM forum_sighting s WHERE s.account_id = %(a)s AND s.removed_at IS NULL AND s.classification <= %(clearance)s::tlp AND s.seen_at = %(seen_at)s
                         AND (s.uid_norm, s.handle_norm, s.url, s.status) = (%(uid_norm)s, %(handle_norm)s, %(url)s, %(status)s)
                         AND s.item_id IS NOT DISTINCT FROM %(item)s::uuid""", access.params(user, a=account["id"], item=item_id, **facts)):
        raise conflict("That sighting is on record already.")
    columns = facts | {"account_id": account["id"], "item_id": item_id, "classification": label, "created_by": user.id}
    row = one(conn, f"INSERT INTO forum_sighting ({', '.join(columns)}) VALUES ({', '.join(f'%({k})s' for k in columns)}) RETURNING *", columns)
    ledger.record(conn, user, "FORUM_SEEN", "forum_sighting", row["id"], home["id"], forum=account["forum"], status=row["status"],
                  **{k: row[k] for k in ("uid", "handle", "url") if row[k]}, seen_at=row["seen_at"].isoformat(), **({"item": str(item_id)} if item_id else {}))
    return row


def add(conn: Conn, user: User, profile_id, *, forum: str, item_id=None, classification: str | None = None, text: str | None = None, relevance: str | None = None,
        reason: str = "", account_note: str = "", **given) -> dict:
    """ForumAccount, with what was first seen of it. `text` is what was pasted of the page, kept as the item the sighting rests on."""
    name = " ".join((forum or "").split())[:100]
    if not key(name):
        raise invalid("Say which forum it is, by its name or its address.")
    if text and text.strip():
        from correl8 import payments
        item_id = payments.keep(conn, user, profile_id, text, relevance, reason)["id"]
    home = access.open_profile(conn, user, profile_id, write=True)
    facts = _facts(given)
    for r in all_rows(conn, f"""SELECT s.uid, s.handle FROM forum_sighting s JOIN forum_account x ON x.id = s.account_id JOIN profile p ON p.id = x.profile_id
                                 WHERE x.profile_id = %(pid)s AND x.forum_norm = %(f)s AND {SEEN}
                                   AND (s.uid_norm <> '' AND s.uid_norm = %(u)s OR %(u)s = '' AND s.handle_norm <> '' AND s.handle_norm = %(h)s) LIMIT 1""",
                      access.params(user, pid=home["id"], f=key(name), u=facts["uid_norm"], h=facts["handle_norm"])):
        raise conflict(f"{r['uid'] or r['handle']} on {name} is on this profile already. Add what you saw to that account.")
    account = one(conn, "INSERT INTO forum_account (profile_id, forum, forum_norm, note, created_by) VALUES (%s, %s, %s, %s, %s) RETURNING *",
                  (home["id"], name, key(name), (account_note or "").strip()[:2000], user.id))
    ledger.record(conn, user, "FORUM_ACCOUNT_ADDED", "forum_account", account["id"], home["id"], forum=name)
    _write(conn, user, home, account, given, item_id, classification)
    access.touched(conn, home["id"])
    return _one(conn, user, account["id"])


def _one(conn: Conn, user: User, account_id) -> dict:
    found = _accounts(conn, user, "x.id = %(id)s", id=account_id)
    if not found:
        raise not_found("That forum account")
    return found[0]


def _open(conn: Conn, user: User, account_id) -> tuple[dict, dict]:
    """(the account, its page), both locked, with every profile whose finished version holds it."""
    _one(conn, user, account_id)
    access.need_writer(user)
    page = value(conn, "SELECT profile_id FROM forum_account WHERE id = %s", (account_id,))
    claims.lock_reach(conn, other_ids=[account_id], profile_ids=[page])
    home = access.open_profile(conn, user, page, write=True)
    row = one(conn, "SELECT * FROM forum_account WHERE id = %s AND profile_id = %s AND removed_at IS NULL FOR NO KEY UPDATE", (account_id, home["id"]))
    if row is None:
        raise conflict("Somebody moved or removed that account a moment ago. Open the page again.")
    return row, home


def see(conn: Conn, user: User, account_id, *, item_id=None, classification: str | None = None, text: str | None = None, relevance: str | None = None, reason: str = "",
        **given) -> dict:
    """One more sighting. What was seen before stays as it was written. Reports that gave the account as it was are marked superseded when it reads otherwise now."""
    if text and text.strip():
        from correl8 import payments
        page = _one(conn, user, account_id) and value(conn, "SELECT profile_id FROM forum_account WHERE id = %s", (account_id,))
        item_id = payments.keep(conn, user, page, text, relevance, reason)["id"]
    account, home = _open(conn, user, account_id)
    _write(conn, user, home, account, given, item_id, classification)
    conn.execute("UPDATE forum_account SET updated_at = now() WHERE id = %s", (account["id"],))
    if value(conn, "SELECT state IN ('LINKED', 'SEALED') FROM item WHERE id = %s", (item_id,)):      # otherwise it counts for nothing yet
        claims.supersede(conn, user, other_ids=[account["id"]], why="a forum account was seen again")
    access.touched(conn, home["id"])
    return _one(conn, user, account["id"])


def take_back(conn: Conn, user: User, sighting_id, reason: str) -> dict | None:
    """A sighting that was a slip. It stays in the record with the reason. With its last one the account leaves the page, and None is returned."""
    if not reason.strip():
        raise invalid("Say why it is taken back. The record keeps it.")
    row = one(conn, f"{_ROW} WHERE s.id = %(id)s AND {SEEN}", access.params(user, id=sighting_id))
    if row is None:
        raise not_found("That sighting")
    account, home = _open(conn, user, row["account_id"])
    conn.execute("UPDATE forum_sighting SET removed_at = now(), removed_by = %s, removed_reason = %s WHERE id = %s AND removed_at IS NULL",
                 (user.id, reason.strip()[:2000], row["id"]))
    conn.execute("UPDATE forum_link SET removed_at = now() WHERE removed_at IS NULL AND %s IN (before_id, after_id)", (row["id"],))
    left = value(conn, "SELECT count(*) FROM forum_sighting WHERE account_id = %s AND removed_at IS NULL", (account["id"],))
    conn.execute("UPDATE forum_account SET updated_at = now(), removed_at = CASE WHEN %s THEN now() END WHERE id = %s", (not left, account["id"]))
    ledger.record(conn, user, "FORUM_TAKEN_BACK", "forum_sighting", row["id"], home["id"], forum=account["forum"], reason=reason.strip()[:2000],
                  **{k: row[k] for k in ("uid", "handle", "url") if row[k]}, **({"item": str(row["item_id"])} if row["item_id"] else {}))
    claims.supersede(conn, user, other_ids=[account["id"], row["id"]], why="a sighting on a forum was taken back")
    access.touched(conn, home["id"])
    try:
        return _one(conn, user, account["id"])
    except Refused:
        return None


def link(conn: Conn, user: User, account_id, *, before, after, basis: list[str], confidence: str, reason: str, item_id=None, what: list[str] | None = None) -> dict:
    """Why it is the same account after a change. Only what the forum cannot forge, shown by accepted evidence, carries more than a low grade: the database
    holds that too. `what` names the fields that are meant, where some of a change have a reason already."""
    account, home = _open(conn, user, account_id)
    basis = list(dict.fromkeys(basis))
    if not basis or set(basis) - set(OUTSIDE) - set(INSIDE):
        raise invalid("Choose what shows that it is the same account.")
    if not reason.strip():
        raise invalid("Say what shows it, in words somebody else can check.")
    if confidence != "LOW" and not set(basis) & set(OUTSIDE):
        raise conflict("Whoever runs the forum could have made all of that, so it carries a low grade at most.",
                       [f"{LABELS['forum_basis'][b]} would carry more." for b in OUTSIDE])
    _evidence(conn, user, home, item_id)
    if confidence != "LOW" and value(conn, "SELECT state IN ('LINKED', 'SEALED') FROM item WHERE id = %s", (item_id,)) is not True:
        raise conflict("Above low, it has to rest on accepted evidence. Choose the item that shows it, or keep the grade low.")
    shown = [c for c in _one(conn, user, account["id"])["changes"] if (str(c["before"]), str(c["after"])) == (str(before), str(after))
             and (what is None or {w["name"] for w in c["what"]} == set(what))]
    if not shown:
        raise conflict("Nothing changed between those two sightings now. Look at the account again.")
    meant = min(shown, key=lambda c: c["link"] is not None)
    if meant["link"]:
        conn.execute("UPDATE forum_link SET removed_at = now() WHERE id = %s AND removed_at IS NULL", (meant["link"]["id"],))
    row = one(conn, """INSERT INTO forum_link (account_id, before_id, after_id, what, item_id, basis, confidence, reason, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              (account["id"], before, after, Jsonb(meant["what"]), item_id, basis, confidence, reason.strip()[:4000], user.id))
    ledger.record(conn, user, "FORUM_LINKED", "forum_link", row["id"], home["id"], forum=account["forum"], what=[w["name"] for w in meant["what"]], basis=basis,
                  confidence=confidence, reason=reason.strip()[:2000], **({"item": str(item_id)} if item_id else {}))
    claims.supersede(conn, user, other_ids=[account["id"]], why="why a forum account is the same one was said anew")
    access.touched(conn, home["id"])
    return _one(conn, user, account["id"])


def unlink(conn: Conn, user: User, link_id) -> dict:
    account_id = value(conn, "SELECT account_id FROM forum_link WHERE id = %s AND removed_at IS NULL", (link_id,))
    seen = _accounts(conn, user, "x.id = %(id)s", id=account_id) if account_id else []
    if not any(c["link"] and str(c["link"]["id"]) == str(link_id) for a in seen for c in a["changes"]):
        raise not_found("That reason")
    account, home = _open(conn, user, account_id)
    conn.execute("UPDATE forum_link SET removed_at = now() WHERE id = %s AND removed_at IS NULL", (link_id,))
    ledger.record(conn, user, "FORUM_UNLINKED", "forum_link", link_id, home["id"], forum=account["forum"])
    claims.supersede(conn, user, other_ids=[account["id"]], why="the reason that a forum account is the same one was taken back")
    access.touched(conn, home["id"])
    return _one(conn, user, account["id"])


def remark(conn: Conn, user: User, account_id, reason: str, classification: str | None = None) -> dict:
    """That a forum's staff change or sell accounts. Everybody cleared for the label reads it beside every account on that forum."""
    _one(conn, user, account_id)
    beside = _beside(conn, value(conn, "SELECT forum_norm FROM forum_account WHERE id = %s", (account_id,)))
    claims.lock_reach(conn, other_ids=[account_id, *beside])          # every finished version that will have to say it, before any page is held
    account, home = _open(conn, user, account_id)
    if not reason.strip():
        raise invalid("Say what is known, and from where.")
    if home["visibility"] == "RESTRICTED":
        raise conflict("Only named people may open this profile, and a remark on a forum is read by everybody cleared for it. Make it on another account of that forum.")
    label = access.strictest(classification or home["classification"], home["classification"])
    access.need_clearance(user, label)
    id_ = value(conn, "INSERT INTO forum_remark (forum, forum_norm, reason, classification, created_by) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (account["forum"], account["forum_norm"], reason.strip()[:4000], label, user.id))
    ledger.record(conn, user, "FORUM_REMARKED", "forum_remark", id_, home["id"], forum=account["forum"], reason=reason.strip()[:2000])
    claims.supersede(conn, user, other_ids=_beside(conn, account["forum_norm"], label), why="something was noted of a forum's staff")
    return _one(conn, user, account["id"])


def _beside(conn: Conn, norm: str, label: str = "CLEAR") -> list:
    """Accounts on this forum whose reports say what is known of its staff under that label."""
    return [r["id"] for r in all_rows(conn, """SELECT x.id FROM forum_account x JOIN profile p ON p.id = x.profile_id
                                                WHERE x.forum_norm = %s AND x.removed_at IS NULL AND p.classification >= %s::tlp""", (norm, label))]


def unremark(conn: Conn, user: User, remark_id) -> None:
    """Its author takes it back, or an administrator does."""
    access.need_writer(user)
    row = one(conn, "SELECT * FROM forum_remark WHERE id = %s AND removed_at IS NULL AND classification <= %s::tlp FOR UPDATE", (remark_id, user.clearance))
    if row is None:
        raise not_found("That remark")
    if row["created_by"] != user.id and user.role != "ADMIN":
        raise Refused(403, "Only the person who made that remark, or an administrator, can take it back.")
    conn.execute("UPDATE forum_remark SET removed_at = now(), removed_by = %s WHERE id = %s", (user.id, row["id"]))
    ledger.record(conn, user, "FORUM_UNREMARKED", "forum_remark", row["id"], forum=row["forum"])
    beside = _beside(conn, row["forum_norm"], row["classification"])
    claims.lock_reach(conn, other_ids=beside)
    claims.supersede(conn, user, other_ids=beside, why="a note on a forum's staff was taken back")


# -- when what it rests on goes ---------------------------------------------------------------------------------

def unsupported(conn: Conn, item_ids) -> list:
    """Accounts with a sighting on these items that no longer counts, or a reason that rests on one."""
    these = [str(i) for i in item_ids]
    return [r["id"] for r in all_rows(conn, f"""SELECT x.id FROM forum_sighting s JOIN forum_account x ON x.id = s.account_id
                                                  WHERE x.removed_at IS NULL AND s.removed_at IS NULL AND s.item_id = ANY(%s::uuid[]) AND NOT {COUNTS}
                                                 UNION SELECT k.account_id FROM forum_link k WHERE k.removed_at IS NULL AND k.item_id = ANY(%s::uuid[])""", (these, these))]


def supported(conn: Conn, item_id) -> list:
    """Accounts that read otherwise now that this item is accepted."""
    return [r["account_id"] for r in all_rows(conn, """SELECT account_id FROM forum_sighting WHERE item_id = %(i)s AND removed_at IS NULL
                                                        UNION SELECT account_id FROM forum_link WHERE item_id = %(i)s AND removed_at IS NULL""", {"i": item_id})]


def follow(conn: Conn, actor, source, new, item_ids, why: str) -> None:
    """Part of a profile becomes another. An account goes where its evidence goes, when all of that goes."""
    for r in all_rows(conn, """UPDATE forum_account x SET profile_id = %(new)s, updated_at = now() WHERE x.profile_id = %(source)s AND x.removed_at IS NULL
                                AND EXISTS (SELECT 1 FROM forum_sighting s WHERE s.account_id = x.id AND s.item_id IS NOT NULL AND s.removed_at IS NULL)
                                AND NOT EXISTS (SELECT 1 FROM forum_sighting s WHERE s.account_id = x.id AND s.removed_at IS NULL
                                                 AND (s.item_id IS NULL OR s.item_id <> ALL(%(items)s::uuid[]))) RETURNING x.id, x.forum""",
                      {"new": new, "source": source, "items": [str(i) for i in item_ids]}):
        for page in (source, new):
            ledger.record(conn, actor, "FORUM_ACCOUNT_MOVED", "forum_account", r["id"], page, forum=r["forum"], reason=why)
    # And what was seen since in an item of the page it has left now.
    parted = all_rows(conn, """SELECT s.item_id FROM forum_sighting s JOIN forum_account x ON x.id = s.account_id JOIN item i ON i.id = s.item_id
                                WHERE x.profile_id IN (%s, %s) AND i.profile_id <> x.profile_id AND s.removed_at IS NULL""", (source, new))
    let_go(conn, actor, [*item_ids, *(r["item_id"] for r in parted)], why)


def let_go(conn: Conn, actor, item_ids, why: str) -> None:
    """These items left the page an account is on, so what was seen in them rests on them no longer."""
    for r in all_rows(conn, """UPDATE forum_sighting s SET item_id = NULL FROM forum_account x, item i WHERE x.id = s.account_id AND i.id = s.item_id
                                AND s.item_id = ANY(%s::uuid[]) AND i.profile_id <> x.profile_id AND s.removed_at IS NULL RETURNING s.id, x.profile_id, i.id AS item""",
                      ([str(i) for i in item_ids],)):
        ledger.record(conn, actor, "FORUM_UNSUPPORTED", "forum_sighting", r["id"], r["profile_id"], item=str(r["item"]), reason=why)


# -- in a version ---------------------------------------------------------------------------------------------

def frozen(conn: Conn, page: dict, top: str) -> tuple[list[dict], set]:
    """(accounts, ids of the items they rest on) for a version: what was seen on accepted evidence, and what changed between those sightings."""
    rows = all_rows(conn, f"""SELECT * FROM (SELECT s.*, greatest(s.classification, i.classification, %(c)s::tlp) AS label, x.forum, x.forum_norm, x.created_at AS begun,
                                                    row_number() OVER (PARTITION BY x.id ORDER BY s.seen_at DESC, s.created_at DESC, s.id DESC) AS nth,
                                                    count(*) OVER (PARTITION BY x.id) AS of_all FROM forum_sighting s
                                JOIN forum_account x ON x.id = s.account_id JOIN item i ON i.id = s.item_id
                               WHERE x.profile_id = %(id)s AND x.removed_at IS NULL AND s.removed_at IS NULL AND {COUNTS}
                                 AND greatest(s.classification, i.classification, %(c)s::tlp) <= %(top)s::tlp) y
                               WHERE nth <= {MOST} ORDER BY lower(forum), begun, account_id, seen_at, created_at, id""",
                    {"id": page["id"], "c": page["classification"], "top": top})
    by: dict = {}
    for r in rows:
        by.setdefault(r["account_id"], []).append(r)
    links, rests = _links(conn, list(by), top), {r["item_id"] for r in rows}
    said = {r["forum_norm"] for r in all_rows(conn, "SELECT DISTINCT forum_norm FROM forum_remark WHERE removed_at IS NULL AND classification <= %s::tlp",
                                              (page["classification"],))}
    out = []
    for id_, seen in by.items():
        moved = []
        for c in changes(seen, links.get(id_, [])):
            x = c["link"]
            moved.append(c | {"link": x and {**{k: x[k] for k in ("id", "basis", "confidence", "reason", "what")}, "before": x["before_id"], "after": x["after_id"],
                                             "by": x["created_by_name"], "item_id": x["item_id"] if x["held"] else None, "classification": access.strictest(x["label"], page["classification"])}})
            rests |= {x["item_id"]} if x and x["held"] else set()
        remarked = seen[0]["forum_norm"] in said
        out.append({"id": id_, "forum": seen[0]["forum"], "classification": access.strictest(*(r["label"] for r in seen)), "remarked": remarked,
                    "earlier": seen[0]["of_all"] - len(seen), "doubts": doubts(seen, moved, remarked), "changes": moved,
                    "sightings": [{**{k: r[k] for k in ("id", "seen_at", "precision", "uid", "handle", "url", "status", "rank", "posts", "joined_on", "key_fpr", "note",
                                                        "item_id", "created_at")}, "classification": r["label"]} for r in seen]})
    return out, rests


def moved(conn: Conn, page: dict, then: list[dict], top: str = "RED") -> int:
    """How many of a version's accounts no longer read as they did in it, as far as somebody cleared for `top` can tell."""
    from correl8.jsonutil import plain
    now = {a["id"]: a for a in plain(frozen(conn, page, top)[0])} if then else {}
    told = lambda a: (a["forum"], a["remarked"], [{k: s[k] for k in s if k != "classification"} for s in a["sightings"]], sorted(  # noqa: E731
        (c["before"], c["after"], [(w["name"], w["was"], w["now"]) for w in c["what"]], c["link"] and [c["link"][k] for k in ("basis", "confidence", "reason")] or []) for c in a["changes"]))
    return sum(a["id"] not in now or told(now[a["id"]]) != told(a) for a in then)


def low(accounts: list[dict], top: str) -> list[dict]:
    """Those of a version's accounts that an output up to this label may carry, each with only the sightings that fit, and the changes between those."""
    out = []
    for a in accounts:
        seen = [s for s in a["sightings"] if TLP.index(s["classification"]) <= TLP.index(top)]
        if seen:
            # Worked out again between the sightings that are left: one in the middle must not take the change with it. A version from before 0.6.0
            # holds no more of a reason than the pair it stands between.
            links = {}
            for c in a["changes"]:
                if x := c["link"]:
                    links[x.get("id", c["before"] + c["after"])] = {"id": x.get("id", c["before"] + c["after"]), "before_id": x.get("before", c["before"]),
                                                                    "after_id": x.get("after", c["after"]), "what": x.get("what", c["what"]), "said": x}
            fits = [x for x in links.values() if TLP.index(x["said"].get("classification", "CLEAR")) <= TLP.index(top)]
            whole = len(seen) == len(a["sightings"]) and len(fits) == len(links)
            moved_ = a["changes"] if whole else [c | {"link": c["link"] and c["link"]["said"]} for c in changes(seen, fits)]
            out.append(a | {"sightings": seen, "changes": moved_, "classification": access.strictest(*(s["classification"] for s in seen)),
                            "doubts": a["doubts"] if whole else doubts(seen, moved_, a["remarked"])})
    return out


# -- timeline and table -------------------------------------------------------------------------------------------

def day(s: dict):
    return s["seen_at"].date() if s["precision"] == "DAY" else s["seen_at"]


def who(s: dict) -> str:
    """As the forum gave it: a name and a user ID, as far as it showed them."""
    return " ".join(x for x in (s["handle"], f"(user ID {s['uid']})" if s["uid"] and s["handle"] else f"user ID {s['uid']}" if s["uid"] else "") if x) or s["url"]


def timeline(conn: Conn, user: User, profile_id) -> list[tuple]:
    """(when, title, detail, account id, whether it counts) for each first sighting, and for each later one that read otherwise."""
    out = []
    for a in for_profile(conn, user, profile_id):
        told: dict = {}
        for c in reversed(a["changes"]):
            told.setdefault(c["after"], []).extend(c["what"])
        status = None
        for n, s in enumerate(reversed(a["sightings"])):
            what, turned = told.get(s["id"]), s["status"] not in ("UNKNOWN", status)
            status = s["status"] if s["status"] != "UNKNOWN" else status
            if n == 0:
                out.append((day(s), f"{a['forum']} showed {who(s)}", LABELS["forum_status"][s["status"]], a["id"], s["counts"]))
            elif what or turned:
                words = ". ".join([*([LABELS["forum_status"][s["status"]]] if turned else []), *(f"The {w['name']} was {w['was']} and is {w['now']}" for w in what or ())])
                out.append((day(s), f"{a['forum']} showed something else for {who(s)}", words, a["id"], s["counts"]))
    return out


HEADER = ("forum", "seen", "user_id", "name", "address", "status", "rank", "posts", "joined", "pgp_key", "evidence", "counts", "note", "label", "recorded_by", "recorded_at")


def table(conn: Conn, user: User, profile_id) -> list[list]:
    """One row for each sighting, for the CSV."""
    return [[a["forum"], day(s), s["uid"], s["handle"], s["url"], LABELS["forum_status"][s["status"]], s["rank"], s["posts"], s["joined_on"], s["key_fpr"],
             s["item"]["title"] if s["item"] else "", s["counts"], s["note"], LABELS["tlp"][s["classification"]], s["created_by"]["name"], s["created_at"]]
            for a in for_profile(conn, user, profile_id) for s in reversed(a["sightings"])]
