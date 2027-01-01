"""Behaviour indicators, motivation, and "not assessed, because...".

Structured observations with the words they rest on. Not a diagnosis: there is no field for a condition, and naming one in
free text is refused. Both sections are restricted: somebody who is not cleared for them gets None, never an empty list.
"""
from __future__ import annotations

import datetime as dt

from correl8 import access, claims, ledger, policy, views
from correl8.accounts import User
from correl8.db import Conn, all_rows, one
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.vocab import DIMENSIONS, LABELS, MOTIVATIONS

ASSESSED = ("GROUPS", "STYLE", "BEHAVIOUR", "IDEOLOGY")
#: `claims` holds every section to it, whichever way the words arrive.
no_diagnosis = claims.no_diagnosis


# -- "not assessed, because..." --------------------------------------------------------------------------------

def assessments(conn: Conn, profile_id, user: User | None = None) -> list[dict]:
    """Every recorded answer. With `user`, without the sections that reader may not open."""
    hidden = [s for s in access.RESTRICTED if user is not None and s not in user.sections]
    return [{"section": r["section"], "assessed": r["assessed"], "reason": r["reason"], "by": views.person(r["recorded_by"], r["name"]),
             "at": r["recorded_at"]}
            for r in all_rows(conn, """SELECT s.*, u.name FROM section_assessment s JOIN app_user u ON u.id = s.recorded_by
                                        WHERE s.profile_id = %s AND s.section <> ALL(%s) ORDER BY s.section""", (profile_id, hidden))]


def assess(conn: Conn, user: User, profile_id, section: str, assessed: bool, reason: str = "") -> dict:
    access.open_profile(conn, user, profile_id, write=True)
    if section not in ASSESSED:
        raise invalid("Only groups, typing signature, behaviour and ideology are answered this way.")
    access.need_section(user, section)
    reason = (reason or "").strip()
    if not assessed and len(reason) < 5:
        raise invalid("Say why it was not assessed. The reason is printed in the report.")
    no_diagnosis(reason)
    conn.execute("""INSERT INTO section_assessment (profile_id, section, assessed, reason, recorded_by) VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (profile_id, section) DO UPDATE SET assessed = EXCLUDED.assessed, reason = EXCLUDED.reason,
                                recorded_by = EXCLUDED.recorded_by, recorded_at = now()""", (profile_id, section, assessed, reason, user.id))
    ledger.record(conn, user, "SECTION_ASSESSED", "profile", profile_id, profile_id, section=section, assessed=assessed,
                  reason=claims.on_record(section, reason))
    access.touched(conn, profile_id)
    return next(a for a in assessments(conn, profile_id) if a["section"] == section)


# -- quotes ---------------------------------------------------------------------------------------------------

def _fold(text: str) -> str:
    return " ".join(text.split())


def _check_quotes(conn: Conn, user: User, profile_id, quotes: list[tuple]) -> dict:
    """Every (item id, quote) must be words really in that item. Returns the items by id."""
    items = {str(i["id"]): i for i in all_rows(conn, """
        SELECT id, title, kind, state, text_body, purged_at FROM item WHERE id = ANY(%s) AND profile_id = %s AND classification <= %s::tlp""",
        ([i for i, _ in quotes], profile_id, user.clearance))}
    chats = [i["id"] for i in items.values() if i["kind"] == "CHAT"]
    said: dict = {}
    for m in all_rows(conn, """SELECT m.item_id, m.body, s.profile_id AS who FROM chat_message m
                                 JOIN chat_speaker s ON s.item_id = m.item_id AND s.speaker_key = m.speaker_key
                                WHERE m.item_id = ANY(%s)""", (chats,)) if chats else []:
        said.setdefault(str(m["item_id"]), []).append((_fold(m["body"]), m["who"]))
    for item_id, quote in quotes:
        i, words = items.get(str(item_id)), _fold(quote)
        if i is None:
            raise not_found("One of those items")
        if i["state"] == "RULED_OUT":
            raise conflict(f"“{i['title']}” was ruled out for this actor, so it cannot be quoted.")
        if len(words) < 3:
            raise invalid("An excerpt needs the actor's words, copied from the item.")
        wrote = [who for body, who in said.get(str(item_id), []) if words in body]
        if wrote and all(who is not None and str(who) != str(profile_id) for who in wrote):
            raise conflict(f"In “{i['title']}”, those words were written by someone else in the chat.")
        if not wrote and words not in _fold(i["text_body"]):
            raise conflict(f"“{words[:80]}” is not in “{i['title']}”. Copy the words exactly as they are in the item.")
    return items


def _claims(conn: Conn, user: User, profile_id, section: str) -> dict:
    rows = claims.for_profile(conn, user, profile_id, policy.current(conn)["content"])
    return {r["id"]: views.claim(r) for r in rows if r["section"] == section}


