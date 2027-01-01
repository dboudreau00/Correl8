"""Claims, and the highest confidence their support allows.

An analyst picks the grade. This module works out the ceiling and says why. It never produces a score, because a
number looks more certain than it is, and it never raises a grade by itself. It does lower one, at once, when the
support under it goes.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from correl8 import access, alerts, ledger, policy
from correl8.accounts import User
from correl8.db import Conn, Jsonb, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found

ORDER = {"LOW": 1, "MODERATE": 2, "HIGH": 3}
SECTIONS = ("OVERVIEW", "ACTIVITY", "CAPABILITY", "GROUPS", "STYLE", "BEHAVIOUR", "IDEOLOGY", "ATTRIBUTION", "IDENTITY")
BASES = {"DIRECT_OBSERVATION": "Seen directly", "THIRD_PARTY_REPORT": "Reported by someone else",
         "ANALYST_INFERENCE": "Worked out by an analyst", "SELF_CLAIM": "The actor's own statement about themselves",
         "LEGAL_PROCESS": "Obtained through legal process"}
#: How many dated excerpts a behaviour indicator rests on.
EXCERPTS = 3
#: For `edit`: this was not sent, which is not the same as being emptied.
UNSET = object()
_CLINICAL = re.compile(r"""(?ix)\b(?: narcissis\w* | psychopath\w* | sociopath\w* | bipolar | schizo\w* | autis\w* | asperger\w* | adhd | ptsd | bpd |
    ocd | aspd | psychosis | psychotic\w* | neurotic\w* | (?:personality|mental|mood|anxiety|delusional|compulsive)\s+disorder\w* |
    paranoid\s+personality | mental(?:ly)?\s+ill\w* | clinical(?:ly)?\s+\w+ | depression | depressive | manic | megalomani\w* | dementia | diagnos(?:ed|is)\s+(?:with|of) |
    шизо\w* | психопат\w* | социопат\w* | аутис\w* | аутизм\w* | биполярн\w* | психоз\w* | нарцисс\w* | депресси\w* | паранойяльн\w* )\b""")


def no_diagnosis(*texts: str) -> None:
    for text in texts:
        if found := _CLINICAL.search(text or ""):
            raise invalid(f"“{found[0]}” is a clinical term, and captured text cannot support a diagnosis. Describe what the actor "
                          "did or wrote instead, such as “answers criticism with threats within minutes”.")


def _plain_words(section: str, *texts: str | None) -> None:
    """Behaviour and belief are described, never diagnosed, whichever way the words arrive."""
    if section in ("BEHAVIOUR", "IDEOLOGY"):
        no_diagnosis(*(t or "" for t in texts))


def on_record(section: str, text: str | None):
    """Words for the ledger, which more people read than a restricted section. From one of those only the hash is kept."""
    if not text or section not in access.RESTRICTED:
        return text
    return {"sha256": hashlib.sha256(text.encode()).hexdigest()}


@dataclass
class Ceiling:
    cap: str | None = None                      # None: it cannot be graded at all
    reasons: list[str] = field(default_factory=list)     # what holds it there
    to_raise: list[str] = field(default_factory=list)    # what would lift it


def ceiling(claim: dict, items: list[dict], caps: dict, person: dict | None = None) -> Ceiling:
    """`items` are the claim's material with role, state, origin and origin_group. `person` describes the extra tests
    for naming somebody: strong_identifier, hypotheses, second_review. `excerpts` on the claim of an indicator is how
    many of them are in accepted items."""
    out = Ceiling()
    support = [i for i in items if i["role"] == "SUPPORTS" and i["state"] in ("LINKED", "SEALED") and i["origin"] != "CORREL8_EXPORT"]
    against = [i for i in items if i["role"] == "CONTRADICTS" and i["state"] in ("LINKED", "SEALED")]
    if not support:
        out.reasons.append("Nothing accepted as evidence supports it yet.")
        out.to_raise.append("Link at least one item that has been accepted as concerning this actor.")
        return out
    if claim.get("excerpts") is not None and claim["excerpts"] < EXCERPTS:
        out.reasons.append(f"Only {claim['excerpts']} of its indicator's excerpts are in accepted items, and a habit needs at least three.")
        out.to_raise.append("Accept the items the excerpts are in, or remove the indicator and add it again with other excerpts.")
        return out
    limits: list[tuple[str, str, str]] = []
    if all(i["origin"] == "ANALYSIS_STYLE" for i in support):
        limits.append((caps["style_only"], "Typing signature is the only support.", "Add evidence of another kind."))
    if claim["basis"] == "SELF_CLAIM":
        limits.append((caps["self_claim"], "It rests on the actor's own word about themselves.",
                       "Find a source other than the actor, then change the basis."))
    sources = len({i["origin_group"] for i in support if i["origin"] != "ANALYSIS_STYLE"})
    if sources < caps["no_independent_sources"]:
        limits.append((caps["one_source"],
                       "It has one independent source." if sources == 1 else f"It has {sources} independent sources.",
                       "Add a source with a different origin. Reposts of the same material count once."))
    # Our own comparison is no source, so locking it away proves nothing about one.
    if not any(i["state"] == "SEALED" and i["origin"] == "EXTERNAL" for i in support):
        limits.append((caps["all_unsealed"], "None of its support is sealed.", "Seal at least one supporting item."))
    if against and not (claim.get("contradiction_note") or "").strip():
        limits.append((caps["open_contradiction"], "Something contradicts it and nobody has said how that was dealt with.",
                       "Explain the contradiction, or withdraw the claim."))
    if claim["section"] in ("BEHAVIOUR", "IDEOLOGY") and claim["stance"] != "STATED":
        limits.append((caps["inference"], "It is an inference about behaviour or belief.", ""))
    if claim["section"] == "IDENTITY":
        person = person or {}
        if not (person.get("strong_identifier") or claim["basis"] == "LEGAL_PROCESS"):
            limits.append(("MODERATE", "Naming a person needs a strong identifier or legal process.",
                           "Add a strong identifier to the profile, or evidence from legal process."))
        if person.get("hypotheses", 0) < 2:
            limits.append(("MODERATE", "Fewer than two explanations were tested.", "Hold evidence against at least two explanations on the Attribution tab."))
        if not person.get("second_review"):
            limits.append(("MODERATE", "Nobody else has reviewed it.", "Ask a second person to review this claim."))
    if not limits:
        out.cap = "HIGH"
        return out
    out.cap = min((c for c, _, _ in limits), key=ORDER.get)
    out.reasons = [why for c, why, _ in sorted(limits, key=lambda x: ORDER[x[0]])]
    out.to_raise = [how for _, _, how in sorted(limits, key=lambda x: ORDER[x[0]]) if how]
    return out


# -- reading --------------------------------------------------------------------------------------------------

_ITEMS = """SELECT ci.claim_id, ci.role, ci.note, i.id, i.title, i.kind, i.state, i.origin, i.origin_group, i.relevance,
                   i.classification, i.classification <= %(clearance)s::tlp AS readable,
                   i.purged_at IS NULL AND (SELECT b.deleted_at IS NOT NULL FROM blob b WHERE b.id = coalesce(i.sealed_blob_id, i.blob_id)) AS original_deleted
              FROM claim_item ci JOIN item i ON i.id = ci.item_id WHERE ci.claim_id = ANY(%(ids)s) ORDER BY ci.created_at"""


#: Whether an identifier `a` helps to name a person. One read from what was ruled out names nobody, and neither does one that rests only on what a partner told us
#: and that nobody here has judged yet.
NAMES = """(a.strong AND NOT EXISTS (SELECT 1 FROM item ai WHERE ai.id = a.item_id AND (ai.state = 'RULED_OUT'
              OR ai.state = 'POSSIBLE' AND EXISTS (SELECT 1 FROM share_receipt ar WHERE ar.item_id = ai.id))))"""
#: Whether an explanation `h` was tested: something was held against it. A sentence alone was only thought of.
TESTED = """(h.removed_at IS NULL AND EXISTS (SELECT 1 FROM hypothesis_item hi JOIN item ti ON ti.id = hi.item_id
              WHERE hi.hypothesis_id = h.id AND hi.stance <> 'NOT_APPLICABLE' AND ti.state IN ('LINKED', 'SEALED')))"""
#: What makes two excerpts different: the words and the time. One remark in three captures is one remark.
REMARK = r"(lower(regexp_replace(btrim(x.quote), '\s+', ' ', 'g')), x.said_at)"


def _person_tests(conn: Conn, profile_id, claim: dict) -> dict:
    return {"strong_identifier": value(conn, f"SELECT 1 FROM account a WHERE a.profile_id = %s AND {NAMES}", (profile_id,)) is not None,
            "hypotheses": value(conn, f"SELECT count(*) FROM hypothesis h WHERE h.profile_id = %s AND {TESTED}", (profile_id,)),
            "second_review": claim["second_review_by"] is not None}


def with_ceilings(conn: Conn, rows: list[dict], content: dict, clearance: str = "RED") -> list[dict]:
    """Each claim with its items, ceiling and staleness. Items above the reader's clearance still count and are only
    numbered."""
    by_claim: dict = {}
    for i in all_rows(conn, _ITEMS, {"ids": [r["id"] for r in rows], "clearance": clearance}):
        by_claim.setdefault(i["claim_id"], []).append(i)
    excerpts = {r["claim_id"]: r["n"] for r in all_rows(conn, f"""
        SELECT d.claim_id, count(DISTINCT {REMARK}) FILTER (WHERE i.state IN ('LINKED', 'SEALED') AND i.origin <> 'CORREL8_EXPORT') AS n
          FROM indicator d JOIN indicator_excerpt x ON x.indicator_id = d.id JOIN item i ON i.id = x.item_id
         WHERE d.claim_id = ANY(%s) AND d.removed_at IS NULL GROUP BY d.claim_id""",
        ([r["id"] for r in rows if r["section"] == "BEHAVIOUR"],))}
    stale = content["retention"]["stale_claim_days"]
    for r in rows:
        items = by_claim.get(r["id"], [])
        r["excerpts"] = excerpts.get(r["id"])
        c = ceiling(r, items, content["caps"], _person_tests(conn, r["profile_id"], r) if r["section"] == "IDENTITY" else None)
        r["cap"], r["cap_reasons"], r["to_raise"] = c.cap, c.reasons, c.to_raise
        r["items"] = [i for i in items if i["readable"]]
        r["hidden_items"] = len(items) - len(r["items"])
        r["has_open_contradiction"] = any(i["role"] == "CONTRADICTS" and i["state"] in ("LINKED", "SEALED") for i in items) \
            and not (r["contradiction_note"] or "").strip()
        r["stale"] = r["confidence"] is not None and r["age_days"] >= stale
        r["may_raise"] = bool(r["confidence"] and c.cap and ORDER[c.cap] > ORDER[r["confidence"]])
    return rows


_CLAIM = """SELECT c.*, extract(day FROM now() - c.last_reviewed_at)::int AS age_days, g.name AS graded_by_name,
                   s.name AS second_review_name
              FROM claim c LEFT JOIN app_user g ON g.id = c.graded_by LEFT JOIN app_user s ON s.id = c.second_review_by"""
#: Rows of `claim c` a person may read, given that they may open its profile. Takes `readable_params`.
READABLE = """(c.classification <= %(clearance)s::tlp AND (c.section <> ALL(%(restricted)s) OR c.section = ANY(%(sections)s)))"""


def readable_params(user: User, **more) -> dict:
    return access.params(user, restricted=list(access.RESTRICTED), **more)


def for_profile(conn: Conn, user: User | None, profile_id, content: dict, *, include_withdrawn: bool = False) -> list[dict]:
    """Claims this user may read; every claim when `user` is None."""
    where = "c.profile_id = %(id)s AND (%(w)s OR c.withdrawn_at IS NULL)" + (f" AND {READABLE}" if user else "")
    p = {"id": profile_id, "w": include_withdrawn}
    rows = all_rows(conn, f"{_CLAIM} WHERE {where} ORDER BY c.key_judgement DESC, c.created_at", readable_params(user, **p) if user else p)
    return with_ceilings(conn, rows, content, user.clearance if user else "RED")


def read(conn: Conn, user: User, claim_id) -> dict:
    """One claim, ready for `views.claim`."""
    open_claim(conn, user, claim_id, write=False)
    return with_ceilings(conn, [one(conn, f"{_CLAIM} WHERE c.id = %s", (claim_id,))], policy.current(conn)["content"], user.clearance)[0]


def open_claim(conn: Conn, user: User, claim_id, *, write: bool = True) -> dict:
    row = _readable(conn, user, claim_id)
    access.open_profile(conn, user, row["profile_id"])
    if write:
        lock_reach(conn, claim_ids=[claim_id])
        # Somebody else may have withdrawn, moved or graded it while this waited for the lock.
        was, row = row, _readable(conn, user, claim_id)
        if row["profile_id"] != was["profile_id"]:
            raise conflict("That claim was moved to another profile a moment ago. Open it again, then repeat this.")
        access.open_profile(conn, user, row["profile_id"], write=True)
        if row["withdrawn_at"]:
            raise conflict("That claim was withdrawn. Make a new one.")
    return row


def _readable(conn: Conn, user: User, claim_id) -> dict:
    row = one(conn, f"SELECT c.* FROM claim c JOIN profile p ON p.id = c.profile_id WHERE c.id = %(id)s AND {READABLE} AND {access.VISIBLE}", readable_params(user, id=claim_id))
    if row is None:
        raise not_found("That claim")
    return row


# -- finished versions and their reports ------------------------------------------------------------------------

def lock_reach(conn: Conn, *, claim_ids=(), item_ids=(), event_ids=(), profile_ids=(), other_ids=()) -> None:
    """Lock, by id, every profile a change to these can reach: their own, those whose claims and events rest on the items,
    and those with a version that holds any of it. `other_ids` are payments and identifiers. Call it before the first change and the first ledger row, so that
    `supersede` finds its locks held and nobody waits for a profile while others wait for the ledger."""
    claim_ids, event_ids = {str(i) for i in claim_ids}, {str(i) for i in event_ids}
    items, others = [str(i) for i in item_ids], {str(i) for i in other_ids}
    if items:
        others |= {str(r["payment_id"]) for r in all_rows(conn, "SELECT payment_id FROM payment_item WHERE item_id = ANY(%s::uuid[])", (items,))}
        others |= {str(r["account_id"]) for r in all_rows(conn, "SELECT account_id FROM forum_sighting WHERE item_id = ANY(%s::uuid[]) UNION SELECT account_id FROM forum_link WHERE item_id = ANY(%s::uuid[])", (items, items))}
        claim_ids |= {str(r["claim_id"]) for r in all_rows(conn, "SELECT claim_id FROM claim_item WHERE item_id = ANY(%s::uuid[])", (items,))}
        event_ids |= {str(r["event_id"]) for r in all_rows(conn, "SELECT event_id FROM event_item WHERE item_id = ANY(%s::uuid[])", (items,))}
    conn.execute("""SELECT id FROM profile WHERE id IN (
                        SELECT unnest(%(p)s::uuid[])
                        UNION SELECT profile_id FROM claim WHERE id = ANY(%(c)s::uuid[])
                        UNION SELECT profile_id FROM item WHERE id = ANY(%(i)s::uuid[])
                        UNION SELECT profile_id FROM event_participant WHERE event_id = ANY(%(e)s::uuid[])
                        UNION SELECT profile_id FROM profile_version WHERE version_ids(content) && %(held)s::text[]
                        UNION SELECT r.profile_id FROM report r JOIN report_holds h ON h.report_id = r.id
                               WHERE r.type = 'CUSTOM' AND h.object_id = ANY(%(i)s::uuid[]))
                     ORDER BY id FOR NO KEY UPDATE""",
                 {"p": [str(i) for i in profile_ids], "c": list(claim_ids), "i": items, "e": list(event_ids),
                  "held": [*claim_ids, *items, *event_ids, *others]})


def supersede(conn: Conn, actor, *, claim_ids=(), item_ids=(), event_ids=(), other_ids=(), profile_id=None, why: str) -> None:
    """Something a frozen version says no longer holds. Every report made from a version with one of these in it, on
    whatever profile that version is now, is marked superseded and never deleted. Its profile is reopened where it was
    finished, and the owner hears of it. `profile_id` means every version of that profile, and `other_ids` are payments and identifiers.

    `why` goes into the ledger and the alert, so it never names the thing: "a source was ruled out". Call this before
    `access.touched`, which turns a finished profile into work in progress."""
    _end(conn, actor, [*claim_ids, *item_ids, *event_ids, *other_ids], why, profile_id=profile_id,
         said=_BECAUSE.get(why.removeprefix("a claim dropped because ")) or (
             "A claim in this version changed." if claim_ids or item_ids else "An event in this version changed." if event_ids else
             "An identifier or a payment in this version changed." if other_ids else "The profile this version describes changed."))


#: What a superseded report says of itself when the cause was an exhibit, for everybody who may list it: the cause, and no name.
_BECAUSE = {**dict.fromkeys(("a forum account was seen again", "a sighting on a forum was taken back", "why a forum account is the same one was said anew",
                            "the reason that a forum account is the same one was taken back", "something was noted of a forum's staff",
                            "a note on a forum's staff was taken back"), "A forum account in this version changed."),
            "a source was ruled out": "An exhibit this version cites was ruled out.",
            "a source went back to possible": "An exhibit this version cites is no longer accepted as evidence.",
            "a source was moved to another profile": "An exhibit this version cites was moved to another profile.",
            "a source is being read again": "An exhibit this version cites is being read again as another kind of file.",
            "a source was given a stricter label": "An exhibit this version cites was given a stricter label.",
            "the original of a dump was deleted when its time was up": "The original of a dump this version cites was deleted when its time was up.",
            "what it rests on was found to be one source": "Exhibits this version counts as separate sources were found to be one."}


def supersede_above(conn: Conn, actor, confidence: str, *, claim_id=None, event_id=None) -> None:
    """Somebody gave it this grade. Reports that print a higher one say more than anybody now stands behind."""
    higher = [x for x in ORDER if ORDER[x] > ORDER[confidence]]
    if claim_id:
        _end(conn, actor, [claim_id], "a claim was given a lower grade", says=[
            {k: [{name: str(claim_id), "confidence": x}]} for x in higher for k, name in (("claims", "id"), ("relationships", "claim_id"))])
    if event_id:
        _end(conn, actor, [event_id], "an event was given a lower grade", said="An event in this version changed.",
             says=[{"events": [{"id": str(event_id), "confidence": x}]} for x in higher])


def _end(conn: Conn, actor, ids: list, why: str, *, says: list[dict] | None = None, profile_id=None,
         said: str = "A claim in this version changed.") -> None:
    """For versions that hold one of `ids`, and with `says` only those whose content contains one of these."""
    versions = all_rows(conn, """SELECT id, profile_id, purpose FROM profile_version
                                  WHERE version_ids(content) && %s::text[] AND (%s OR content @> ANY(%s::jsonb[]))""",
                        ([str(i) for i in ids], says is None, [Jsonb(x) for x in says or []])) if ids else []
    if profile_id:
        versions += all_rows(conn, "SELECT id, profile_id, purpose FROM profile_version WHERE profile_id = %s", (profile_id,))
    # A custom report can also hold an item its version says nothing about. Only that report falls, and the profile stays finished.
    holding = all_rows(conn, """SELECT DISTINCT r.id, r.profile_id FROM report r JOIN report_holds h ON h.report_id = r.id
                                 WHERE r.type = 'CUSTOM' AND r.superseded_at IS NULL AND h.object_id = ANY(%s::uuid[])""",
                       ([str(i) for i in ids],)) if ids and says is None else []
    if not versions and not holding:
        return
    finished = sorted({v["profile_id"] for v in versions if v["purpose"] != "WORKING"})
    conn.execute("SELECT 1 FROM profile WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (sorted({x["profile_id"] for x in versions + holding}),))
    reports = [r for column, those, words in (("version_id", versions, said), ("id", holding, "Something in this report changed."))
               for r in all_rows(conn, f"""UPDATE report SET superseded_at = now(), superseded_reason = %s
                                            WHERE {column} = ANY(%s) AND superseded_at IS NULL RETURNING id, profile_id""",
                                 (words, [x["id"] for x in those]))]
    reopened = [r["id"] for r in all_rows(conn, """UPDATE profile SET work_state = 'REOPENED', updated_at = now()
                                                    WHERE id = ANY(%s) AND work_state IN ('COMPLETE', 'IN_REVIEW') RETURNING id""", (finished,))]
    for r in reports:
        ledger.record(conn, actor, "REPORT_SUPERSEDED", "report", r["id"], r["profile_id"], reason=why)
    for p in sorted(reopened):
        ledger.record(conn, actor, "PROFILE_REOPENED", "profile", p, p, reason=why)
        alerts.tell_owner(conn, p, "REOPENED", f"The profile was reopened: {why}. Earlier reports are marked superseded.")
    for p in sorted({r["profile_id"] for r in reports} - set(reopened)):
        alerts.tell_owner(conn, p, "REPORT_SUPERSEDED", f"Reports on this profile are marked superseded: {why}. Submit a new version to "
                          "replace them.")


# -- writing --------------------------------------------------------------------------------------------------

def create(conn: Conn, user: User, profile_id, *, section: str, label: str, value_: str, stance: str | None = None,
           key_judgement: bool = False, observed_at=None, valid_from=None, valid_to=None, classification: str | None = None,
           items: list | None = None, quoted: str = "", techniques=()) -> dict:
    """`quoted` is the part of the value a caller has found in an item, word for word. The actor's own words are not ours
    to put differently."""
    p = access.open_profile(conn, user, profile_id, write=True)
    if section not in SECTIONS:
        raise invalid("That is not a section of a profile.")
    access.need_section(user, section)
    _plain_words(section, label, value_.replace(quoted, " ") if quoted else value_)
    techniques = _techniques(section, techniques)
    label_ = classification or p["classification"]
    access.need_clearance(user, label_)
    row = one(conn, """INSERT INTO claim (profile_id, section, label, value, stance, key_judgement, observed_at, valid_from,
                                          valid_to, classification, created_by, techniques)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
              (profile_id, section, label.strip(), value_.strip(), stance, key_judgement, observed_at, valid_from, valid_to,
               access.strictest(label_, p["classification"]), user.id, techniques))
    for item_id in items or []:
        attach(conn, user, row["id"], item_id, "SUPPORTS")
    ledger.record(conn, user, "CLAIM_ADDED", "claim", row["id"], profile_id, section=section, label=label.strip())
    access.touched(conn, profile_id)
    return row


