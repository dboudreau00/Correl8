"""Payments: value that moved from one identifier to another.

A payment is recorded on one profile and rests on that profile's material. Until an accepted item supports it, it is shown
there and counts nowhere else. Its ends are identifiers. Whose they are is looked up for each reader when it is read, so a
wallet that gets a profile later joins its payments by itself, and an end held by a profile the reader may not open looks
exactly like one nobody holds. That is also why no payment is hidden for the sake of an end: whoever could make one
disappear by naming an address in it would know that somebody has that address on a closed page.
"""
from __future__ import annotations

import datetime as dt
import decimal
import re
from collections import Counter

from correl8 import access, claims, ledger, ownership, views
from correl8 import identifiers as ids
from correl8.accounts import TLP, User
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.vocab import LABELS

#: What money can be sent from or to, besides a wallet: accounts that some services pay by.
PAYABLE = (*ids.WALLETS, "EMAIL", "PHONE", "TELEGRAM_ID", "TELEGRAM_USER")
ENDS = ("sender", "receiver")
_COLUMN = {"sender": "from", "receiver": "to"}
MOST = 2000

#: Payments `x` on profile `p` that this reader may see, and those that count.
SEEN = f"x.removed_at IS NULL AND x.classification <= %(clearance)s::tlp AND p.merged_into_id IS NULL AND {access.VISIBLE}"
COUNTS = """EXISTS (SELECT 1 FROM payment_item pi JOIN item ci ON ci.id = pi.item_id WHERE pi.payment_id = x.id AND ci.profile_id = x.profile_id
              AND ci.state IN ('LINKED', 'SEALED') AND ci.origin <> 'CORREL8_EXPORT')"""
#: Ids of payments that one of these profiles sent, received or holds the record of. `a` is as `access.ACCOUNT_SEEN` has it.
_TOUCHING = f"""SELECT y.id FROM payment y WHERE y.profile_id = ANY(%(of)s::uuid[])
    UNION SELECT y.id FROM account a JOIN payment y ON y.from_type = a.type AND y.from_norm = a.norm
           WHERE a.profile_id = ANY(%(of)s::uuid[]) AND a.held_by = 'ACTOR' AND {access.ACCOUNT_SEEN}
    UNION SELECT y.id FROM account a JOIN payment y ON y.to_type = a.type AND y.to_norm = a.norm
           WHERE a.profile_id = ANY(%(of)s::uuid[]) AND a.held_by = 'ACTOR' AND {access.ACCOUNT_SEEN}"""
_ROW = f"""SELECT x.*, {COUNTS} AS counts, u.name AS created_by_name, p.kind AS home_kind, p.display_name AS home_name, p.classification AS home_label
             FROM payment x JOIN profile p ON p.id = x.profile_id JOIN app_user u ON u.id = x.created_by"""


# -- reading --------------------------------------------------------------------------------------------------

def _pairs(rows: list[dict]) -> list[tuple]:
    return [(r[f"{c}_type"], r[f"{c}_norm"]) for r in rows for c in _COLUMN.values() if r[f"{c}_type"]]


def _end(row: dict, column: str, held: dict, marks: dict) -> dict | None:
    """One end of a payment, with who holds it as far as this reader may know."""
    type_, norm = row[f"{column}_type"], row[f"{column}_norm"]
    if not type_:
        return None
    mark = next(iter(marks.get((type_, norm), ())), None)
    return {"type": type_, "type_label": views.type_label(type_), "value": row[f"{column}_value"], "norm": norm,
            "profiles": held.get((type_, norm), []), "held_by": mark and mark["held_by"], "holder": mark["holder"] if mark else "",
            "belongs_to": mark["belongs_to"] if mark else ""}


def amount(v) -> str | None:
    """Exactly as it was given. A float would round a payment."""
    return None if v is None else format(v, "f")


def _direction(sender: dict | None, receiver: dict | None, profile_id) -> str | None:
    out, in_ = (end is not None and any(str(p["id"]) == str(profile_id) for p in end["profiles"]) for end in (sender, receiver))
    return "WITHIN" if out and in_ else "OUT" if out else "IN" if in_ else None


def _shape(conn: Conn, user: User, rows: list[dict], profile_id=None) -> list[dict]:
    """Payment, for rows of `_ROW` this reader may see, read from the side of `profile_id`."""
    if not rows:
        return []
    pairs, by = _pairs(rows), {r["id"]: [] for r in rows}
    held, marks = views.holders(conn, user, pairs), ownership.marked(conn, user, pairs, first=profile_id)
    for i in all_rows(conn, f"""SELECT pi.payment_id, i.id, i.title, i.kind, i.state FROM payment_item pi JOIN item i ON i.id = pi.item_id
                                  JOIN profile p ON p.id = i.profile_id
                                 WHERE pi.payment_id = ANY(%(ids)s) AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE}
                                 ORDER BY i.created_at, i.id""", access.params(user, ids=list(by))):
        by[i.pop("payment_id")].append(i)
    homes = _writable(conn, user, {r["profile_id"] for r in rows})
    out = []
    for r in rows:
        sender, receiver = (_end(r, _COLUMN[e], held, marks) for e in ENDS)
        out.append({
            **{k: r[k] for k in ("id", "asset", "chain", "txid", "paid_at", "precision", "note", "classification", "counts", "created_at")},
            "amount": amount(r["amount"]), "sender": sender, "receiver": receiver, "direction": _direction(sender, receiver, profile_id),
            "recorded_on": {"id": r["profile_id"], "kind": r["home_kind"], "display_name": r["home_name"], "classification": r["home_label"]},
            "items": by[r["id"]], "can_write": r["profile_id"] in homes, "created_by": views.person(r["created_by"], r["created_by_name"])})
    return out


