"""A report says what is doubtful about it: what came up since, what was left out, whose words they are, and who is not named."""
from __future__ import annotations

import io
import json
import shutil
import subprocess

import make
import psycopg
import pypdf
import pytest
from api import Browser, error
from PIL import Image
from test_branding import stored as picture
from test_custom_report import STANDARD, chat, choices, custom, pick
from test_gates_versions import account, hypotheses, ready, start, state, stored, submit
from test_outputs_hold import why
from test_reports_exports import behaviour, fetch, order, text

from correl8 import attribution, claims, custom_report, items, versions
from correl8 import behaviour as conduct
from correl8.db import Jsonb, all_rows, one, value
from correl8.sandbox import run


def superseded(tx, r) -> bool:
    with tx() as conn:
        return value(conn, "SELECT superseded_at IS NOT NULL FROM report WHERE id = %s", (r["id"],))


def working(u, p) -> dict:
    r = Browser(u).post(f"/profiles/{p['id']}/versions/working")
    assert r.status_code == 200, r.text
    return r.json()


# -- what came up since a version was frozen ----------------------------------------------------------------------

def test_an_answer_does_not_make_a_contradicted_claim_clean_again(tx):
    u, p, c = start(tx)
    v = submit(u, p)
    with tx() as conn:
        claims.attach(conn, u, c["id"], stored(conn, p, u, b"against")["id"], "CONTRADICTS")
        claims.edit(conn, u, c["id"], contradiction_note="A copycat wrote that one.")
    assert "contradicted" in custom(u, v, "KEY_JUDGEMENTS", status=409)["reasons"][0]
    order(u, v, status=409)
    assert Browser(u).get(f"/versions/{v['id']}").json()["can_report"] == []
    new = submit(u, p)
    assert "Contradicted, and answered" in text(fetch(u, custom(u, new, "KEY_JUDGEMENTS")))
    with tx() as conn:
        claims.edit(conn, u, c["id"], contradiction_note="Nobody can tell who wrote it.")
    custom(u, new, "KEY_JUDGEMENTS", status=409)


def test_a_working_copy_counts_what_its_author_may_not_open(tx):
    u, p, c = start(tx)
    with tx() as conn:
        low = make.user(conn, clearance="AMBER", sections=())
        red = make.item(conn, p, u)
        claims.attach(conn, u, c["id"], red["id"], "CONTRADICTS")
        claims.edit(conn, u, c["id"], contradiction_note="A copycat wrote that one.")
        conn.execute("UPDATE item SET classification = 'RED' WHERE id = %s", (red["id"],))
    v = working(low, p)
    assert why(tx, v) == [] and custom(low, v, "KEY_JUDGEMENTS")
    assert "against" not in Browser(low).get(f"/versions/{v['id']}").json()["claims"][0]
    with tx() as conn:
        claims.attach(conn, u, c["id"], make.item(conn, p, u)["id"], "CONTRADICTS")
        claims.edit(conn, u, c["id"], contradiction_note="A copycat wrote that one.")
    assert why(tx, v) != []


@pytest.fixture
def explained(tx):
    """A profile with a leading explanation, a version and a report of it, and what the other tests change."""
    u, p, _ = start(tx)
    with tx() as conn:
        h = one(conn, "SELECT * FROM hypothesis WHERE profile_id = %s ORDER BY statement LIMIT 1", (p["id"],))
        sealed = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],))
        attribution.change(conn, u, h["id"], status="LEADING", reason="Fits best.")
        attribution.weigh(conn, u, h["id"], sealed["id"], "CONSISTENT")
    v = submit(u, p)
    return u, p, h, sealed, v, custom(u, v, "ATTRIBUTION")


