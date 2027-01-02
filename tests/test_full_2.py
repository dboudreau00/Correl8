"""Full review of 0.5.0, area 2: confidentiality inside one firm."""
from __future__ import annotations

import datetime as dt
import uuid
from types import SimpleNamespace

import make
import pytest
from api import Browser
from test_gates_versions import ready, start, stored, submit
from test_reports_exports import fetch, order, text

from correl8 import ledger
from correl8.db import Jsonb, value


def word() -> str:
    return "v" + uuid.uuid4().hex[:14]


def sent(r, *codes):
    assert r.status_code in (codes or (200, 204)), r.text
    return r.json() if r.content and "json" in r.headers.get("content-type", "") else None


@pytest.fixture
def w(tx):
    with tx() as conn:
        high, low = make.user(conn), make.user(conn, clearance="AMBER", sections=())
        rev = make.user(conn, "REVIEWER", clearance="AMBER", sections=())
        page = make.profile(conn, high, word())
        closed = make.profile(conn, high, word(), visibility="RESTRICTED")
    return SimpleNamespace(high=high, low=low, b=Browser(high), a=Browser(low), r=Browser(rev), page=page, closed=closed, at=f"/profiles/{page['id']}")


# 1. a report names a profile that was closed since
def test_a_report_that_names_a_profile_closed_since_is_closed_with_it(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        other = make.profile(conn, u, "crew_" + word()[:8], kind="GROUP")
    sent(Browser(u).post(f"/profiles/{p['id']}/relationships", json={"type": "MEMBER_OF", "direction": "OUT", "other_id": str(other["id"]), "role": "coder"}))
    rel = Browser(u).get(f"/profiles/{p['id']}").json()["relationships"][0]
    with tx() as conn:
        src = value(conn, "SELECT id FROM item WHERE profile_id = %s AND state = 'SEALED' LIMIT 1", (p["id"],))
    sent(Browser(u).put(f"/claims/{rel['claim']['id']}/items/{src}", json={"role": "SUPPORTS", "note": ""}))
    sent(Browser(u).post(f"/claims/{rel['claim']['id']}/grade", json={"confidence": "LOW", "reliability": "B", "credibility": "2", "basis": "DIRECT_OBSERVATION", "rationale": "Says so."}))
    v = submit(u, p)
    r = order(u, v)
    assert other["display_name"] in text(fetch(low, r)), "before it was closed anybody here could read it"
    sent(Browser(u).patch(f"/profiles/{other['id']}", json={"visibility": "RESTRICTED"}))
    b = Browser(low)
    assert b.get(f"/profiles/{other['id']}").status_code == 404 and other["display_name"] not in b.get(f"/versions/{v['id']}").text
    got = b.get(f"/reports/{r['id']}/download")
    assert got.status_code == 404 or other["display_name"] not in text(got.content)


# 2. the pointer a merge leaves cannot be closed any more
def test_closing_the_profile_closes_what_was_merged_into_it(tx, w):
    with tx() as conn:
        lost = make.profile(conn, w.high, word(), summary="Lives above the bakery, says the informant.")
    sent(w.b.post(f"{w.at}/merge", json={"loser_id": str(lost["id"]), "reason": "The same key signs both."}))
    sent(w.b.patch(w.at, json={"visibility": "RESTRICTED"}))
    assert w.a.get(w.at).status_code == 404
    print("owner tries to close the other:", w.b.patch(f"/profiles/{lost['id']}", json={"visibility": "RESTRICTED"}).text)
    got = w.a.get(f"/profiles/{lost['id']}")
    assert got.status_code == 404, got.text[:900]


def test_raising_the_label_reaches_what_was_merged_into_it(tx, w):
    with tx() as conn:
        lost = make.profile(conn, w.high, word(), summary="Lives above the bakery, says the informant.")
    sent(w.b.post(f"{w.at}/merge", json={"loser_id": str(lost["id"]), "reason": "The same key signs both."}))
    sent(w.b.patch(w.at, json={"classification": "RED"}))
    assert w.a.get(w.at).status_code == 404
    assert "bakery" not in w.a.get(f"/profiles/{lost['id']}").text


# 3. the label of a page is lost when its item moves
def test_an_item_keeps_the_label_of_the_page_it_was_on(tx, w):
    with tx() as conn:
        secret = make.item(conn, w.page, w.high, title="Statement of the informant", text_body="He meets the handler on Tuesdays.")
        to = make.profile(conn, w.high, word())
    sent(w.b.patch(w.at, json={"classification": "RED"}))
    assert w.a.get(f"/items/{secret['id']}").status_code == 404
    sent(w.b.post(f"/items/{secret['id']}/move", json={"profile_id": str(to["id"]), "reason": "It is about this one."}))
    got = w.a.get(f"/profiles/{to['id']}")
    assert "informant" not in got.text


def test_names_from_an_import_keep_the_label_of_their_page(tx, w):
    name = word()
    with tx() as conn:
        item = make.item(conn, w.page, w.high, kind="CHAT", provenance_class="OPEN_GROUP")
        known = make.profile(conn, w.high, word())
        conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, message_count, profile_id) VALUES (%s, 'k', %s, 3, %s)", (item["id"], name, known["id"]))
    sent(w.b.patch(w.at, json={"classification": "RED"}))
    made = sent(w.b.post(f"{w.at}/imports", json={"source": "CHAT", "item_id": str(item["id"])}))
    sent(w.b.put(f"/imports/{made['id']}/decisions", json={"parties": [{"id": made["parties"][0]["id"], "decision": "MATCH"}]}))
    w.b.post(f"/imports/{made['id']}/apply")
    assert name not in w.a.get(f"/profiles/{known['id']}").text