def _writable(conn: Conn, user: User, profile_ids) -> set:
    return {r["id"] for r in all_rows(conn, """SELECT p.id FROM profile p WHERE p.id = ANY(%(ids)s) AND p.merged_into_id IS NULL
        AND (p.visibility = 'TEAM' OR p.owner_id = %(uid)s OR EXISTS (SELECT 1 FROM profile_access w WHERE w.profile_id = p.id
             AND w.user_id = %(uid)s AND w.can_write))""", {"ids": list(profile_ids), "uid": user.id})} if user.can_write else set()


def for_profile(conn: Conn, user: User, profile_id) -> list[dict]:
    """Payment[], newest first: what was recorded on this page, and what its own identifiers sent or received. The caller has
    opened it."""
    rows = all_rows(conn, f"""{_ROW} WHERE x.id IN ({_TOUCHING}) AND {SEEN}
                               ORDER BY x.paid_at DESC NULLS LAST, x.created_at DESC, x.id LIMIT {MOST}""", access.params(user, of=[profile_id]))
    return _shape(conn, user, rows, profile_id)


def _one(conn: Conn, user: User, payment_id, *, lock: bool = False) -> dict:
    row = one(conn, f"{_ROW} WHERE x.id = %(id)s AND {SEEN}{' FOR NO KEY UPDATE OF x' if lock else ''}", access.params(user, id=payment_id))
    if row is None:
        raise not_found("That payment")
    return row


def naming(conn: Conn, user: User, txid_norm: list[str]) -> dict:
    """{transaction id: [{id, profile}]} of payments this reader may see."""
    out: dict = {}
    for r in all_rows(conn, f"""SELECT x.txid_norm, x.id, p.id AS pid, p.kind, p.display_name, p.classification FROM payment x
                                  JOIN profile p ON p.id = x.profile_id WHERE x.txid_norm = ANY(%(t)s) AND {SEEN}
                                 ORDER BY x.created_at LIMIT 200""", access.params(user, t=list(txid_norm))) if txid_norm else []:
        out.setdefault(r["txid_norm"], []).append({"id": r["id"], "profile": {"id": r["pid"], **{k: r[k] for k in ("kind", "display_name", "classification")}}})
    return out


# -- words ----------------------------------------------------------------------------------------------------

def shorter(text: str) -> str:
    return f"{text[:10]}…{text[-6:]}" if len(text) > 24 else text


def who(end: dict | None) -> str:
    """Who stands at one end, or the address where nobody is known."""
    if end is None:
        return "somebody not known"
    return " and ".join(p["display_name"] for p in end["profiles"][:3]) or end["belongs_to"] or shorter(end["value"])


def how_much(p: dict) -> str:
    return " ".join(x for x in (_grouped(p["amount"]), p["asset"]) if x) or "an amount not known"


def _grouped(v: str | None) -> str:
    whole, dot, part = (v or "").partition(".")
    return f"{int(whole):,}{dot}{part}" if whole else ""


def title(p: dict) -> str:
    """One line for a payment, from the side of the profile it was read for."""
    if p["direction"] == "OUT":
        return f"Paid {how_much(p)} to {who(p['receiver'])}"
    if p["direction"] == "IN":
        return f"Received {how_much(p)} from {who(p['sender'])}"
    if p["direction"] == "WITHIN":
        return f"Moved {how_much(p)} between their own identifiers"
    return f"{how_much(p)[:1].upper()}{how_much(p)[1:]} from {who(p['sender'])} to {who(p['receiver'])}"


def timeline(conn: Conn, user: User, profile_id) -> list[tuple]:
    """(at, title, detail, id, counts) for the timeline."""
    return [(r["paid_at"] if r["precision"] == "TIME" else r["paid_at"] and r["paid_at"].date(), title(r),
             " ".join(x for x in (r["chain"] and f"On {r['chain']}.", r["txid"] and f"Transaction {shorter(r['txid'])}.", r["note"],
                                  "" if r["counts"] else "No accepted evidence supports it yet.") if x), r["id"], r["counts"], r["created_at"])
            for r in for_profile(conn, user, profile_id)]


# -- the network ----------------------------------------------------------------------------------------------

def links(conn: Conn, user: User, profile_ids) -> tuple[list[dict], dict]:
    """(edges, nodes) of the money round these profiles: what was paid between two holders, one edge for each pair and way, and a
    dashed one between two profiles that hold the same identifier. An address nobody is known to hold is left to the table."""
    of = list(profile_ids)
    nodes: dict = {}
    sums: dict = {}

    def node(end: dict, home) -> list[str]:
        for p in end["profiles"]:
            nodes[str(p["id"])] = {"id": str(p["id"]), "name": p["display_name"], "kind": p["kind"], "profiled": True}
        if end["profiles"] or not end["holder"]:
            return [str(p["id"]) for p in end["profiles"]]
        # One exchange is one exchange wherever it is named. Two people who go by one name may be two.
        near = "" if end["held_by"] in ("EXCHANGE", "MIXER", "PAYMENT_SERVICE") else f"{home}:"
        key = f"holder:{near}{ids.handle(end['holder'])}"
        nodes[key] = {"id": key, "name": end["holder"], "kind": None, "profiled": False}
        return [key]

    rows = all_rows(conn, f"""{_ROW} WHERE x.id IN ({_TOUCHING}) AND {SEEN} AND {COUNTS} AND x.from_type IS NOT NULL AND x.to_type IS NOT NULL
                               ORDER BY x.paid_at NULLS LAST, x.created_at LIMIT {MOST}""", access.params(user, of=of))
    for r in _shape(conn, user, rows):
        home = r["recorded_on"]["id"]
        for a in node(r["sender"], home):
            for b in node(r["receiver"], home):
                if a != b:
                    sums.setdefault((a, b), []).append(r)
    edges = []
    for (a, b), paid in sums.items():
        days = [r["paid_at"].date() for r in paid if r["paid_at"]]
        edges.append({"id": f"paid:{a}:{b}", "kind": "PAYMENT", "source": a, "target": b, "label": _paid(paid), "sign": 0, "suggested": False,
                      "confidence": None, "from": min(days, default=None), "to": max(days, default=None)})
    return edges + _shared(conn, user, of, nodes), nodes


