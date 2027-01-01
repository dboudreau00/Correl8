"""What was frozen, held against what is true now: nothing is approved, made or shown from a version that says more than the
live profile does, and nothing Correl8 made comes back as evidence."""
from __future__ import annotations

import glob
import hashlib
import io
import zipfile

import make
import psycopg
import pytest
from api import Browser, error
from test_gates_versions import _named, account, decide, ready, start, state, stored, submit, unmet
from test_reports_exports import behaviour, fetch, objects, order, text

from correl8 import claims, exports, gates, ledger, policy, reports, store, style, versions
from correl8.db import Jsonb, one, value


def call(u, method, path, **body):
    r = Browser(u).request(method, path, json=body or None)
    assert r.status_code < 300, r.text
    return r.json() if r.content else None


def an_item(conn, p, state="SEALED"):
    return one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = %s", (p["id"], state))


def why(tx, v) -> list[str]:
    with tx() as conn:
        row = versions.load(conn, v["id"])
        return versions.outdated(conn, row, versions.content_of(conn, row))


def refused(u, v, says, *types):
    for t in types or ("ACTOR", "STIX", "EVIDENCE_PACK"):
        e = order(u, v, t, status=409)["error"]
        assert "changed" in e["message"] and says in " ".join(e["reasons"]), e
    assert Browser(u).get(f"/versions/{v['id']}").json()["can_report"] == []


# -- a version against the live rows ----------------------------------------------------------------------------

def _possible(conn, u, p, c):
    i = an_item(conn, p, "LINKED")
    from correl8 import items
    items.set_state(conn, u, i["id"], "POSSIBLE", reason="Somebody doubts it.")


CHANGES = {
    "stricter label": lambda conn, u, p, c: conn.execute("UPDATE claim SET classification = 'RED' WHERE id = %s", (c["id"],)),
    "stricter label ": lambda conn, u, p, c: conn.execute("UPDATE profile SET classification = 'AMBER_STRICT' WHERE id = %s", (p["id"],)),
    "stricter label  ": lambda conn, u, p, c: conn.execute("UPDATE item SET classification = 'RED' WHERE id = %s", (an_item(conn, p, "LINKED")["id"],)),
    "exhibits": _possible,
    "claims": lambda conn, u, p, c: claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "CONTRADICTS"),
    "claims ": lambda conn, u, p, c: conn.execute("UPDATE claim SET profile_id = %s WHERE id = %s", (make.profile(conn, u)["id"], c["id"])),
    "claims  ": lambda conn, u, p, c: claims.detach(conn, u, c["id"], an_item(conn, p, "LINKED")["id"]),
    "accounts": lambda conn, u, p, c: conn.execute("UPDATE account SET profile_id = %s WHERE profile_id = %s", (make.profile(conn, u)["id"], p["id"])),
}


@pytest.mark.parametrize("says", CHANGES)
def test_a_version_the_profile_moved_away_from_is_neither_approved_nor_exported(tx, says):
    u, p, c = start(tx)
    done, waiting = submit(u, p), submit(u, p, purpose="ATTRIBUTION")
    assert why(tx, done) == [] == why(tx, waiting)
    with tx() as conn:
        reviewer = make.user(conn, "REVIEWER")
        CHANGES[says](conn, u, p, c)
        conn.execute("UPDATE profile SET work_state = 'IN_REVIEW' WHERE id = %s", (p["id"],))     # the version is asked, not the page
    refused(u, done, says.strip())
    assert says.strip() in " ".join(decide(reviewer, waiting, 409)["error"]["reasons"])


def test_a_contradiction_stands_in_the_way_until_a_version_holds_it(tx):
    u, p, c = start(tx)
    v = submit(u, p)
    with tx() as conn:
        claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "CONTRADICTS")
    assert len(why(tx, v)) == 1
    with tx() as conn:
        claims.edit(conn, u, c["id"], contradiction_note="A copycat wrote that one.")
    assert len(why(tx, v)) == 1, "the version still prints a claim that nothing speaks against"


def test_what_was_split_off_is_not_said_about_the_old_profile_again(tx):
    u, p, c = start(tx)
    v = submit(u, p)
    with tx() as conn:
        rows = {t: [str(r["id"]) for r in conn.execute(f"SELECT id FROM {t} WHERE profile_id = %s", (p["id"],))] for t in ("item", "account")}
    call(u, "POST", f"/profiles/{p['id']}/split", display_name="someone_else", subject_basis="Another person, in this story.",
         item_ids=rows["item"], account_ids=rows["account"], claim_ids=[str(c["id"])])
    refused(u, v, "moved")