def _techniques(section: str, given) -> list[str]:
    from correl8 import indicators
    found = indicators.techniques(given)
    if found and section != "CAPABILITY":
        raise invalid("ATT&CK techniques go on a claim under Capability. Choose that section, or leave them out.")
    return found


def attach(conn: Conn, user: User, claim_id, item_id, role: str, note: str = "") -> None:
    c = open_claim(conn, user, claim_id)
    i = one(conn, "SELECT * FROM item WHERE id = %s AND profile_id = %s AND classification <= %s::tlp",
            (item_id, c["profile_id"], user.clearance))
    if i is None:
        raise not_found("That item")
    if role not in ("SUPPORTS", "CONTRADICTS"):
        raise invalid("Say whether the item supports or contradicts the claim.")
    if role == "SUPPORTS" and i["origin"] == "CORREL8_EXPORT":
        raise conflict("That file was exported by Correl8. Its own output cannot be used as evidence.")
    if i["state"] in ("POSSIBLE", "RULED_OUT") and (role == "CONTRADICTS" or c["confidence"]):
        raise conflict("Accept the item first. A possible has not been judged to concern this actor."
                       if i["state"] == "POSSIBLE" else "That item was ruled out for this actor.")
    if value(conn, "UPDATE claim SET classification = %(c)s WHERE id = %(id)s AND classification < %(c)s::tlp RETURNING 1",
             {"c": i["classification"], "id": claim_id}):
        supersede(conn, user, claim_ids=[claim_id], why="a claim was given a stricter label")
    was = value(conn, "SELECT role FROM claim_item WHERE claim_id = %s AND item_id = %s", (claim_id, item_id))
    conn.execute("""INSERT INTO claim_item (claim_id, item_id, role, note, created_by) VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (claim_id, item_id) DO UPDATE SET role = EXCLUDED.role, note = EXCLUDED.note""",
                 (claim_id, item_id, role, note, user.id))
    if role == "CONTRADICTS" or was not in (None, role):
        # Neither the answer to what spoke against it nor the review was given to this.
        conn.execute("UPDATE claim SET contradiction_note = NULL WHERE id = %s", (claim_id,))
        _clear_review(conn, claim_id)
    ledger.record(conn, user, "CLAIM_ITEM_ADDED", "claim", claim_id, c["profile_id"], item=str(item_id), role=role,
                  **({"was": was} if was else {}))
    why = "contradicting material was added" if role == "CONTRADICTS" else "its support changed"
    recheck(conn, user, [claim_id], why)
    if role == "CONTRADICTS":
        supersede(conn, user, claim_ids=[claim_id], why=why)
    access.touched(conn, c["profile_id"])


