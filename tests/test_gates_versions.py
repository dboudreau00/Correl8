"""What a profile needs before it can be finished, and how a finished version is frozen and reviewed."""
from __future__ import annotations

import datetime as dt
import io
import os
import uuid
from types import SimpleNamespace

import make
import psycopg
import pytest
from api import Browser, error

from correl8 import claims, gates, store, versions
from correl8.db import all_rows, one, value
from correl8.errors import Refused


def stored(conn, p, u, data: bytes, state="LINKED", **more):
    """An item whose file really is in storage."""
    got = store.receive(io.BytesIO(data))
    try:
        b = store.put(conn, got, where="possibles", media_type="text/plain", filename=more.pop("filename", "thread.txt"), created_by=u.id)
    finally:
        os.unlink(got.path)
    i = make.item(conn, p, u, "LINKED", blob_id=b["id"], **more)
    if state == "SEALED":
        locked = store.seal(conn, b, until=make.SOON.replace(microsecond=0), actor_id=u.id)
        i = one(conn, "UPDATE item SET state = 'SEALED', sealed_blob_id = %s, sealed_at = now(), sealed_by = %s WHERE id = %s RETURNING *",
                (locked["id"], u.id, i["id"]))
    return i


def account(conn, p, u, type_="TELEGRAM_ID", norm=None, **more):
    norm = norm or str(uuid.uuid4().int)[:12]
    fields = {"profile_id": p["id"], "type": type_, "value": norm, "norm": norm, "strong": True, "created_by": u.id} | more
    return one(conn, f"INSERT INTO account ({', '.join(fields)}) VALUES ({', '.join(['%s'] * len(fields))}) RETURNING *", tuple(fields.values()))


def assess(conn, p, u, *sections, assessed=False, reason="Nobody has looked at this yet."):
    for s in sections:
        conn.execute("INSERT INTO section_assessment (profile_id, section, assessed, reason, recorded_by) VALUES (%s, %s, %s, %s, %s)",
                     (p["id"], s, assessed, reason, u.id))


def hypotheses(conn, p, u, *statements, **more):
    for s in statements or ("One person runs both accounts.", "Two people share the accounts."):
        conn.execute("INSERT INTO hypothesis (profile_id, statement, names_person, created_by) VALUES (%s, %s, %s, %s)",
                     (p["id"], s, more.get("names_person", False), u.id))


def ready(conn, u, **more) -> tuple[dict, dict]:
    """A profile that meets every gate of an actor profile and of an attribution report, and its one claim."""
    p = make.profile(conn, u, **more)
    sealed = stored(conn, p, u, os.urandom(40), "SEALED")
    linked = stored(conn, p, u, os.urandom(40))
    c = make.claim(conn, p, u, sealed, linked, key_judgement=True)
    make.grade(conn, u, c)
    account(conn, p, u, platform="forum-a", item_id=sealed["id"])
    hypotheses(conn, p, u)
    assess(conn, p, u, "GROUPS", "STYLE", "BEHAVIOUR", "IDEOLOGY")
    conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp(), work_state = 'WORKING' WHERE id = %s", (p["id"],))
    return p, c


def unmet(conn, p, purpose="ACTOR", **more) -> list[str]:
    return [g["key"] for g in gates.evaluate(conn, p["id"], purpose, **more) if not g["ok"]]


def put(sql):
    return lambda conn, p, u, c: conn.execute(sql, {"p": p["id"], "u": u.id})


def contradict(conn, p, u, c):
    claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "CONTRADICTS")


