"""The seven rules of docs/PROJECT-MAP.md section 15. Each test tries to break one, past the code, in the database."""
from __future__ import annotations

import make
import psycopg
import pytest
from psycopg.errors import CheckViolation, InsufficientPrivilege

GRADE = """UPDATE claim SET confidence = 'LOW', reliability = 'B', credibility = '2', basis = 'DIRECT_OBSERVATION',
                  graded_by = %s, graded_at = now(), rationale = %s WHERE id = %s"""


def setup(tx, *states, **more):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        items = [make.item(conn, p, u, s, **more) for s in states]
        return u, p, items, make.claim(conn, p, u, *items)


# Rule 1 ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", ["POSSIBLE", "RULED_OUT"])
def test_rule_1_unaccepted_material_cannot_support_a_graded_claim(tx, state):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        bad, c = make.item(conn, p, u, state), make.claim(conn, p, u, make.item(conn, p, u))
        make.grade(conn, u, c, "LOW")
    with pytest.raises(CheckViolation, match="cannot support a graded claim"), tx() as conn:
        conn.execute("INSERT INTO claim_item (claim_id, item_id, role, created_by) VALUES (%s, %s, 'SUPPORTS', %s)",
                     (c["id"], bad["id"], u.id))


def test_rule_1_holds_when_the_item_changes_instead(tx):
    u, p, (i,), c = setup(tx, "LINKED")
    with tx() as conn:
        make.grade(conn, u, c, "LOW")
    with pytest.raises(CheckViolation), tx() as conn:
        conn.execute("UPDATE item SET state = 'POSSIBLE' WHERE id = %s", (i["id"],))


# Rule 2 ------------------------------------------------------------------------------------------------------

def test_rule_2_a_graded_claim_needs_an_item(tx):
    u, p, _, c = setup(tx)
    with pytest.raises(CheckViolation, match="at least one supporting item"), tx() as conn:
        conn.execute(GRADE, (u.id, "because", c["id"]))


def test_rule_2_a_graded_claim_needs_a_reason(tx):
    u, p, _, c = setup(tx, "LINKED")
    with pytest.raises(CheckViolation), tx() as conn:
        conn.execute(GRADE, (u.id, "  ", c["id"]))


def test_rule_2_the_last_support_cannot_be_taken_away(tx):
    u, p, (i,), c = setup(tx, "LINKED")
    with tx() as conn:
        make.grade(conn, u, c, "LOW")
    with pytest.raises(CheckViolation), tx() as conn:
        conn.execute("DELETE FROM claim_item WHERE claim_id = %s", (c["id"],))


# Rule 3 ------------------------------------------------------------------------------------------------------

def test_rule_3_sealed_items_versions_and_ledger_rows_are_permanent(tx, connect):
    """Tried as the schema owner, which the application never is."""
    from correl8 import policy
    from correl8.config import owner_database_url
    u, p, (i,), _ = setup(tx, "SEALED")
    with tx() as conn:
        v = conn.execute("""INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id,
                                                         names_person, author_id)
                            VALUES (%s, 1, 'ACTOR', '{}', 'x', %s, false, %s) RETURNING id""",
                         (p["id"], policy.current(conn)["id"], u.id)).fetchone()["id"]
    attempts = {
        "UPDATE item SET title = 'other' WHERE id = %s": i["id"],
        "UPDATE item SET state = 'LINKED' WHERE id = %s": i["id"],
        "UPDATE item SET sealed_blob_id = NULL WHERE id = %s": i["id"],
        "DELETE FROM item WHERE id = %s": i["id"],
        "UPDATE profile_version SET number = 9 WHERE id = %s": v,
        "DELETE FROM profile_version WHERE id = %s": v,
        "UPDATE ledger SET action = 'X' WHERE object_id = %s": i["id"],
        "DELETE FROM ledger WHERE seq > 0 OR object_id = %s": i["id"],
    }
    for statement, target in attempts.items():
        with connect(owner_database_url()) as conn:
            if "ledger SET" in statement:
                statement, target = "UPDATE ledger SET action = 'X' WHERE profile_id = %s", p["id"]
            with pytest.raises(InsufficientPrivilege):
                conn.execute(statement, (target,))
            conn.rollback()


