"""Files made from a version: what goes in, what stays out, and that they are locked, recorded and known for ours."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import subprocess
import sys
import zipfile

import make
import psycopg
import pypdf
import pytest
import stix2
from api import Browser, error
from test_gates_versions import _named, account, decide, ready, start, stored, submit

from correl8 import claims, exports, reports, stix, store, versions
from correl8.db import one, value

EVIL = "\u202egpj.exe <script>alert(1)</script><img src=http://evil.example.test/x> =cmd"


def order(u, v, type_="ACTOR", status=200, include=(), **more):
    r = Browser(u).post(f"/versions/{v['id']}/reports", json={"type": type_, "include": list(include)} | more)
    assert r.status_code == status, r.text
    return r.json()


def fetch(u, r) -> bytes:
    got = Browser(u).get(f"/reports/{r['id']}/download")
    assert got.status_code == 200 and got.headers["content-disposition"].startswith("attachment;"), got.text
    assert hashlib.sha256(got.content).hexdigest() == r["sha256"] and len(got.content) == r["size"]
    return got.content


def text(pdf: bytes) -> str:
    return " ".join(" ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages).split())


def behaviour(conn, p, u, statement="Panics when accused", motive="revenge"):
    """Restricted content: an indicator and a motivation, each under its own graded claim."""
    sealed = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],))
    c, m = (make.claim(conn, p, u, sealed, section=s, label=label, stance="INFERRED") for s, label in (("BEHAVIOUR", "Conduct"), ("IDEOLOGY", "Motive")))
    conn.execute("UPDATE claim SET value = %s WHERE id = %s", (statement, c["id"]))       # as add_indicator writes it
    for x in (c, m):
        make.grade(conn, u, x, "LOW")
    i = value(conn, """INSERT INTO indicator (profile_id, dimension, statement, mode, counter_evidence, claim_id, created_by)
                       VALUES (%s, 'CONFLICT', %s, 'OBSERVED', 'Stayed calm in May.', %s, %s) RETURNING id""", (p["id"], statement, c["id"], u.id))
    for n in range(3):
        conn.execute("INSERT INTO indicator_excerpt (indicator_id, item_id, quote, said_at) VALUES (%s, %s, %s, now())", (i, sealed["id"], f"secret quote {n}"))
    conn.execute("INSERT INTO motivation (profile_id, value, rank, claim_id, created_by) VALUES (%s, %s, 'PRIMARY', %s, %s)", (p["id"], motive, m["id"], u.id))


def test_a_complete_profile_gives_a_locked_pdf(tx):
    u, p, c = start(tx, display_name="bit_forge")
    with tx() as conn:
        make.item(conn, p, u, "RULED_OUT", title="A copycat's post")
        make.item(conn, p, u, "POSSIBLE", title="Unjudged thing")
    v = submit(u, p)
    assert Browser(u).get(f"/versions/{v['id']}").json()["can_report"] == ["ONE_PAGE", "ACTOR", "STIX", "EVIDENCE_PACK", "CUSTOM"]
    r = order(u, v)
    assert set(r) == {"id", "profile", "version", "type", "sections", "classification", "sha256", "size", "filename", "locked_until",
                      "superseded_at", "superseded_reason", "created_by", "created_at"}
    assert r["filename"] == "bit-forge-v1-actor.pdf" and r["sections"] == ["OVERVIEW", "ATTRIBUTION"]
    pdf = fetch(u, r)
    said, doc = text(pdf), pypdf.PdfReader(io.BytesIO(pdf))
    assert b"pdfaid" in doc.trailer["/Root"]["/Metadata"].get_object().get_data() and "/OutputIntents" in doc.trailer["/Root"]
    heads = ["Key judgements", "Identity: handles", "Activity timeline", "Groups and associates", "Capability and methods", "Typing signature",
             "Behaviour, motivation and ideology", "Attribution", "What is not known", "Evidence register", "How to read the confidence scale"]
    at = [said.index(h) for h in heads]
    assert at == sorted(at) and "TLP:AMBER" in said and "2027.1" in said
    assert "Nobody has looked at this yet." in said and "A copycat's post" in said and "Unjudged thing" not in said
    assert "No second reviewer was required" in said and "WORKING, NOT" not in said
    with tx() as conn:
        b = one(conn, "SELECT b.* FROM report r JOIN blob b ON b.id = r.blob_id WHERE r.id = %s", (r["id"],))
        kept = store.client().get_object_retention(store.bucket("reports"), b["object_key"], b["version_id"])
        assert kept.mode == "COMPLIANCE" and (b["locked_until"] - b["created_at"]).days >= 1824
        actions = {x["action"] for x in conn.execute("SELECT action FROM ledger WHERE object_id = %s", (r["id"],))}
        assert actions == {"REPORT_MADE", "REPORT_DOWNLOADED"}
        assert value(conn, "SELECT count(*) FROM ledger WHERE profile_id = %s AND action = 'ITEM_VERIFIED'", (p["id"],)) >= 4, "hashed at submission and again"
        assert reports.is_ours(conn, bytes.fromhex(r["sha256"])) and not reports.is_ours(conn, b"x" * 32)


def test_hostile_text_is_shown_and_does_nothing(tx):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u, display_name=EVIL[:60], summary=EVIL + " see https://evil.example.test/a and 10.1.2.3")
        make.grade(conn, u, make.claim(conn, p, u, stored(conn, p, u, b"x" * 9, title=EVIL), label="</style><b>x"))
    v = submit(u, p)
    for type_ in ("ACTOR", "ONE_PAGE"):
        said = text(fetch(u, order(u, v, type_)))
        assert "[U+202E]" in said and "\u202e" not in said and "<script>" in said
        assert "hxxp" in said and "evil[.]example[.]test" in said and "10[.]1[.]2[.]3" in said and "http://" not in said and "https://" not in said


def test_text_is_defanged():
    for raw, safe in {"https://a.example.test/b": "hxxps://a[.]example[.]test/b", "me@mail.example.test": "me@mail[.]example[.]test",
                      "javascript:alert(1)": "javascript[:]alert(1)", "xn--80ak6aa92e.xn--p1ai": "xn--80ak6aa92e[.]xn--p1ai", "a\u3002com": "a[.]com",
                      "TLP:AMBER, policy 2027.1, at 14:05.": "TLP:AMBER, policy 2027.1, at 14:05.", "e\u200bvil": "e[U+200B]vil"}.items():
        assert reports.show(raw) == safe


def test_a_report_never_fetches_anything():
    with pytest.raises(RuntimeError, match="tried to fetch"):
        reports._pdf('<img src="http://127.0.0.1:1/x.png">')
    with pytest.raises(RuntimeError, match="tried to fetch"):
        reports._pdf('<link rel="stylesheet" href="file:///etc/hostname">')


def test_restricted_sections_go_in_only_with_a_reason_and_a_clearance(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        behaviour(conn, p, u)
        low = make.user(conn, sections=())
    v = submit(u, p)
    without = order(low, v)
    assert "secret quote" not in text(fetch(low, without)) and "left out of this report" in text(fetch(low, without))
    order(u, v, status=400, include=["BEHAVIOUR"])
    order(low, v, status=403, include=["BEHAVIOUR"], include_reason="The unit asked for it.")
    full = order(u, v, include=["BEHAVIOUR", "IDEOLOGY"], include_reason="The unit asked for it.")
    said = text(fetch(u, full))
    assert {"BEHAVIOUR", "IDEOLOGY"} <= set(full["sections"]) and "secret quote 2" in said and "Revenge" in said and "The unit asked for it." in said
    error(Browser(low).get(f"/reports/{full['id']}/download"), 404)
    rows = Browser(low).get(f"/reports?profile_id={p['id']}").json()
    assert rows["total"] == 1 and [r["id"] for r in rows["rows"]] == [without["id"]]


def test_every_key_judgement_has_a_claim_or_there_is_no_report(tx):
    u, p, c = start(tx)
    v = submit(u, p)
    with tx() as conn:
        content = versions.content_of(conn, versions.load(conn, v["id"]))
    assert [j["id"] for j in reports.judgements(reports.select(content, ()))] == [str(c["id"])]
    for broken in (content | {"claims": []}, content | {"key_judgements": []}):
        with pytest.raises(Exception, match="no claim behind it"):
            reports.judgements(reports.select(broken, ()))


def test_losing_support_supersedes_the_report_and_keeps_it(tx):
    u, p, c = start(tx)
    v = submit(u, p)
    r = order(u, v)
    with tx() as conn:
        claims.withdraw(conn, u, c["id"], "It was somebody else.")
    (row,) = Browser(u).get(f"/reports?profile_id={p['id']}&superseded=true").json()["rows"]
    assert row["id"] == r["id"] and row["superseded_reason"] == "A claim in this version changed."
    got = Browser(u).get(f"/reports/{r['id']}/download")
    assert got.status_code == 200 and "SUPERSEDED-" in got.headers["content-disposition"]
    assert "evidence under this version changed" in order(u, v, status=409)["error"]["message"]
    for sql in ("UPDATE report SET classification = 'CLEAR' WHERE id = %s", "UPDATE report SET superseded_at = NULL WHERE id = %s"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx() as conn:
            conn.execute(sql, (r["id"],))


def test_reports_wait_for_the_review(tx):
    u, p, _ = start(tx)
    v = submit(u, p, purpose="ATTRIBUTION")
    order(u, v, "ATTRIBUTION", status=409)
    with tx() as conn:
        reviewer = make.user(conn, "REVIEWER", name="Rhea Viewer")
    decide(reviewer, v)
    assert "Approved by Rhea Viewer" in text(fetch(u, order(u, v, "ATTRIBUTION")))
    order(u, v, "ACTOR", status=400)


def test_a_self_review_is_printed(tx):
    u, p, _ = start(tx)
    v = submit(u, p, purpose="ATTRIBUTION")
    with tx() as conn:
        conn.execute("INSERT INTO review (version_id, kind, reviewer_id, decision) VALUES (%s, 'SELF', %s, 'APPROVED')", (v["id"], u.id))
        conn.execute("UPDATE profile SET work_state = 'COMPLETE' WHERE id = %s", (p["id"],))
    for type_ in ("ATTRIBUTION", "ONE_PAGE"):
        assert "Not independently reviewed" in text(fetch(u, order(u, v, type_)))


def test_a_damaged_file_stops_every_export(tx):
    u, p, _ = start(tx)
    v = submit(u, p)
    with tx() as conn:
        b = one(conn, "SELECT b.* FROM item i JOIN blob b ON b.id = i.blob_id WHERE i.profile_id = %s AND i.state = 'LINKED'", (p["id"],))
    store.client().put_object(store.bucket("possibles"), b["object_key"], io.BytesIO(b"something else"), 14)
    for type_ in ("ACTOR", "EVIDENCE_PACK", "STIX"):
        order(u, v, type_, status=409)
    error(Browser(u).post(f"/profiles/{p['id']}/reports/working"), 409)
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM report WHERE profile_id = %s", (p["id"],)) == 0
        assert value(conn, "SELECT count(*) FROM ledger WHERE profile_id = %s AND action = 'ITEM_INTEGRITY_FAILED'", (p["id"],)) >= 1


def test_a_working_export_is_watermarked_and_holds_what_its_author_may_open(tx):
    with tx() as conn:
        u, low = make.user(conn), make.user(conn, clearance="AMBER", sections=())
        p = make.profile(conn, u, display_name="half_done")
        make.claim(conn, p, u, label="Language")
        make.claim(conn, p, u, label="Red thing", classification="RED")
        make.claim(conn, p, u, label="Real name", section="IDENTITY")
    e = error(Browser(low).post(f"/profiles/{p['id']}/reports/working"), 409)
    assert e["reasons"] == ["A handle and an identifier: Add at least one account or identifier."]
    with tx() as conn:
        account(conn, p, u)
    r = Browser(low).post(f"/profiles/{p['id']}/reports/working").json()
    said = text(fetch(low, r))
    assert r["type"] == "WORKING" and r["classification"] == "AMBER" and "WORKING, NOT ASSESSED" in said and "Language" in said
    assert "Red thing" not in said and "Real name" not in said
    with tx() as conn:
        assert value(conn, "SELECT work_state FROM profile WHERE id = %s", (p["id"],)) != "COMPLETE"
    (v,) = [x for x in _versions(tx, u, p)]
    order(u, v, "ACTOR", status=400)


def _versions(tx, u, p):
    with tx() as conn:
        return versions.for_profile(conn, u, p["id"])


# -- CSV ------------------------------------------------------------------------------------------------------

def test_csv_cells_cannot_be_formulas(tx):
    bad = ["=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx", "  =1", "\uff1d1", "\n=1"]
    r = exports.csv_response("people.csv", ["Handle", "n"], [[b, -1] for b in bad] + [["plain", None], ["Привет", True]])
    rows = list(csv.reader(io.StringIO(r.body.decode("utf-8-sig"), newline="")))
    # Where a semicolon parts the cells, a line end inside one of ours starts a new cell, so what follows it is marked as well.
    assert [x[0] for x in rows[1:10]] == ["'" + b for b in bad[:-1]] + ["'\n'=1"] and rows[1][1] == "-1" and rows[10:] == [["plain", ""], ["Привет", "yes"]]
    with tx() as conn:
        assert reports.is_ours(conn, hashlib.sha256(r.body).digest())


# -- evidence pack --------------------------------------------------------------------------------------------

def test_the_evidence_pack_checks_itself(tx, tmp_path):
    u, p, c = start(tx)
    with tx() as conn:
        claims.attach(conn, u, c["id"], stored(conn, p, u, b"rows of strangers", kind="DUMP", title="=dump of https://shop.example.test", filename="../../x.sh")["id"], "SUPPORTS")
    v = submit(u, p)
    with zipfile.ZipFile(io.BytesIO(fetch(u, order(u, v, "EVIDENCE_PACK")))) as z:
        names = z.namelist()
        z.extractall(tmp_path)
    assert set(names) == {"exhibits/E1.txt", "exhibits/E2.txt", "register.csv", "custody.csv", "manifest.json", "README.txt", "verify.py", "SHA256SUMS",
                          "manifest.sig", "signing-key.pub"}
    held = [e for e in json.loads((tmp_path / "manifest.json").read_text())["exhibits"] if e["held_back"]]
    assert len(held) == 1 and held[0]["sha256"] == hashlib.sha256(b"rows of strangers").hexdigest()
    register = (tmp_path / "register.csv").read_text("utf-8-sig")
    assert "'=dump of hxxps://shop[.]example[.]test" in register and held[0]["exhibit"] in (tmp_path / "README.txt").read_text()
    check = lambda: subprocess.run([sys.executable, "-I", str(tmp_path / "verify.py")], capture_output=True, text=True)  # noqa: E731
    assert check().returncode == 0
    (tmp_path / "exhibits/E1.txt").write_text("changed")
    (tmp_path / "extra").write_text("x")
    bad = check()
    assert bad.returncode == 1 and "changed: exhibits/E1.txt" in bad.stdout and "not listed: extra" in bad.stdout


# -- STIX -----------------------------------------------------------------------------------------------------

def objects(raw: bytes) -> dict:
    parsed = stix2.parse(raw.decode(), allow_custom=True)
    out: dict = {}
    for o in parsed.objects:
        out.setdefault(o["type"], []).append(o)
    return out


def test_stix_holds_what_may_leave_and_nothing_else(tx):
    with tx() as conn:
        u = make.user(conn)
    p, _ = _named(tx, u)
    with tx() as conn:
        behaviour(conn, p, u)
        account(conn, p, u, "DOMAIN", "shop.example.test")
        account(conn, p, u, "TELEGRAM_USER", "forge_sales", strong=False)
        conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp() WHERE id = %s", (p["id"],))
        make.item(conn, p, u, "POSSIBLE", title="Unjudged thing")
        conn.execute("INSERT INTO alias (profile_id, value, norm, created_by) VALUES (%s, 'forgemaster', 'forgemaster', %s), (%s, 'Admin', 'admin', %s)",
                     (p["id"], u.id, p["id"], u.id))
        crew, secret = make.profile(conn, u, "Crew A", kind="GROUP"), make.profile(conn, u, "Hidden crew", kind="GROUP", classification="RED")
        for other in (crew, secret):
            c = make.claim(conn, p, u, one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],)), section="GROUPS", label="Tie")
            make.grade(conn, u, c)
            conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, claim_id, created_by)
                            VALUES (%s, 'x', %s, %s, 'MEMBER_OF', 1, %s, %s)""", (p["id"], other["id"], other["display_name"], c["id"], u.id))
        conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp() WHERE id = %s", (p["id"],))
        reviewer = make.user(conn, "REVIEWER")
    v = submit(u, p, include_identity=True)
    decide(reviewer, v)
    order(u, v, "STIX", status=409, include=["BEHAVIOUR"], include_reason="The unit asked for it.")
    r = order(u, v, "STIX")
    raw = fetch(u, r)
    for hidden in (b"Real name", b"Conduct", b"secret quote", b"revenge", b"Unjudged", b"Hidden crew"):
        assert hidden not in raw
    o = objects(raw)
    me = next(t for t in o["threat-actor"] if t["name"] == p["display_name"])
    assert me["x_opencti_type"] == "Threat-Actor-Individual" and me["aliases"] == ["forgemaster"] and me["confidence"] == 50
    assert {t["name"]: t["x_opencti_type"] for t in o["threat-actor"] if t is not me} == {"Crew A": "Threat-Actor-Group"}
    assert r["classification"] == "AMBER" and {m["definition"]["tlp"] for m in o["marking-definition"]} == {"amber"}
    assert o["domain-name"][0]["id"] == stix2.v21.DomainName(value="shop.example.test").id
    login = next(a for a in o["user-account"] if a.get("account_login"))
    assert login["id"] == stix2.v21.UserAccount(account_type="telegram", account_login="forge_sales").id
    assert all(x["created_by_ref"] == o["identity"][0]["id"] for x in o["note"] + o["relationship"] + o["report"])
    with tx() as conn:
        assert stix.bundle(versions.shaped(conn, u, [versions.load(conn, v["id"])])[0], reports.select(
            versions.content_of(conn, versions.load(conn, v["id"])), (), identity=False, top=stix.TOP)) == raw, "the same version gives the same bytes"
    asked = objects(fetch(u, order(u, v, "STIX", include=["IDEOLOGY"], include_reason="Their platform sorts by motive.")))
    assert next(t for t in asked["threat-actor"] if t["name"] == p["display_name"])["primary_motivation"] == "revenge"