@pytest.mark.parametrize("how", ["rejected", "reworded", "removed", "weighed", "against", "another leads"])
def test_an_explanation_that_fell_is_not_printed_as_it_stood(tx, explained, how):
    u, p, h, sealed, v, r = explained
    with tx() as conn:
        if how == "rejected":
            attribution.change(conn, u, h["id"], status="REJECTED", reason="Disproved by the host's logs.")
        elif how == "reworded":
            attribution.change(conn, u, h["id"], statement="Three people run both accounts.")
        elif how == "removed":
            attribution.remove(conn, u, h["id"])
        elif how == "another leads":
            other = value(conn, "SELECT id FROM hypothesis WHERE profile_id = %s AND id <> %s", (p["id"], h["id"]))
            attribution.change(conn, u, other, status="LEADING")
        else:
            at = sealed["id"] if how == "weighed" else value(conn, "SELECT id FROM item WHERE profile_id = %s AND state = 'LINKED'", (p["id"],))
            attribution.weigh(conn, u, h["id"], at, None if how == "weighed" else "INCONSISTENT")
    assert superseded(tx, r) and state(tx, p) == "REOPENED"
    assert why(tx, v) == ["The explanations considered were changed, rejected, removed or contradicted since."]
    custom(u, v, "ATTRIBUTION", status=409)
    order(u, v, status=409)


def test_more_that_fits_an_explanation_changes_nothing(tx, explained):
    u, p, h, _, v, r = explained
    with tx() as conn:
        item = value(conn, "SELECT id FROM item WHERE profile_id = %s AND state = 'LINKED'", (p["id"],))
        attribution.weigh(conn, u, h["id"], item, "CONSISTENT")
        attribution.weigh(conn, u, h["id"], item, None)
        hypotheses(conn, p, u, "Somebody bought the account.")
    assert why(tx, v) == [] and not superseded(tx, r)


def _taken_back(conn, u, p):
    gone = one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'RULED_OUT'", (p["id"],))
    items.set_state(conn, u, gone["id"], "LINKED", relevance="MODERATE", reason="It was theirs after all.")


SINCE = {
    "summary": ("about the subject", "UPDATE profile SET summary = 'Sells nothing.' WHERE id = %(p)s"),
    "name": ("about the subject", "UPDATE profile SET display_name = 'somebody_else' WHERE id = %(p)s"),
    "role": ("about the subject", "UPDATE profile SET roles = '{}' WHERE id = %(p)s"),
    "control": ("weaker control", "UPDATE account SET control = 'CLAIMED' WHERE profile_id = %(p)s"),
    "ruled out": ("taken back", _taken_back),
    "speaker": ("typing result", "UPDATE chat_speaker SET incidental = true WHERE profile_id = %(p)s"),
}


@pytest.mark.parametrize("what", SINCE)
def test_what_a_version_says_besides_its_claims_is_held_against_the_page(tx, what):
    says, change = SINCE[what]
    with tx() as conn:
        u = make.user(conn)
        p, _ = ready(conn, u, roles=["Broker"], summary="Sells access.")
        make.item(conn, p, u, "RULED_OUT", title="A copycat's post")
        talk = chat(conn, p, u, incidental=())
        conn.execute("UPDATE chat_speaker SET profile_id = %s WHERE item_id = %s AND speaker = 'vexmarrow'", (p["id"], talk["id"]))
        conn.execute("""INSERT INTO style_fingerprint (profile_id, method, language, words, messages, sufficiency, inputs, inputs_sha256, features,
                                                       habits, rhythm, created_by)
                        VALUES (%s, 'm1', 'en', 6000, 90, 'SUFFICIENT', %s, 'x', '{}', '[]', '{}', %s)""",
                     (p["id"], Jsonb([{"item_id": str(talk["id"]), "account": "u:999999999999101"}]), u.id))
    v = submit(u, p)
    assert why(tx, v) == []
    with tx() as conn:
        conn.execute("UPDATE profile SET last_seen = '2026-12-01', roles = roles || ARRAY['Seller'] WHERE id = %s", (p["id"],))
    assert why(tx, v) == [], "more is not otherwise"
    with tx() as conn:
        change(conn, u, p) if callable(change) else conn.execute(change, {"p": p["id"]})
    (said,) = why(tx, v)
    assert says in said
    custom(u, v, "SUMMARY", status=409)


def test_the_cover_says_when_a_newer_version_exists(tx):
    u, p, _ = start(tx)
    first = submit(u, p)
    assert "is newer" not in text(fetch(u, custom(u, first, "SUMMARY")))
    working(u, p)
    assert "is newer" not in text(fetch(u, custom(u, first, "SUMMARY"))), "unfinished work replaces nothing"
    last = submit(u, p)
    for r in (custom(u, first, "SUMMARY"), order(u, first), order(u, first, "ONE_PAGE")):
        assert f"Version {last['number']} is newer." in text(fetch(u, r))
    assert "is newer" not in text(fetch(u, order(u, last)))


