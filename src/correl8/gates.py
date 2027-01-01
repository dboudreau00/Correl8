"""What a profile still needs before a version, a report or an export may be made from it.

The policy file says which gates each purpose asks. This module answers them. A gate never says what a reader may not
open: it counts.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from correl8 import ledger, policy, store
from correl8.accounts import TLP, User
from correl8.claims import NAMES, ORDER, REMARK, TESTED, ceiling
from correl8.db import Conn, all_rows, one, transaction, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.vocab import LABELS

TABS = {"subject_basis": "overview", "classification": "overview", "primary_identifier": "accounts", "claims_graded": "overview",
        "sealed_exhibit": "evidence", "accounts_reviewed": "accounts", "groups": "groups", "typing_signature": "writing",
        "behaviour": "behaviour", "ideology": "ideology", "hypotheses": "attribution", "contradictions": "overview",
        "exhibits_verified": "evidence", "reviewed": "reports"}
_SECTION_TAB = {"GROUPS": "groups", "STYLE": "writing", "BEHAVIOUR": "behaviour", "IDEOLOGY": "ideology", "ATTRIBUTION": "attribution",
                "IDENTITY": "attribution"}
_ASSESSED = {"groups": "GROUPS", "typing_signature": "STYLE", "behaviour": "BEHAVIOUR", "ideology": "IDEOLOGY"}
_MISSING = {"groups": "No group or associate is recorded.", "typing_signature": "The typing signature has not been run.",
            "behaviour": "No behaviour is recorded.", "ideology": "No motivation is recorded."}
#: Claims `c` that count: not withdrawn, and not riding on a tie that is only a suggestion or was removed.
SETTLED = """c.withdrawn_at IS NULL AND NOT EXISTS (SELECT 1 FROM relationship r WHERE r.claim_id = c.id
                                                     AND (r.suggested OR r.removed_at IS NOT NULL))"""
#: Indicators `x` that still have a claim, and those that also still say what it says, on three accepted excerpts.
CLAIMED = "x.removed_at IS NULL AND EXISTS (SELECT 1 FROM claim c WHERE c.id = x.claim_id AND c.withdrawn_at IS NULL)"
HOLDS = f"""({CLAIMED} AND x.statement = (SELECT c.value FROM claim c WHERE c.id = x.claim_id)
             AND (SELECT count(DISTINCT {REMARK.replace("x.", "q.")}) FROM indicator_excerpt q JOIN item i ON i.id = q.item_id
                   WHERE q.indicator_id = x.id AND i.state IN ('LINKED', 'SEALED')) >= 3)"""


def left_out(purpose: str, include_identity: bool) -> list[str]:
    """Sections whose claims do not go into an output of this purpose."""
    return ([] if include_identity and purpose != "STIX" else ["IDENTITY"]) + (["BEHAVIOUR"] if purpose == "STIX" else [])


def _profiles(conn: Conn, ids: list, identity: bool) -> dict:
    from correl8 import style
    signed = style.signed(conn, ids)
    return {r["id"]: r | {"typing_signature": r["id"] in signed} for r in all_rows(conn, f"""
        SELECT p.id, p.work_state, length(btrim(p.subject_basis)) AS basis, p.accounts_reviewed_at,
               u.is_active AS owner_active, u.clearance >= p.classification AS owner_cleared,
               (SELECT count(*) FROM account a WHERE a.profile_id = p.id AND a.held_by = 'ACTOR') AS accounts,
               greatest((SELECT max(a.created_at) FROM account a WHERE a.profile_id = p.id),
                        (SELECT max(a.created_at) FROM forum_account a WHERE a.profile_id = p.id AND a.removed_at IS NULL),
                        (SELECT max(a.created_at) FROM alias a WHERE a.profile_id = p.id)) AS newest,
               EXISTS (SELECT 1 FROM relationship r WHERE p.id IN (r.source_id, r.target_id) AND r.removed_at IS NULL
                          AND NOT r.suggested) AS groups,
               EXISTS (SELECT 1 FROM indicator x WHERE x.profile_id = p.id AND {CLAIMED}) AS behaviour,
               (SELECT count(*) FROM indicator x WHERE x.profile_id = p.id AND {CLAIMED} AND NOT {HOLDS}) AS thin,
               EXISTS (SELECT 1 FROM motivation x WHERE x.profile_id = p.id AND {CLAIMED}) AS ideology,
               EXISTS (SELECT 1 FROM account a WHERE a.profile_id = p.id AND {NAMES}) AS strong_identifier,
               (SELECT count(*) FROM hypothesis h WHERE h.profile_id = p.id AND {TESTED}) AS tested,
               (SELECT count(*) FROM hypothesis h WHERE h.profile_id = p.id AND h.removed_at IS NULL
                   AND (%(identity)s OR NOT h.names_person)) AS hypotheses,
               (SELECT count(*) FROM item i WHERE i.profile_id = p.id AND i.integrity_failed_at IS NOT NULL
                   AND i.purged_at IS NULL AND i.state <> 'RULED_OUT') AS failed
          FROM profile p JOIN app_user u ON u.id = p.owner_id WHERE p.id = ANY(%(ids)s)""", {"ids": ids, "identity": identity})}


def _claims(conn: Conn, ids: list, without: list[str], caps: dict, profiles: dict) -> dict:
    """Each claim with what the gates ask of it. `above`: graded higher than these caps allow for the support it has now."""
    out: dict = {i: [] for i in ids}
    for r in all_rows(conn, f"""
            SELECT c.*, coalesce(bool_or(ci.role = 'SUPPORTS' AND i.state = 'SEALED' AND i.origin = 'EXTERNAL'), false) AS sealed,
                   coalesce(bool_or(ci.role = 'CONTRADICTS' AND i.state IN ('LINKED', 'SEALED')), false)
                     AND btrim(coalesce(c.contradiction_note, '')) = '' AS contradicted,
                   coalesce(jsonb_agg(jsonb_build_object('role', ci.role, 'state', i.state, 'origin', i.origin, 'origin_group', i.origin_group))
                     FILTER (WHERE i.id IS NOT NULL), '[]') AS items
              FROM claim c LEFT JOIN claim_item ci ON ci.claim_id = c.id LEFT JOIN item i ON i.id = ci.item_id
             WHERE c.profile_id = ANY(%s) AND c.section <> ALL(%s) AND {SETTLED}
             GROUP BY c.id ORDER BY c.created_at""", (ids, without)):
        p = profiles.get(r["profile_id"], {})
        top = ceiling(r, r["items"], caps, {"strong_identifier": p.get("strong_identifier"), "hypotheses": p.get("tested", 0),
                                            "second_review": r["second_review_by"] is not None}) if r["confidence"] else None
        out[r["profile_id"]].append(r | {"above": top is not None and ORDER[r["confidence"]] > ORDER.get(top.cap, 0)})
    return out


def _assessments(conn: Conn, ids: list) -> dict:
    return {(r["profile_id"], r["section"]): r["assessed"] for r in all_rows(
        conn, "SELECT profile_id, section, assessed FROM section_assessment WHERE profile_id = ANY(%s)", (ids,))}


def _reviewed(conn: Conn, ids: list, purpose: str) -> dict:
    return {r["profile_id"]: r for r in all_rows(conn, """
        SELECT DISTINCT ON (v.profile_id) v.profile_id, v.names_person,
               EXISTS (SELECT 1 FROM review r WHERE r.version_id = v.id AND r.decision = 'APPROVED') AS approved
          FROM profile_version v WHERE v.profile_id = ANY(%s) AND v.purpose = %s ORDER BY v.profile_id, v.number DESC""", (ids, purpose))}


def _named(claims: list[dict], user: User | None) -> str:
    """Up to three labels this reader may see. Nothing is said about the others beyond the count before this."""
    seen = [c["label"] for c in claims if user and TLP.index(c["classification"]) <= TLP.index(user.clearance)
            and (c["section"] not in ("BEHAVIOUR", "IDEOLOGY", "IDENTITY") or c["section"] in user.sections)][:3]
    return f" ({', '.join(seen)})" if seen else ""


def _count(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


def _answer(gate: str, need: str, p: dict, claims: list[dict], assessed: dict, review: dict | None, identity: bool,
            user: User | None) -> tuple[bool, str, str]:
    """(passes, what is missing, where to fix it)."""
    tab = TABS[gate]
    if gate == "subject_basis":
        return p["basis"] >= 10, "Say why this is a subject.", tab
    if gate == "classification":
        why = "Its owner's account is off. Choose another owner." if not p["owner_active"] else \
            "Its owner is not cleared for its classification. Choose another owner."
        return p["owner_active"] and p["owner_cleared"], why, tab
    if gate == "primary_identifier":
        return p["accounts"] > 0, "Add at least one account or identifier.", tab
    if gate == "claims_graded":
        if not claims:
            return False, "Nothing is claimed yet. Add a claim and grade it.", tab
        open_, high = [c for c in claims if not c["confidence"]], [c for c in claims if c["above"]]
        said = [f"{_count(len(open_), 'claim')} still to grade{_named(open_, user)}."] if open_ else []
        if high:
            said.append(f"{_count(len(high), 'claim')} graded above what the support allows{_named(high, user)}. Grade it again, or add support.")
        mine = next((c for c in open_ or high if user is None or TLP.index(c["classification"]) <= TLP.index(user.clearance)
                     and (c["section"] not in ("BEHAVIOUR", "IDEOLOGY", "IDENTITY") or c["section"] in user.sections)), None)
        return not said, " ".join(said), _SECTION_TAB.get(mine["section"], tab) if mine else tab
    if gate == "sealed_exhibit":
        return any(c["sealed"] for c in claims), "No claim rests on sealed evidence. Seal at least one supporting item.", tab
    if gate == "accounts_reviewed":
        at = p["accounts_reviewed_at"]
        return bool(at and (p["newest"] is None or p["newest"] <= at)), \
            "Accounts or aliases were added since the last review. Look through them again." if at else \
            "Look through the accounts and aliases, then mark them reviewed.", tab
    if gate == "behaviour" and p["thin"]:
        return False, f"{_count(p['thin'], 'indicator')} without three accepted excerpts, or whose claim was reworded. Record it again, or remove it.", tab
    if gate in _ASSESSED:
        said = assessed.get((p["id"], _ASSESSED[gate]))
        done = p[gate] or said is True or (said is False and need == "or_reason")
        return done, _MISSING[gate] + (" Add it, or say why it was not assessed." if need == "or_reason" else " Add it."), tab
    if gate == "hypotheses":
        return p["hypotheses"] >= 2, f"{_count(p['hypotheses'], 'explanation')} on record. Test at least two, and keep the rejected ones.", tab
    if gate == "contradictions":
        open_ = [c for c in claims if c["contradicted"]]
        return not open_, f"{_count(len(open_), 'claim')} contradicted without an answer{_named(open_, user)}. Say how each was dealt with.", \
            _SECTION_TAB.get(open_[0]["section"], tab) if open_ else tab
    if gate == "exhibits_verified":
        return p["failed"] == 0, f"{_count(p['failed'], 'stored file')} no longer matching the hash taken on arrival. Restore it from " \
            "backup, or rule the item out.", tab
    done = bool(review and review["approved"] and review["names_person"] == identity and p["work_state"] == "COMPLETE")
    return done, "After you submit it, somebody else has to approve the version.", tab


def _needs(content: dict, purpose: str, identity: bool) -> list[tuple[str, str]]:
    """(gate, requirement) for those this purpose asks. Naming a person always asks for a second reviewer."""
    out = [(g, policy.requirement(content, g, purpose)) for g in policy.GATES]
    return [(g, "required" if g == "reviewed" and identity else need) for g, need in out
            if need != "off" or (g == "reviewed" and identity)]


def evaluate(conn: Conn, profile_id, purpose: str, *, user: User | None = None, include_identity: bool = False) -> list[dict]:
    """Gate[] for one profile. Files are not read here: `rehash` does that when something is made."""
    if purpose not in policy.PURPOSES:
        raise invalid("That is not something a profile can be checked for.")
    content = policy.current(conn)["content"]
    identity = include_identity and purpose in ("ACTOR", "ATTRIBUTION")
    p = next(iter(_profiles(conn, [profile_id], identity).values()), None)
    if p is None:
        raise not_found("That profile")
    claims = _claims(conn, [p["id"]], left_out(purpose, identity), content["caps"], {p["id"]: p})[p["id"]]
    assessed, review = _assessments(conn, [p["id"]]), _reviewed(conn, [p["id"]], purpose).get(p["id"])
    fixed = policy.FIXED | set(content["gate_rules"]["never_overridden"]) | ({"reviewed"} if identity else set())
    out = []
    for gate, need in _needs(content, purpose, identity):
        ok, missing, tab = _answer(gate, need, p, claims, assessed, review, identity, user)
        out.append({"key": gate, "label": LABELS["gate"][gate], "requirement": need, "ok": ok, "detail": "" if ok else missing,
                    "tab": tab, "can_override": gate not in fixed})
    return out


def completeness(conn: Conn, ids) -> dict:
    """{id: 0 to 100}: the share of the actor profile's gates that pass. Four queries however many profiles."""
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {}
    content = policy.current(conn)["content"]
    needs, profiles, assessed = _needs(content, "ACTOR", False), _profiles(conn, ids, False), _assessments(conn, ids)
    claims = _claims(conn, ids, left_out("ACTOR", False), content["caps"], profiles)
    review = _reviewed(conn, ids, "ACTOR") if any(g == "reviewed" for g, _ in needs) else {}
    return {i: 100 * sum(_answer(g, need, p, claims[i], assessed, review.get(i), False, None)[0] for g, need in needs) // max(len(needs), 1)
            for i, p in profiles.items()}