def detach(conn: Conn, user: User, claim_id, item_id) -> None:
    c = open_claim(conn, user, claim_id)
    if value(conn, "DELETE FROM claim_item WHERE claim_id = %s AND item_id = %s RETURNING 1", (claim_id, item_id)) is None:
        raise not_found("That link")
    _clear_review(conn, claim_id)
    ledger.record(conn, user, "CLAIM_ITEM_REMOVED", "claim", claim_id, c["profile_id"], item=str(item_id))
    recheck(conn, user, [claim_id], "a supporting item was removed")
    # Even where the grade holds, a version that cites it for this claim cites something nobody rests it on now.
    _end(conn, user, [claim_id], "a supporting item was removed from a claim",
         says=[{"claims": [{"id": str(claim_id), "items": [{"id": str(item_id), "role": "SUPPORTS"}]}]}])
    access.touched(conn, c["profile_id"])


def _loaded(conn: Conn, claim_id) -> dict:
    row = one(conn, "SELECT *, 0 AS age_days FROM claim WHERE id = %s", (claim_id,))
    return with_ceilings(conn, [row], policy.current(conn)["content"])[0]


def grade(conn: Conn, user: User, claim_id, *, confidence: str, reliability: str, credibility: str, basis: str,
          rationale: str) -> dict:
    c = open_claim(conn, user, claim_id)
    if confidence not in ORDER or basis not in BASES or reliability not in tuple("ABCDEF") or credibility not in tuple("123456"):
        raise invalid("A grade needs a confidence, a source reliability (A to F), a credibility (1 to 6) and a basis.")
    if not rationale.strip():
        raise invalid("Say in a sentence why you give it this grade.")
    _plain_words(c["section"], rationale)
    # A second review covers who graded it, on what footing and why. Only a raise keeps it: an identity is graded
    # MODERATE, reviewed, and then raised.
    if (c["graded_by"], c["basis"], c["reliability"], c["credibility"]) != (user.id, basis, reliability, credibility):
        _clear_grade(conn, claim_id)
    elif rationale.strip() != c["rationale"] and ORDER[confidence] <= ORDER[c["confidence"]]:
        _clear_review(conn, claim_id)
    trial = _loaded(conn, claim_id) | {"basis": basis}
    items = [i | {"claim_id": claim_id} for i in all_rows(conn, _ITEMS, {"ids": [claim_id], "clearance": "RED"})]
    if any(i["role"] == "SUPPORTS" and i["state"] in ("POSSIBLE", "RULED_OUT") for i in items):
        raise conflict("Some of its support has not been accepted. Link or remove those items first.")
    top = ceiling(trial, items, policy.current(conn)["content"]["caps"],
                  _person_tests(conn, c["profile_id"], trial) if c["section"] == "IDENTITY" else None)
    if top.cap is None or ORDER[confidence] > ORDER[top.cap]:
        raise conflict(f"The support allows {top.cap.lower()} confidence at most." if top.cap else "It cannot be graded yet.",
                       top.reasons + top.to_raise)
    conn.execute("""UPDATE claim SET confidence = %s, reliability = %s, credibility = %s, basis = %s, rationale = %s, graded_by = %s,
                           graded_at = now(), last_reviewed_at = now(), lowered_from = NULL, lowered_reason = NULL WHERE id = %s""",
                 (confidence, reliability, credibility, basis, rationale.strip(), user.id, claim_id))
    ledger.record(conn, user, "CLAIM_GRADED", "claim", claim_id, c["profile_id"], confidence=confidence,
                  grade=reliability + credibility, basis=basis, rationale=on_record(c["section"], rationale.strip()),
                  was={"confidence": c["confidence"], "grade": (c["reliability"] or "") + (c["credibility"] or ""), "basis": c["basis"],
                       "rationale": on_record(c["section"], c["rationale"])} if c["confidence"] or c["rationale"] else None)
    supersede_above(conn, user, confidence, claim_id=claim_id)
    if c["section"] == "IDENTITY" and ORDER[confidence] >= 2:
        alerts.tell_owner(conn, c["profile_id"], "SECOND_REVIEW", f"“{c['label']}” names a person at {confidence.lower()} "
                          "confidence. Ask someone else to review it.", str(claim_id))
    access.touched(conn, c["profile_id"])
    return _loaded(conn, claim_id)


