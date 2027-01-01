"""One exhibit handed over with its whole history, matched to the case file: custody that follows it into reports and packs, the
record as a download, the disclosure schedule, the case file's own references, and times of day."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import re
import uuid
import zipfile

import make
import psycopg
import pypdf
import pytest
from api import Browser, browser, error
from test_evidence import contract
from test_gates_versions import start, submit
from test_reports_exports import fetch, order

from correl8 import migrate, reports, when
from correl8.db import all_rows, one, value


def pdf_text(raw: bytes) -> str:
    return " ".join(" ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(raw)).pages).split())


def table(raw: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def sealed_of(tx, p) -> dict:
    with tx() as conn:
        return one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],))


# -- custody --------------------------------------------------------------------------------------------------

def test_the_custody_of_an_exhibit_follows_it_into_every_report_and_pack_and_to_whoever_downloaded_them(tx):
    u, p, c = start(tx, display_name="vex__marrow")
    exhibit = sealed_of(tx, p)
    v = submit(u, p)
    report, pack = order(u, v), order(u, v, "EVIDENCE_PACK")
    colleague = browser("REVIEWER", name="Ada Reviewer")
    assert colleague.get(f"/reports/{pack['id']}/download").status_code == 200
    fetch(u, report)

    d = Browser(u).get(f"/items/{exhibit['id']}").json()
    assert set(d["custody"][0]) == contract("CustodyRow") and d["custody_total"] == len(d["custody"]) and d["custody_first"] == []
    went = [(r["label"], r["actor"], r["report"]["id"]) for r in reversed(d["custody"]) if r["report"]]
    assert went == [("Cited in: Actor profile of version 1", u.name, report["id"]), ("Included in: Evidence pack of version 1", u.name, pack["id"]),
                    ("Downloaded: Evidence pack of version 1", "Ada Reviewer", pack["id"]), ("Downloaded: Actor profile of version 1", u.name, report["id"])]
    with tx() as conn:
        hashes = {r["seq"]: bytes(r["hash"]).hex() for r in all_rows(conn, "SELECT seq, hash FROM ledger WHERE seq = ANY(%s)", ([r["seq"] for r in d["custody"]],))}
    assert all(r["hash"] == hashes[r["seq"]] for r in d["custody"]), "each row carries the hash the ledger has for it"
    assert d["custody"][-1]["action"] == "ITEM_ADDED" or "ITEM_ADDED" not in {r["action"] for r in d["custody"]}


def test_a_report_the_reader_may_not_open_is_absent_from_the_custody_they_see(tx):
    u, p, c = start(tx)
    exhibit = sealed_of(tx, p)
    v = submit(u, p)
    order(u, v)
    with tx() as conn:                           # the report is labelled above what this reader may open, the exhibit is not
        conn.execute("UPDATE claim SET classification = 'RED' WHERE profile_id = %s", (p["id"],))
    low = browser(clearance="AMBER")
    seen = low.get(f"/items/{exhibit['id']}").json()
    assert [r for r in seen["custody"] if r["report"] or r["object_type"] == "report"] == []
    full = Browser(u).get(f"/items/{exhibit['id']}").json()
    assert len([r for r in full["custody"] if r["report"]]) == 1 and full["custody_total"] == seen["custody_total"] + 2, "their own look, and the report"
    assert "Actor profile" not in low.get(f"/items/{exhibit['id']}/custody.csv").text


def test_a_long_custody_keeps_its_first_rows_and_can_be_paged_to_the_end(tx):
    u, p, c = start(tx)
    exhibit = sealed_of(tx, p)
    b = Browser(u)
    for _ in range(108):
        assert b.post(f"/items/{exhibit['id']}/verify").json() == {"matches": True}
    d = b.get(f"/items/{exhibit['id']}").json()
    assert d["custody_total"] > 108 and len(d["custody"]) == 100 and len(d["custody_first"]) == 5
    assert d["custody_first"][0]["seq"] < d["custody_first"][1]["seq"] < d["custody"][-1]["seq"], "the beginning, oldest first"
    with tx() as conn:
        first = value(conn, "SELECT min(seq) FROM ledger WHERE object_id = %s", (exhibit["id"],))
    assert d["custody_first"][0]["seq"] == first
    seqs, offset = [], 0
    while True:
        page = b.get(f"/items/{exhibit['id']}/custody", params={"limit": 50, "offset": offset}).json()
        seqs += [r["seq"] for r in page["rows"]]
        offset += 50
        if offset >= page["total"]:
            break
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs)) == page["total"] >= d["custody_total"] and seqs[0] == first
    error(browser(clearance="CLEAR").get(f"/items/{exhibit['id']}/custody"), 404)


def test_the_custody_record_of_one_exhibit_is_a_download_with_the_hash_of_every_row(tx):
    u, p, c = start(tx, display_name="vex__marrow", case_reference="OP/2026/0417", officer_in_case="DC J. Example")
    exhibit = sealed_of(tx, p)
    b = Browser(u)
    assert b.patch(f"/items/{exhibit['id']}", json={"exhibit_ref": "JB/7"}).status_code == 200
    v = submit(u, p)
    pack = order(u, v, "EVIDENCE_PACK")
    fetch(u, pack)
    b = Browser(u)
    got = b.get(f"/items/{exhibit['id']}/custody.csv")
    assert got.status_code == 200 and got.headers["content-disposition"].startswith('attachment; filename="custody-jb-7.csv"')
    rows = table(got.content)
    assert list(rows[0]) == ["Ledger row", "Time (UTC)", "Exhibit", "By", "Action", "Detail", "Row hash"]
    assert [r["Action"] for r in rows if "Evidence pack" in r["Action"]] == ["Included in: Evidence pack of version 1", "Downloaded: Evidence pack of version 1"]
    with tx() as conn:
        for r in rows:
            assert bytes(value(conn, "SELECT hash FROM ledger WHERE seq = %s", (int(r["Ledger row"]),))).hex() == r["Row hash"]
        assert value(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'CUSTODY_EXPORTED'", (exhibit["id"],))["format"] == "csv"

    got = b.get(f"/items/{exhibit['id']}/custody.pdf")
    assert got.status_code == 200 and got.content[:5] == b"%PDF-"
    words = pdf_text(got.content)
    for part in ("Custody record of one exhibit", "JB/7", "OP/2026/0417", "DC J. Example", "vex__marrow",
                 "Included in: Evidence pack of version 1", "Downloaded: Evidence pack of version 1", f"by {u.name}"):
        assert part in words, part
    assert bytes(exhibit_hash(tx, exhibit)).hex()[:20] in words.replace(" ", "")
    with tx() as conn:
        assert reports.is_ours(conn, hashlib.sha256(got.content).digest()), "known for our own output if it comes back as an upload"


def exhibit_hash(tx, item) -> bytes:
    with tx() as conn:
        return value(conn, "SELECT sha256 FROM blob WHERE id = %s", (item["blob_id"],))


# -- the disclosure schedule ----------------------------------------------------------------------------------

def test_the_disclosure_schedule_lists_everything_held_used_or_not(tx):
    u, p, c = start(tx, display_name="vex__marrow", case_reference="OP/2026/0417")
    with tx() as conn:
        make.item(conn, p, u, "RULED_OUT", title="A copycat's post", relevance_reason="Another person with the same name.")
        make.item(conn, p, u, "POSSIBLE", title="Unjudged thing")
        secret = make.item(conn, p, u, "POSSIBLE", title="Above some readers", classification="RED")
        gone = make.item(conn, p, u, "POSSIBLE", title="Deleted long ago")
        conn.execute("UPDATE item SET purged_at = now() WHERE id = %s", (gone["id"],))
        binned = make.item(conn, p, u, "POSSIBLE", title="In the trash now")
    b = Browser(u)
    assert b.post("/items/trash", json={"ids": [str(binned["id"])], "reason": "Not needed."}).json()["trashed"] == 1
    got = b.get(f"/profiles/{p['id']}/disclosure.csv")
    assert got.status_code == 200 and "vex-marrow-disclosure-schedule.csv" in got.headers["content-disposition"]
    rows = {r["Title"]: r for r in table(got.content)}
    assert rows.pop("1 more is in the trash and not listed: deleted, still held, and purged by "
                    f"{dt.datetime.now(dt.UTC) + dt.timedelta(days=30):%Y-%m-%d} unless restored")["SHA-256"] == "", "it says so, and names nothing"
    assert set(rows) == {r["title"] for r in all_items(tx, p)} - {"In the trash now"} and len(rows) == 6
    assert rows["A copycat's post"]["State"] == "Ruled out" and rows["A copycat's post"]["Reason"] == "Another person with the same name."
    assert rows["Unjudged thing"]["State"] == "Possible" and rows["Deleted long ago"]["State"] == "Deleted" and "Deleted 2" in rows["Deleted long ago"]["File"]
    used = [r for r in rows.values() if r["Cited by a claim, event, version or report"] == "yes"]
    assert {r["State"] for r in used} == {"Sealed", "Linked"} and all(re.fullmatch("[0-9a-f]{64}", r["SHA-256"]) for r in rows.values())
    assert "Above some readers" not in browser(clearance="AMBER").get(f"/profiles/{p['id']}/disclosure.csv").text and str(secret["id"])
    words = pdf_text(b.get(f"/profiles/{p['id']}/disclosure.pdf").content)
    assert "Disclosure schedule" in words and "OP/2026/0417" in words and "A copycat's post" in words and "In the trash now" not in words \
        and "1 more is in the trash" in words
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action = 'DISCLOSURE_SCHEDULE_EXPORTED'", (p["id"],)) == 3
    error(browser(clearance="CLEAR").get(f"/profiles/{p['id']}/disclosure.csv"), 404)


def all_items(tx, p) -> list[dict]:
    with tx() as conn:
        conn.execute("SELECT set_config('correl8.trash', 'on', true)")
        return all_rows(conn, "SELECT title FROM item WHERE profile_id = %s", (p["id"],))


# -- the case file's own references ---------------------------------------------------------------------------

def test_a_profile_carries_the_case_reference_the_legal_basis_and_the_officer_and_they_are_printed_and_found(tx):
    u, p, c = start(tx, display_name=f"case_{uuid.uuid4().hex[:8]}")
    b = Browser(u)
    ref = f"OP/2026/{uuid.uuid4().hex[:6]}"
    assert b.patch(f"/profiles/{p['id']}", json={"case_reference": ref, "legal_basis": "Production order 12 of 2026, Example Crown Court",
                                                 "officer_in_case": "DC J. Example"}).status_code == 204
    page = b.get(f"/profiles/{p['id']}").json()["profile"]
    assert (page["case_reference"], page["officer_in_case"]) == (ref, "DC J. Example") and page["legal_basis"].startswith("Production order")
    found = b.get("/profiles", params={"q": ref}).json()["rows"]
    assert [r["id"] for r in found] == [str(p["id"])]
    hits = b.get("/search", params={"q": ref}).json()
    assert str(p["id"]) in json.dumps(hits) and "case reference" in json.dumps(hits)

    exhibit = sealed_of(tx, p)
    assert b.patch(f"/items/{exhibit['id']}", json={"exhibit_ref": "JB/7"}).status_code == 200, "a sealed exhibit can still be given the force's number"
    assert [i["id"] for i in b.get("/items", params={"q": "JB/7", "profile_id": str(p["id"])}).json()["rows"]] == [str(exhibit["id"])]
    error(b.patch(f"/items/{exhibit['id']}", json={"title": "Another name"}), 409)
    v = submit(u, p)
    words = pdf_text(fetch(u, order(u, v)))
    for part in ("Case reference", ref, "Officer in the case", "DC J. Example", "Production order 12 of 2026", "exhibit reference JB/7"):
        assert part in words, part
    with zipfile.ZipFile(io.BytesIO(fetch(u, order(u, v, "EVIDENCE_PACK")))) as z:
        manifest, register, readme = json.loads(z.read("manifest.json")), table(z.read("register.csv")), z.read("README.txt").decode()
    assert manifest["case"] == {"case_reference": ref, "legal_basis": "Production order 12 of 2026, Example Crown Court", "officer_in_case": "DC J. Example"}
    assert {e["exhibit_ref"] for e in manifest["exhibits"]} == {"JB/7", ""} and {r["Exhibit reference"] for r in register} == {"JB/7", ""}
    assert {r["Case reference"] for r in register} == {ref} and f"Case:     {ref}" in readme and "Officer:  DC J. Example" in readme

    made = Browser(u).post("/profiles", json={"kind": "INDIVIDUAL", "display_name": f"new_{uuid.uuid4().hex[:8]}", "classification": "AMBER",
                                              "subject_basis": "Named in the same operation, in this story.", "case_reference": "OP/2026/0418"})
    assert made.status_code == 200, made.text
    assert Browser(u).get(f"/profiles/{made.json()['id']}").json()["profile"]["case_reference"] == "OP/2026/0418"


def test_a_change_to_the_case_file_fields_does_not_age_a_version_and_is_in_the_history(tx):
    u, p, c = start(tx)
    v = submit(u, p)
    b = Browser(u)
    assert b.patch(f"/profiles/{p['id']}", json={"case_reference": "OP/2026/0999"}).status_code == 204
    order(u, v)                                  # still current: the reference says nothing about the subject
    with tx() as conn:
        row = one(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'PROFILE_CHANGED' ORDER BY seq DESC LIMIT 1", (p["id"],))
    assert row["detail"]["fields"] == ["case_reference"] and row["detail"]["now"] == {"case_reference": "OP/2026/0999"}
    error(Browser(u).patch(f"/profiles/{p['id']}", json={"case_reference": "x" * 201}), 400)


# -- times of day ---------------------------------------------------------------------------------------------

def test_a_time_is_said_as_entered_and_in_utc():
    assert when.offset_words(0) == "UTC+00:00" and when.offset_words(-210) == "UTC-03:30" and when.offset_words(345) == "UTC+05:45"
    late = dt.datetime(2026, 3, 3, 23, 30, tzinfo=dt.UTC)
    assert when.moment(late, None) == "3 Mar 2026"
    assert when.moment(late, 120) == "4 Mar 2026, 01:30 UTC+02:00 (3 Mar 2026, 23:30 UTC)"
    assert when.moment(late, 0) == "3 Mar 2026, 23:30 UTC"
    assert when.moment("2026-03-03T12:05:00Z", -300) == "3 Mar 2026, 07:05 UTC-05:00 (12:05 UTC)"
    event = {"starts_on": "2026-03-04", "ends_on": None, "starts_time": "14:05", "ends_time": "16:00", "utc_offset": 120}
    assert when.event_times(event) == "4 Mar 2026, 14:05 UTC+02:00 (12:05 UTC) to 4 Mar 2026, 16:00 UTC+02:00 (14:00 UTC)"
    assert when.event_times({"starts_on": "2026-03-04"}) == "", "a version from before times of day has none"
    assert when.instant(event) == dt.datetime(2026, 3, 4, 12, 5, tzinfo=dt.UTC)


def event_body(p, **more) -> dict:
    return {"title": f"Access sold {uuid.uuid4().hex[:6]}", "kind": "SALE", "starts_on": "2026-03-04", "precision": "DAY", "classification": "AMBER",
            "participants": [{"profile_id": str(p["id"]), "part": "seller"}]} | more


def test_an_event_can_carry_a_time_of_day_and_the_offset_it_was_read_at(tx):
    b = browser()
    with tx() as conn:
        p = make.profile(conn, b.user)
    assert "offset from UTC" in error(b.post("/events", json=event_body(p, starts_time="14:05")), 400)["message"]
    assert "known to the day" in error(b.post("/events", json=event_body(p, starts_time="14:05", utc_offset=120, precision="MONTH")), 400)["message"]
    assert "needs a start time" in error(b.post("/events", json=event_body(p, ends_time="14:05", utc_offset=0)), 400)["message"]
    assert "ends before it starts" in error(b.post("/events", json=event_body(p, starts_time="14:05", ends_time="13:00", utc_offset=0)), 400)["message"]
    error(b.post("/events", json=event_body(p, starts_time="14:05", utc_offset=900)), 400)

    made = b.post("/events", json=event_body(p, starts_time="14:05", ends_time="16:00", utc_offset=120))
    assert made.status_code == 200, made.text
    e = made.json()
    assert (e["starts_time"], e["ends_time"], e["utc_offset"]) == ("14:05", "16:00", 120)
    assert e["when"] == "4 Mar 2026, 14:05 UTC+02:00 (12:05 UTC) to 4 Mar 2026, 16:00 UTC+02:00 (14:00 UTC)"
    assert set(e) >= contract("EventCard")
    plain = b.post("/events", json=event_body(p)).json()
    assert (plain["starts_time"], plain["utc_offset"], plain["when"]) == (None, None, "")
    line = [t for t in b.get(f"/profiles/{p['id']}/timeline").json() if t["ref"]["id"] == e["id"]][0]
    assert line["precision"] == "time" and line["at"].startswith("2026-03-04T12:05") and "14:05 UTC+02:00" in line["detail"]

    changed = b.patch(f"/events/{e['id']}", json={"starts_time": None})
    assert changed.status_code == 200, changed.text
    changed = changed.json()
    assert (changed["starts_time"], changed["ends_time"], changed["utc_offset"], changed["when"]) == (None, None, None, "")
    assert "known to the day" in error(b.patch(f"/events/{plain['id']}", json={"precision": "YEAR", "starts_time": "09:00", "utc_offset": 0}), 400)["message"]
    with pytest.raises(psycopg.errors.CheckViolation), tx() as conn:
        conn.execute("UPDATE event SET starts_time = '09:00' WHERE id = %s", (plain["id"],))


def test_the_date_of_material_can_carry_a_time_and_an_offset_and_reports_print_both(tx):
    u, p, c = start(tx)
    exhibit = sealed_of(tx, p)
    b = Browser(u)
    text = b.post(f"/profiles/{p['id']}/items/text", json={"body": f"Posted late at night. {uuid.uuid4()}", "occurred_at": "2026-03-03T23:30:00Z",
                                                           "occurred_offset": 120})
    assert text.status_code == 200, text.text
    assert text.json()["occurred_offset"] == 120 and text.json()["occurred_at"].startswith("2026-03-03T23:30")
    assert "belongs to a time" in error(b.post(f"/profiles/{p['id']}/items/text", json={"body": "No date given here.", "occurred_offset": 60}), 400)["message"]
    card = b.patch(f"/items/{text.json()['id']}", json={"occurred_at": "2026-03-05T00:00:00Z"}).json()
    assert card["occurred_offset"] is None, "a new date without a time of day loses the offset of the old one"
    with tx() as conn:                           # sealed evidence keeps what it is: its date is set here as it would have been at intake
        conn.execute("UPDATE item SET occurred_at = '2026-03-03T23:30:00Z', occurred_offset = 120 WHERE id = %s", (exhibit["id"],))
    v = submit(u, p)
    assert "Dated 4 Mar 2026, 01:30 UTC+02:00 (3 Mar 2026, 23:30 UTC)" in pdf_text(fetch(u, order(u, v)))
    with zipfile.ZipFile(io.BytesIO(fetch(u, order(u, v, "EVIDENCE_PACK")))) as z:
        assert "4 Mar 2026, 01:30 UTC+02:00 (3 Mar 2026, 23:30 UTC)" in {r["Date of the material"] for r in table(z.read("register.csv"))}


def test_a_link_whose_page_was_not_captured_says_so_in_the_register(tx):
    u, p, c = start(tx)
    b = Browser(u)
    link = b.post(f"/profiles/{p['id']}/items/link", json={"url": f"https://forum.example.test/t/{uuid.uuid4().hex}", "title": "The sale thread"}).json()
    assert b.post(f"/items/{link['id']}/state", json={"state": "LINKED", "relevance": "HIGH", "reason": "The sale itself."}).status_code == 200
    assert b.put(f"/claims/{c['id']}/items/{link['id']}", json={"role": "SUPPORTS"}).status_code == 200
    v = submit(u, p)
    assert "Only the address and the time were recorded: the page itself was not captured." in pdf_text(fetch(u, order(u, v)))
    with zipfile.ZipFile(io.BytesIO(fetch(u, order(u, v, "EVIDENCE_PACK")))) as z:
        notes = {r["Title"]: r["Note"] for r in table(z.read("register.csv"))}
    assert notes["The sale thread"] == "Only the address and the time were recorded. The page itself was not captured." and list(notes.values()).count("") == 2


# -- the upgrade ----------------------------------------------------------------------------------------------

def test_a_database_that_holds_cases_takes_the_new_columns_and_keeps_what_it_had(connect, monkeypatch):
    """As an install of 0.1.0 does when it is updated: everything up to 0021, cases in it, then 0022."""
    import conftest
    from psycopg import sql
    name = f"{conftest.RUN}_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(conftest.OWNER, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    old_app, old_owner = f"{conftest.APP}/{name}", f"{conftest.BASE}/{name}"
    files = migrate.migration_files()
    new = [f for f in files if f[0].startswith("0022")]
    later = [f[0] for f in files if f[0] > "0022_zz"]
    assert len(new) == 1
    monkeypatch.setattr(migrate, "migration_files", lambda: [f for f in files if f[0] < "0022"])
    assert len(migrate.migrate(old_owner, old_app)) == 21
    shipped = re.search(r"\$policy\$(.*?)\$policy\$", new[0][1], re.S)[1]
    with connect(old_app) as conn:
        u = make.user(conn)
        p = make.profile(conn, u, name="kept__actor")
        make.item(conn, p, u, "SEALED", title="Sealed before the update")
        make.item(conn, p, u, "POSSIBLE", title="Possible before the update")
        gone = make.item(conn, p, u, "RULED_OUT", title="Deleted before the update")
        conn.execute("UPDATE item SET purged_at = now() WHERE id = %s", (gone["id"],))
        conn.execute("INSERT INTO policy_version (version, sha256, content, activated_by) VALUES ('2027.1', %s, '{}', %s)",
                     (hashlib.sha256(shipped.encode()).digest(), u.id))
        conn.execute("INSERT INTO event (title, kind, starts_on, created_by) VALUES ('Before the update', 'SALE', '2026-03-04', %s)", (u.id,))
        before = {r["id"]: r for r in all_rows(conn, "SELECT * FROM item WHERE profile_id = %s", (p["id"],))}
        ledger = value(conn, "SELECT count(*) FROM ledger")
    monkeypatch.setattr(migrate, "migration_files", lambda: files)
    assert migrate.migrate(old_owner, old_app) == [new[0][0], *later] and migrate.migrate(old_owner, old_app) == []
    with connect(old_app) as conn:
        after = {r["id"]: r for r in all_rows(conn, "SELECT * FROM item WHERE profile_id = %s", (p["id"],))}
        assert set(after) == set(before) and all({k: after[i][k] for k in before[i]} == before[i] for i in before), "every row as it was"
        assert {(r["exhibit_ref"], r["occurred_offset"], r["trashed_at"], r["retention_warned_at"]) for r in after.values()} == {("", None, None, None)}
        assert one(conn, "SELECT case_reference, legal_basis, officer_in_case FROM profile WHERE id = %s", (p["id"],)) == {
            "case_reference": "", "legal_basis": "", "officer_in_case": ""}
        assert one(conn, "SELECT starts_time, ends_time, utc_offset FROM event WHERE title = 'Before the update'") == {
            "starts_time": None, "ends_time": None, "utc_offset": None}
        assert value(conn, "SELECT body FROM policy_text") == shipped, "the words of the rules 0.1.0 shipped are kept before the file changes"
        assert value(conn, "SELECT count(*) FROM ledger") == ledger and value(conn, "SELECT count(*) FROM key_check") == 0
        assert value(conn, "SELECT relrowsecurity FROM pg_class WHERE relname = 'item'") is True
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("DELETE FROM key_check")
    with psycopg.connect(conftest.OWNER, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