def _paid(rows: list[dict]) -> str:
    """"paid 1,200 USDT", or "paid 3 times: 0.5 BTC, 1,200 USDT"."""
    total: Counter = Counter()
    for r in rows:
        if r["amount"]:
            total[r["asset"]] += decimal.Decimal(r["amount"])
    said = ", ".join(f"{_grouped(amount(v))} {asset}" for asset, v in list(total.items())[:4])
    return " ".join(x for x in ("paid", f"{len(rows)} times{':' if said else ''}" if len(rows) > 1 else "", said) if x)


def _shared(conn: Conn, user: User, of: list, nodes: dict) -> list[dict]:
    """Profiles that hold the same strong identifier, or the same wallet of any kind, as their own."""
    seen = lambda a, p: f"{access.under(access.VISIBLE, 'p', p)} AND {p}.merged_into_id IS NULL AND {access.under(access.ACCOUNT_SEEN, 'a', a)}"  # noqa: E731
    found: dict = {}
    for r in all_rows(conn, f"""SELECT a.type, a.value, p.id AS a, p.kind AS a_kind, p.display_name AS a_name, q.id AS b, q.kind AS b_kind, q.display_name AS b_name
                                  FROM account a JOIN account o ON o.type = a.type AND o.norm = a.norm AND o.profile_id > a.profile_id
                                  JOIN profile p ON p.id = a.profile_id JOIN profile q ON q.id = o.profile_id
                                 WHERE a.held_by = 'ACTOR' AND o.held_by = 'ACTOR' AND (a.strong OR a.type = ANY(%(w)s))
                                   AND (a.profile_id = ANY(%(of)s::uuid[]) OR o.profile_id = ANY(%(of)s::uuid[])) AND {seen('a', 'p')} AND {seen('o', 'q')}
                                 ORDER BY a.type, a.norm LIMIT {MOST}""", access.params(user, of=of, w=list(ids.WALLETS))):
        for end in ("a", "b"):
            nodes[str(r[end])] = {"id": str(r[end]), "name": r[f"{end}_name"], "kind": r[f"{end}_kind"], "profiled": True}
        found.setdefault((str(r["a"]), str(r["b"])), []).append(r)
    return [{"id": f"shared:{a}:{b}", "kind": "SHARED", "source": a, "target": b, "sign": 0, "suggested": True, "confidence": None, "from": None, "to": None,
             "label": f"has the same {views.type_label(rows[0]['type'])}: {shorter(rows[0]['value'])}" if len(rows) == 1 else
             f"has {len(rows)} identifiers in common"} for (a, b), rows in found.items()]


# -- writing --------------------------------------------------------------------------------------------------

def _found(end: dict | None, side: str) -> ids.Found | None:
    """An end as it is kept. Without a type it is read as a pasted value would be."""
    if not end or not (end.get("value") or "").strip():
        return None
    text, type_ = end["value"].strip(), end.get("type")
    found = ids.make(type_, text) if type_ else next((f for f in ids.extract(text) if f.type in PAYABLE), None) or ids.make("WALLET", text)
    if found and found.type not in PAYABLE:
        raise invalid(f"A {ids.TYPES[found.type].display_name} cannot send or receive a payment. Give the {side}'s wallet or account.")
    if found is None:
        kind = ids.TYPES[type_].display_name if type_ in ids.TYPES else "wallet or account Correl8 knows"
        raise invalid(f"The {side}, “{text[:80]}”, is not a {kind}. Check it for a typing slip, or choose Other wallet and put the chain in front, "
                      "like Cardano: addr1...")
    return found


def _amount(text) -> decimal.Decimal | None:
    text = str(text if text is not None else "").strip().replace(" ", "").replace(",", "")
    if not text:
        return None
    if not re.fullmatch(r"\d{1,30}(\.\d{1,30})?", text) or not decimal.Decimal(text):
        raise invalid("Give the amount as a number above nothing, like 0.4821 or 1200.")
    return decimal.Decimal(text)


def _when(at: dt.datetime | None) -> dt.datetime | None:
    if at is None:
        return None
    at = (at if at.tzinfo else at.replace(tzinfo=dt.UTC)).astimezone(dt.UTC)
    if not 2000 <= at.year <= 2200:
        raise invalid("Give a date between 2000 and 2200.")
    return at


def _facts(given: dict, now: dict | None = None) -> dict:
    """The columns a payment is made of, checked together. `given` holds what was sent and `now` what there is."""
    out = {} if now is None else {k: now[k] for k in _FACTS}
    for side in ENDS:
        if side in given:
            found, c = _found(given[side], side), _COLUMN[side]
            out |= {f"{c}_type": found and found.type, f"{c}_value": found and found.value, f"{c}_norm": found and found.norm}
    if "amount" in given:
        out["amount"] = _amount(given["amount"])
    for key, most in (("asset", 40), ("chain", 40), ("note", 4000)):
        if key in given:
            out[key] = (given[key] or "").strip() if key == "note" else " ".join((given[key] or "").split())
            if len(out[key]) > most:
                raise invalid(f"Use up to {most} characters for the {key}.")
    if "txid" in given:
        text = (given["txid"] or "").strip()
        found = ids.make("TXID", text) if text else None
        if text and found is None:
            raise invalid(f"“{text[:80]}” is not a transaction id. It has 64 digits and letters a to f, or 87 or 88 characters on Solana. Check that "
                          "all of it was copied.")
        out |= {"txid": found and found.value, "txid_norm": found and found.norm}
    if "paid_at" in given or "precision" in given:
        at, precision = _when(given.get("paid_at", now and now["paid_at"])), given.get("precision") or (now and now["precision"]) or "TIME"
        out |= {"paid_at": at and (at if precision == "TIME" else at.replace(hour=0, minute=0, second=0, microsecond=0)), "precision": precision}
    if not out["from_type"] and not out["to_type"]:
        raise invalid("Give at least one end of the payment: who sent it, or who received it.")
    if out["from_type"] and (out["from_type"], out["from_norm"]) == (out["to_type"], out["to_norm"]):
        raise invalid("The sender and the receiver are the same. Check which of the two was pasted twice.")
    if out["amount"] and not out["asset"]:
        raise invalid("Say what was paid, such as BTC or USDT. An amount alone can be read as anything.")
    return out