# -- indicators -----------------------------------------------------------------------------------------------

def indicators(conn: Conn, user: User, profile_id) -> list[dict] | None:
    if "BEHAVIOUR" not in user.sections:
        return None
    access.open_profile(conn, user, profile_id)
    rows = all_rows(conn, "SELECT * FROM indicator WHERE profile_id = %s AND removed_at IS NULL ORDER BY dimension, created_at", (profile_id,))
    if not rows:
        return []
    said: dict = {}
    for e in all_rows(conn, """SELECT e.indicator_id, e.item_id, i.title AS item_title, e.quote, e.said_at, i.classification <= %s::tlp AS readable
                                 FROM indicator_excerpt e JOIN item i ON i.id = e.item_id WHERE e.indicator_id = ANY(%s) ORDER BY e.said_at""",
                      (user.clearance, [r["id"] for r in rows])):
        said.setdefault(e.pop("indicator_id"), []).append(e)
    known = _claims(conn, user, profile_id, "BEHAVIOUR")
    # One excerpt above the reader's clearance hides the whole indicator: its statement was drawn from those words.
    return [{**{k: r[k] for k in ("id", "dimension", "statement", "mode", "counter_evidence")},
             "excerpts": [{k: e[k] for k in ("item_id", "item_title", "quote", "said_at")} for e in said[r["id"]]], "claim": known[r["claim_id"]]}
            for r in rows if r["claim_id"] in known and all(e["readable"] for e in said[r["id"]])]