# 4. history of outputs after a label was raised
def test_the_history_closes_a_report_whose_parts_were_labelled_higher(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        secret = stored(conn, p, u, b"told in confidence", title="Statement")
        make.grade(conn, u, make.claim(conn, p, u, secret, label="Told by K"))
    v = submit(u, p, request_review=True)
    with tx() as conn:
        rev = make.user(conn, "REVIEWER")
    sent(Browser(rev).post(f"/versions/{v['id']}/review", json={"decision": "APPROVED", "note": "K the informant stands by it."}))
    r = order(u, v)
    sent(Browser(u).patch(f"/items/{secret['id']}", json={"classification": "RED"}))
    b = Browser(low)
    assert b.get(f"/reports?profile_id={p['id']}").json()["total"] == 0 and "informant" not in b.get(f"/versions/{v['id']}").text
    rows = sent(b.get(f"/profiles/{p['id']}/history?limit=200"))["rows"]
    assert "informant" not in str(rows), [x for x in rows if "informant" in str(x)]
    assert not [x for x in rows if x["object_id"] == r["id"]], [x for x in rows if x["object_id"] == r["id"]]


# 5. an event counts what the reader cannot open
def test_an_event_counts_only_the_evidence_its_reader_may_open(tx, w):
    with tx() as conn:
        seen, hidden = make.item(conn, w.page, w.high), make.item(conn, w.closed, w.high)
    e = sent(w.b.post("/events", json={"title": word(), "kind": "SALE", "starts_on": "2026-05-01", "precision": "DAY", "classification": "AMBER",
                                       "summary": "", "location": "", "participants": [{"profile_id": str(w.page["id"]), "name": None, "part": ""}],
                                       "item_ids": [str(seen["id"]), str(hidden["id"])]}))
    got = sent(w.a.get(f"/events/{e['id']}"))
    assert len(got["evidence"]) == 1
    assert got["items"] == 1 and "2 independent" not in str(got["cap_reasons"]), (got["items"], got["cap_reasons"])


def test_the_refusal_to_empty_an_event_says_nothing_of_a_closed_participant(tx, w):
    def refusal(*people) -> str:
        e = sent(w.b.post("/events", json={"title": word(), "kind": "SALE", "starts_on": "2026-05-01", "precision": "DAY", "classification": "AMBER",
                                           "summary": "", "location": "", "participants": [{"profile_id": str(p["id"]), "name": None, "part": ""} for p in people], "item_ids": []}))
        r = w.a.patch(f"/events/{e['id']}", json={"participants": []})
        return r.json()["error"]["message"]
    assert refusal(w.page) == refusal(w.page, w.closed)


# 6. a forum account's note
def test_the_note_on_a_forum_account_is_as_closed_as_what_it_was_written_with(tx, w):
    a = sent(w.b.post(f"{w.at}/forums", json={"forum": word(), "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z", "classification": "RED",
                                              "account_note": "Pointed out by the informant in the crew."}))
    assert "informant" not in w.a.get(w.at).text
    sent(w.b.post(f"/forums/{a['id']}/sightings", json={"uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-10T00:00:00Z"}))
    assert "informant" not in w.a.get(w.at).text


def test_a_reason_one_may_not_read_is_not_ones_to_take_back(tx, w):
    a = sent(w.b.post(f"{w.at}/forums", json={"forum": word(), "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z"}))
    a = sent(w.b.post(f"/forums/{a['id']}/sightings", json={"uid": "777", "handle": "glass__otter", "seen_at": "2026-05-10T00:00:00Z", "classification": "RED"}))
    c = a["changes"][0]
    a = sent(w.b.post(f"/forums/{a['id']}/links", json={"before": c["before"], "after": c["after"], "basis": ["STAFF"], "confidence": "LOW", "reason": "The informant says so."}))
    link = a["changes"][0]["link"]["id"]
    print("an auditor who may not read it is given its id:", link in w.r.get("/ledger?limit=200").text)
    assert w.r.delete(f"/forums/links/{link}").status_code == 404
    assert sent(w.b.get(w.at))["forums"][0]["changes"][0]["link"]


# 7. the log
def test_search_words_of_an_export_are_the_masters(tx, w):
    secret = w.closed["display_name"]
    sent(w.b.get("/profiles.csv", params={"q": secret}))
    assert secret not in w.r.get("/ledger?limit=200").text


def test_a_filter_by_a_closed_group_is_not_told_to_an_auditor(tx, w):
    with tx() as conn:
        crew = make.profile(conn, w.high, word(), kind="GROUP", visibility="RESTRICTED")
    sent(w.b.get("/profiles", params={"group": crew["display_name"]}))
    sent(w.b.get("/events", params={"profile_id": str(crew["id"])}))
    got = w.r.get("/ledger?limit=200").text
    assert crew["display_name"] not in got and str(crew["id"]) not in got


def test_an_auditor_gets_no_id_of_a_thing_they_cannot_open(tx, w):
    with tx() as conn:
        item = make.item(conn, w.closed, w.high)
    sent(w.b.get(f"/profiles/{w.closed['id']}")), sent(w.b.get(f"/items/{item['id']}"))
    got = w.r.get("/ledger?limit=200").text
    assert str(w.closed["id"]) not in got and str(item["id"]) not in got


def test_the_check_of_every_file_does_not_list_closed_items_to_an_auditor(tx, w):
    with tx() as conn:
        item = make.item(conn, w.closed, w.high)
        ledger.record(conn, w.high, "EVIDENCE_VERIFIED_ALL", files=1, matched=0, failed=1, unreachable=0,
                      failed_files=[{"what": "item", "id": str(item["id"]), "blob": str(item["blob_id"])}])      # as items.verify_all writes it
    assert str(item["id"]) not in w.r.get("/ledger?limit=50").text


# 8. what a thing was called while its label was stricter
def test_what_an_item_said_under_a_stricter_label_stays_there(tx, w):
    with tx() as conn:
        item = make.item(conn, w.page, w.high, classification="RED", title="Statement of informant Koval")
    sent(w.b.patch(f"/items/{item['id']}", json={"title": "A forum post", "classification": "AMBER"}))
    assert "Koval" not in w.a.get(f"{w.at}/history").text and "Koval" not in w.a.get(f"/items/{item['id']}").text


def test_what_an_event_said_under_a_stricter_label_stays_there(tx, w):
    e = sent(w.b.post("/events", json={"title": "Informant Koval meets him", "kind": "SALE", "starts_on": "2026-05-01", "precision": "DAY", "classification": "RED",
                                       "summary": "", "location": "", "participants": [{"profile_id": str(w.page["id"]), "name": None, "part": ""}], "item_ids": []}))
    sent(w.b.patch(f"/events/{e['id']}", json={"title": "A meeting", "classification": "AMBER"}))
    assert sent(w.a.get(f"/events/{e['id']}"))["title"] == "A meeting"
    assert "Koval" not in w.a.get(f"{w.at}/history").text


# 9. a suggested tie rests on a chat
def test_a_suggested_tie_follows_the_label_of_the_chat_it_was_read_from(tx, w):
    with tx() as conn:
        chat = make.item(conn, w.page, w.high, kind="CHAT", provenance_class="OPEN_GROUP")
        for k, name, pid in (("a", "first", w.page["id"]), ("b", "zmey_" + word(), None)):
            conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, message_count, profile_id) VALUES (%s, %s, %s, 9, %s)", (chat["id"], k, name, pid))
        name = value(conn, "SELECT speaker FROM chat_speaker WHERE item_id = %s AND speaker_key = 'b'", (chat["id"],))
        for n in range(1, 9):
            conn.execute("INSERT INTO chat_message (item_id, seq, speaker, speaker_key, sent_at, body, clean, reply_to) VALUES (%s, %s, %s, %s, %s, 'x', 'x', %s)",
                         (chat["id"], n, "ab"[n % 2], "ab"[n % 2], dt.datetime(2026, 5, 1, 1, n, tzinfo=dt.UTC), n - 1 or None))
    made = sent(w.b.post(f"{w.at}/imports", json={"source": "CHAT", "item_id": str(chat["id"])}))
    sent(w.b.put(f"/imports/{made['id']}/decisions", json={"parties": [{"id": x["id"], "decision": "MATCH" if x["match"] else "NAME_ONLY"} for x in made["parties"]],
                                                           "ties": [{"id": t["id"], "decision": "ACCEPT"} for t in made["ties"]]}))
    sent(w.b.post(f"/imports/{made['id']}/apply"))
    assert name in w.a.get(w.at).text
    sent(w.b.patch(f"/items/{chat['id']}", json={"classification": "RED"}))
    assert name not in w.a.get(w.at).text, sent(w.a.get(w.at))["relationships"]