_FACTS = ("from_type", "from_value", "from_norm", "to_type", "to_value", "to_norm", "amount", "asset", "chain", "txid", "txid_norm", "paid_at",
          "precision", "note")


def _on_page(conn: Conn, user: User, home: dict, item_ids) -> str:
    """Checks that the items are this page's and may support something, and gives their strictest label."""
    item_ids = list({str(i) for i in item_ids})
    rows = all_rows(conn, """SELECT title, state, origin, classification FROM item WHERE id = ANY(%s::uuid[]) AND profile_id = %s AND purged_at IS NULL
                              AND classification <= %s::tlp""", (item_ids, home["id"], user.clearance))
    if len(rows) != len(item_ids):
        raise not_found("One of those items")
    for r in rows:
        if r["origin"] == "CORREL8_EXPORT":
            raise conflict(f"“{r['title']}” was exported by Correl8. Its own output cannot be used as evidence.")
        if r["state"] == "RULED_OUT":
            raise conflict(f"“{r['title']}” was ruled out for {home['display_name']}. Choose another item, or return it to possible first.")
    return access.strictest("CLEAR", *(r["classification"] for r in rows))


def _holders(conn: Conn, user: User, home: dict, facts: dict) -> list[dict]:
    """The other profiles that hold an end, as far as this person may know. One that fewer people may open keeps its payments."""
    from correl8 import profiles
    held = views.holders(conn, user, _pairs([facts]), other_than=home["id"])
    others = all_rows(conn, "SELECT * FROM profile WHERE id = ANY(%s) ORDER BY id", (list({p["id"] for found in held.values() for p in found}),))
    for other in others:
        if profiles.opens_wider(conn, home, other):
            raise conflict(f"{other['display_name']} holds one end of this payment, and fewer people may open that profile. Record the payment there, "
                           "so that it stays with them.")
    return others


def _again(conn: Conn, user: User, facts: dict, but=None) -> None:
    """The same payment twice is a slip, where this person can see that it is there."""
    row = one(conn, f"""SELECT p.display_name FROM payment x JOIN profile p ON p.id = x.profile_id WHERE {SEEN} AND x.id IS DISTINCT FROM %(but)s::uuid
                           AND (x.from_type, x.from_norm) IS NOT DISTINCT FROM (%(from_type)s::text, %(from_norm)s::text)
                           AND (x.to_type, x.to_norm) IS NOT DISTINCT FROM (%(to_type)s::text, %(to_norm)s::text) AND x.txid_norm IS NOT DISTINCT FROM %(txid_norm)s::text
                           AND (x.txid_norm IS NOT NULL OR (x.paid_at, x.asset) IS NOT DISTINCT FROM (%(paid_at)s::timestamptz, %(asset)s::text))
                           AND x.amount IS NOT DISTINCT FROM %(amount)s::numeric LIMIT 1""", access.params(user, but=but, **facts))
    if row:
        raise conflict(f"That payment is on record already, on {row['display_name']}. Change it there if something in it is wrong.")


def _record(conn: Conn, user: User, action: str, row: dict, pages, **more) -> None:
    """One ledger row for each page it concerns, as for an event. Who may not see the payment does not see the row."""
    said = {"txid": row["txid"], "amount": " ".join(x for x in (amount(row["amount"]), row["asset"]) if x) or None,
            "sender": row["from_value"], "receiver": row["to_value"]}
    then = {"then": {"classification": row["classification"], "closed": False}} | more
    for page in dict.fromkeys(pages):
        ledger.record(conn, user, action, "payment", row["id"], page, **{k: v for k, v in said.items() if v}, **then)


def _own_up(conn: Conn, user: User, home: dict, given: dict, facts: dict, item_id) -> None:
    """Keeps on the page whose an end is, where the person said so while recording the payment."""
    from correl8 import profiles
    for side in ENDS:
        end, c = given.get(side) or {}, _COLUMN[side]
        if end.get("held_by") and facts[f"{c}_type"]:
            profiles.keep_account(conn, user, home["id"], type=facts[f"{c}_type"], value=facts[f"{c}_value"], held_by=end["held_by"],
                                  holder=end.get("holder") or "", item_id=item_id)


def add(conn: Conn, user: User, profile_id, *, classification: str | None = None, item_ids=(), text: str | None = None, relevance: str | None = None,
        reason: str = "", **given) -> dict:
    """Payment. An end may say whose it is (`held_by`, `holder`), which is then kept on the page too. `text` is what was pasted, kept as an item the
    payment rests on, and accepted at once with a `relevance` and a `reason`."""
    home = access.open_profile(conn, user, profile_id)
    facts = _facts({k: None for k in (*ENDS, "amount", "asset", "chain", "txid", "note", "paid_at")} | given)
    item_ids = list(item_ids)
    if text and text.strip():
        item_ids.append(keep(conn, user, home["id"], text, relevance, reason)["id"])
    home = access.open_profile(conn, user, profile_id, write=True)
    others = _holders(conn, user, home, facts)
    label = access.strictest(classification or home["classification"], home["classification"], _on_page(conn, user, home, item_ids),
                             *(p["classification"] for p in others))
    access.need_clearance(user, label)
    _again(conn, user, facts)
    columns = facts | {"profile_id": home["id"], "classification": label, "created_by": user.id}
    row = one(conn, f"INSERT INTO payment ({', '.join(columns)}) VALUES ({', '.join(f'%({k})s' for k in columns)}) RETURNING *", columns)
    conn.execute("INSERT INTO payment_item (payment_id, item_id) SELECT %s, unnest(%s::uuid[]) ON CONFLICT DO NOTHING", (row["id"], [str(i) for i in item_ids]))
    _record(conn, user, "PAYMENT_ADDED", row, [home["id"], *(p["id"] for p in others)], items=[str(i) for i in item_ids])
    _own_up(conn, user, home, given, facts, item_ids[0] if item_ids else None)
    access.touched(conn, home["id"])
    return _shape(conn, user, [_one(conn, user, row["id"])], home["id"])[0]


