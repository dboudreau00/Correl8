"""Claims, and the highest confidence their support allows.

An analyst picks the grade. This module works out the ceiling and says why. It never produces a score, because a
number looks more certain than it is, and it never raises a grade by itself. It does lower one, at once, when the
support under it goes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from correl8 import access, alerts, ledger, policy
from correl8.accounts import User
from correl8.db import Conn, all_rows, one, value
from correl8.errors import Refused, conflict, invalid, not_found

ORDER = {"LOW": 1, "MODERATE": 2, "HIGH": 3}
SECTIONS = ("OVERVIEW", "ACTIVITY", "CAPABILITY", "GROUPS", "STYLE", "BEHAVIOUR", "IDEOLOGY", "ATTRIBUTION", "IDENTITY")
BASES = {"DIRECT_OBSERVATION": "Seen directly", "THIRD_PARTY_REPORT": "Reported by someone else",
         "ANALYST_INFERENCE": "Worked out by an analyst", "SELF_CLAIM": "The actor's own statement about themselves",
         "LEGAL_PROCESS": "Obtained through legal process"}


@dataclass
class Ceiling:
    cap: str | None = None                      # None: it cannot be graded at all
    reasons: list[str] = field(default_factory=list)     # what holds it there
    to_raise: list[str] = field(default_factory=list)    # what would lift it


def ceiling(claim: dict, items: list[dict], caps: dict, person: dict | None = None) -> Ceiling:
    """`items` are the claim's material with role, state, origin and origin_group. `person` describes the extra tests
    for naming somebody: strong_identifier, hypotheses, second_review."""
    out = Ceiling()
    support = [i for i in items if i["role"] == "SUPPORTS" and i["state"] in ("LINKED", "SEALED") and i["origin"] != "CORREL8_EXPORT"]
    against = [i for i in items if i["role"] == "CONTRADICTS" and i["state"] in ("LINKED", "SEALED")]
    if not support:
        out.reasons.append("Nothing accepted as evidence supports it yet.")
        out.to_raise.append("Link at least one item that has been accepted as concerning this actor.")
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
    if not any(i["state"] == "SEALED" for i in support):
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
            limits.append(("MODERATE", "Fewer than two explanations were tested.", "Add a competing hypothesis on the Attribution tab."))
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
                   i.classification, i.classification <= %(clearance)s::tlp AS readable
              FROM claim_item ci JOIN item i ON i.id = ci.item_id WHERE ci.claim_id = ANY(%(ids)s) ORDER BY ci.created_at"""


def _person_tests(conn: Conn, profile_id, claim: dict) -> dict:
    return {"strong_identifier": value(conn, "SELECT 1 FROM account WHERE profile_id = %s AND strong", (profile_id,)) is not None,
            "hypotheses": value(conn, "SELECT count(*) FROM hypothesis WHERE profile_id = %s AND removed_at IS NULL", (profile_id,)),
            "second_review": claim["second_review_by"] is not None}


def with_ceilings(conn: Conn, rows: list[dict], content: dict, clearance: str = "RED") -> list[dict]:
    """Each claim with its items, ceiling and staleness. Items above the reader's clearance still count and are only
    numbered."""
    by_claim: dict = {}
    for i in all_rows(conn, _ITEMS, {"ids": [r["id"] for r in rows], "clearance": clearance}):
        by_claim.setdefault(i["claim_id"], []).append(i)
    stale = content["retention"]["stale_claim_days"]
    for r in rows:
        items = by_claim.get(r["id"], [])
        c = ceiling(r, items, content["caps"], _person_tests(conn, r["profile_id"], r) if r["section"] == "IDENTITY" else None)
        r["cap"], r["cap_reasons"], r["to_raise"] = c.cap, c.reasons, c.to_raise
        r["items"] = [i for i in items if i["readable"]]
        r["hidden_items"] = len(items) - len(r["items"])
        r["has_open_contradiction"] = any(i["role"] == "CONTRADICTS" and i["state"] in ("LINKED", "SEALED") for i in items) \
            and not (r["contradiction_note"] or "").strip()
        r["stale"] = r["confidence"] is not None and r["age_days"] >= stale
        r["may_raise"] = bool(r["confidence"] and c.cap and ORDER[c.cap] > ORDER[r["confidence"]])
    return rows


def for_profile(conn: Conn, user: User | None, profile_id, content: dict, *, include_withdrawn: bool = False) -> list[dict]:
    """Claims this user may read; every claim when `user` is None."""
    p = {"id": profile_id, "all": user is None, "clearance": user.clearance if user else "RED",
         "open": sorted(user.sections) if user else [], "restricted": list(access.RESTRICTED), "w": include_withdrawn}
    rows = all_rows(conn, """SELECT c.*, extract(day FROM now() - c.last_reviewed_at)::int AS age_days, g.name AS graded_by_name,
                                    s.name AS second_review_name
                               FROM claim c LEFT JOIN app_user g ON g.id = c.graded_by LEFT JOIN app_user s ON s.id = c.second_review_by
                              WHERE c.profile_id = %(id)s AND (%(w)s OR c.withdrawn_at IS NULL)
                                AND (%(all)s OR (c.classification <= %(clearance)s::tlp
                                     AND (c.section <> ALL(%(restricted)s) OR c.section = ANY(%(open)s))))
                              ORDER BY c.key_judgement DESC, c.created_at""", p)
    return with_ceilings(conn, rows, content, p["clearance"])