def second_review(conn: Conn, user: User, claim_id) -> None:
    def looked_at() -> list[dict]:
        return all_rows(conn, """SELECT c.label, c.value, c.stance, c.confidence, c.graded_at, c.contradiction_note, ci.item_id, ci.role, i.state
                                   FROM claim c LEFT JOIN claim_item ci ON ci.claim_id = c.id LEFT JOIN item i ON i.id = ci.item_id
                                  WHERE c.id = %s ORDER BY ci.item_id""", (claim_id,))

    before = looked_at()
    c = open_claim(conn, user, claim_id)
    if looked_at() != before:
        raise conflict("Somebody changed this claim a moment ago. Read it again, then review it.")
    if not c["confidence"]:
        raise conflict("Only a graded claim can be reviewed.")
    if user.role not in ("REVIEWER", "ADMIN"):
        raise Refused(403, "Reviewing needs the reviewer role.")
    if c["graded_by"] == user.id:
        raise conflict("You graded this claim, so somebody else has to review it.")
    conn.execute("UPDATE claim SET second_review_by = %s, second_review_at = now() WHERE id = %s", (user.id, claim_id))
    ledger.record(conn, user, "CLAIM_REVIEWED", "claim", claim_id, c["profile_id"])


def confirm_current(conn: Conn, user: User, claim_id) -> None:
    c = open_claim(conn, user, claim_id)
    conn.execute("UPDATE claim SET last_reviewed_at = now() WHERE id = %s", (claim_id,))
    ledger.record(conn, user, "CLAIM_CONFIRMED_CURRENT", "claim", claim_id, c["profile_id"])