def keep(conn: Conn, user: User, profile_id, text: str, relevance: str | None = None, reason: str = "") -> dict:
    """What was pasted, as an item of the profile: the one there is, if it was pasted before. With a relevance it is accepted."""
    from correl8 import items
    try:
        item = items.add_text(conn, user, profile_id, body=text)
    except Refused as exc:
        there = getattr(exc, "more", {}).get("existing")
        if not there or there["state"] == "RULED_OUT":
            raise
        item = there
    if relevance and item["state"] == "POSSIBLE":
        item = items.set_state(conn, user, item["id"], "LINKED", reason=reason, relevance=relevance)["item"]
    return item


def _open(conn: Conn, user: User, payment_id) -> tuple[dict, dict]:
    """The payment and its page, both locked, with every profile whose finished version holds it."""
    row = _one(conn, user, payment_id)
    access.need_writer(user)
    claims.lock_reach(conn, other_ids=[payment_id], profile_ids=[row["profile_id"]])
    row = _one(conn, user, payment_id, lock=True)
    return row, access.open_profile(conn, user, row["profile_id"], write=True)


def change(conn: Conn, user: User, payment_id, given: dict) -> dict:
    """`given` holds only what was sent. Reports that gave it as it was are marked superseded."""
    row, home = _open(conn, user, payment_id)
    item_ids, taken = given.pop("item_ids", None), []
    facts = _facts(given, row)
    changed = {k: facts[k] for k in _FACTS if facts[k] != row[k]}
    if changed:
        _again(conn, user, facts, but=row["id"])
    others = _holders(conn, user, home, facts)
    label = access.strictest(given.get("classification") or row["classification"], home["classification"], *(p["classification"] for p in others))
    if item_ids is not None:
        label = access.strictest(label, _on_page(conn, user, home, item_ids))
        # One that this person may not open is not theirs to take off.
        taken = all_rows(conn, f"""DELETE FROM payment_item x USING item i JOIN profile p ON p.id = i.profile_id WHERE x.payment_id = %(id)s AND i.id = x.item_id
                           AND i.id <> ALL(%(keep)s::uuid[]) AND i.classification <= %(clearance)s::tlp AND {access.VISIBLE} RETURNING x.item_id""",
                         access.params(user, id=row["id"], keep=[str(i) for i in item_ids]))
        conn.execute("INSERT INTO payment_item (payment_id, item_id) SELECT %s, unnest(%s::uuid[]) ON CONFLICT DO NOTHING", (row["id"], [str(i) for i in item_ids]))
    label = access.strictest(label, value(conn, """SELECT coalesce(max(i.classification), 'CLEAR') FROM payment_item x JOIN item i ON i.id = x.item_id
                                                    WHERE x.payment_id = %s""", (row["id"],)))
    access.need_clearance(user, label)
    conn.execute(f"UPDATE payment SET {''.join(f'{k} = %({k})s, ' for k in changed)}classification = %(label)s, updated_at = now() WHERE id = %(id)s",
                 changed | {"label": label, "id": row["id"]})
    now = _one(conn, user, row["id"])
    if changed or taken or row["counts"] and not now["counts"] or TLP.index(label) > TLP.index(row["classification"]):
        claims.supersede(conn, user, other_ids=[row["id"]], why="a payment was changed")
    told = {k for k in changed if not k.endswith(("_norm", "_type"))}
    show = lambda r: {k: amount(r[k]) if k == "amount" else r[k] for k in sorted(told)} | ({"classification": r["classification"]} if label != row["classification"] else {})  # noqa: E731
    _record(conn, user, "PAYMENT_CHANGED", now, [home["id"], *(p["id"] for p in others)], was=show(row), now=show(now),
            then={"classification": access.strictest(row["classification"], label), "closed": False},
            **({"items": [str(i) for i in item_ids]} if item_ids is not None else {}))
    _own_up(conn, user, home, given, facts, next(iter(item_ids or ()), None))
    access.touched(conn, home["id"])
    return _shape(conn, user, [_one(conn, user, row["id"])], home["id"])[0]


def remove(conn: Conn, user: User, payment_id) -> None:
    row, home = _open(conn, user, payment_id)
    conn.execute("UPDATE payment SET removed_at = now(), updated_at = now() WHERE id = %s", (row["id"],))
    claims.supersede(conn, user, other_ids=[row["id"]], why="a payment was removed")
    _record(conn, user, "PAYMENT_REMOVED", row, [home["id"], *(p["id"] for found in views.holders(conn, user, _pairs([row]), other_than=home["id"]).values()
                                                              for p in found)])
    access.touched(conn, home["id"])


# -- when what it rests on goes ---------------------------------------------------------------------------------

def unsupported(conn: Conn, item_ids) -> list:
    """Payments on these items that no accepted item supports any more. A version on another page may hold one, and not its item."""
    return [r["id"] for r in all_rows(conn, f"""SELECT x.id FROM payment x WHERE x.removed_at IS NULL AND NOT {COUNTS}
                                                  AND EXISTS (SELECT 1 FROM payment_item i WHERE i.payment_id = x.id AND i.item_id = ANY(%s::uuid[]))""",
                                      ([str(i) for i in item_ids],))]