def test_rule_3_a_lock_is_only_ever_lengthened(tx):
    with tx() as conn:
        b = make.blob(conn, "sealed")
    for change in ("locked_until = now()", "locked_until = NULL", "deleted_at = now()", "version_id = 'v2'", "sha256 = blake3"):
        with pytest.raises(psycopg.Error), tx() as conn:
            conn.execute(f"UPDATE blob SET {change} WHERE id = %s", (b["id"],))
    with tx() as conn:
        conn.execute("UPDATE blob SET locked_until = locked_until + interval '1 day' WHERE id = %s", (b["id"],))


# Rule 4 ------------------------------------------------------------------------------------------------------

def test_rule_4_the_sealed_copy_is_the_file_that_was_received(tx):
    u, p, (i,), _ = setup(tx, "LINKED")
    for bucket, sha in (("sealed", None), ("possibles", "same")):
        with pytest.raises(CheckViolation, match="not the file that was received"), tx() as conn:
            intake = conn.execute("SELECT sha256 FROM blob WHERE id = %s", (i["blob_id"],)).fetchone()["sha256"]
            other = make.blob(conn, bucket, intake if sha else None)
            conn.execute("UPDATE item SET state = 'SEALED', sealed_blob_id = %s WHERE id = %s", (other["id"], i["id"]))


# Rule 5 ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("basis", [None, "", "          ", "too short"])
def test_rule_5_nobody_is_profiled_without_a_reason(tx, basis):
    with pytest.raises(psycopg.IntegrityError), tx() as conn:
        make.profile(conn, make.user(conn), subject_basis=basis)


# Rule 6 ------------------------------------------------------------------------------------------------------

def test_rule_6_our_own_output_supports_nothing(tx):
    u, p, _, c = setup(tx)
    with pytest.raises(CheckViolation, match="exported by Correl8"), tx() as conn:
        ours = make.item(conn, p, u, origin="CORREL8_EXPORT")
        conn.execute("INSERT INTO claim_item (claim_id, item_id, role, created_by) VALUES (%s, %s, 'SUPPORTS', %s)",
                     (c["id"], ours["id"], u.id))
        conn.execute(GRADE, (u.id, "because", c["id"]))


def test_rule_6_the_origin_mark_cannot_be_washed_off(tx):
    with tx() as conn:
        u = make.user(conn)
        i = make.item(conn, make.profile(conn, u), u, origin="CORREL8_EXPORT")
    with pytest.raises(InsufficientPrivilege), tx() as conn:
        conn.execute("UPDATE item SET origin = 'EXTERNAL' WHERE id = %s", (i["id"],))


# Rule 7 ------------------------------------------------------------------------------------------------------

def version(conn, p, author, names_person):
    from correl8 import policy
    return conn.execute("""INSERT INTO profile_version (profile_id, number, purpose, content, content_sha256, policy_id,
                                                        names_person, author_id)
                           VALUES (%s, (SELECT count(*) + 1 FROM profile_version WHERE profile_id = %s), 'ATTRIBUTION', '{}',
                                   'x', %s, %s, %s) RETURNING id""",
                        (p["id"], p["id"], policy.current(conn)["id"], names_person, author.id)).fetchone()["id"]


def review(conn, v, reviewer, kind, decision="APPROVED"):
    conn.execute("INSERT INTO review (version_id, kind, reviewer_id, decision) VALUES (%s, %s, %s, %s)",
                 (v, kind, reviewer.id, decision))


def test_rule_7_an_author_is_not_their_own_reviewer(tx):
    with tx() as conn:
        author, other = make.user(conn), make.user(conn, "REVIEWER")
        p = make.profile(conn, author)
        plain, named = version(conn, p, author, False), version(conn, p, author, True)
    for v, who, kind, why in ((plain, author, "INDEPENDENT", "cannot be its independent reviewer"),
                              (plain, other, "SELF", "only the author can self-review"),
                              (named, author, "SELF", "needs an independent reviewer")):
        with pytest.raises(CheckViolation, match=why), tx() as conn:
            review(conn, v, who, kind)
    with tx() as conn:
        review(conn, plain, author, "SELF")
        review(conn, named, other, "INDEPENDENT")
        review(conn, named, author, "SELF", "RETURNED")