def edit(conn: Conn, user: User, claim_id, *, label: str | None = None, value_: str | None = None, stance=UNSET,
         key_judgement: bool | None = None, contradiction_note=UNSET, alone: bool = False, quoted: bool = True, techniques=UNSET) -> None:
    """Changing what a claim says clears its grade: the old grade was given to different words. None empties the stance or
    the note. `alone` says it was asked for on the claim itself, and not by the relationship it belongs to. Without `quoted` the
    ledger says that it changed, and not from what to what."""
    c = open_claim(conn, user, claim_id)
    now = {"label": c["label"] if label is None else label.strip(), "value": c["value"] if value_ is None else value_.strip(),
           "stance": c["stance"] if stance is UNSET else stance,
           "key_judgement": c["key_judgement"] if key_judgement is None else key_judgement,
           "contradiction_note": c["contradiction_note"] if contradiction_note is UNSET else (contradiction_note or "").strip() or None,
           "techniques": c["techniques"] if techniques is UNSET else _techniques(c["section"], techniques)}
    changed = [k for k in now if now[k] != c[k]]
    if not changed:
        return
    reworded = bool({"label", "value", "stance", "techniques"} & set(changed))
    _plain_words(c["section"], *(now[k] for k in ("label", "value", "contradiction_note") if k in changed))
    if reworded:
        part = _part_of(conn, claim_id)
        if part and (alone or part != "relationship"):
            raise conflict(_PARTS[part])
        _clear_grade(conn, claim_id)
        supersede(conn, user, claim_ids=[claim_id], why="a claim was reworded")
    elif "contradiction_note" in changed:
        _clear_review(conn, claim_id)           # the reviewer agreed with the old answer, or saw that there was none
    conn.execute("""UPDATE claim SET label = %(label)s, value = %(value)s, stance = %(stance)s, key_judgement = %(key_judgement)s,
                           contradiction_note = %(contradiction_note)s, techniques = %(techniques)s WHERE id = %(id)s""", now | {"id": claim_id})
    kept = lambda row: {k: on_record(c["section"], row[k]) if k in ("label", "value", "contradiction_note") else row[k] for k in changed}  # noqa: E731
    ledger.record(conn, user, "CLAIM_CHANGED", "claim", claim_id, c["profile_id"], reworded=reworded, **({"was": kept(c), "now": kept(now)} if quoted else {}))
    recheck(conn, user, [claim_id], "it was edited")
    if "contradiction_note" in changed and _loaded(conn, claim_id)["has_open_contradiction"]:
        supersede(conn, user, claim_ids=[claim_id], why="a contradiction is open again")
    access.touched(conn, c["profile_id"])