def let_go(conn: Conn, actor, item_ids, why: str) -> None:
    """These items left the page a payment is on, so it rests on them no longer."""
    gone: dict = {}
    for r in all_rows(conn, """DELETE FROM payment_item g USING payment x, item i WHERE x.id = g.payment_id AND i.id = g.item_id AND g.item_id = ANY(%s::uuid[])
                                AND i.profile_id <> x.profile_id AND x.removed_at IS NULL RETURNING x.id, x.profile_id, g.item_id""", ([str(i) for i in item_ids],)):
        gone.setdefault((r["id"], r["profile_id"]), []).append(str(r["item_id"]))
    for (payment, page), items in gone.items():
        ledger.record(conn, actor, "PAYMENT_CHANGED", "payment", payment, page, items=items, reason=why)


def follow(conn: Conn, actor, source, new, item_ids, why: str) -> None:
    """Part of a profile becomes another. A payment goes where its evidence goes, when all of that goes."""
    for r in all_rows(conn, """UPDATE payment x SET profile_id = %(new)s, updated_at = now() WHERE x.profile_id = %(source)s AND x.removed_at IS NULL
                                AND EXISTS (SELECT 1 FROM payment_item i WHERE i.payment_id = x.id)
                                AND NOT EXISTS (SELECT 1 FROM payment_item i WHERE i.payment_id = x.id AND i.item_id <> ALL(%(items)s::uuid[])) RETURNING x.id""",
                      {"new": new, "source": source, "items": [str(i) for i in item_ids]}):
        for page in (source, new):
            ledger.record(conn, actor, "PAYMENT_CHANGED", "payment", r["id"], page, reason=why)
    let_go(conn, actor, item_ids, why)


# -- in a version ---------------------------------------------------------------------------------------------

#: Accounts `a` on profile `p` that a version on another page may speak of: nothing read from stricter or closer material than that page is.
_FIT_TO_NAME = """(a.item_id IS NULL OR EXISTS (SELECT 1 FROM item i JOIN profile q ON q.id = i.profile_id WHERE i.id = a.item_id
                     AND i.classification <= p.classification AND q.classification <= p.classification AND (q.id = p.id OR q.visibility = 'TEAM')))"""


def frozen(conn: Conn, user: User, page: dict, top: str, nameable) -> tuple[list[dict], set]:
    """(payments, ids of the items on this page they rest on) for a version: those that count, on this page or between identifiers it holds.
    `nameable(ids)` gives those profiles a version may name. One recorded on a page kept to a chosen few is left out, as such a tie is."""
    rows = all_rows(conn, f"""SELECT x.*, greatest(x.classification, p.classification) AS label, p.visibility FROM payment x JOIN profile p ON p.id = x.profile_id
                               WHERE x.removed_at IS NULL AND p.merged_into_id IS NULL AND {COUNTS} AND greatest(x.classification, p.classification) <= %(top)s::tlp
                                 AND (x.profile_id = %(id)s OR EXISTS (SELECT 1 FROM account a WHERE a.profile_id = %(id)s AND a.held_by = 'ACTOR'
                                      AND ((a.type, a.norm) = (x.from_type, x.from_norm) OR (a.type, a.norm) = (x.to_type, x.to_norm))))
                               ORDER BY x.paid_at NULLS LAST, x.created_at, x.id LIMIT {MOST}""", {"id": page["id"], "top": top})
    known = nameable([r["profile_id"] for r in rows if r["profile_id"] != page["id"]])
    rows = [r for r in rows if r["profile_id"] == page["id"] or r["profile_id"] in known]
    held = _named(conn, _pairs(rows))
    others = nameable([h["id"] for found in held.values() for h in found if h["id"] != page["id"]])
    items: dict = {}
    for r in all_rows(conn, """SELECT pi.payment_id, i.id FROM payment_item pi JOIN item i ON i.id = pi.item_id WHERE pi.payment_id = ANY(%s) AND i.profile_id = %s
                                  AND i.state IN ('LINKED', 'SEALED') AND i.origin <> 'CORREL8_EXPORT' AND i.classification <= %s::tlp ORDER BY i.created_at, i.id""",
                      ([r["id"] for r in rows], page["id"], top)):
        items.setdefault(r["payment_id"], []).append(r["id"])

    def end(r: dict, c: str) -> dict | None:
        if not r[f"{c}_type"]:
            return None
        found = [h for h in held.get((r[f"{c}_type"], r[f"{c}_norm"]), ()) if h["id"] == page["id"] or h["id"] in others]
        mark = next((h for h in found if h["held_by"] != "ACTOR" and TLP.index(h["classification"]) <= TLP.index(r["label"])), None)
        return {"type": r[f"{c}_type"], "type_label": views.type_label(r[f"{c}_type"]), "value": r[f"{c}_value"], "norm": r[f"{c}_norm"],
                "ours": any(h["id"] == page["id"] and h["held_by"] == "ACTOR" for h in found),
                "profiles": [others[h["id"]] for h in found if h["held_by"] == "ACTOR" and h["id"] in others],
                "held_by": mark and mark["held_by"], "holder": mark["holder"] if mark else ""}

    out = []
    for r in rows:
        sender, receiver = end(r, "from"), end(r, "to")
        ours = [e is not None and e["ours"] for e in (sender, receiver)]
        out.append({**{k: r[k] for k in ("id", "asset", "chain", "txid", "paid_at", "precision", "note", "created_at")}, "amount": amount(r["amount"]),
                    "classification": r["label"], "sender": sender, "receiver": receiver, "items": items.get(r["id"], []),
                    "direction": "WITHIN" if all(ours) else "OUT" if ours[0] else "IN" if ours[1] else None,
                    "recorded_on": known.get(r["profile_id"])})
    return out, {i for found in items.values() for i in found}