# 10. closed sections, counted
def test_a_gate_says_nothing_of_a_closed_section(tx):
    with tx() as conn:
        u, low = make.user(conn), make.user(conn, sections=())
        p, _ = ready(conn, u)
    b, url = Browser(low), f"/profiles/{p['id']}"
    before = {g["key"]: (g["ok"], g["detail"], g["tab"]) for g in sent(b.get(url))["gates"]}
    with tx() as conn:
        make.claim(conn, p, u, section="IDEOLOGY", label="Belief", stance="INFERRED")
    page = sent(b.get(url))
    after = {g["key"]: (g["ok"], g["detail"], g["tab"]) for g in page["gates"]}
    # That hidden claims are counted is settled (test_gates_say_no_more_than_the_reader_may_know). Which closed section they are in is not.
    assert page["ideology"] is None and after["claims_graded"][2] == before["claims_graded"][2], after["claims_graded"]


def test_a_signature_drawn_from_closed_words_leaves_no_row(tx, w):
    with tx() as conn:
        red = make.item(conn, w.page, w.high, classification="RED")
        conn.execute("""INSERT INTO style_fingerprint (profile_id, method, language, words, messages, sufficiency, inputs, inputs_sha256, features, habits, rhythm, created_by)
                        VALUES (%s, 'm', 'en', 4200, 9, 'PROVISIONAL', %s, 'x', '{}', '[]', '{}', %s)""",
                     (w.page["id"], Jsonb([{"item_id": str(red["id"]), "account": None, "texts": 9}]), w.high.id))
        ledger.record(conn, w.high, "STYLE_FINGERPRINTED", "profile", w.page["id"], w.page["id"], method="m", words={"en": 4200}, items=[str(red["id"])])   # as style.fingerprint writes it
    assert sent(w.a.get(f"{w.at}/style"))["fingerprints"] == []
    assert "4200" not in w.a.get(f"{w.at}/history").text