def unseal(conn, p, u, c):
    linked = stored(conn, p, u, os.urandom(40))
    claims.attach(conn, u, c["id"], linked["id"], "SUPPORTS")
    sealed = value(conn, "SELECT id FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],))
    claims.detach(conn, u, c["id"], sealed)


#: Each leaves a finished profile short of one gate and no other.
ONE_SHORT = {
    "classification": put("UPDATE app_user SET is_active = false WHERE id = %(u)s"),
    "primary_identifier": put("DELETE FROM account WHERE profile_id = %(p)s"),
    "claims_graded": lambda conn, p, u, c: make.claim(conn, p, u, label="Language"),
    "sealed_exhibit": unseal,
    "accounts_reviewed": lambda conn, p, u, c: account(conn, p, u),
    "groups": put("DELETE FROM section_assessment WHERE profile_id = %(p)s AND section = 'GROUPS'"),
    "typing_signature": put("DELETE FROM section_assessment WHERE profile_id = %(p)s AND section = 'STYLE'"),
    "behaviour": put("DELETE FROM section_assessment WHERE profile_id = %(p)s AND section = 'BEHAVIOUR'"),
    "ideology": put("DELETE FROM section_assessment WHERE profile_id = %(p)s AND section = 'IDEOLOGY'"),
    "contradictions": contradict,
    "exhibits_verified": put("UPDATE item SET integrity_failed_at = now() WHERE profile_id = %(p)s AND state = 'SEALED'"),
}


@pytest.mark.parametrize("gate", ONE_SHORT)
def test_a_profile_missing_only_this_is_refused(tx, gate):
    with tx() as conn:
        u = make.user(conn)
        p, c = ready(conn, u)
        assert unmet(conn, p) == [] and gates.completeness(conn, [p["id"]]) == {p["id"]: 100}
    with tx() as conn:
        ONE_SHORT[gate](conn, p, u, c)
    with tx() as conn:
        assert unmet(conn, p) == [gate]
        assert 0 < gates.completeness(conn, [p["id"]])[p["id"]] < 100
    with pytest.raises(Refused) as e, tx() as conn:
        versions.submit(conn, u, p["id"], purpose="ACTOR")
    assert e.value.status == 409 and len(e.value.reasons) == 1


def test_a_missing_subject_basis_is_refused(scratch, connect):
    """The database does not let it happen, so the rule is taken away from a copy of the database first."""
    app, owner = scratch
    with connect(owner, autocommit=True) as conn:
        for (name,) in [tuple(r.values()) for r in all_rows(conn, """SELECT conname FROM pg_constraint WHERE conrelid = 'profile'::regclass
                                                                       AND pg_get_constraintdef(oid) LIKE '%%subject_basis%%'""")]:
            conn.execute(f'ALTER TABLE profile DROP CONSTRAINT "{name}"')
    with connect(app) as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        conn.execute("UPDATE profile SET subject_basis = ' ' WHERE id = %s", (p["id"],))
        assert unmet(conn, p) == ["subject_basis"] == unmet(conn, p, "WORKING")


def test_attribution_needs_hypotheses_and_a_reviewer(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        assert unmet(conn, p, "ATTRIBUTION") == ["reviewed"]
        conn.execute("UPDATE hypothesis SET removed_at = now() WHERE id = (SELECT id FROM hypothesis WHERE profile_id = %s LIMIT 1)", (p["id"],))
        assert unmet(conn, p, "ATTRIBUTION") == ["hypotheses", "reviewed"]
        assert unmet(conn, p) == [], "an actor profile does not ask for them"


def test_gates_say_no_more_than_the_reader_may_know(tx):
    with tx() as conn:
        u, low = make.user(conn), make.user(conn, clearance="AMBER", sections=())
        p, _ = ready(conn, u)
        for more in ({"section": "BEHAVIOUR", "label": "Panics"}, {"label": "Red thing", "classification": "RED"}, {"label": "Open thing"}):
            make.claim(conn, p, u, **more)
    (g,) = [g for g in Browser(low).get(f"/profiles/{p['id']}/gates").json() if not g["ok"]]
    assert set(g) == {"key", "label", "requirement", "ok", "detail", "tab", "can_override"}
    assert g["key"] == "claims_graded" and "3 claims" in g["detail"] and "Open thing" in g["detail"]
    assert "Panics" not in g["detail"] and "Red" not in g["detail"]
    error(Browser(low).get(f"/profiles/{p['id']}/gates?include_identity=true"), 403)


def test_completeness_of_many_takes_the_same_queries_as_of_one(tx, monkeypatch):
    with tx() as conn:
        u = make.user(conn)
        ids = [make.profile(conn, u)["id"] for _ in range(20)]
        gates.completeness(conn, ids[:1])
        ran = []
        monkeypatch.setattr(gates, "all_rows", lambda *a: ran.append(1) or all_rows(*a))
        assert set(gates.completeness(conn, ids)) == set(ids)
    assert len(ran) <= 4


# -- submitting -----------------------------------------------------------------------------------------------

def start(tx, role="ANALYST", **more):
    with tx() as conn:
        u = make.user(conn, role)
        p, c = ready(conn, u, **more)
    return u, p, c


def submit(u, p, status=200, **body):
    r = Browser(u).post(f"/profiles/{p['id']}/versions", json={"purpose": "ACTOR", "include_identity": False, "overrides": []} | body)
    assert r.status_code == status, r.text
    return r.json()


def state(tx, p):
    with tx() as conn:
        return value(conn, "SELECT work_state FROM profile WHERE id = %s", (p["id"],))


def test_an_actor_profile_is_frozen_and_complete(tx):
    u, p, c = start(tx)
    v = submit(u, p)
    assert (v["number"], v["state"], v["names_person"], v["review"]["allowed"]) == (1, "COMPLETE", False, None)
    assert state(tx, p) == "COMPLETE"
    with tx() as conn:
        claims.edit(conn, u, c["id"], value_="Ransomware operator")
    d = Browser(u).get(f"/versions/{v['id']}").json()
    assert d["claims"][0]["value"] == "Initial access broker" and d["withheld"] == [] and d["can_report"] == []
    assert set(d) - set(v) == {"claims", "gates", "sections", "withheld", "can_report", "cannot_report", "unreviewed"}
    with tx() as conn:
        row = one(conn, "SELECT content, content_sha256 FROM profile_version WHERE id = %s", (v["id"],))
        from correl8.jsonutil import digest
        assert digest(row["content"]) == bytes(row["content_sha256"]), "what comes back from the database hashes the same"
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action IN ('VERSION_SUBMITTED', 'VERSION_OPENED')", (v["id"],)) == 2
    assert state(tx, p) == "REOPENED"


def test_signing_past_a_gate(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        ONE_SHORT["sealed_exhibit"](conn, p, u, one(conn, "SELECT * FROM claim WHERE profile_id = %s", (p["id"],)))
    e = submit(u, p, 409)["error"]
    assert e["reasons"] == ["Sealed evidence: No claim rests on sealed evidence. Seal at least one supporting item."]
    submit(u, p, 400, overrides=[{"gate": "sealed_exhibit", "reason": "Because"}])
    v = submit(u, p, overrides=[{"gate": "sealed_exhibit", "reason": "The source closes tonight."}])
    assert [(o["gate"], o["reason"], o["by"]["name"]) for o in v["overrides"]] == [("sealed_exhibit", "The source closes tonight.", u.name)]


@pytest.mark.parametrize("gate", ["classification", "exhibits_verified"])
def test_some_gates_cannot_be_signed_past(tx, gate):
    u, p, c = start(tx)
    with tx() as conn:
        if gate == "classification":        # the owner goes, and somebody else tries
            other = make.user(conn)
            ONE_SHORT[gate](conn, p, u, c)
            u = other
        else:
            ONE_SHORT[gate](conn, p, u, c)
    e = submit(u, p, 409, overrides=[{"gate": gate, "reason": "I am sure that it is fine."}])["error"]
    assert "Nobody can sign past" in e["message"]


def test_nobody_submits_what_they_may_not_open(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low = make.user(conn, sections=())
        make.grade(conn, u, make.claim(conn, p, u, one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],)),
                                       section="BEHAVIOUR", stance="INFERRED"))
    submit(low, p, 403)
    assert set(submit(u, p)) and state(tx, p) == "COMPLETE"


def test_a_file_that_changed_stops_it_and_stays_marked(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        i = one(conn, "SELECT i.id, b.object_key FROM item i JOIN blob b ON b.id = i.blob_id WHERE i.profile_id = %s AND i.state = 'LINKED'", (p["id"],))
    store.client().put_object(store.bucket("possibles"), i["object_key"], io.BytesIO(b"something else"), 14)
    assert "no longer matches" in submit(u, p, 409)["error"]["message"]
    with tx() as conn:
        assert value(conn, "SELECT integrity_failed_at FROM item WHERE id = %s", (i["id"],)) is not None
        assert value(conn, "SELECT count(*) FROM profile_version WHERE profile_id = %s", (p["id"],)) == 0


# -- reviewing ------------------------------------------------------------------------------------------------

def decide(u, v, status=200, decision="APPROVED", note=""):
    r = Browser(u).post(f"/versions/{v['id']}/review", json={"decision": decision, "note": note})
    assert r.status_code == status, r.text
    return r.json()


def test_an_attribution_waits_for_somebody_else(tx):
    u, p, _ = start(tx)
    v = submit(u, p, purpose="ATTRIBUTION")
    assert v["state"] == "IN_REVIEW" == state(tx, p) and v["review"]["allowed"] is None and "self-review after" in v["review"]["why"]
    with tx() as conn:
        analyst, reviewer = make.user(conn), make.user(conn, "REVIEWER")
        assert [w["id"] for w in versions.waiting_for(conn, reviewer) if w["profile"]["id"] == p["id"]] == [uuid.UUID(v["id"])]
        assert versions.waiting_for(conn, analyst) == [] == versions.waiting_for(conn, u)
    decide(u, v, 403)
    decide(analyst, v, 403)
    decide(reviewer, v, 400, decision="RETURNED")
    done = decide(reviewer, v)
    assert done["state"] == "COMPLETE" == state(tx, p) and done["reviews"][0]["kind"] == "INDEPENDENT"
    decide(reviewer, v, 409)
    with tx() as conn:
        assert unmet(conn, p, "ATTRIBUTION") == []
    error(Browser(reviewer).stale().post(f"/versions/{v['id']}/review", json={"decision": "APPROVED", "note": ""}), 403, "confirm")


def test_a_returned_version_is_followed_by_another(tx):
    u, p, _ = start(tx)
    v = submit(u, p, purpose="ATTRIBUTION")
    with tx() as conn:
        reviewer = make.user(conn, "REVIEWER")
    assert decide(reviewer, v, decision="RETURNED", note="Say who sold it.")["state"] == "RETURNED"
    assert state(tx, p) == "WORKING"
    assert submit(u, p, purpose="ATTRIBUTION")["number"] == 2


def later(monkeypatch):
    """A version cannot be backdated, so the clock moves instead."""
    real = dt.datetime

    class Tomorrow(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + dt.timedelta(hours=25)
    monkeypatch.setattr(versions, "dt", SimpleNamespace(datetime=Tomorrow, timedelta=dt.timedelta, UTC=dt.UTC))


def test_self_review_opens_a_day_later_and_never_for_a_name(tx, monkeypatch):
    u, p, _ = start(tx)
    plain = submit(u, p, purpose="ATTRIBUTION")
    named_p, _ = _named(tx, u)
    named = submit(u, named_p, include_identity=True)
    assert named["names_person"] and named["state"] == "IN_REVIEW", "a name needs a reviewer on any kind of report"
    with tx() as conn:
        before = [versions.may_review(u, versions.load(conn, v["id"])) for v in (plain, named)]
        later(monkeypatch)
        after = [versions.may_review(u, versions.load(conn, v["id"])) for v in (plain, named)]
    assert [m["allowed"] for m in before + after] == [None, None, "SELF", None] and "names a person" in after[1]["why"]
    monkeypatch.undo()
    with pytest.raises(psycopg.errors.CheckViolation), tx() as conn:
        conn.execute("INSERT INTO review (version_id, kind, reviewer_id, decision) VALUES (%s, 'SELF', %s, 'APPROVED')", (named["id"], u.id))


def _named(tx, u):
    with tx() as conn:
        p, _ = ready(conn, u)
        sealed = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],))
        c = make.claim(conn, p, u, sealed, section="IDENTITY", label="Real name")
        make.grade(conn, u, c)
    return p, c