def _named(conn: Conn, pairs: list) -> dict:
    """{(type, norm): rows} of who a version may say holds each, or says whose it is."""
    out: dict = {}
    pairs = list(set(pairs))
    for r in all_rows(conn, f"""SELECT a.type, a.norm, a.held_by, a.holder, p.id, p.classification FROM unnest(%s::text[], %s::text[]) AS w(type, norm)
                                  JOIN account a ON a.type = w.type AND a.norm = w.norm JOIN profile p ON p.id = a.profile_id
                                 WHERE p.merged_into_id IS NULL AND {_FIT_TO_NAME} ORDER BY p.display_name, p.id""",
                      ([t for t, _ in pairs], [n for _, n in pairs])) if pairs else []:
        out.setdefault((r["type"], r["norm"]), []).append(r)
    return out


def moved(conn: Conn, page_id: str, then: list[dict]) -> int:
    """How many of a version's payments no longer say, on accepted evidence and between the same holders, what they said in it."""
    from correl8.jsonutil import plain
    rows = {str(r["id"]): r for r in all_rows(conn, f"SELECT x.*, {COUNTS} AS counts FROM payment x WHERE x.id = ANY(%s::uuid[])", ([p["id"] for p in then],))}
    held, rests = _named(conn, _pairs(list(rows.values()))), {}
    for r in all_rows(conn, "SELECT payment_id, item_id FROM payment_item WHERE payment_id = ANY(%s::uuid[])", ([p["id"] for p in then],)):
        rests.setdefault(str(r["payment_id"]), set()).add(str(r["item_id"]))

    def gone(p: dict) -> bool:
        live = rows.get(p["id"])
        home = p["recorded_on"]["id"] if p["recorded_on"] else page_id
        if live is None or live["removed_at"] or not live["counts"] or str(live["profile_id"]) != home or amount(live["amount"]) != p["amount"] \
                or any(plain(live[k]) != p[k] for k in ("asset", "chain", "txid", "paid_at", "precision", "note")) \
                or not set(p.get("items", [])) <= rests.get(p["id"], set()):
            return True
        for side, c in _COLUMN.items():
            if (p[side] and (p[side]["type"], p[side]["norm"])) != (live[f"{c}_type"] and (live[f"{c}_type"], live[f"{c}_norm"])):
                return True
            if p[side]:
                now = held.get((p[side]["type"], p[side]["norm"]), [])
                own = {str(h["id"]) for h in now if h["held_by"] == "ACTOR"}
                if p[side]["ours"] and page_id not in own or not {o["id"] for o in p[side]["profiles"]} <= own \
                        or p[side]["held_by"] and not any((h["held_by"], h["holder"]) == (p[side]["held_by"], p[side]["holder"]) for h in now):
                    return True
        return False
    return sum(map(gone, then))


def in_report(p: dict, side: str) -> dict:
    """{name, value, kind} of one end of a frozen payment, for a report."""
    end = p[side]
    if end is None:
        return {"name": "Not known", "value": "", "kind": ""}
    words = ownership.belongs(end["held_by"], end["holder"]) if end["held_by"] else "Nobody on record"
    name = "The subject" if end["ours"] else " and ".join(o["display_name"] for o in end["profiles"]) or \
        (words if end["holder"] else words[:1].upper() + words[1:])          # a name stays as it is written
    return {"name": name, "value": end["value"], "kind": end["type_label"]}


# -- CSV ------------------------------------------------------------------------------------------------------

HEADER = ["paid_at_utc", "precision", "direction", "amount", "asset", "chain", "transaction", "from", "from_type", "from_holder", "to", "to_type", "to_holder",
          "counts", "classification", "recorded_on", "evidence", "note"]


def table(conn: Conn, user: User, profile_id) -> list[list]:
    """A profile's payments as this reader sees them."""
    def end(e: dict | None) -> list:
        return [e["value"], e["type_label"], "; ".join(p["display_name"] for p in e["profiles"]) or e["belongs_to"]] if e else ["", "", ""]
    return [[p["paid_at"] if p["precision"] == "TIME" else p["paid_at"] and p["paid_at"].date(), p["precision"].lower(), (p["direction"] or "").lower(),
             p["amount"], p["asset"], p["chain"], p["txid"], *end(p["sender"]), *end(p["receiver"]), "yes" if p["counts"] else "no",
             LABELS["tlp"][p["classification"]], p["recorded_on"]["display_name"], "; ".join(i["title"] for i in p["items"]), p["note"]]
            for p in for_profile(conn, user, profile_id)]


# -- reading a pasted payment -------------------------------------------------------------------------------------