def add_indicator(conn: Conn, user: User, profile_id, *, dimension: str, statement: str, mode: str, counter_evidence: str,
                  excerpts: list[dict]) -> dict:
    """`excerpts` are {item_id, quote, said_at}, with said_at an aware time."""
    access.need_section(user, "BEHAVIOUR")
    access.open_profile(conn, user, profile_id, write=True)
    if dimension not in DIMENSIONS:
        raise invalid("That is not one of the behaviour dimensions.")
    if mode not in ("OBSERVED", "INFERRED"):
        raise invalid("Say whether it was observed or inferred.")
    if len(statement.strip()) < 5:
        raise invalid("Describe the behaviour in a sentence.")
    if len(counter_evidence.strip()) < 3:
        raise invalid("Say what speaks against it, or that you looked and found nothing.")
    no_diagnosis(statement, counter_evidence)
    if len({(_fold(e["quote"]).lower(), e["said_at"]) for e in excerpts}) < claims.EXCERPTS:
        raise invalid("An indicator needs at least three different dated excerpts. One remark does not show a habit, however often it was captured.")
    if any(e["said_at"] > dt.datetime.now(dt.UTC) + dt.timedelta(days=1) for e in excerpts):
        raise invalid("An excerpt is dated in the future. Check its date.")
    _check_quotes(conn, user, profile_id, [(e["item_id"], e["quote"]) for e in excerpts])
    c = claims.create(conn, user, profile_id, section="BEHAVIOUR", label=DIMENSIONS[dimension][0], value_=statement, stance=mode,
                      items=list(dict.fromkeys(str(e["item_id"]) for e in excerpts)))
    row = one(conn, """INSERT INTO indicator (profile_id, dimension, statement, mode, counter_evidence, claim_id, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              (profile_id, dimension, statement.strip(), mode, counter_evidence.strip(), c["id"], user.id))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO indicator_excerpt (indicator_id, item_id, quote, said_at) VALUES (%s, %s, %s, %s)",
                        [(row["id"], e["item_id"], e["quote"].strip(), e["said_at"]) for e in excerpts])
    ledger.record(conn, user, "INDICATOR_ADDED", "indicator", row["id"], profile_id, dimension=dimension, mode=mode,
                  items=sorted({str(e["item_id"]) for e in excerpts}))
    return next(i for i in indicators(conn, user, profile_id) if i["id"] == row["id"])


def _remove(conn: Conn, user: User, table: str, id_, section: str, what: str) -> None:
    """Take a row of `table` off its profile and withdraw its claim with it."""
    row = one(conn, f"SELECT * FROM {table} WHERE id = %s AND removed_at IS NULL", (id_,))
    if row is None or section not in user.sections or not views.refs(conn, user, [row["profile_id"]]):
        raise not_found(what)
    access.open_profile(conn, user, row["profile_id"])
    claims.lock_reach(conn, claim_ids=[row["claim_id"]], profile_ids=[row["profile_id"]])
    # It may have been removed, or moved with its claim, while this waited.
    row = one(conn, f"SELECT * FROM {table} WHERE id = %s AND removed_at IS NULL", (id_,))
    if row is None:
        raise not_found(what)
    access.open_profile(conn, user, row["profile_id"], write=True)
    c = one(conn, "SELECT withdrawn_at FROM claim WHERE id = %s", (row["claim_id"],))
    conn.execute(f"UPDATE {table} SET removed_at = now() WHERE id = %s", (id_,))
    if c["withdrawn_at"] is None:
        claims.withdraw(conn, user, row["claim_id"], f"The {table} was removed.")      # refuses a claim above the reader's clearance
    ledger.record(conn, user, f"{table.upper()}_REMOVED", table, id_, row["profile_id"])


def remove_indicator(conn: Conn, user: User, indicator_id) -> None:
    _remove(conn, user, "indicator", indicator_id, "BEHAVIOUR", "That indicator")


# -- motivation -----------------------------------------------------------------------------------------------

def motivations(conn: Conn, user: User, profile_id) -> list[dict] | None:
    if "IDEOLOGY" not in user.sections:
        return None
    access.open_profile(conn, user, profile_id)
    rows = all_rows(conn, """SELECT * FROM motivation WHERE profile_id = %s AND removed_at IS NULL
                              ORDER BY array_position(ARRAY['PRIMARY', 'SECONDARY', 'PERSONAL'], rank), created_at""", (profile_id,))
    known = _claims(conn, user, profile_id, "IDEOLOGY") if rows else {}
    return [{"id": r["id"], "value": r["value"], "label": MOTIVATIONS[r["value"]], "rank": r["rank"], "claim": known[r["claim_id"]]}
            for r in rows if r["claim_id"] in known]


def add_motivation(conn: Conn, user: User, profile_id, *, value: str, rank: str, stance: str, quote: str | None = None, item_ids=()) -> dict:
    access.need_section(user, "IDEOLOGY")
    access.open_profile(conn, user, profile_id, write=True)
    if value not in MOTIVATIONS or rank not in LABELS["motivation_rank"] or stance not in LABELS["stance"]:
        raise invalid("Choose one of the listed motivations, a rank, and whether it was stated or inferred.")
    quote, item_ids = (quote or "").strip(), list(dict.fromkeys(str(i) for i in item_ids or []))
    if stance == "STATED" and not (quote and item_ids):
        raise invalid("A stated motivation needs the actor's own words and the item they are in. Without them, record it as inferred.")
    if quote:
        if not item_ids:
            raise invalid("Say which item the quote is in.")
        _find_quote(conn, user, profile_id, item_ids, quote)
    # Withdrawing the claim took the motivation back, so it no longer stands in the way of a new one.
    conn.execute("""UPDATE motivation m SET removed_at = now() FROM claim c WHERE c.id = m.claim_id AND m.profile_id = %s
                       AND m.removed_at IS NULL AND c.withdrawn_at IS NOT NULL""", (profile_id,))
    for r in all_rows(conn, """SELECT m.value, m.rank, c.classification <= %s::tlp AS readable FROM motivation m JOIN claim c ON c.id = m.claim_id
                               WHERE m.profile_id = %s AND m.removed_at IS NULL AND (m.value = %s OR m.rank = 'PRIMARY')""",
                      (user.clearance, profile_id, value)):
        if not r["readable"] and (r["value"] == value or rank == "PRIMARY"):
            raise conflict("This motivation cannot be added here.", ["Ask the profile's owner to add it."])
        if r["value"] == value:
            raise conflict(f"{MOTIVATIONS[value]} is already recorded. Remove that entry first.")
        if rank == "PRIMARY":
            raise conflict("There is already a primary motivation. Remove it first, or record this one as secondary.")
    said = MOTIVATIONS[value] + (f". In their words: “{_fold(quote)}”" if quote else "")
    c = claims.create(conn, user, profile_id, section="IDEOLOGY", label=f"{LABELS['motivation_rank'][rank]} motivation", value_=said,
                      stance=stance, items=item_ids, quoted=_fold(quote))
    row = one(conn, "INSERT INTO motivation (profile_id, value, rank, claim_id, created_by) VALUES (%s, %s, %s, %s, %s) RETURNING id",
              (profile_id, value, rank, c["id"], user.id))
    ledger.record(conn, user, "MOTIVATION_ADDED", "motivation", row["id"], profile_id, items=item_ids)
    return next(m for m in motivations(conn, user, profile_id) if m["id"] == row["id"])


def _find_quote(conn: Conn, user: User, profile_id, item_ids: list, quote: str) -> None:
    """In one of them is enough: the others support it in their own way."""
    for n, item_id in enumerate(item_ids):
        try:
            _check_quotes(conn, user, profile_id, [(item_id, quote)])
            return
        except Refused:
            if n == len(item_ids) - 1:
                raise


def remove_motivation(conn: Conn, user: User, motivation_id) -> None:
    _remove(conn, user, "motivation", motivation_id, "IDEOLOGY", "That motivation")
