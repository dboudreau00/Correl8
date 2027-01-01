"""The rules file: loaded, checked, and kept as an edition so a report can say which rules it met."""
from __future__ import annotations

import hashlib
import tomllib
from importlib.resources import files

from correl8 import ledger
from correl8.db import Conn, Jsonb, one
from correl8.errors import invalid

PURPOSES = ("WORKING", "ACTOR", "ATTRIBUTION", "STIX")
GATES = ("subject_basis", "classification", "primary_identifier", "claims_graded", "sealed_exhibit",
         "accounts_reviewed", "groups", "typing_signature", "behaviour", "ideology", "hypotheses",
         "contradictions", "exhibits_verified", "reviewed")
#: Whatever a policy file says, these cannot be signed past.
FIXED = {"subject_basis", "classification", "exhibits_verified"}
_NUMBERS = {("retention", "possible_days"): (1, 3650), ("retention", "sealed_days"): (1, 36500),
            ("retention", "report_days"): (1, 36500), ("retention", "stale_claim_days"): (1, 3650),
            ("review", "self_review_after_hours"): (1, 8760), ("caps", "no_independent_sources"): (2, 20),
            ("style", "minimum_words"): (250, 100000), ("style", "sufficient_words"): (250, 1000000),
            ("style", "minimum_background"): (3, 1000)}
#: Days a deleted item waits in the trash before it is purged, where the edition in force does not say.
TRASH_DAYS = 30
_CAPS = ("self_claim", "one_source", "all_unsealed", "open_contradiction", "style_only", "inference")


def parse(text: str) -> dict:
    try:
        p = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise invalid(f"The policy file is not valid TOML: {exc}") from exc
    problems = []
    if not str(p.get("version", "")).strip():
        problems.append("version is missing")
    for (table, key), (low, high) in _NUMBERS.items():
        v = p.get(table, {}).get(key)
        if type(v) is not int or not low <= v <= high:      # true is an int to isinstance
            problems.append(f"{table}.{key} must be a whole number from {low} to {high}")
    trash = p.get("retention", {}).get("trash_days", TRASH_DAYS)        # an edition from before the trash has none, and means the default
    if type(trash) is not int or not 1 <= trash <= 3650:
        problems.append("retention.trash_days must be a whole number from 1 to 3650")
    for key in _CAPS:
        if p.get("caps", {}).get(key) not in ("LOW", "MODERATE"):
            problems.append(f"caps.{key} must be LOW or MODERATE")
    gates = p.get("gates", {})
    for gate in GATES:
        row = gates.get(gate)
        if not (isinstance(row, list) and len(row) == 4 and set(row) <= {"required", "or_reason", "off"}):
            problems.append(f"gates.{gate} must list four of required, or_reason, off")
    for gate in FIXED - {"exhibits_verified"}:
        if gates.get(gate) != ["required"] * 4:
            problems.append(f"gates.{gate} must be required everywhere")
    if not FIXED <= set(p.get("gate_rules", {}).get("never_overridden", [])):
        problems.append("gate_rules.never_overridden must keep " + ", ".join(sorted(FIXED)))
    if problems:
        raise invalid("The policy file was not loaded.", problems)
    return p


def load(conn: Conn, text: str, actor) -> dict:
    """`upkeep.load_policy` is the way in: it also holds what is already graded to the new rules."""
    content = parse(text)
    digest = hashlib.sha256(text.encode()).digest()
    current = one(conn, "SELECT * FROM policy_version ORDER BY id DESC LIMIT 1")
    if current and bytes(current["sha256"]) == digest:
        return current
    if one(conn, "SELECT 1 FROM policy_version WHERE sha256 = %s OR version = %s", (digest, content["version"])):
        raise invalid("That edition was loaded before. Give the file a new version to bring its rules back.")
    row = one(conn, "INSERT INTO policy_version (version, sha256, content, activated_by) VALUES (%s, %s, %s, %s) RETURNING *",
              (content["version"], digest, Jsonb(content), actor.id))
    ledger.record(conn, actor, "POLICY_LOADED", detail_version=content["version"], sha256=digest.hex())
    return row


def default_text() -> str:
    return (files("correl8.policy") / "default.toml").read_text()


def current(conn: Conn) -> dict:
    row = one(conn, "SELECT * FROM policy_version ORDER BY id DESC LIMIT 1")
    return row or load(conn, default_text(), ledger.SYSTEM)


def requirement(content: dict, gate: str, purpose: str) -> str:
    return content["gates"][gate][PURPOSES.index(purpose)]