_ASSETS = "BTC|XBT|ETH|USDT|USDC|DAI|BUSD|TRX|SOL|XMR|LTC|BCH|BNB|TON|XRP|DOGE|ADA|DOT|MATIC|POL|EUR|USD|GBP|CAD|CHF|RUB|sats?|satoshis?"
_NUMBER = r"\d{1,3}(?:[ ,\u00a0]\d{3}){1,7}(?:\.\d{1,30})?|\d{1,30}(?:[.,]\d{1,30})?"
_AMOUNT = re.compile(rf"(?i)(?<![\w.,:/-])(?:(?P<n>{_NUMBER})\s?(?P<a>{_ASSETS})|(?P<b>{_ASSETS})\s?(?P<m>{_NUMBER}))(?![\w])")
_MONTHS = {m: n for n, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_MONTH = "(?P<mon>" + "|".join(_MONTHS) + r")[a-z]{0,6}\.?"
_CLOCK = r"(?:,?\s{1,3}(?:at\s)?\(?(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2})(?:\.\d{1,9})?)?\s?(?P<half>[AP]M)?\s?\(?(?P<zone>\+?UTC|GMT|Z|[+-]\d{2}:?\d{2})?)?"
#: As block explorers and people write it. A date of digits alone with the year last can be read two ways, so it is not read.
_TIMES = [re.compile("(?i)(?<![\\w-])" + p) for p in (
    r"(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})(?:T(?P<h>\d{2}):(?P<mi>\d{2})(?::(?P<s>\d{2})(?:\.\d{1,9})?)?(?P<half>)(?P<zone>Z|[+-]\d{2}:?\d{2})?)",
    r"(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})" + _CLOCK, rf"{_MONTH}[ -](?P<d>\d{{1,2}}),?[ -](?P<y>\d{{4}})" + _CLOCK,
    rf"(?P<d>\d{{1,2}})[ -]{_MONTH}[ -](?P<y>\d{{4}})" + _CLOCK)]


def _time_in(text: str) -> tuple[dt.datetime | None, str, bool]:
    """(time in UTC, precision, whether the text named no zone)."""
    for m in (m for p in _TIMES if (m := p.search(text))):
        g = m.groupdict()
        try:
            hour = int(g["h"] or 0)
            if g["half"]:
                hour = hour % 12 + (12 if g["half"].lower() == "pm" else 0)
            at = dt.datetime(int(g["y"]), int(g.get("mo") or 0) or _MONTHS[g["mon"].lower()], int(g["d"]), hour, int(g["mi"] or 0), int(g["s"] or 0), tzinfo=dt.UTC)
            zone = g["zone"] or ""
            if z := re.fullmatch(r"([+-])(\d{2}):?(\d{2})", zone):
                shift = dt.timedelta(hours=int(z[2]), minutes=int(z[3]))
                at = at - shift if z[1] == "+" else at + shift
        except (ValueError, KeyError, OverflowError):
            continue
        return at, "TIME" if g["h"] else "DAY", bool(g["h"]) and not zone
    return None, "TIME", False


def _amount_in(text: str) -> tuple[str | None, str]:
    for m in _AMOUNT.finditer(text):
        number, asset = (m["n"] or m["m"]).replace("\u00a0", " "), (m["a"] or m["b"])
        whole, comma, part = number.partition(",")     # one comma with one, two, or four and more digits after it is a decimal comma
        decimal = bool(comma) and whole.isdecimal() and part.isdecimal() and len(part) != 3
        number = f"{whole}.{part}" if decimal else number.replace(" ", "").replace(",", "")
        if re.search(r"[1-9]", number):
            return number, {"XBT": "BTC"}.get(asset.upper(), "sats" if asset.lower().startswith("sat") else asset.upper())
    return None, ""


def read(conn: Conn, user: User, profile_id, text: str) -> dict:
    """PaymentDraft: what a pasted line or paragraph says of one payment, and what is known of it already. Nothing is kept."""
    page = access.open_profile(conn, user, profile_id)
    if len(text) > 200_000:
        raise invalid("That is more text than one payment needs. Paste the part that says who paid whom.")
    found = ids.extract(text)
    if len(text) < 300 and not any(f.type in PAYABLE for f in found) and (other := ids.make("WALLET", text)):
        found.append(other)         # one wallet typed by hand, with its chain in front
    places = {f.value: text.find(f.value) for f in found}
    ends = sorted((f for f in found if f.type in PAYABLE), key=lambda f: places[f.value])
    txid = next((f for f in found if f.type == "TXID"), None) or next((r for f in found for r in ids.readings(f) if r.type == "TXID"), None)
    pairs = [(f.type, f.norm) for f in ends]
    held, marks = views.holders(conn, user, pairs), ownership.marked(conn, user, pairs, first=page["id"])
    words = {f: text[max(0, places[f.value] - 40):places[f.value]].lower() for f in ends}
    said = {f: "sender" if re.search(r"\bfrom\W[^.]{0,24}$", w) else "receiver" if re.search(r"\b(?:to|into)\W[^.]{0,30}$", w) else None for f, w in words.items()}
    picked: dict = {side: next((f for f in ends if said[f] == side), None) for side in ENDS}
    for f in ends:
        if f not in picked.values():
            ours = any(p["id"] == page["id"] for p in held[f.type, f.norm])
            # Alone, one of the page's own sent it. Otherwise people write who paid before who was paid.
            order = ("sender", "receiver") if ours or len(ends) > 1 else ("receiver", "sender")
            if side := next((s for s in order if picked[s] is None), None):
                picked[side] = f
    amount_, asset = _amount_in(text)
    at, precision, no_zone = _time_in(text)
    chain, paid_in = next((ids.WALLETS[f.type] for f in picked.values() if f and ids.WALLETS.get(f.type, ("",))[0]), ("", ""))
    other = next((f.value.split(":")[0].strip() for f in picked.values() if f and f.type == "WALLET"), "")
    notes = ["No time zone was given, so the time was read as UTC."] if no_zone else []
    on = {ids.WALLETS[f.type][0] for f in picked.values() if f and ids.WALLETS.get(f.type, ("",))[0]} - {"Lightning"}
    if len(on) > 1:
        notes.append(f"The two are on different chains, {' and '.join(sorted(on))}, so this may be two payments.")
    if len(ends) > 2:
        notes.append(f"There are {len(ends)} wallets in the text. Check that the right two were taken.")
    return {**{side: f and {"type": f.type, "type_label": views.type_label(f.type), "value": f.value, "norm": f.norm, "profiles": held[f.type, f.norm],
                            **(_marked(marks[f.type, f.norm]) or {"held_by": None, "holder": "", "belongs_to": ""}),
                            "suggested": None if held[f.type, f.norm] or marks[f.type, f.norm] else ownership.hint(text, f.value)}
               for side, f in picked.items()},
            "amount": amount_, "asset": asset or paid_in, "chain": chain or other, "txid": txid and txid.value, "paid_at": at, "precision": precision,
            "notes": notes, "recorded": naming(conn, user, [txid.norm]).get(txid.norm, []) if txid else []}


def _marked(found: list[dict]) -> dict | None:
    return {k: found[0][k] for k in ("held_by", "holder", "belongs_to")} if found else None