# -- restricted sections, and what was left out --------------------------------------------------------------------

INFORMANT = "An informant close to them asked us not to record it."


def test_why_a_restricted_section_was_not_assessed_stays_in_it(tx):
    with tx() as conn:
        u, low = make.user(conn), make.user(conn, sections=())
        p, _ = ready(conn, u)
        for s in ("BEHAVIOUR", "IDEOLOGY"):
            conduct.assess(conn, u, p["id"], s, assessed=False, reason=INFORMANT)
    v = submit(u, p)
    for who, r in ((low, custom(low, v, *STANDARD)), (u, order(u, v)), (u, order(u, v, "ONE_PAGE"))):
        said = text(fetch(who, r))
        assert "informant" not in said and "not assessed" in said.lower()
        assert text(fetch(low, r)) == said
    assert "Nobody has looked at this yet." in text(fetch(u, order(u, v))), "the open sections keep their reason"
    assert "informant" not in text(fetch(u, Browser(u).post(f"/profiles/{p['id']}/reports/working").json()))


def _member(conn, u, p, name="Crew Nine", **more):
    other = make.profile(conn, u, name, kind="GROUP")
    c = make.claim(conn, p, u, one(conn, "SELECT * FROM item WHERE profile_id = %s AND state = 'SEALED'", (p["id"],)), section="GROUPS", label="Tie")
    make.grade(conn, u, c)
    conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, claim_id, created_by)
                    VALUES (%s, 'x', %s, 'y', 'MEMBER_OF', 1, %s, %s)""", (p["id"], other["id"], c["id"], u.id))
    return other, c


def test_a_section_left_out_is_not_called_unassessed(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        _member(conn, u, p)
    v = submit(u, p)
    short, full = (text(fetch(u, custom(u, v, *parts))) for parts in (("KEY_JUDGEMENTS", "GAPS"), STANDARD))
    assert "Groups and associates is recorded and was left out" in short or "Groups is recorded and was left out" in short, short
    assert "Groups: not assessed" not in short and "Crew Nine" not in short
    assert "Crew Nine" in full and "Groups: not assessed" not in full and "was left out of this report" not in full
    assert "Typing signature: not assessed, because: Nobody has looked at this yet." in short


def test_a_disputed_tie_on_the_other_page_is_marked_and_counted(tx):
    u, crew, _ = start(tx, kind="GROUP", display_name="Crew E")
    with tx() as conn:
        member = make.profile(conn, u, "member_two")
        c = make.claim(conn, member, u, make.item(conn, member, u), section="GROUPS", label="Tie")
        conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, claim_id, created_by)
                        VALUES (%s, 'x', %s, 'y', 'MEMBER_OF', 1, %s, %s)""", (member["id"], crew["id"], c["id"], u.id))
        claims.attach(conn, u, c["id"], make.item(conn, member, u)["id"], "CONTRADICTS")
        make.grade(conn, u, c, "LOW")
        conn.execute("UPDATE claim SET lowered_from = 'HIGH', lowered_reason = 'a source was ruled out' WHERE id = %s", (c["id"],))
    v = submit(u, crew)
    for r in (custom(u, v, *STANDARD), order(u, v)):
        said = text(fetch(u, r))
        assert "member_two" in said and "Lowered from high." in said and "Contradicted, and nobody has said how that was dealt with." in said
    without = text(fetch(u, custom(u, v, "KEY_JUDGEMENTS")))
    assert "Contradicted claims 1 left out." in without and "Lowered claims 1 left out." in without
    with tx() as conn:
        claims.attach(conn, u, c["id"], make.item(conn, member, u)["id"], "CONTRADICTS")
        claims.edit(conn, u, c["id"], contradiction_note="Two copycats.")
    assert "ties" in " ".join(why(tx, v))