def test_what_came_with_a_merge_is_not_said_after_it_is_undone(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        other, _ = ready(conn, u)
    call(u, "POST", f"/profiles/{p['id']}/merge", loser_id=str(other["id"]), reason="The same key.")
    call(u, "POST", f"/profiles/{p['id']}/accounts/reviewed")
    v = submit(u, p)
    with tx() as conn:
        merge = value(conn, "SELECT id FROM profile_merge WHERE loser_id = %s", (other["id"],))
    call(u, "POST", f"/merges/{merge}/undo")
    refused(u, v, "moved")


EVENT = {"changed": "UPDATE event SET title = 'Ransomed a school' WHERE id = %s", "removed": "UPDATE event SET removed_at = now() WHERE id = %s",
         "lowered": "UPDATE event SET confidence = 'LOW' WHERE id = %s", "without them": "DELETE FROM event_participant WHERE event_id = %s"}


@pytest.mark.parametrize("how", EVENT)
def test_an_event_that_changed_goes_into_no_new_report(tx, how):
    """Its evidence is on another profile, so nothing else about this one moves."""
    u, p, _ = start(tx)
    with tx() as conn:
        elsewhere = make.item(conn, make.profile(conn, u), u)
    e = call(u, "POST", "/events", title="Ransomed a hospital", kind="ATTACK", starts_on="2026-05-01", precision="DAY", classification="AMBER",
             participants=[{"profile_id": str(p["id"]), "part": "attacker"}, {"name": "a friend", "part": "broker"}], item_ids=[str(elsewhere["id"])])
    call(u, "POST", f"/events/{e['id']}/grade", confidence="MODERATE", reliability="A", credibility="1", rationale="One post.")
    v = submit(u, p)
    assert "Ransomed a hospital" in text(fetch(u, order(u, v)))
    with tx() as conn:
        conn.execute(EVENT[how], (e["id"],))
    refused(u, v, "events")


def test_a_tie_that_was_closed_or_changed_goes_into_no_new_report(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        other = make.profile(conn, u, "crew_d", kind="GROUP")
        conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, created_by)
                        VALUES (%s, 'x', %s, 'y', 'MEMBER_OF', 1, %s)""", (p["id"], other["id"], u.id))
    v = submit(u, p)
    for change, says in (("UPDATE profile SET visibility = 'RESTRICTED' WHERE id = %(o)s", "closed"),
                         ("UPDATE profile SET classification = 'RED' WHERE id = %(o)s", "stricter label"),
                         ("UPDATE relationship SET removed_at = now() WHERE source_id = %(p)s", "ties")):
        assert why(tx, v) == [] or says != "closed"
        with tx() as conn:
            conn.execute(change, {"o": other["id"], "p": p["id"]})
        assert says in " ".join(why(tx, v))


# -- who reads an old version -----------------------------------------------------------------------------------

def test_a_label_raised_later_closes_the_old_version_and_its_report(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        secret = stored(conn, p, u, b"told in confidence", title="Name of the source is K")
        make.grade(conn, u, make.claim(conn, p, u, secret, label="Told by K"))
    v = submit(u, p)
    r = order(u, v)
    before = Browser(low).get(f"/versions/{v['id']}")
    assert "Told by K" in before.text and "Name of the source" in before.text
    call(u, "PATCH", f"/items/{secret['id']}", classification="RED")
    after = Browser(low).get(f"/versions/{v['id']}")
    assert "Told by K" not in after.text and "Name of the source" not in after.text
    assert after.json()["withheld"] == ["1 claim above your clearance"] and after.json()["classification"] == "RED"
    error(Browser(low).get(f"/reports/{r['id']}/download"), 404)
    assert Browser(low).get(f"/reports?profile_id={p['id']}").json()["total"] == 0
    (row,) = Browser(u).get(f"/reports?profile_id={p['id']}").json()["rows"]
    assert row["classification"] == "RED", "somebody who may still open it is told how to treat it"
    for sql in ("DELETE FROM report_holds WHERE report_id = %s", "UPDATE report_holds SET object_id = gen_random_uuid() WHERE report_id = %s"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx() as conn:
            conn.execute(sql, (r["id"],))


def test_a_report_stays_open_when_only_what_it_left_out_was_raised(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low = make.user(conn, clearance="AMBER", sections=())
        behaviour(conn, p, u)
    r = order(u, submit(u, p))
    with tx() as conn:
        conn.execute("UPDATE claim SET classification = 'RED' WHERE profile_id = %s AND section = 'BEHAVIOUR'", (p["id"],))
    assert fetch(low, r)


def test_a_review_note_is_read_by_those_cleared_for_the_version(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low, reviewer = make.user(conn, clearance="AMBER", sections=()), make.user(conn, "REVIEWER")
        make.grade(conn, u, make.claim(conn, p, u, an_item(conn, p), section="IDEOLOGY", stance="INFERRED"), "LOW")
        conn.execute("UPDATE profile SET accounts_reviewed_at = NULL WHERE id = %s", (p["id"],))
    v = submit(u, p, purpose="ATTRIBUTION", overrides=[{"gate": "accounts_reviewed", "reason": "K. looked at them already."}])
    decide(reviewer, v, decision="RETURNED", note="The ideology claim quotes K. by name.")
    for url, pick in ((f"/profiles/{p['id']}", lambda d: d["versions"][0]), (f"/versions/{v['id']}", lambda d: d)):
        seen, full = (pick(Browser(who).get(url).json()) for who in (low, u))
        assert (seen["reviews"][0]["note"], seen["overrides"][0]["reason"]) == ("", "")
        assert seen["reviews"][0]["decision"] == "RETURNED" and seen["reviews"][0]["by"]["name"] == reviewer.name
        assert "K. by name" in full["reviews"][0]["note"] and "K. looked" in full["overrides"][0]["reason"]


# -- typing signature -------------------------------------------------------------------------------------------

def fingerprint(conn, p, u, *items):
    """Made from chats in which `p` is a speaker."""
    for i in items:
        conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, profile_id, message_count) VALUES (%s, 'k', 'k', %s, 90)", (i["id"], p["id"]))
    conn.execute("""INSERT INTO style_fingerprint (profile_id, method, language, words, messages, sufficiency, inputs, inputs_sha256, features,
                                                   habits, rhythm, created_by)
                    VALUES (%s, 'm1', 'en', 6000, 90, 'SUFFICIENT', %s, 'x', '{}', %s, '{}', %s)""",
                 (p["id"], Jsonb([{"item_id": str(i["id"]), "account": "k"} for i in items]),
                  Jsonb([{"label": "Commas", "value": "none", "example": "meet at pier nineteen"}]), u.id))


def test_a_report_quotes_nothing_from_a_page_its_readers_may_not_open(tx):
    u, p, _ = start(tx)
    for visibility, label in (("RESTRICTED", "AMBER"), ("TEAM", "AMBER_STRICT")):
        with tx() as conn:
            page = make.profile(conn, u, visibility=visibility, classification=label)
            chat = make.item(conn, page, u, kind="CHAT", provenance_class="OPEN_GROUP", classification="AMBER")
            fingerprint(conn, p, u, chat)
            (f,) = style.frozen(conn, u, p["id"])["fingerprints"]
            assert (f["habits"][0]["example"] is None) == (visibility == "RESTRICTED") and f["classification"] == label
    v = submit(u, p)
    assert v["classification"] == "AMBER_STRICT"
    with tx() as conn:
        conn.execute("UPDATE item SET classification = 'RED' WHERE id = %s", (chat["id"],))
    assert "stricter label" in " ".join(why(tx, v)), "the chat is on another profile, and the quote is from it"
    with tx() as conn:
        conn.execute("UPDATE item SET classification = 'AMBER', state = 'RULED_OUT' WHERE id = %s", (chat["id"],))
    assert "exhibits" in " ".join(why(tx, v))


def test_a_closed_page_is_not_quoted_in_the_pdf(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        fingerprint(conn, p, u, make.item(conn, make.profile(conn, u, visibility="RESTRICTED"), u, kind="CHAT", provenance_class="OPEN_GROUP"))
    said = text(fetch(u, order(u, submit(u, p))))
    assert "Commas" in said and "pier nineteen" not in said


# -- gates ------------------------------------------------------------------------------------------------------

def test_our_own_analysis_is_no_sealed_source(tx):
    u, p, c = start(tx)
    with tx() as conn:
        claims.attach(conn, u, c["id"], make.item(conn, p, u, "SEALED", origin="ANALYSIS_STYLE", kind="ANALYSIS")["id"], "SUPPORTS")
        claims.detach(conn, u, c["id"], value(conn, "SELECT id FROM item WHERE profile_id = %s AND state = 'SEALED' AND origin = 'EXTERNAL'", (p["id"],)))
        assert unmet(conn, p) == ["sealed_exhibit"]


def test_a_grade_above_what_the_policy_allows_does_not_pass(tx, monkeypatch):
    with tx() as conn:
        u = make.user(conn)
        p, c = ready(conn, u)
        make.grade(conn, u, c, "HIGH")
        assert unmet(conn, p) == []
        now = policy.current(conn)
        stricter = now | {"content": now["content"] | {"caps": now["content"]["caps"] | {"no_independent_sources": 3}}}
        monkeypatch.setattr(policy, "current", lambda conn: stricter)
        (g,) = [g for g in gates.evaluate(conn, p["id"], "ACTOR", user=u) if not g["ok"]]
        assert g["key"] == "claims_graded" and "1 claim graded above what the support allows (Role)" in g["detail"]
        assert gates.completeness(conn, [p["id"]])[p["id"]] < 100


def test_an_indicator_that_lost_an_excerpt_is_not_printed(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        behaviour(conn, p, u)
        assert unmet(conn, p) == []
        conn.execute("""UPDATE indicator_excerpt SET item_id = %s WHERE id = (SELECT x.id FROM indicator_excerpt x JOIN indicator i ON i.id = x.indicator_id
                         WHERE i.profile_id = %s LIMIT 1)""", (make.item(conn, p, u, "RULED_OUT")["id"], p["id"]))
        assert unmet(conn, p) == ["behaviour"]
    v = submit(u, p, overrides=[{"gate": "behaviour", "reason": "It is needed tonight."}])
    with tx() as conn:
        content = versions.content_of(conn, versions.load(conn, v["id"]))
    assert content["indicators"] == [] and "BEHAVIOUR" not in content["sections"]


def test_an_indicator_is_not_printed_with_a_grade_given_to_other_words(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        behaviour(conn, p, u)
        conn.execute("UPDATE claim SET value = 'Is polite to everybody' WHERE profile_id = %s AND section = 'BEHAVIOUR'", (p["id"],))
        assert unmet(conn, p) == ["behaviour"]


# -- who reviews a name -----------------------------------------------------------------------------------------

def test_whoever_graded_the_name_does_not_review_it(tx):
    with tx() as conn:
        grader, analyst, other = make.user(conn, "REVIEWER"), make.user(conn), make.user(conn, "REVIEWER")
    p, _ = _named(tx, grader)
    v = submit(analyst, p, include_identity=True)
    assert "graded the claim that names" in decide(grader, v, 403)["error"]["message"]
    with tx() as conn:
        assert str(v["id"]) not in {str(w["id"]) for w in versions.waiting_for(conn, grader)}
    with pytest.raises(psycopg.errors.CheckViolation, match="graded the claim"), tx() as conn:
        conn.execute("INSERT INTO review (version_id, kind, reviewer_id, decision) VALUES (%s, 'INDEPENDENT', %s, 'APPROVED')", (v["id"], grader.id))
    assert decide(other, v)["state"] == "COMPLETE" == state(tx, p)


# -- STIX -------------------------------------------------------------------------------------------------------

def test_a_tie_to_a_shared_name_is_left_out_of_stix(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        for name, twin in (("lathe_77", True), ("lonely_77", False)):
            other = make.profile(conn, u, name)
            if twin:
                make.profile(conn, u, name.upper())
            c = make.claim(conn, p, u, an_item(conn, p), section="GROUPS", label="Tie")
            make.grade(conn, u, c)
            conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, claim_id, created_by)
                            VALUES (%s, 'x', %s, %s, 'WORKS_WITH', 1, %s, %s)""", (p["id"], other["id"], name, c["id"], u.id))
    o = objects(fetch(u, order(u, submit(u, p), "STIX")))
    assert {t["name"] for t in o["threat-actor"]} == {p["display_name"], "lonely_77"}
    assert "Ties to 1 profile were left out" in o["report"][0]["description"]