# 11. different words for a picture above the reader
def test_a_picture_above_the_reader_answers_like_none(tx, w):
    with tx() as conn:
        red = make.item(conn, w.page, w.high, classification="RED", kind="IMAGE", display_blob_id=make.blob(conn)["id"])
    none = w.a.get(f"{w.at}/avatar").json()["error"]["message"]
    with tx() as conn:
        conn.execute("UPDATE profile SET avatar_item_id = %s WHERE id = %s", (red["id"], w.page["id"]))
    assert w.a.get(f"{w.at}/avatar").json()["error"]["message"] == none


# 12. what was weighed
def test_a_leading_explanation_that_names_somebody_is_not_given_away(tx, w):
    with tx() as conn:
        conn.execute("INSERT INTO hypothesis (profile_id, statement, names_person, status, created_by) VALUES (%s, 'It is K. K.', true, 'LEADING', %s)", (w.page["id"], w.high.id))
    h = sent(w.a.post(f"{w.at}/hypotheses", json={"statement": "One person runs both."}))
    r = w.a.patch(f"/hypotheses/{h['id']}", json={"status": "LEADING"})
    assert "identity" not in r.text, r.text


def test_an_explanation_does_not_count_what_speaks_against_it_above_the_reader(tx, w):
    with tx() as conn:
        red = make.item(conn, w.page, w.high, classification="RED")
    h = sent(w.b.post(f"{w.at}/hypotheses", json={"statement": "One person runs both."}))
    sent(w.b.put(f"/hypotheses/{h['id']}/items/{red['id']}", json={"stance": "INCONSISTENT"}))
    (got,) = sent(w.a.get(w.at))["attribution"]["hypotheses"]
    assert got["stances"] == {} and got["inconsistent"] == 0, got