def open_claim(conn: Conn, user: User, claim_id, *, write: bool = True) -> dict:
    row = one(conn, "SELECT * FROM claim WHERE id = %s", (claim_id,))
    if row is None:
        raise not_found("That claim")
    access.open_profile(conn, user, row["profile_id"], write=write)
    if row["section"] in access.RESTRICTED and row["section"] not in user.sections:
        raise not_found("That claim")
    if one(conn, "SELECT 1 FROM claim WHERE id = %s AND classification <= %s::tlp", (claim_id, user.clearance)) is None:
        raise not_found("That claim")
    if write and row["withdrawn_at"]:
        raise conflict("That claim was withdrawn. Make a new one.")
    return row


# -- writing --------------------------------------------------------------------------------------------------

def create(conn: Conn, user: User, profile_id, *, section: str, label: str, value_: str, stance: str | None = None,
           key_judgement: bool = False, observed_at=None, valid_from=None, valid_to=None, classification: str | None = None,
           items: list | None = None) -> dict:
    p = access.open_profile(conn, user, profile_id, write=True)
    if section not in SECTIONS:
        raise invalid("That is not a section of a profile.")
    access.need_section(user, section)
    label_ = classification or p["classification"]
    access.need_clearance(user, label_)
    row = one(conn, """INSERT INTO claim (profile_id, section, label, value, stance, key_judgement, observed_at, valid_from,
                                          valid_to, classification, created_by)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
              (profile_id, section, label.strip(), value_.strip(), stance, key_judgement, observed_at, valid_from, valid_to,
               access.strictest(label_, p["classification"]), user.id))
    for item_id in items or []:
        attach(conn, user, row["id"], item_id, "SUPPORTS")
    ledger.record(conn, user, "CLAIM_ADDED", "claim", row["id"], profile_id, section=section, label=label.strip())
    access.touched(conn, profile_id)
    return row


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
    if i["classification"] != c["classification"]:
        conn.execute("UPDATE claim SET classification = greatest(classification, %s::tlp) WHERE id = %s", (i["classification"], claim_id))
    conn.execute("""INSERT INTO claim_item (claim_id, item_id, role, note, created_by) VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (claim_id, item_id) DO UPDATE SET role = EXCLUDED.role, note = EXCLUDED.note""",
                 (claim_id, item_id, role, note, user.id))
    if role == "CONTRADICTS":
        conn.execute("UPDATE claim SET contradiction_note = NULL WHERE id = %s", (claim_id,))
    ledger.record(conn, user, "CLAIM_ITEM_ADDED", "claim", claim_id, c["profile_id"], item=str(item_id), role=role)
    recheck(conn, user, [claim_id], "contradicting material was added" if role == "CONTRADICTS" else "its support changed")
    access.touched(conn, c["profile_id"])


def detach(conn: Conn, user: User, claim_id, item_id) -> None:
    c = open_claim(conn, user, claim_id)
    if value(conn, "DELETE FROM claim_item WHERE claim_id = %s AND item_id = %s RETURNING 1", (claim_id, item_id)) is None:
        raise not_found("That link")
    ledger.record(conn, user, "CLAIM_ITEM_REMOVED", "claim", claim_id, c["profile_id"], item=str(item_id))
    recheck(conn, user, [claim_id], "a supporting item was removed")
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
    conn.execute("UPDATE claim SET basis = NULL, confidence = NULL, reliability = NULL, credibility = NULL, graded_by = NULL, "
                 "graded_at = NULL, second_review_by = NULL, second_review_at = NULL WHERE id = %s", (claim_id,)) \
        if c["graded_by"] != user.id or c["basis"] != basis or not _same_grade(c, confidence, reliability, credibility) else None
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
                  grade=reliability + credibility, basis=basis, was=c["confidence"])
    if c["section"] == "IDENTITY" and ORDER[confidence] >= 2:
        alerts.tell_owner(conn, c["profile_id"], "SECOND_REVIEW", f"“{c['label']}” names a person at {confidence.lower()} "
                          "confidence. Ask someone else to review it.", str(claim_id))
    access.touched(conn, c["profile_id"])
    return _loaded(conn, claim_id)


def _same_grade(c: dict, confidence, reliability, credibility) -> bool:
    return (c["confidence"], c["reliability"], c["credibility"]) == (confidence, reliability, credibility)


def second_review(conn: Conn, user: User, claim_id) -> None:
    c = open_claim(conn, user, claim_id)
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


def edit(conn: Conn, user: User, claim_id, *, label=None, value_=None, stance=None, key_judgement=None,
         contradiction_note=None) -> None:
    """Changing what a claim says clears its grade: the old grade was given to different words."""
    c = open_claim(conn, user, claim_id)
    reworded = (label is not None and label.strip() != c["label"]) or (value_ is not None and value_.strip() != c["value"]) \
        or (stance is not None and stance != c["stance"])
    if reworded:
        _clear_grade(conn, claim_id)
        _reopen_if_completed(conn, user, c["profile_id"], claim_id, f"“{c['label']}” was reworded")
    conn.execute("""UPDATE claim SET label = coalesce(%s, label), value = coalesce(%s, value), stance = coalesce(%s, stance),
                           key_judgement = coalesce(%s, key_judgement), contradiction_note = coalesce(%s, contradiction_note)
                     WHERE id = %s""", (label and label.strip(), value_ and value_.strip(), stance, key_judgement, contradiction_note, claim_id))
    ledger.record(conn, user, "CLAIM_CHANGED", "claim", claim_id, c["profile_id"], reworded=reworded,
                  was=c["value"] if reworded else None, contradiction_explained=bool(contradiction_note))
    recheck(conn, user, [claim_id], "it was edited")
    access.touched(conn, c["profile_id"])


def _clear_grade(conn: Conn, claim_id) -> None:
    conn.execute("""UPDATE claim SET confidence = NULL, reliability = NULL, credibility = NULL, basis = NULL, graded_by = NULL,
                           graded_at = NULL, second_review_by = NULL, second_review_at = NULL WHERE id = %s""", (claim_id,))


def withdraw(conn: Conn, user: User, claim_id, reason: str) -> None:
    c = open_claim(conn, user, claim_id)
    if not reason.strip():
        raise invalid("Say why it is withdrawn.")
    conn.execute("UPDATE claim SET withdrawn_at = now(), withdrawn_reason = %s WHERE id = %s", (reason.strip(), claim_id))
    ledger.record(conn, user, "CLAIM_WITHDRAWN", "claim", claim_id, c["profile_id"], reason=reason.strip())
    _reopen_if_completed(conn, user, c["profile_id"], claim_id, f"“{c['label']}” was withdrawn")
    access.touched(conn, c["profile_id"])


def recheck(conn: Conn, actor, claim_ids: list, why: str) -> list:
    """Hold graded claims to what still supports them. Returns those that dropped."""
    dropped = []
    for claim_id in claim_ids:
        c = _loaded(conn, claim_id)
        if not c["confidence"] or c["withdrawn_at"]:
            continue
        if c["cap"] and ORDER[c["confidence"]] <= ORDER[c["cap"]]:
            continue
        if c["cap"]:
            conn.execute("UPDATE claim SET confidence = %s, lowered_from = %s, lowered_reason = %s WHERE id = %s",
                         (c["cap"], c["confidence"], why, claim_id))
        else:
            _clear_grade(conn, claim_id)
            conn.execute("UPDATE claim SET lowered_from = %s, lowered_reason = %s WHERE id = %s", (c["confidence"], why, claim_id))
        now = c["cap"].lower() if c["cap"] else "ungraded"
        ledger.record(conn, actor, "CLAIM_LOWERED", "claim", claim_id, c["profile_id"], was=c["confidence"], now=c["cap"], reason=why)
        alerts.tell_owner(conn, c["profile_id"], "CLAIM_LOWERED",
                          f"“{c['label']}” dropped from {c['confidence'].lower()} to {now} because {why}.", str(claim_id))
        _reopen_if_completed(conn, actor, c["profile_id"], claim_id, f"“{c['label']}” dropped to {now} because {why}")
        dropped.append(claim_id)
    return dropped


def recheck_profile(conn: Conn, actor, profile_id, why: str, section: str | None = None) -> None:
    ids = [r["id"] for r in all_rows(conn, "SELECT id FROM claim WHERE profile_id = %s AND confidence IS NOT NULL AND withdrawn_at IS NULL "
                                     "AND (%s::text IS NULL OR section = %s)", (profile_id, section, section))]
    recheck(conn, actor, ids, why)


def _reopen_if_completed(conn: Conn, actor, profile_id, claim_id, why: str) -> None:
    """A finished report that used this claim is superseded, never deleted, and the profile is open again."""
    stale = all_rows(conn, """SELECT v.id FROM profile_version v WHERE v.profile_id = %s AND v.purpose <> 'WORKING'
                                 AND v.content->'claims' @> jsonb_build_array(jsonb_build_object('id', %s::text))""",
                     (profile_id, str(claim_id)))
    if not stale:
        return
    ids = [v["id"] for v in stale]
    conn.execute("UPDATE report SET superseded_at = now(), superseded_reason = %s WHERE version_id = ANY(%s) AND superseded_at IS NULL",
                 (why, ids))
    if value(conn, "UPDATE profile SET work_state = 'REOPENED', updated_at = now() WHERE id = %s AND work_state <> 'REOPENED' RETURNING id",
             (profile_id,)):
        ledger.record(conn, actor, "PROFILE_REOPENED", "profile", profile_id, profile_id, reason=why)
        alerts.tell_owner(conn, profile_id, "REOPENED", f"The profile was reopened: {why}. Earlier reports are marked superseded.")