#: Tables whose rows put a claim into words of their own, and what to do instead of rewording it alone.
_PARTS = {"indicator": "These are the words of a behaviour indicator. Remove the indicator, then add it again in the new words.",
          "motivation": "These are the words of a recorded motivation. Remove the motivation, then add the right one.",
          "relationship": "These are the words of a relationship. Change the relationship, or remove it and add the right one."}


def _part_of(conn: Conn, claim_id) -> str | None:
    return value(conn, " UNION ALL ".join(f"SELECT '{t}' AS part FROM {t} WHERE claim_id = %(id)s AND removed_at IS NULL" for t in _PARTS)
                 + " LIMIT 1", {"id": claim_id})


def _clear_grade(conn: Conn, claim_id) -> None:
    conn.execute("""UPDATE claim SET confidence = NULL, reliability = NULL, credibility = NULL, basis = NULL, graded_by = NULL,
                           graded_at = NULL, second_review_by = NULL, second_review_at = NULL WHERE id = %s""", (claim_id,))


def _clear_review(conn: Conn, claim_id) -> None:
    """The reviewer agreed to the support as it stood. Less of it, or something against it, needs another look."""
    conn.execute("UPDATE claim SET second_review_by = NULL, second_review_at = NULL WHERE id = %s", (claim_id,))