# -- files that stopped matching ------------------------------------------------------------------------------

class FilesChanged(Refused):
    """Evidence whose stored file is not the one that arrived. `items` are marked again after the refusal rolls back."""

    def __init__(self, items: list):
        super().__init__(409, "A stored file no longer matches the hash taken when it arrived, so nothing was made from this profile.",
                         ["Administrators were told. Restore the file from backup, or rule the item out."], code="conflict")
        self.items = items


def _verify(conn: Conn, user, item: dict) -> bool:
    from correl8 import items
    return items.verify(conn, user or ledger.SYSTEM, item)


def rehash(conn: Conn, item_ids: list) -> list[dict]:
    """Read and hash every stored file again. Raises `FilesChanged` when one differs. Nothing is on record until
    `rehashed`, because whoever holds the ledger keeps everybody else waiting."""
    # The original of a dump goes under its retention rule, and the item stays.
    rows = all_rows(conn, """SELECT b.*, i.id AS item_id, i.profile_id FROM item i JOIN blob b ON b.id = coalesce(i.sealed_blob_id, i.blob_id)
                              WHERE b.deleted_at IS NULL AND i.id = ANY(%s::uuid[]) ORDER BY i.id""", ([str(i) for i in item_ids],))
    bad = [r["item_id"] for r in rows if not store.matches(r)]
    if bad:
        raise FilesChanged(bad)
    return rows


def rehashed(conn: Conn, user, rows: list[dict]) -> int:
    """Write down what `rehash` found. Call it after everything slow."""
    for r in rows:
        ledger.record(conn, user, "ITEM_VERIFIED", "item", r["item_id"], r["profile_id"], matches=True)
    return len(rows)


def need_intact(conn: Conn, profile_id) -> None:
    """Every export of a profile stops while one of its files does not match its hash."""
    if value(conn, """SELECT 1 FROM item WHERE profile_id = %s AND integrity_failed_at IS NOT NULL AND purged_at IS NULL
                         AND state <> 'RULED_OUT' LIMIT 1""", (profile_id,)):
        raise conflict("A stored file of this profile no longer matches its hash, so nothing can be exported from it.",
                       ["Restore the file from backup, or rule the item out."])


@contextmanager
def remembering(user) -> Iterator[Conn]:
    """A transaction for work that re-hashes evidence. A mismatch refuses the work, which also rolls back the mark and
    the alerts about it, so those are written again on their own."""
    try:
        with transaction() as conn:
            yield conn
    except FilesChanged as exc:
        for id_ in exc.items:
            with transaction() as conn:
                _verify(conn, user, one(conn, "SELECT * FROM item WHERE id = %s", (id_,)))
        raise