# 13. a page's label raised later does not reach what it takes part in
def test_an_event_follows_the_label_of_the_profile_it_is_about(tx, w):
    with tx() as conn:
        other = make.profile(conn, w.low, word())
    event = {"kind": "MEETING", "starts_on": "2026-05-01", "precision": "DAY", "classification": "AMBER", "location": "", "item_ids": [],
             "participants": [{"profile_id": str(x["id"]), "name": None, "part": ""} for x in (w.page, other)]}
    early = sent(w.b.post("/events", json=event | {"title": "Early " + word(), "summary": "The source was wired."}))
    sent(w.b.patch(w.at, json={"classification": "RED"}))
    late = sent(w.b.post("/events", json=event | {"title": "Late " + word(), "summary": "The source was wired."}))
    assert late["classification"] == "RED" and w.a.get(f"/events/{late['id']}").status_code == 404, "the rule, for one made after"
    assert w.a.get(f"/events/{early['id']}").status_code == 404


def test_a_payment_follows_the_label_of_the_profile_at_its_other_end(tx, w):
    import wallets
    with tx() as conn:
        other = make.profile(conn, w.low, word())
    mine = wallets.btc(word())
    sent(w.b.post(f"{w.at}/accounts", json={"type": "BTC_ADDR", "value": mine}))
    pay = lambda n: sent(w.b.post(f"/profiles/{other['id']}/payments", json={"receiver": {"value": mine}, "amount": n, "asset": "BTC", "chain": "Bitcoin",  # noqa: E731
                                                                            "paid_at": "2026-05-01T10:00:00Z", "note": f"Our own money, {n}"}))
    pay("0.1")
    sent(w.b.patch(w.at, json={"classification": "RED"}))
    assert pay("0.2")["classification"] == "RED"
    text_ = w.a.get(f"/profiles/{other['id']}").text
    assert "Our own money, 0.2" not in text_, "the rule, for one made after"
    assert "Our own money, 0.1" not in text_


# 14. the log as an oracle
def test_the_log_does_not_confirm_what_was_asked_for(tx, w):
    assert w.a.get(f"/profiles/{w.closed['id']}").status_code == 404
    got = [sent(w.r.get("/ledger", params={"action": "ACCESS_REFUSED", "object_id": str(i)}))["total"] for i in (uuid.uuid4(), w.closed["id"])]
    assert got == [0, 0]


# 15. a speaker said to be a closed profile
def test_a_speaker_given_away_from_a_closed_profile_leaves_a_trace(tx, w):
    with tx() as conn:
        chat = make.item(conn, w.page, w.high, kind="CHAT", provenance_class="OPEN_GROUP", derived=Jsonb({"chat": {"kind": "x", "notes": []}}))
        conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, message_count, profile_id) VALUES (%s, 'k', 'somebody', 3, %s)", (chat["id"], w.closed["id"]))
    assert sent(w.a.get(f"/items/{chat['id']}"))["chat"]["speakers"][0]["profile"] is None
    sent(w.a.put(f"/items/{chat['id']}/speakers", json={"key": "k", "profile_id": str(w.page["id"]), "incidental": False}))
    with tx() as conn:
        now, said = value(conn, "SELECT profile_id FROM chat_speaker WHERE item_id = %s", (chat["id"],)), value(
            conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'CHAT_SPEAKER_SET'", (chat["id"],))
    assert now == w.closed["id"] or str(w.closed["id"]) in str(said), said