def review_again(conn: Conn, claim_ids: list) -> None:
    """Claims about who a subject is, now on another page: the reviewer looked at the one they were on."""
    conn.execute("""UPDATE claim SET second_review_by = NULL, second_review_at = NULL
                     WHERE id = ANY(%s::uuid[]) AND section = 'IDENTITY' AND second_review_by IS NOT NULL""", ([str(i) for i in claim_ids],))


def withdraw(conn: Conn, user: User, claim_id, reason: str) -> None:
    c = open_claim(conn, user, claim_id)
    if not reason.strip():
        raise invalid("Say why it is withdrawn.")
    conn.execute("UPDATE claim SET withdrawn_at = now(), withdrawn_reason = %s WHERE id = %s", (reason.strip(), claim_id))
    ledger.record(conn, user, "CLAIM_WITHDRAWN", "claim", claim_id, c["profile_id"], reason=reason.strip())
    for table in ("indicator", "motivation"):       # they say nothing without it, and would still be printed
        for r in all_rows(conn, f"UPDATE {table} SET removed_at = now() WHERE claim_id = %s AND removed_at IS NULL RETURNING id", (claim_id,)):
            ledger.record(conn, user, f"{table.upper()}_REMOVED", table, r["id"], c["profile_id"])
    supersede(conn, user, claim_ids=[claim_id], why="a claim was withdrawn")
    access.touched(conn, c["profile_id"])