def test_a_name_on_a_closed_page_is_not_given_away(tx):
    """The closed one is what gets something added when it is exported, so the two do not merge either way."""
    u, p, _ = start(tx, display_name="nightjar_x")
    with tx() as conn:
        closed, _ = ready(conn, u, display_name="Nightjar_X ", visibility="RESTRICTED")
    names = [next(t["name"] for t in objects(fetch(u, order(u, submit(u, x), "STIX")))["threat-actor"]) for x in (p, closed)]
    assert names[0] == "nightjar_x" and names[1].startswith("Nightjar_X (")


# -- our own output ---------------------------------------------------------------------------------------------

def test_every_part_of_a_pack_that_is_ours_is_known_again(tx):
    u, p, _ = start(tx)
    with zipfile.ZipFile(io.BytesIO(fetch(u, order(u, submit(u, p), "EVIDENCE_PACK")))) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    with tx() as conn:
        for name, data in parts.items():
            assert reports.is_ours(conn, hashlib.sha256(data).digest()) != name.startswith("exhibits/"), name
        for name in ("README.txt", "SHA256SUMS", "register.csv", "custody.csv", "manifest.json"):
            pasted = parts[name].decode("utf-8-sig").replace("\n", "\r\n  ")
            assert reports.is_ours_text(conn, pasted), name
        assert not reports.is_ours_text(conn, " \n") and not reports.is_ours_text(conn, "A post by somebody else.")