def test_the_review_of_a_name_cannot_be_signed_past(tx):
    with tx() as conn:
        u = make.user(conn)
    p, _ = _named(tx, u)
    signed = [{"gate": "reviewed", "reason": "Nobody else is here this week."}]
    submit(u, p, 409, include_identity=True, overrides=signed)
    submit(u, p, 409, purpose="ATTRIBUTION", include_identity=True, overrides=signed)
    assert submit(u, p, purpose="ATTRIBUTION", overrides=signed)["state"] == "COMPLETE", "it may be when nobody is named"


def test_a_reader_and_a_reviewer_see_only_what_they_are_cleared_for(tx):
    with tx() as conn:
        u = make.user(conn)
    p, c = _named(tx, u)
    with tx() as conn:
        red = make.claim(conn, p, u, one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],)),
                         label="Red thing", classification="RED")
        make.grade(conn, u, red)
    v = submit(u, p, include_identity=True)
    assert v["classification"] == "RED"
    with tx() as conn:
        low = make.user(conn, "REVIEWER", clearance="AMBER", sections=("BEHAVIOUR", "IDEOLOGY"))
    d = Browser(low).get(f"/versions/{v['id']}").json()
    assert [x["label"] for x in d["claims"]] == ["Role"] and "IDENTITY" not in d["sections"]
    assert d["withheld"] == ["The real identity section", "1 claim above your clearance"]
    assert d["review"]["allowed"] is None and "not cleared" in d["review"]["why"]
    decide(low, v, 403)
    plain = submit(u, p)
    with tx() as conn:
        content = value(conn, "SELECT content::text FROM profile_version WHERE id = %s", (plain["id"],))
    assert "Real name" not in content, "without the choice to name somebody, the version holds no identity"


def test_a_version_that_lost_its_support_cannot_be_approved(tx):
    u, p, c = start(tx)
    v = submit(u, p, purpose="ATTRIBUTION")
    with tx() as conn:
        reviewer = make.user(conn, "REVIEWER")
        claims.withdraw(conn, u, c["id"], "It was somebody else.")
    decide(reviewer, v, 403)
    assert state(tx, p) == "REOPENED"


def test_a_profile_out_of_reach_hides_its_versions(tx):
    u, p, _ = start(tx, visibility="RESTRICTED")
    v = submit(u, p)
    with tx() as conn:
        admin = make.user(conn, "ADMIN")
    other = Browser(admin)
    for r in (other.get(f"/versions/{v['id']}"), other.post(f"/versions/{v['id']}/reports", json={"type": "ACTOR", "include": []}),
              other.get(f"/profiles/{p['id']}/gates")):
        error(r, 404)