def test_a_version_from_before_the_marks_still_prints_and_says_so(tx, monkeypatch):
    u, crew, _ = start(tx, kind="GROUP", display_name="Crew E")
    with tx() as conn:
        member = make.profile(conn, u, "member_two")
        c = make.claim(conn, member, u, make.item(conn, member, u), section="GROUPS", label="Tie")
        make.grade(conn, u, c)
        conn.execute("""INSERT INTO relationship (source_id, source_name, target_id, target_name, type, sign, claim_id, created_by)
                        VALUES (%s, 'x', %s, 'y', 'MEMBER_OF', 1, %s, %s)""", (member["id"], crew["id"], c["id"], u.id))
        talk = chat(conn, crew, u)
    whole, offered = versions.snapshot, versions._offer

    def older(*a, **k):
        content = whole(*a, **k)
        for x in content["claims"] + content["relationships"]:
            for key in ("against", *(("has_open_contradiction", "contradiction_note", "lowered_from") if "other" in x else ())):
                x.pop(key)
        return content

    def offer(*a):
        out = offered(*a)
        for i in out["items"]:
            for key in ("notes", "unsure"):
                i["chat"] and i["chat"].pop(key)
        return out
    monkeypatch.setattr(versions, "snapshot", older)
    monkeypatch.setattr(versions, "_offer", offer)
    v = submit(u, crew)
    monkeypatch.undo()
    with tx() as conn:
        conn.execute("UPDATE item SET derived = %s WHERE id = %s", (Jsonb({"chat": {"kind": "log", "notes": ["Times carry no zone and were read as UTC."]}}), talk["id"]))
    for r in (order(u, v), custom(u, v, *STANDARD, appendices=[pick(talk)])):
        assert "Whether anything contradicts it was not kept with this version." in text(fetch(u, r))
    assert "Times carry no zone" in text(fetch(u, r))
    with tx() as conn:
        claims.attach(conn, u, c["id"], make.item(conn, member, u)["id"], "CONTRADICTS")
        claims.edit(conn, u, c["id"], contradiction_note="A copycat.")
    assert "ties" in " ".join(why(tx, v))


def test_a_working_copy_says_that_it_may_not_hold_everything(tx):
    u, p, c = start(tx)
    with tx() as conn:
        low = make.user(conn, clearance="AMBER", sections=())
        red = make.claim(conn, p, u, label="Told in confidence", classification="RED")
        claims.attach(conn, u, red["id"], make.item(conn, p, u, classification="RED")["id"], "CONTRADICTS")
        conn.execute("UPDATE claim SET lowered_from = 'HIGH' WHERE id = %s", (c["id"],))
    said = text(fetch(low, custom(low, working(low, p), "SUMMARY")))
    assert "It holds only what its author may open" in said and "None that is in this version was left out." in said and "Lowered claims 1 left out." in said
    assert "It holds only what its author may open" in text(fetch(low, Browser(low).post(f"/profiles/{p['id']}/reports/working").json()))


