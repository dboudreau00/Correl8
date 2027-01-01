"""A report put together by hand: what its author chose, all that it has to say about the choice, and nothing else."""
from __future__ import annotations

import datetime as dt
import io

import make
import psycopg
import pypdf
import pytest
from api import Browser, error
from test_branding import board, far, harbour, lantern, pictures_in
from test_branding import stored as picture
from test_gates_versions import _named, account, decide, ready, start, stored, submit
from test_reports_exports import behaviour, fetch, text

from correl8 import claims, custom_report, items, reports, versions
from correl8.db import Jsonb, all_rows, one, value

#: seq: who, key, what. The bystander is marked as no subject.
TALK = [("vexmarrow", "u:999999999999101", "the lot is still open"), ("Petra Lindqvist", "u:999999999999202", "is this the flower shop"),
        ("quillfen", "u:999999999999303", "wrong room, go away"), ("vexmarrow", "u:999999999999101", "see https://shop.example.test/lot3"),
        ("quillfen", "u:999999999999303", "<b>half now</b>"), ("vexmarrow", "u:999999999999101", "agreed"), ("Petra Lindqvist", "u:999999999999202", "sorry"),
        ("vexmarrow", "u:999999999999101", "done")]


def chat(conn, p, u, talk=TALK, incidental=("Petra Lindqvist",), title="Channel export", **more):
    i = stored(conn, p, u, f"{title} {p['id']}".encode(), kind="CHAT", provenance_class="OPEN_GROUP", title=title, text_body=talk[0][2], **more)
    start_at = dt.datetime(2026, 10, 5, 19, 0, tzinfo=dt.UTC)
    for n, (who, key, said) in enumerate(talk):
        conn.execute("INSERT INTO chat_message (item_id, seq, speaker, speaker_key, sent_at, body, clean, reply_to) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                     (i["id"], n, who, key, start_at + dt.timedelta(minutes=n), said, said, n - 1 if n == 2 else None))
    conn.execute("""INSERT INTO chat_speaker (item_id, speaker_key, speaker, message_count, incidental)
                    SELECT item_id, speaker_key, min(speaker), count(*), min(speaker) = ANY(%s) FROM chat_message WHERE item_id = %s GROUP BY 1, 2""",
                 (list(incidental), i["id"]))
    return i


def choices(u, v) -> dict:
    r = Browser(u).get(f"/versions/{v['id']}/report-options")
    assert r.status_code == 200, r.text
    return r.json()


def custom(u, v, *parts, appendices=(), status=200, **more):
    r = Browser(u).post(f"/versions/{v['id']}/reports/custom", json={
        "title": "Seller of access", "recipient": "", "introduction": "", "parts": list(parts), "reason": None,
        "appendices": [{"item_id": str(a["id"]), "note": "", "chat": None} | a.get("with", {}) for a in appendices]} | more)
    assert r.status_code == status, r.text
    return r.json() if status == 200 else r.json()["error"]


def pick(i, note="", **chat_):
    span = {"from_seq": None, "to_seq": None, "speakers": None, "show_incidental": False} | chat_ if chat_ else None
    return {"id": i["id"], "with": {"note": note, "chat": span}}


def part(opts, key) -> dict:
    return next(p for p in opts["parts"] if p["key"] == key)


STANDARD = list(custom_report.STANDARD)


def test_the_chosen_parts_and_the_appendices_are_printed_in_order(tx):
    with tx() as conn:
        u = make.user(conn, name="Robin Vale")
        p, c = ready(conn, u, display_name="vexmarrow", summary="Sells access through a guarantor.")
        logo = picture(conn, p, u, lantern(), "AVATAR", title="Forum avatar")
        talk = chat(conn, p, u)
        post = stored(conn, p, u, b"a post", title="Forum post", text_body="Lot 3 <script>x</script>\nWrite to sales@shop.example.test\u202e")
        link = make.item(conn, p, u, kind="LINK", title="Thread", source_url="http://forum.example.test/t/1", blob_id=stored(conn, p, u, b"l")["blob_id"])
    v = submit(u, p)
    o = choices(u, v)
    assert set(o) == {"parts", "fixed", "appendices", "classification", "templates"} and [x["key"] for x in o["parts"]] == list(custom_report.PARTS)
    assert [x["key"] for x in o["parts"] if x["on"]] == STANDARD and {x["key"] for x in o["parts"] if x["needs_reason"]} == {"BEHAVIOUR", "IDEOLOGY", "IDENTITY"}
    row = next(a for a in o["appendices"] if a["item_id"] == str(talk["id"]))
    assert set(row) == {"item_id", "title", "kind", "state", "branding", "classification", "occurred_at", "captured_at", "excerpt", "has_image", "cited", "chat"}
    assert row["chat"]["messages"] == 8 and {s["name"]: s["incidental"] for s in row["chat"]["speakers"]} == {"vexmarrow": False, "quillfen": False, "Petra Lindqvist": True}
    assert sum(a["cited"] for a in o["appendices"]) == 2 and next(a for a in o["appendices"] if a["item_id"] == str(logo["id"]))["has_image"]

    r = custom(u, v, *STANDARD, appendices=[pick(talk, "Who buys."), pick(logo), pick(post), pick(link)], title="Who sells  access", recipient="Unit 4",
               introduction="Read this first.")
    assert (r["type"], r["version"], r["classification"]) == ("CUSTOM", 1, "AMBER") and r["filename"] == "vexmarrow-v1-custom-who-sells-access.pdf"
    pdf = fetch(u, r)
    said = text(pdf)
    body = said.index("Sells access through")
    at = [said.index(w) for w in ("Who sells access", "For Unit 4", "No second reviewer was required", "Read this first.", "A selection.", "Contents")] + [
        said.index(w, body) for w in ("Initial access broker", "Identity: handles", "Activity timeline", "Typing signature", "What is not known",
                                      "No. Exhibit SHA-256", "How to read the confidence scale", "Who buys.", "half now", "Lot 3 <script>")]
    assert at == sorted(at) and "In the words of Robin Vale" in said and "Note by Robin Vale" in said
    assert "hxxp://forum[.]example[.]test/t/1" in said and "sales@shop[.]example[.]test[U+202E]" in said and "https://" not in said
    assert min(far(i, lantern()) for i in pictures_in(pdf)) < 1 and "WORKING, NOT" not in said
    assert [f"Appendix {x}" in said for x in "ABCDE"] == [True] * 4 + [False]
    with tx() as conn:
        made = one(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'REPORT_MADE'", (r["id"],))["detail"]
        assert {a["item"] for a in made["appendices"]} == {str(i["id"]) for i in (talk, logo, post, link)} <= set(made["exhibits"])
        assert made["files_checked"] == len(made["exhibits"]) and reports.is_ours(conn, bytes.fromhex(r["sha256"]))
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action = 'REPORT_PLANNED'", (v["id"],)) == 1
    assert [x["id"] for x in Browser(u).get(f"/reports?type=CUSTOM&profile_id={p['id']}").json()["rows"]] == [r["id"]]


#: What each extra adds, which nothing else prints. The restricted ones also need a reason.
ADDS = {"BEHAVIOUR": "secret quote 1", "IDEOLOGY": "Revenge", "REASONING": "Two captured threads say so.", "NOTES": "Call the host on Monday.",
        "SOURCES": "hxxp://mirror[.]example[.]test/av", "IMAGE_DETAILS": "51.500000, 0.120000", "REJECTED": "A copycat's post", "CUSTODY": "Item linked by hand"}


def test_each_extra_is_absent_until_it_is_asked_for(tx):
    u, p, c = start(tx)
    with tx() as conn:
        behaviour(conn, p, u)
        make.item(conn, p, u, "RULED_OUT", title="A copycat's post")
        conn.execute("INSERT INTO note (profile_id, body, created_by) VALUES (%s, 'Call the host on Monday.', %s), (%s, 'Taken back.', %s)", (p["id"], u.id, p["id"], u.id))
        av = picture(conn, p, u, board(), None, title="Screen", source_url="http://mirror.example.test/av", text_body="Board closes",
                     derived=Jsonb({"image": {"width": 9, "height": 9, "format": "PNG", "exif": {"GPSPosition": "51.500000, 0.120000"}, "ocr_state": "done"}}))
        from correl8 import ledger
        ledger.record(conn, u, "ITEM_LINKED", "item", av["id"], p["id"], reason="Item linked by hand")
    v = submit(u, p)
    with tx() as conn:
        conn.execute("UPDATE note SET deleted_at = now() WHERE body = 'Taken back.' AND profile_id = %s", (p["id"],))
    said = text(fetch(u, custom(u, v, *STANDARD, appendices=[pick(av)])))
    assert not [k for k, words in ADDS.items() if words in said], "off unless asked"
    assert "Behaviour Recorded, and left out." in said and "Basis" in said and "Seen directly" in said
    error_ = custom(u, v, "SUMMARY", "BEHAVIOUR", status=400)
    assert "Say why the restricted sections are included" in error_["reasons"][0]
    for key, words in ADDS.items():
        r = custom(u, v, "KEY_JUDGEMENTS", key, appendices=[pick(av)], reason="The unit asked for it." if key in reports.OPTIONAL else None)
        said = text(fetch(u, r))
        assert [k for k, w in ADDS.items() if w in said] == [key] and "Taken back." not in said
        assert ("The unit asked for it." in said) == (key in reports.OPTIONAL) == (key in r["sections"])
        assert key != "IMAGE_DETAILS" or "Metadata can be forged" in said and "Board closes" in said


def test_restricted_parts_need_the_clearance(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        behaviour(conn, p, u)
        low, some = make.user(conn, sections=()), make.user(conn, clearance="AMBER")
        conn.execute("UPDATE claim SET classification = 'RED' WHERE profile_id = %s AND section = 'BEHAVIOUR'", (p["id"],))
    v = submit(u, p)
    assert part(choices(u, v), "BEHAVIOUR")["available"]
    shut = [part(choices(who, v), "BEHAVIOUR") for who in (low, some)]
    assert shut[0] == shut[1] and not shut[0]["available"] and shut[0]["count"] is None
    assert part(choices(low, v), "IDENTITY")["why"] == shut[0]["why"], "it does not say whether there is one"
    custom(low, v, "BEHAVIOUR", status=403, reason="The unit asked for it.")
    custom(some, v, "BEHAVIOUR", status=400, reason="The unit asked for it.")
    r = custom(u, v, "BEHAVIOUR", reason="The unit asked for it.")
    assert r["classification"] == "RED"
    for who in (low, some):
        error(Browser(who).get(f"/reports/{r['id']}/download"), 404)
    assert fetch(low, custom(low, v, "KEY_JUDGEMENTS"))


def test_a_name_goes_in_only_from_a_version_somebody_else_approved(tx):
    with tx() as conn:
        u, reviewer, low = make.user(conn), make.user(conn, "REVIEWER"), make.user(conn, sections=())
    p, _ = _named(tx, u)
    why = {"reason": "The court needs it."}
    assert part(choices(u, submit(u, p)), "IDENTITY")["why"] == "This version was submitted without naming anybody."
    v = submit(u, p, include_identity=True)
    assert "approve" in part(choices(u, v), "IDENTITY")["why"]
    custom(u, v, "IDENTITY", status=409, **why)
    decide(reviewer, v)
    plain = custom(low, v, *STANDARD)
    assert "Real name" not in text(fetch(low, plain)) and "IDENTITY" not in plain["sections"]
    named = custom(u, v, "IDENTITY", **why)
    said = text(fetch(u, named))
    assert "Real name" in said and "names a real person" in said and "The court needs it." in said
    with pytest.raises(psycopg.errors.CheckViolation, match="somebody else approved"), tx() as conn:
        conn.execute("""INSERT INTO report (version_id, profile_id, type, sections, classification, blob_id, created_by, include_reason)
                        SELECT x.id, r.profile_id, 'CUSTOM', r.sections, r.classification, r.blob_id, r.created_by, r.include_reason
                          FROM report r, profile_version x WHERE r.id = %s AND x.profile_id = r.profile_id AND x.number = 1""", (named["id"],))


def test_a_stretch_of_a_chat_shows_its_gaps_and_no_bystander(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        first = chat(conn, p, u)
        # The same person in another chat, where nobody marked them, once by the same account and once by name alone.
        second = chat(conn, p, u, [("vexmarrow", "u:999999999999101", "hello"), ("petra  LINDQVIST", "x9", "hi"), ("Petra", "u:999999999999202", "hi again")], (), "Second chat")
    v = submit(u, p)
    petra, twin = (next(s["mask"] for a in choices(u, v)["appendices"] if a["chat"] for s in a["chat"]["speakers"] if s["key"] == key)
                   for key in ("u:999999999999202", "x9"))
    out = custom(u, v, appendices=[pick(first, from_seq=1, to_seq=6, speakers=["u:999999999999101", "u:999999999999202"]), pick(second)])
    said = text(fetch(u, out))
    assert "Petra" not in said and "LINDQVIST" not in said and "u:7000" not in said and "Names were withheld" in said
    assert f"Messages 1 to 6. 4 shown, of 8 in the chat. By {petra} (2), vexmarrow (2). 1 other speaker is not in it." in said
    order = ["1 message left out", "is this the flower shop", "see hxxps", "1 message left out", "agreed", "sorry", "1 message left out"]
    place = said.index(f"By {petra}")
    for words in order:
        place = said.index(words, place) + 1
    assert said.count("message left out") == 4 and "wrong room" not in said and f"{petra} 5 Oct 2026, 19:01 UTC" in said
    assert petra != twin and f"vexmarrow (1), {twin} (1), {petra} (1)" in said, "one account is one person. One name on two accounts in a chat is not"
    wrong = custom(u, v, appendices=[pick(first, show_incidental=True)], status=400)
    assert "names of people who are not subjects" in wrong["reasons"][0]
    shown = text(fetch(u, custom(u, v, appendices=[pick(first, show_incidental=True)], reason="She is a witness.")))
    assert "Petra Lindqvist" in shown and "She is a witness." in shown and "Names were withheld" not in shown


def test_what_cannot_be_chosen_is_said_at_once(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        long = chat(conn, p, u, [("vexmarrow", "u:999999999999101", "x")] * 501, ())
        post = stored(conn, p, u, b"a post")
        other = make.item(conn, make.profile(conn, u), u)
    v = submit(u, p)
    e = custom(u, v, "NOTES", status=400, title="x", appendices=[pick(post), pick(post), pick(other), pick(post, from_seq=1)])
    assert len(e["reasons"]) == 6 and "3 to 120" in e["reasons"][0] and any("attached twice" in r for r in e["reasons"])
    assert "501 messages" in custom(u, v, appendices=[pick(long)], status=400)["reasons"][0]
    assert "no such speaker" in custom(u, v, appendices=[pick(long, speakers=["nobody"])], status=400)["reasons"][0]
    assert "no message" in custom(u, v, appendices=[pick(long, from_seq=900)], status=400)["reasons"][0]
    assert "at most 40" in custom(u, v, appendices=[pick(long, to_seq=0)] * 41, status=400)["reasons"][0]
    assert custom(u, v, appendices=[pick(long, to_seq=499)]) and "at least one" in custom(u, v, status=400)["reasons"][0]


def test_a_stricter_thing_is_absent_for_those_below_it_and_labels_the_report_it_is_in(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        secret = picture(conn, p, u, harbour(), "LOGO", title="Told in confidence", classification="RED")
        mark = picture(conn, p, u, lantern(), "LOGO", title="Open mark")
    v = submit(u, p)
    assert v["classification"] == "AMBER", "nothing frozen beside the version raises it"
    actor = Browser(u).post(f"/versions/{v['id']}/reports", json={"type": "ACTOR", "include": []}).json()
    assert actor["classification"] == "AMBER" and "1 more under a stricter label than the profile was left out." in text(fetch(low, actor))
    mine, theirs = ({a["item_id"] for a in choices(who, v)["appendices"]} for who in (u, low))
    assert mine - theirs == {str(secret["id"])} and "Told in" not in Browser(low).get(f"/versions/{v['id']}/report-options").text
    unknown = custom(low, v, appendices=[pick({"id": make.uuid.uuid4()})], status=400)
    assert custom(low, v, appendices=[pick(secret)], status=400) == unknown
    r = custom(u, v, "KEY_JUDGEMENTS", appendices=[pick(mark), pick(secret)])
    assert r["classification"] == "RED" and "TLP:RED" in text(fetch(u, r))
    error(Browser(low).get(f"/reports/{r['id']}/download"), 404)
    fine = custom(u, v, appendices=[pick(mark)])
    assert fetch(low, fine)
    with tx() as conn:
        conn.execute("UPDATE item SET classification = 'AMBER_STRICT' WHERE id = %s", (secret["id"],))
        conn.execute("UPDATE item SET classification = 'RED' WHERE id = %s", (stored(conn, p, u, b"later")["id"],))
    assert str(secret["id"]) not in {a["item_id"] for a in choices(low, v)["appendices"]}, "the frozen label still holds"


def test_an_attached_item_that_falls_takes_the_report_and_not_the_profile(tx):
    u, p, c = start(tx)
    with tx() as conn:
        post = stored(conn, p, u, b"a post", title="Loose post")
    v = submit(u, p)
    with_it, without = custom(u, v, appendices=[pick(post)]), custom(u, v, "KEY_JUDGEMENTS")
    with tx() as conn:
        items.set_state(conn, u, post["id"], "RULED_OUT", reason="Somebody else wrote it.")
    now = {r["id"]: r for r in Browser(u).get(f"/reports?profile_id={p['id']}").json()["rows"]}
    assert now[with_it["id"]]["superseded_reason"] == "Something in this report changed." and not now[without["id"]]["superseded_at"]
    assert "Loose post" not in str(choices(u, v)) and "no longer counts" in custom(u, v, appendices=[pick(post)], status=400)["reasons"][0]
    with tx() as conn:
        assert value(conn, "SELECT work_state FROM profile WHERE id = %s", (p["id"],)) == "WORKING", "changed, and not reopened"
        claims.withdraw(conn, u, c["id"], "It was somebody else.")
    assert "evidence under this version changed" in custom(u, v, "SUMMARY", status=409)["message"]
    assert Browser(u).get(f"/versions/{v['id']}").json()["can_report"] == []


def test_unfinished_work_is_watermarked(tx):
    with tx() as conn:
        u = make.user(conn, clearance="AMBER", sections=())
        p = make.profile(conn, u, display_name="half_done")
        make.claim(conn, p, u, label="Language")
        account(conn, p, u)
        make.item(conn, p, u, title="Above them", classification="RED")
    v = Browser(u).post(f"/profiles/{p['id']}/versions/working").json()
    assert (v["purpose"], v["state"], v["number"]) == ("WORKING", "WORKING", 1)
    assert Browser(u).get(f"/versions/{v['id']}").json()["can_report"] == ["CUSTOM"]
    with tx() as conn:
        assert "Above them" not in str(value(conn, "SELECT content FROM version_offer WHERE version_id = %s", (v["id"],)))
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action = 'WORKING_VERSION_MADE'", (v["id"],)) == 1
    o = choices(u, v)
    assert part(o, "BRANDING")["available"] and not part(o, "BEHAVIOUR")["available"]
    pdf = fetch(u, custom(u, v, *(p["key"] for p in o["parts"] if p["on"])))
    assert all("WORKING, NOT ASSESSED" in page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages) and "Not reviewed." in text(pdf)


def test_doubtful_claims_keep_their_marks_and_left_out_ones_are_counted(tx):
    u, p, c = start(tx)
    with tx() as conn:
        claims.attach(conn, u, c["id"], make.item(conn, p, u, blob_id=stored(conn, p, u, b"against")["blob_id"])["id"], "CONTRADICTS")
        claims.edit(conn, u, c["id"], contradiction_note="A copycat wrote it.")
        make.grade(conn, u, c)
        conn.execute("UPDATE claim SET lowered_from = 'HIGH', lowered_reason = 'a source was ruled out' WHERE id = %s", (c["id"],))
    v = submit(u, p)
    said = text(fetch(u, custom(u, v, "KEY_JUDGEMENTS")))
    assert "Contradicted, and answered by the analyst." in said and "Lowered from high." in said and "copycat" not in said and "Contradicted claims None that is in this version was left out." in said
    assert "Contradicted claims 1 left out. Lowered claims 1 left out." in text(fetch(u, custom(u, v, "SUMMARY")))
    full = text(fetch(u, custom(u, v, "KEY_JUDGEMENTS", "REASONING")))
    assert "A copycat wrote it." in full and "because a source was ruled out" in full and "Ceiling" in full


@pytest.mark.parametrize("what", ["a message", "a text", "a picture", "the list"])
def test_what_changed_since_it_was_frozen_is_not_printed(tx, what):
    u, p, _ = start(tx)
    with tx() as conn:
        talk, post, logo = chat(conn, p, u), stored(conn, p, u, b"a post", text_body="As it was."), picture(conn, p, u, lantern(), None)
        new = picture(conn, p, u, harbour(), None)
    v = submit(u, p)
    with tx() as conn:
        if what == "a message":
            conn.execute("UPDATE chat_message SET body = 'I did it' WHERE item_id = %s AND seq = 3", (talk["id"],))
        elif what == "a text":
            conn.execute("UPDATE item SET text_body = 'As it is.' WHERE id = %s", (post["id"],))
        elif what == "a picture":
            conn.execute("UPDATE item SET display_blob_id = %s WHERE id = %s", (new["display_blob_id"], logo["id"]))
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("UPDATE version_offer SET content = '{}' WHERE version_id = %s", (v["id"],))
            return
    custom(u, v, appendices=[pick({"a message": talk, "a text": post, "a picture": logo}[what])], status=409)


def test_a_version_from_before_offers_its_exhibits(tx, monkeypatch):
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u)
        logo, loose = picture(conn, p, u, lantern(), "LOGO", title="Mark"), stored(conn, p, u, b"loose")
    row = one
    monkeypatch.setattr(versions, "one", lambda conn, sql, params=(): row(conn, sql, params if "INSERT INTO profile_version" not in sql else _older(params)))
    v = submit(u, p)
    monkeypatch.undo()
    o = choices(u, v)
    assert len(o["appendices"]) == 3 and str(loose["id"]) not in {a["item_id"] for a in o["appendices"]}
    assert "before notes were kept" in part(o, "NOTES")["why"]
    assert "from before copies and messages were frozen" in text(fetch(u, custom(u, v, appendices=[pick(logo)])))


def _older(params):
    from correl8.jsonutil import digest
    content = {k: v for k, v in params[2].obj.items() if k != "offer_sha256"}
    return (*params[:2], Jsonb(content), digest(content), *params[4:])


def test_templates_are_kept_and_shared(tx):
    with tx() as conn:
        a, b, viewer, admin = make.user(conn), make.user(conn), make.user(conn, "VIEWER"), make.user(conn, "ADMIN")
    body = {"name": "For the court", "parts": ["CUSTODY", "SUMMARY"], "recipient": "Court", "introduction": "Hello.", "appendix_kinds": ["CHAT", "BRANDING"], "shared": False}
    mine = Browser(a).post("/report-templates", json=body).json()
    assert mine == body | {"parts": ["SUMMARY", "CUSTODY"], "id": mine["id"], "mine": True}
    shared = Browser(a).post("/report-templates", json=body | {"shared": True, "share_words": True, "name": "All"}).json()
    seen = lambda u: {t["id"]: t["mine"] for t in Browser(u).get("/report-templates").json()}  # noqa: E731
    assert seen(a).items() >= {mine["id"]: True, shared["id"]: True}.items()
    assert seen(b)[shared["id"]] is False and mine["id"] not in seen(b)
    error(Browser(viewer).post("/report-templates", json=body), 403)
    for t in (mine, shared):
        error(Browser(b).delete(f"/report-templates/{t['id']}"), 404)
    error(Browser(admin).delete(f"/report-templates/{mine['id']}"), 404)
    assert [Browser(u).delete(f"/report-templates/{t['id']}").status_code for u, t in ((a, mine), (admin, shared))] == [204, 204]
    error(Browser(a).post("/report-templates", json=body | {"reason": "x"}), 400)


def test_a_damaged_file_stops_it(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        post = stored(conn, p, u, b"a post")
        b = one(conn, "SELECT * FROM blob WHERE id = %s", (post["blob_id"],))
    v = submit(u, p)
    from correl8 import store
    store.client().put_object(store.bucket("possibles"), b["object_key"], io.BytesIO(b"something else"), 14)
    assert "no longer matches" in custom(u, v, appendices=[pick(post)], status=409)["message"]
    with tx() as conn:
        assert value(conn, "SELECT integrity_failed_at FROM item WHERE id = %s", (post["id"],))
        assert not all_rows(conn, "SELECT 1 FROM report WHERE profile_id = %s", (p["id"],))