def test_a_tie_recorded_on_the_other_profile_counts_here_too(tx):
    u, crew, _ = start(tx, kind="GROUP", display_name="Crew B")
    with tx() as conn:
        member = make.profile(conn, u, "member_one")
        c = make.claim(conn, member, u, make.item(conn, member, u), section="GROUPS", label="Tie")
        make.grade(conn, u, c)
        conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, claim_id, created_by)
                        VALUES (%s, 'x', %s, 'y', 'MEMBER_OF', 1, %s, %s)""", (member["id"], crew["id"], c["id"], u.id))
    v = submit(u, crew)
    said = text(fetch(u, order(u, v)))
    assert "member_one" in said and "Moderate B2" in said
    tie = next(t for t in objects(fetch(u, order(u, v, "STIX")))["relationship"] if t.get("confidence"))
    assert tie["confidence"] == 50
    with tx() as conn:
        claims.withdraw(conn, u, c["id"], "It was somebody else.")
    order(u, v, status=409)


@pytest.mark.parametrize("label", ["AMBER_STRICT", "RED"])
def test_strict_profiles_never_leave_as_stix(tx, label):
    u, p, _ = start(tx, classification=label)
    v = submit(u, p)
    assert "STIX" not in Browser(u).get(f"/versions/{v['id']}").json()["can_report"]
    assert "ever exported" in order(u, v, "STIX", status=409)["error"]["reasons"][0]


def test_a_common_name_is_sent_with_something_that_sets_it_apart(tx):
    u, p, _ = start(tx, display_name="Admin")
    (name,) = [t["name"] for t in objects(fetch(u, order(u, submit(u, p), "STIX")))["threat-actor"]]
    assert name.startswith("Admin (forum-a ")
    alone = {"profile": {"display_name": "admin", "classification": "AMBER", "name_shared": False}, "accounts": [], "stix_gates": []}
    assert stix.actor_name(alone) is None and "too common" in stix.refusals(alone)[0]


def test_hostile_ties_and_events_draw(tx):
    """Everything the full report can hold, at once: a template that trips over a value fails here."""
    u, p, c = start(tx)
    with tx() as conn:
        sealed = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],))
        hidden = make.profile(conn, u, "kept_quiet", visibility="RESTRICTED")
        for n, other in enumerate([None, None, hidden["id"]]):
            conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, role, valid_from, created_by)
                            VALUES (%s, 'x', %s, %s, 'RIVAL_OF', -1, 'seller', '2026-01-02', %s)""", (p["id"], other, f"rival_{n} " * 9, u.id))
        e = value(conn, """INSERT INTO event (title, kind, starts_on, ends_on, precision, location, created_by) VALUES
                           ('Sold access', 'SALE', '2026-03-01', '2026-04-01', 'MONTH', 'forum-a', %s) RETURNING id""", (u.id,))
        conn.execute("INSERT INTO event_participant (event_id, profile_id, name, part) VALUES (%s, %s, 'x', 'seller'), (%s, NULL, 'a buyer', 'buyer')",
                     (e, p["id"], e))
        conn.execute("INSERT INTO event_item (event_id, item_id) VALUES (%s, %s)", (e, sealed["id"]))
        conn.execute("""INSERT INTO style_fingerprint (profile_id, method, language, words, messages, sufficiency, inputs, inputs_sha256, features,
                                                       habits, rhythm, created_by)
                        VALUES (%s, 'm1', 'en', 6000, 90, 'SUFFICIENT', '[]', 'x', '{}', '[{"label": "Commas", "value": "none", "example": "ok so"}]', '{}', %s)""",
                     (p["id"], u.id))
        cal = value(conn, """INSERT INTO style_calibration (method, language, accounts, same_pairs, different_pairs, thresholds, false_match, missed_match, synthetic)
                             VALUES ('m1', 'en', 12, 6, 60, '{}', '{"CONSISTENT": 0.05}', '{}', true) RETURNING id""")
        conn.execute("""INSERT INTO style_comparison (profile_id, other_id, language, words, other_words, background, score, band, reasons, calibration_id, created_by)
                        VALUES (%s, %s, 'en', 6000, 5500, 8, 0.8, 'CONSISTENT', '[]', %s, %s)""", (p["id"], make.profile(conn, u, "typist")["id"], cal, u.id))
        behaviour(conn, p, u)
        conn.execute("""INSERT INTO hypothesis_item (hypothesis_id, item_id, stance, updated_by)
                        SELECT id, %s, 'INCONSISTENT', %s FROM hypothesis WHERE profile_id = %s
                        ON CONFLICT (hypothesis_id, item_id) DO UPDATE SET stance = EXCLUDED.stance""", (sealed["id"], u.id, p["id"]))
    v = submit(u, p)
    said = text(fetch(u, order(u, v, include=["BEHAVIOUR", "IDEOLOGY"], include_reason="The unit asked for it.")))
    assert "March 2026 to April 2026" in said and "a buyer" in said and "5.0% of pairs, over 12 accounts" in said and "made-up writers" in said
    assert "typist" in said and "rival_0" in said and "kept_quiet" not in said and "rival_2" not in said