def test_doubt_inside_a_restricted_section_is_not_counted_and_it_says_so(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        low = make.user(conn, sections=())
        behaviour(conn, p, u)
        conn.execute("UPDATE claim SET lowered_from = 'HIGH', contradiction_note = 'Somebody else typed.' WHERE profile_id = %s AND section = 'BEHAVIOUR'", (p["id"],))
    said = text(fetch(low, custom(low, submit(u, p), *STANDARD)))
    assert said.count("None that is in this version was left out.") == 2 and "Doubtful claims in a restricted section are not counted here." in said


def test_an_explanation_that_names_a_person_is_neither_shown_nor_denied(tx):
    with tx() as conn:
        u, low = make.user(conn), make.user(conn, sections=())
        p, _ = ready(conn, u)
        none, _ = ready(conn, u)
        conn.execute("UPDATE hypothesis SET names_person = true WHERE profile_id = %s", (p["id"],))
        conn.execute("DELETE FROM hypothesis_item WHERE hypothesis_id IN (SELECT id FROM hypothesis WHERE profile_id = %s)", (none["id"],))
        conn.execute("DELETE FROM hypothesis WHERE profile_id = %s", (none["id"],))
    said = [text(fetch(low, custom(low, submit(u, x), "ATTRIBUTION"))) for x in (p, none)]
    assert all("No explanation is printed here." in s and "No competing explanation is recorded" not in s for s in said)


# -- chats -----------------------------------------------------------------------------------------------------------

def _export(*messages) -> bytes:
    return json.dumps({"name": "Crew", "type": "private_group", "id": 1, "messages": [
        {"id": n, "type": "message", "date_unixtime": str(1791226920 + 60 * n), **m} for n, m in enumerate(messages, 1)]}).encode()


def _read(conn, p, u, data: bytes, title="Crew chat") -> dict:
    """An item read from a file as the reader reads it, and stored as it is stored."""
    i = stored(conn, p, u, data, kind="CHAT", provenance_class="OPEN_GROUP", title=title)
    import tempfile
    with tempfile.NamedTemporaryFile() as f:
        f.write(data)
        f.flush()
        with run("chat", f.name) as (result, _):
            pass
    items._keep_chat(conn, i["id"], result["messages"])
    conn.execute("UPDATE item SET derived = %s WHERE id = %s", (Jsonb({"chat": {"kind": result["kind"], "notes": result["notes"]}}), i["id"]))
    return i


def test_forwarded_words_are_not_the_senders(tx):
    u, p, _ = start(tx)
    me = {"from": "vexmarrow", "from_id": "user999999999999101"}
    with tx() as conn:
        talk = _read(conn, p, u, _export(
            me | {"text": "I hit the hospital last night", "forwarded_from": "other_crew"}, me | {"photo": "photos/1.jpg", "text": ""},
            me | {"text": "look", "photo": "photos/2.jpg"}, me | {"text": "gone too", "forwarded_from": None},
            me | {"text": "she said so", "forwarded_from": "Ann  B"}, {"from": "Ann B", "from_id": "user999999999999202", "text": "hello"}))
        conn.execute("UPDATE chat_speaker SET incidental = true WHERE item_id = %s AND speaker = 'Ann B'", (talk["id"],))
        assert [r["forwarded_from"] for r in all_rows(conn, "SELECT forwarded_from FROM chat_message WHERE item_id = %s ORDER BY seq", (talk["id"],))] == [
            "other_crew", None, "(unknown)", "Ann  B", None]
        old = chat(conn, p, u, title="Read before", incidental=())
        conn.execute("UPDATE chat_message SET clean = '' WHERE item_id = %s AND seq = 3", (old["id"],))
    v = submit(u, p)
    said = text(fetch(u, custom(u, v, appendices=[pick(talk)])))
    assert "UTC, forwarded from other_crew I hit the hospital last night" in said and "forwarded from (unknown) gone too" in said
    assert f"forwarded from {_masks(u, v)['Ann B']} she said so" in said and "Ann" not in said
    assert "1 entry without words was left out" in said and "1 message has a picture or a file beside the words." in said
    assert "forwarded from Ann B she said so" in " ".join(text(fetch(u, custom(u, v, appendices=[pick(talk, show_incidental=True)], reason="A witness."))).split())
    said = text(fetch(u, custom(u, v, appendices=[pick(old)])))
    assert said.count("not certainly their own words") == 1 and "not certainly their own words see hxxps" in said
    with tx() as conn:
        conn.execute("UPDATE chat_message SET clean = body WHERE item_id = %s", (old["id"],))
        conn.execute("UPDATE chat_message SET forwarded_from = NULL WHERE item_id = %s", (talk["id"],))
    for i in (old, talk):
        custom(u, v, appendices=[pick(i)], status=409)


def test_a_guess_about_dates_and_zones_is_printed_with_them(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        log = _read(conn, p, u, b"[03/04/2026 10:00] a: x\n[05/04/2026 10:00] b: y\n[06/04/2026 10:00] b: \n")
    said = text(fetch(u, custom(u, submit(u, p), appendices=[pick(log)])))
    for words in ("They were read as day first.", "Times carry no zone and were read as UTC.", "1 entry without words"):
        assert said.index(words) < said.index("3 Apr 2026, 10:00 UTC")


def test_a_chat_without_forwards_hashes_as_it_always_did(tx):
    """Versions from before forwards were kept hold that hash."""
    with tx() as conn:
        u = make.user(conn)
        talk = chat(conn, make.profile(conn, u), u)
        was = value(conn, """SELECT sha256(string_agg(sha256(convert_to(jsonb_build_array(seq, speaker_key, speaker,
                                to_char(sent_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US'), body, reply_to)::text, 'UTF8')), ''::bytea ORDER BY seq))
                               FROM chat_message WHERE item_id = %s""", (talk["id"],))
        assert bytes(versions.chat_hash(conn, talk["id"])["digest"]) == bytes(was)


# -- names that are withheld -----------------------------------------------------------------------------------------

LOT = [("Quiet Ann", "ann", "first words")] + [("Loud Bob", "bob", f"buying lot {n}") for n in range(4)] + [("vexmarrow", "vex", "sold")]


def _masks(u, v) -> dict:
    return {s["name"]: s["mask"] for a in choices(u, v)["appendices"] if a["chat"] for s in a["chat"]["speakers"]}


def test_the_builder_and_the_report_give_one_number(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        talk = chat(conn, p, u, LOT, ("Quiet Ann", "Loud Bob"))
        other = chat(conn, p, u, [("Loud Bob", "bob", "hi"), ("Carl", "carl", "hi")], (), "Second")
    v = submit(u, p)
    masks = _masks(u, v)
    assert masks["vexmarrow"] is None is masks["Carl"] and len({masks["Quiet Ann"], masks["Loud Bob"]}) == 2
    said = text(fetch(u, custom(u, v, appendices=[pick(talk, from_seq=0, to_seq=2), pick(other)])))
    for name, words in (("Quiet Ann", "first words"), ("Loud Bob", "buying lot 0")):
        assert said.index(masks[name] + " 5 Oct") < said.index(words)
    assert f"{masks['Quiet Ann']} 5 Oct 2026, 19:00 UTC first words" in said and f"{masks['Loud Bob']} 5 Oct 2026, 19:01 UTC buying lot 0" in said
    with tx() as conn:          # somebody marked later, and a chat that falls, move nobody's number
        conn.execute("UPDATE chat_speaker SET incidental = true WHERE speaker IN ('vexmarrow', 'Carl')")
        conn.execute("UPDATE item SET state = 'POSSIBLE', relevance = NULL WHERE id = %s", (other["id"],))
    now = _masks(u, v)
    assert {k: now[k] for k in ("Quiet Ann", "Loud Bob")} == {k: masks[k] for k in ("Quiet Ann", "Loud Bob")} and now["vexmarrow"] and len(set(now.values())) == 3


@pytest.mark.parametrize("title", ["DM with Ann B", "dm_with_ANN_B.json", "ann.b-export", "DM with \uff21nn\u3000B"])
def test_a_title_does_not_name_who_is_withheld(tx, title):
    u, p, _ = start(tx)
    talk = [("vexmarrow", "vex", "hello"), ("Ann B", "ann", "hi"), ("Ann\u200b B", "ann2", "me again"), ("An\u3164n\ufffd B", "ann3", "and again"),
            ("\uff21nn B", "ann4", "wide"), ("Annabel", "bel", "other")]
    with tx() as conn:
        i = chat(conn, p, u, talk, ("Ann B",), title)
        logo = picture(conn, p, u, _plain_picture(), "LOGO", title="Sent by Ann B, for Annabel")
    v = submit(u, p)
    said = text(fetch(u, custom(u, v, "BRANDING", appendices=[pick(i), pick(logo)])))
    n = _masks(u, v)["Ann B"]
    low = said.lower()
    assert "ann b" not in low and "ann_b" not in low and "ann.b" not in low and "[U+" not in said.split("Evidence register", 2)[-1]
    assert low.count(n.lower()) >= 4 and f"Sent by {n}, for Annabel" in said and "Annabel (1)" in said
    assert "other forms of a name in a title" in said
    shown = text(fetch(u, custom(u, v, appendices=[pick(i, show_incidental=True)], reason="She is a witness.")))
    assert "Names were withheld" not in shown and n not in shown


def test_a_name_that_looks_like_a_number_is_told_apart(tx):
    u, p, _ = start(tx)
    with tx() as conn:
        i = chat(conn, p, u, [("Speaker 1", "one", "I am the actor"), ("Ann B", "ann", "hi")], ("Ann B",))
    said = text(fetch(u, custom(u, submit(u, p), appendices=[pick(i)])))
    assert "Speaker 1 (name as given) (1), Speaker 1 (1)" in said


@pytest.mark.parametrize("name, title, out", [
    ("x", "Lot x and axe", "Lot Speaker 9 and axe"), ("王芳", "与王芳的对话", "与Speaker 9的对话"), ("@ann_b", "ann-b and ANN B", "Speaker 9 and Speaker 9"),
    ("...", "a...b", "a...b"), ("straße", "STRASSE 5", "Speaker 9 5")])
def test_names_in_titles(name, title, out):
    assert custom_report._without_names(title, {custom_report._fold(name): "Speaker 9"}) == out


# -- the watermark ---------------------------------------------------------------------------------------------------

def _plain_picture(colour="#a01030"):
    return Image.new("RGB", (900, 800), colour)


@pytest.mark.parametrize("colour", ["#000000", "#808080", "#ffffff"])
def test_a_picture_does_not_hide_the_watermark(tx, tmp_path, colour):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        account(conn, p, u)
        big = picture(conn, p, u, _plain_picture(colour), None, title="Screen")
    pdf = fetch(u, custom(u, working(u, p), "SUMMARY", appendices=[pick(big)]))
    pages = pypdf.PdfReader(io.BytesIO(pdf)).pages
    assert all("WORKING, NOT ASSESSED" in x.extract_text().split("\n")[:3] or x.extract_text().count("WORKING, NOT ASSESSED") >= 3 for x in pages)
    if not shutil.which("pdftoppm"):
        pytest.skip("pdftoppm is not here to draw the page")
    (tmp_path / "r.pdf").write_bytes(pdf)
    subprocess.run(["pdftoppm", "-r", "60", "-png", "-f", str(len(pages)), str(tmp_path / "r.pdf"), str(tmp_path / "p")], check=True)
    (drawn,) = tmp_path.glob("p*.png")
    with Image.open(drawn) as im:
        mm = im.width / 210
        inside = im.convert("L").crop((int(40 * mm), int(105 * mm), int(170 * mm), int(200 * mm)))
    low, high = inside.getextrema()
    assert high - low > 25, "something is drawn across the picture"


# -- templates -------------------------------------------------------------------------------------------------------

def test_words_are_shared_only_when_they_are_meant_to_be(tx):
    with tx() as conn:
        a, viewer = make.user(conn), make.user(conn, "VIEWER", clearance="CLEAR", sections=())
    body = {"name": "Brief", "parts": ["SUMMARY"], "recipient": "DI Holm, source LANTERN", "introduction": "On profile X.", "appendix_kinds": [], "shared": True}
    e = error(Browser(a).post("/report-templates", json=body), 400)
    assert "recipient and the introduction" in e["message"]
    bare = Browser(a).post("/report-templates", json=body | {"recipient": " ", "introduction": ""})
    meant = Browser(a).post("/report-templates", json=body | {"share_words": True})
    mine = Browser(a).post("/report-templates", json=body | {"shared": False})
    assert [r.status_code for r in (bare, meant, mine)] == [200] * 3
    seen = {t["id"]: t["recipient"] for t in Browser(viewer).get("/report-templates").json()}
    assert seen[bare.json()["id"]] == "" and seen[meant.json()["id"]] == "DI Holm, source LANTERN" and mine.json()["id"] not in seen
    with pytest.raises(psycopg.errors.CheckViolation), tx() as conn:
        conn.execute("INSERT INTO report_template (owner_id, name, parts, recipient, shared) VALUES (%s, 'x', '{}', 'Holm', true)", (a.id,))


def test_a_template_shared_before_it_was_asked_keeps_its_words_to_its_author(scratch, connect):
    app, owner = scratch
    with connect(app) as conn:
        a, b = make.user(conn), make.user(conn)
        conn.commit()
    with connect(owner) as conn:
        conn.execute("ALTER TABLE report_template DROP CONSTRAINT shared_words_are_meant_to_be")
        conn.execute("INSERT INTO report_template (owner_id, name, parts, recipient, introduction, shared) VALUES (%s, 'x', '{}', 'Holm', 'On X.', true)", (a.id,))
    with connect(app) as conn:
        assert [(t["recipient"], t["introduction"]) for who in (a, b) for t in custom_report.templates(conn, who)] == [("Holm", "On X."), ("", "")]