def item_changed(conn: Conn, actor, item_id, why: str, *, accepted: bool) -> list:
    """An item was accepted, or stopped being accepted. Call it in the same transaction. Returns the claims that dropped."""
    lock_reach(conn, item_ids=[item_id])
    uses = all_rows(conn, """SELECT c.id, c.profile_id, c.confidence, ci.role FROM claim_item ci JOIN claim c ON c.id = ci.claim_id
                              WHERE ci.item_id = %s AND c.withdrawn_at IS NULL ORDER BY c.created_at""", (item_id,))
    against = [c["id"] for c in uses if accepted and c["role"] == "CONTRADICTS"]
    # An answer written while it was ruled out, or to others like it, is not an answer to this.
    conn.execute("UPDATE claim SET contradiction_note = NULL WHERE id = ANY(%s)", (against,))
    for c in uses:
        if accepted == (c["role"] == "CONTRADICTS"):        # less support, or something against it
            _clear_review(conn, c["id"])
        if not accepted and c["role"] == "SUPPORTS" and c["confidence"]:
            # A graded claim may not rest on it any longer, not even beside better material.
            conn.execute("DELETE FROM claim_item WHERE claim_id = %s AND item_id = %s", (c["id"], item_id))
            ledger.record(conn, actor, "CLAIM_ITEM_REMOVED", "claim", c["id"], c["profile_id"], item=str(item_id), reason=why)
    named = all_rows(conn, """SELECT DISTINCT c.id FROM claim c JOIN account a ON a.profile_id = c.profile_id
                               WHERE a.item_id = %s AND a.strong AND c.section = 'IDENTITY' AND c.withdrawn_at IS NULL""", (item_id,))
    dropped = recheck(conn, actor, list(dict.fromkeys([*(c["id"] for c in uses), *(c["id"] for c in named)])), why)
    # Whether or not a grade dropped: a finished version cites it as evidence, or answers other contradictions than this.
    from correl8 import forums, payments
    if accepted:
        supersede(conn, actor, claim_ids=against, why="material that contradicts a claim was accepted")
        supersede(conn, actor, other_ids=forums.supported(conn, item_id), why="a forum account was seen again")
    else:
        supersede(conn, actor, item_ids=[item_id], other_ids=[*payments.unsupported(conn, [item_id]), *forums.unsupported(conn, [item_id])], why=why)
    return dropped


def recheck(conn: Conn, actor, claim_ids: list, why: str) -> list:
    """Hold graded claims to what still supports them. Returns those that dropped. `why` names nothing: it is read by
    people who may not open the item."""
    claim_ids = list(claim_ids)
    if not claim_ids:
        return []
    lock_reach(conn, claim_ids=claim_ids)
    rows = all_rows(conn, """SELECT *, 0 AS age_days FROM claim WHERE id = ANY(%(ids)s::uuid[]) AND confidence IS NOT NULL AND withdrawn_at IS NULL
                              ORDER BY array_position(%(ids)s::uuid[], id)""", {"ids": [str(i) for i in claim_ids]})
    dropped = []
    for c in with_ceilings(conn, rows, policy.current(conn)["content"]):
        if c["cap"] and ORDER[c["confidence"]] <= ORDER[c["cap"]]:
            continue
        if c["cap"]:
            conn.execute("UPDATE claim SET confidence = %s, lowered_from = %s, lowered_reason = %s WHERE id = %s",
                         (c["cap"], c["confidence"], why, c["id"]))
        else:
            _clear_grade(conn, c["id"])
            conn.execute("UPDATE claim SET lowered_from = %s, lowered_reason = %s WHERE id = %s", (c["confidence"], why, c["id"]))
        now = c["cap"].lower() if c["cap"] else "ungraded"
        ledger.record(conn, actor, "CLAIM_LOWERED", "claim", c["id"], c["profile_id"], was=c["confidence"], now=c["cap"], reason=why)
        alerts.tell_owner(conn, c["profile_id"], "CLAIM_LOWERED",
                          f"“{c['label']}” dropped from {c['confidence'].lower()} to {now} because {why}.", str(c["id"]))
        dropped.append(c["id"])
    supersede(conn, actor, claim_ids=dropped, why=f"a claim dropped because {why}")
    return dropped


def recheck_profile(conn: Conn, actor, profile_id, why: str, section: str | None = None) -> list:
    """The claims that dropped."""
    ids = [r["id"] for r in all_rows(conn, "SELECT id FROM claim WHERE profile_id = %s AND confidence IS NOT NULL AND withdrawn_at IS NULL "
                                     "AND (%s::text IS NULL OR section = %s)", (profile_id, section, section))]
    return recheck(conn, actor, ids, why)