def test_an_analysis_is_known_on_any_profile(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        stored(conn, p, u, b"Result: consistent.", origin="ANALYSIS_STYLE")
        stored(conn, p, u, b"part of a pack", origin="CORREL8_EXPORT")
        real = stored(conn, p, u, b"a real post")
        make.item(conn, p, u, origin="CORREL8_EXPORT", blob_id=real["blob_id"])
        known = [reports.is_ours(conn, hashlib.sha256(d).digest()) for d in (b"Result: consistent.", b"part of a pack", b"a real post")]
        assert known == [True, True, False], "an exhibit that came back in a pack is still a source where it came in by itself"


# -- time and leftovers ----------------------------------------------------------------------------------------

def test_nothing_slow_happens_once_the_ledger_is_held(tx, monkeypatch):
    u, p, _ = start(tx)
    did = []
    record = ledger.record
    monkeypatch.setattr(ledger, "record", lambda *a, **k: did.append("ledger") or record(*a, **k))
    for name in ("matches", "fetch", "put"):
        real = getattr(store, name)
        monkeypatch.setattr(store, name, lambda *a, _real=real, **k: did.append("storage") or _real(*a, **k))
    with gates.remembering(u) as conn:
        v = versions.submit(conn, u, p["id"], purpose="ACTOR")
    assert did == ["storage"] * 4 + ["ledger"] * 3, "each file was matched, which fetches it, before the first row"
    did.clear()
    for type_ in ("ACTOR", "EVIDENCE_PACK", "STIX"):
        with gates.remembering(u) as conn:
            reports.make(conn, u, v["id"], type_=type_)
        assert "storage" in did and did == sorted(did, reverse=True), type_
        did.clear()


def test_a_download_leaves_no_copy_behind(tx):
    u, p, _ = start(tx)
    r = order(u, submit(u, p), "STIX")
    before = set(glob.glob("/tmp/c8-get-*"))
    for wanted in ("bytes=999999999-", "junk", "bytes=5-2"):
        assert Browser(u).get(f"/reports/{r['id']}/download", headers={"Range": wanted}).status_code == 200
    assert set(glob.glob("/tmp/c8-get-*")) - before == set()


def test_an_account_read_from_a_closed_page_stays_out(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        closed = make.item(conn, make.profile(conn, u, visibility="RESTRICTED"), u)
        account(conn, p, u, norm="777000777", item_id=closed["id"])
        conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp() WHERE id = %s", (p["id"],))
    v = submit(u, p)
    with tx() as conn:
        assert "777000777" not in {a["norm"] for a in versions.content_of(conn, versions.load(conn, v["id"]))["accounts"]}


def test_a_text_is_known_however_it_was_wrapped():
    assert exports.text_mark("\ufeffa  b\r\nc") == exports.text_mark("a b c") != exports.text_mark("ab c")
