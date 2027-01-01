"""What rests on an item follows what is known of it: when it moves, when it is read as something else, and when it turns out to be
one page with another."""
from __future__ import annotations

import datetime as dt
import json
import random
import re
import uuid
from importlib.resources import files

import make
import pytest
from api import Browser, error
from test_ease import good, holds, key, paste
from test_evidence import desk, judge, read, run_jobs, sent  # noqa: F401
from test_gates_versions import ready
from test_sandbox import archive, picture

from correl8 import claims, gates, imports, items, ledger, profiles, style
from correl8.db import Jsonb, all_rows, one, value

WORDS = ("the a and of to in on with for from you we they it is was are be not but if so because about when deal access price network "
         "shell payment escrow vendor buyer seller market forum message contact account server").split()


def prose(seed: int = 1, lines: int = 120) -> str:
    r = random.Random(seed)
    return "\n\n".join(" ".join(r.choice(WORDS) for _ in range(15)).capitalize() + "." for _ in range(lines))


def move(b, i, to, status: int = 200):
    return good(b.post(f"/items/{i['id']}/move", json={"profile_id": str(to["id"]), "reason": "Another actor."}), status)


def dump(b, p, files=None, **more):
    """A dump that has been read, and its matches."""
    card = sent(b, p, archive(files or {"a.txt": "bit_forge was here\n"}), "DUMP", "d.zip", **more)
    run_jobs()
    return card, matches(b, p)


def matches(b, p) -> list[dict]:
    return good(b.get("/items", params={"profile_id": str(p["id"]), "kind": "DUMP_MATCH", "state": "POSSIBLE"}))["rows"]


def set_to(tx, i, **columns):
    with tx() as conn:
        conn.execute(f"UPDATE item SET {', '.join(f'{k} = %({k})s' for k in columns)} WHERE id = %(id)s", columns | {"id": i["id"]})


def column(tx, i, name):
    with tx() as conn:
        return value(conn, f"SELECT {name} FROM item WHERE id = %s", (i["id"],))


def soon(days: int = 1) -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(days=days)


# -- how somebody writes --------------------------------------------------------------------------------------

def compared(conn, u, p, other, *read_):
    """A comparison that read these (item, account) of `p`."""
    return one(conn, """INSERT INTO style_comparison (profile_id, other_id, language, words, other_words, background, score, band, reasons, inputs,
                                                      sides, created_by)
                        VALUES (%s, %s, 'en', 5000, 5000, 9, 0.9, 'CONSISTENT', '[]', %s, %s, %s) RETURNING *""",
               (p["id"], other["id"], Jsonb([str(i["id"]) for i, _ in read_]),
                Jsonb([{"who": str(p["id"]), "item_id": str(i["id"]), "account": account} for i, account in read_]), u.id))


def test_what_another_actor_wrote_describes_nobody_else(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q, far = make.profile(conn, u, "lathe"), make.profile(conn, u, "fernlock")
    i = paste(b, p, prose(), written_by_subject=True)
    good(judge(b, i))
    shown = lambda x: (lambda r: (len(r["fingerprints"]), len(r["comparisons"])))(good(b.get(f"/profiles/{x['id']}/style")))  # noqa: E731
    assert len(good(b.post(f"/profiles/{p['id']}/style/fingerprint"))["fingerprints"]) == 1
    with tx() as conn:
        made = [compared(conn, u, p, other, (i, "")) for other in (q, far)]
    assert shown(p) == (1, 2)
    with tx() as conn:
        assert gates._profiles(conn, [p["id"]], True)[p["id"]]["typing_signature"]
    move(b, i, q)
    good(judge(b, i))
    good(b.patch(f"/items/{i['id']}", json={"written_by_subject": True}))
    assert shown(p) == (0, 0) and shown(q) == (0, 0) and shown(far) == (0, 0)
    with tx() as conn:
        assert style.frozen(conn, u, p["id"]) == {"fingerprints": [], "comparisons": []}
        assert not gates._profiles(conn, [p["id"]], True)[p["id"]]["typing_signature"], "the gate asks for it again"
    for c in made:
        error(b.post(f"/style/comparisons/{c['id']}/save"), 404)


def test_a_mark_taken_back_ends_the_comparison_saved_from_it(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u)
    i = paste(b, p, prose(2), written_by_subject=True)
    good(judge(b, i))
    with tx() as conn:
        c = compared(conn, u, p, q, (i, ""))
    saved = good(b.post(f"/style/comparisons/{c['id']}/save"))
    good(b.patch(f"/items/{i['id']}", json={"title": "Another name", "written_by_subject": True}))
    assert read(b, saved["id"])["state"] == "LINKED"
    good(b.patch(f"/items/{i['id']}", json={"written_by_subject": False}))
    assert read(b, saved["id"])["state"] == "RULED_OUT"


def test_a_split_parts_a_signature_from_words_that_left(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u)
    i, kept = paste(b, p, prose(3), written_by_subject=True), paste(b, p, prose(4), written_by_subject=True)
    for x in (i, kept):
        good(judge(b, x))
    good(b.post(f"/profiles/{p['id']}/style/fingerprint"))
    with tx() as conn:
        gone, stays = compared(conn, u, p, q, (i, "")), compared(conn, u, p, q, (kept, ""))
    gone, stays = (good(b.post(f"/style/comparisons/{c['id']}/save")) for c in (gone, stays))
    with tx() as conn:
        profiles.split(conn, u, p["id"], display_name="lathe", subject_basis="Writes the other half.", item_ids=[uuid.UUID(i["id"])])
    assert good(b.get(f"/profiles/{p['id']}/style"))["fingerprints"] == []
    assert (read(b, gone["id"])["state"], read(b, stays["id"])["state"]) == ("RULED_OUT", "LINKED")


def test_a_signature_survives_a_merge_and_a_speaker_named_as_somebody_else_does_not(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q, far = make.profile(conn, u), make.profile(conn, u)
        chat = make.item(conn, far, u, kind="CHAT", provenance_class="OPEN_GROUP")
        for speaker in ("one", "two"):
            conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, profile_id, message_count) VALUES (%s, %s, %s, %s, 9)",
                         (chat["id"], speaker, speaker, p["id"]))
        both, second = compared(conn, u, p, far, (chat, "one"), (chat, "two")), compared(conn, u, p, far, (chat, "two"))

    def shown():
        with tx() as conn:
            return [bool(style._comparisons(conn, u, [c], far["id"])) for c in (both, second)]
    assert shown() == [True, True]
    with tx() as conn:
        profiles.merge(conn, u, q["id"], p["id"], "One person.")
    assert shown() == [True, True]
    good(b.put(f"/items/{chat['id']}/speakers", json={"key": "one", "profile_id": None, "incidental": False}))
    assert shown() == [False, True]


def test_a_comparison_from_before_learns_its_sides_from_the_ledger(scratch, connect):
    sql = (files("correl8") / "migrations" / "0020_intake.sql").read_text(encoding="utf-8")
    fill = re.search(r"UPDATE style_comparison.*?;", sql, re.S)[0]
    with connect(scratch[1]) as conn:
        u = make.user(conn)
        p, q = make.profile(conn, u), make.profile(conn, u)
        mine, theirs = (make.item(conn, x, u, written_by_subject=True) for x in (p, q))
        c = compared(conn, u, p, q, (mine, ""), (theirs, ""))
        for page, item in ((p, mine), (q, theirs)):
            ledger.record(conn, u, "STYLE_COMPARED", "style_comparison", c["id"], page["id"], items=[str(item["id"])])
        conn.execute("UPDATE style_comparison SET sides = '[]'")
        again = lambda: one(conn, "SELECT * FROM style_comparison")  # noqa: E731
        assert style._comparisons(conn, u, [again()], p["id"]) == [], "nobody knows whose words it read"
        conn.execute(fill)
        assert {(s["who"], s["item_id"], s["account"]) for s in again()["sides"]} == {(str(x["id"]), str(i["id"]), None) for x, i in ((p, mine), (q, theirs))}
        assert len(style._comparisons(conn, u, [again()], p["id"])) == 1
        conn.execute("UPDATE item SET profile_id = %s WHERE id = %s", (q["id"], mine["id"]))
        assert style._comparisons(conn, u, [again()], p["id"]) == []


# -- a tie with a closed end ------------------------------------------------------------------------------------

def test_joining_a_name_to_a_closed_profile_says_nothing_of_it(tx):
    with tx() as conn:
        own, u = make.user(conn, clearance="AMBER"), make.user(conn)
        p, _ = ready(conn, own, kind="GROUP", display_name="Night crew")
        secret = make.profile(conn, u, "undercover file", visibility="RESTRICTED")
        source = value(conn, "SELECT id FROM item WHERE profile_id = %s AND state = 'LINKED'", (p["id"],))
    a, b = Browser(own), Browser(u)
    r = good(a.post(f"/profiles/{p['id']}/relationships", json={"type": "MEMBER_OF", "direction": "IN", "role": "seller", "other_name": "brackwell",
                                                               "item_ids": [str(source)]}))
    with tx() as conn:
        make.grade(conn, own, r["claim"], "LOW")
        conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp(), accounts_reviewed_by = %s WHERE id = %s", (own.id, p["id"]))
    good(a.post(f"/profiles/{p['id']}/versions", json={"purpose": "ACTOR"}))
    with tx() as conn:
        last = value(conn, "SELECT max(seq) FROM ledger")
    good(b.patch(f"/relationships/{r['id']}", json={"other_id": str(secret["id"])}))

    after = lambda who: [x for x in good(who.get(f"/profiles/{p['id']}/history?limit=200"))["rows"] if x["seq"] > last]  # noqa: E731
    assert not {x["action"] for x in after(a)} & {"CLAIM_CHANGED", "RELATIONSHIP_CHANGED"}
    assert {x["action"] for x in after(b)} >= {"CLAIM_CHANGED", "RELATIONSHIP_CHANGED"}
    for text in (json.dumps(after(a)), a.get("/alerts").text):
        assert "joined" not in text and "profile of their own" not in text and "brackwell" not in text
    with tx() as conn:
        said = value(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'CLAIM_CHANGED'", (r["claim"]["id"],))
        assert "brackwell" not in str(said), "a ledger row is never emptied"
        admin = make.user(conn, "ADMIN", clearance="AMBER")
    assert "brackwell (seller)" not in Browser(admin).get("/ledger", params={"profile_id": str(p["id"])}).text


def test_an_old_row_that_names_a_joined_tie_is_hidden_as_well(tx, desk):  # noqa: F811
    b, u, _ = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        crew, secret = make.profile(conn, u, "Night crew", kind="GROUP"), make.profile(conn, u, visibility="RESTRICTED")
    a = Browser(low)
    r = good(b.post(f"/profiles/{crew['id']}/relationships", json={"type": "MEMBER_OF", "direction": "IN", "other_name": "brackwell"}))
    good(b.patch(f"/relationships/{r['id']}", json={"role": "seller"}))
    history = lambda who: who.get(f"/profiles/{crew['id']}/history").text  # noqa: E731
    assert "brackwell (seller)" in history(a)
    good(b.patch(f"/relationships/{r['id']}", json={"other_id": str(secret["id"])}))
    assert "brackwell" not in history(a) and "brackwell (seller)" in history(b)


# -- an identifier read from it ---------------------------------------------------------------------------------

def test_a_moved_item_takes_its_identifiers_and_the_grade_they_held(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u, "lathe", visibility="RESTRICTED")
        low = make.user(conn, clearance="AMBER")
    low = Browser(low)
    tox, other = key(), key()
    i = paste(b, p, f"Tox: {tox}")
    good(judge(b, i))
    good(b.post(f"/profiles/{p['id']}/accounts", json={"type": "TOX_PK", "value": tox, "item_id": i["id"]}))
    with tx() as conn:
        for s in ("One person runs both.", "Two people share."):
            conn.execute("INSERT INTO hypothesis (profile_id, statement, created_by) VALUES (%s, %s, %s)", (p["id"], s, u.id))
        c = make.claim(conn, p, u, make.item(conn, p, u, "SEALED"), make.item(conn, p, u), section="IDENTITY", label="Name")
        make.grade(conn, u, c, "MODERATE")
        claims.second_review(conn, make.user(conn, "REVIEWER"), c["id"])
        make.grade(conn, u, c, "HIGH")
    r = move(b, i, q)
    assert r["identifiers_removed"] == [tox] and r["lowered"] == ["Name"]
    with tx() as conn:
        assert value(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],)) == "MODERATE"
        assert value(conn, "SELECT count(*) FROM account WHERE profile_id = %s", (p["id"],)) == 0
        holds(conn, p, u, other)
    gone = lambda who: [x["detail"] for x in good(who.get(f"/profiles/{p['id']}/history"))["rows"] if x["action"] == "ACCOUNT_REMOVED"]  # noqa: E731
    assert [d["value"] for d in gone(b)] == [tox] and gone(low) == [], "nobody who cannot open the item learns what it held"
    assert move(b, paste(b, p, "nothing to find"), q)["identifiers_removed"] == []


def test_an_identifier_above_the_movers_clearance_is_not_told(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        q = make.profile(conn, u)
    tox = key()
    card, (m,) = dump(b, p, {"a.txt": f"bit_forge {tox}\n"})
    good(b.patch(f"/items/{m['id']}", json={"classification": "RED"}))
    good(b.post(f"/profiles/{p['id']}/accounts", json={"type": "TOX_PK", "value": tox, "item_id": m["id"]}))
    assert move(Browser(low), card, q)["identifiers_removed"] == []
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM account WHERE profile_id = %s", (p["id"],)) == 0


# -- a dump under another name ------------------------------------------------------------------------------------

def test_a_dump_keeps_its_clock_whatever_it_is_called(tx, desk):  # noqa: F811
    b, u, p = desk
    card, _ = dump(b, p)
    good(judge(b, card))
    due, at = soon(), f"/items/{card['id']}"
    set_to(tx, card, retention_until=due)
    assert good(b.patch(at, json={"kind": "FILE"}))["retention_until"], "and the page shows it"
    run_jobs()
    assert column(tx, card, "retention_until") == due
    good(judge(b, card))                                # accepting it once more is no reason to keep it longer
    assert column(tx, card, "retention_until") == due
    good(judge(b, card, "POSSIBLE"))
    good(judge(b, card))
    assert column(tx, card, "retention_until") == due, "it is still an archive that was added as a dump"
    good(b.patch(at, json={"kind": "DUMP"}))
    assert column(tx, card, "retention_until") == due
    run_jobs()
    good(b.patch(at, json={"kind": "FILE"}))
    run_jobs()
    good(b.post(f"{at}/retention", json={"until": soon(5).isoformat(), "reason": "The trial is next week."}))
    set_to(tx, card, retention_until=soon(-1), retention_warned_at=soon(-8))
    items.drop_dump_originals()
    with tx() as conn:
        assert value(conn, "SELECT b.deleted_at FROM blob b JOIN item i ON i.blob_id = b.id WHERE i.id = %s", (card["id"],))


def test_a_picture_added_as_a_dump_is_kept_once_it_is_read_as_one(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, picture(), "FILE", "page.png")
    run_jobs()
    good(judge(b, card))
    assert column(tx, card, "retention_until") is None
    good(b.patch(f"/items/{card['id']}", json={"kind": "DUMP"}))
    now = column(tx, card, "retention_until")
    assert now and now <= soon(91)
    change = [c for c in read(b, card["id"])["custody"] if c["action"] == "ITEM_CHANGED"][0]["detail"]
    assert change["was"]["retention_until"] is None and change["now"]["retention_until"]
    run_jobs()
    good(b.patch(f"/items/{card['id']}", json={"kind": "IMAGE"}))
    run_jobs()
    assert column(tx, card, "retention_until") is None
    assert next(c for c in read(b, card["id"])["custody"] if c["action"] == "ITEM_READ")["detail"]["clock_ended"]
    assert good(b.post(f"/items/{card['id']}/seal", json={}))["state"] == "SEALED", "a picture holds nobody else's data"


def test_a_file_held_for_long_gets_a_weeks_notice_when_it_becomes_a_dump(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, archive({"a.txt": "bit_forge\n"}), "FILE", "d.zip")
    run_jobs()
    good(judge(b, card))
    assert column(tx, card, "retention_until") is None
    with tx() as conn:
        days = (soon(0) - soon(-400)).days
        assert items._dump_clock(conn, soon(-days)) > soon(6) and items._dump_clock(conn, soon(-days)) <= soon(8)
        assert items._dump_clock(conn, soon(-80)) < soon(11)


@pytest.mark.parametrize("first", ["DUMP", "FILE"])
def test_an_archive_is_sealed_only_with_the_confirmation(tx, desk, first):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, archive({"a.txt": "bit_forge was here\n"}), first, "d.zip")
    at, asked = f"/items/{card['id']}", {"relevance": "HIGH", "reason": "Theirs."}
    if first == "FILE":
        error(b.post(f"{at}/seal", json=asked), 409, "third_party_data")     # nobody knows yet what is in it
    run_jobs()
    error(b.post(f"{at}/seal", json=asked), 409, "third_party_data")
    if first == "DUMP":
        good(b.patch(at, json={"kind": "FILE"}))
        run_jobs()
        error(b.post(f"{at}/seal", json=asked), 409, "third_party_data")
    good(b.post(f"{at}/seal", json=asked | {"accept_third_party_data": True}))
    sealed = next(c for c in read(b, card["id"])["custody"] if c["action"] == "ITEM_SEALED")
    assert sealed["detail"]["accepted_third_party_data"] is True


# -- what the caller cannot see ------------------------------------------------------------------------------------

def test_a_match_above_the_clearance_is_not_destroyed_by_a_new_kind(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
    low = Browser(low)
    card, (m,) = dump(b, p)
    good(b.patch(f"/items/{m['id']}", json={"classification": "RED"}))
    at = f"/items/{card['id']}"
    e = error(low.patch(at, json={"kind": "FILE"}), 409, "conflict")
    assert "a.txt" not in str(e) and len(e["reasons"]) == 1 and "cannot open" in e["reasons"][0]
    assert read(b, m["id"])["purged_at"] is None
    good(b.patch(at, json={"kind": "FILE"}))
    run_jobs()
    good(b.patch(at, json={"kind": "DUMP"}))
    run_jobs()
    (again,) = matches(b, p)
    assert again["id"] != m["id"] and again["classification"] == "RED" and matches(low, p) == []


# -- a map under review ----------------------------------------------------------------------------------------------

def test_a_map_read_from_a_match_holds_the_dump(tx, desk):  # noqa: F811
    b, u, _ = desk
    with tx() as conn:
        g, q = make.profile(conn, u, "Crew one", kind="GROUP"), make.profile(conn, u, "Other crew", kind="GROUP")
    card, (m,) = dump(b, g, {"staff.txt": "Crew one staff\nCrew one lathe\n"})
    batch = good(b.post(f"/profiles/{g['id']}/imports", json={"source": "STAFF_LIST", "item_id": m["id"]}))
    for r in (b.post(f"/items/{card['id']}/move", json={"profile_id": str(q["id"]), "reason": "x"}), b.patch(f"/items/{card['id']}", json={"kind": "FILE"})):
        assert "under review" in error(r, 409)["reasons"][0]
    good(b.post(f"/imports/{batch['id']}/discard"))
    move(b, card, q)


@pytest.mark.parametrize("meanwhile", ["move", "rule out"])
def test_an_import_is_refused_when_its_item_changed_while_it_was_read(tx, desk, monkeypatch, meanwhile):  # noqa: F811
    b, u, _ = desk
    with tx() as conn:
        g = make.profile(conn, u, "Crew one", kind="GROUP")
        q = make.profile(conn, u, "Closed crew", kind="GROUP", visibility="RESTRICTED")
    i, real = paste(b, g, "nick,role\nlathe,coder\nfern,seller\n"), imports._run

    def slow(path, params):
        move(b, i, q) if meanwhile == "move" else good(judge(b, i, "RULED_OUT"))
        return real(path, params)
    monkeypatch.setattr(imports, "_run", slow)
    error(b.post(f"/profiles/{g['id']}/imports", json={"source": "ROSTER", "item_id": i["id"]}), 404 if meanwhile == "move" else 409)
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM import_batch WHERE item_id = %s", (i["id"],)) == 0


def test_an_import_is_as_closed_as_its_item(tx, desk):  # noqa: F811
    b, u, _ = desk
    with tx() as conn:
        g = make.profile(conn, u, "Crew one", kind="GROUP")
        q = make.profile(conn, u, "Closed crew", kind="GROUP", visibility="RESTRICTED")
        low = make.user(conn, clearance="AMBER")
    low = Browser(low)
    i = paste(b, g, "nick,role\nlathe,coder\nfern,seller\n")
    batch = good(b.post(f"/profiles/{g['id']}/imports", json={"source": "ROSTER", "item_id": i["id"]}))
    good(low.get(f"/imports/{batch['id']}"))
    set_to(tx, i, profile_id=q["id"])
    error(low.get(f"/imports/{batch['id']}"), 404)
    assert good(low.get(f"/profiles/{g['id']}"))["imports"] == []
    assert batch["id"] not in low.get(f"/profiles/{g['id']}/history").text and batch["id"] in b.get(f"/profiles/{g['id']}/history").text


# -- one page -----------------------------------------------------------------------------------------------------------

def groups_of(tx, *cards) -> int:
    with tx() as conn:
        return value(conn, "SELECT count(DISTINCT origin_group) FROM item WHERE id = ANY(%s::uuid[])", ([c["id"] for c in cards],))


def test_passages_of_one_page_are_one_source(tx, desk):  # noqa: F811
    b, u, p = desk
    url = f"https://forum.example.test/t/{uuid.uuid4().hex}"
    first = paste(b, p, f"I sell access, he wrote. {uuid.uuid4()}", source_url=url)
    link = good(b.post(f"/profiles/{p['id']}/items/link", json={"url": url}))
    third, file = paste(b, p, f"Another part. {uuid.uuid4()}", source_url=url), sent(b, p, uuid.uuid4().hex.encode(), source_url=url)
    assert groups_of(tx, first, link, third, file) == 1
    for i in (first, link, third):
        good(judge(b, i))
    good(b.post(f"/items/{first['id']}/seal", json={}))
    with tx() as conn:
        c = make.claim(conn, p, u, first, link, third)
        with pytest.raises(Exception, match="moderate confidence at most"):
            make.grade(conn, u, c, "HIGH")
    good(b.post(f"/items/{third['id']}/same-source-as", json={"item_id": None}))
    good(b.patch(f"/items/{third['id']}", json={"title": "Kept apart", "source_url": url}))
    assert groups_of(tx, first, third) == 2, "an analyst who took them apart is not overruled"


def test_an_address_given_later_lowers_what_counted_it_twice(tx, desk):  # noqa: F811
    b, u, p = desk
    url = f"https://forum.example.test/t/{uuid.uuid4().hex}"
    one_, two = paste(b, p, f"First. {uuid.uuid4()}", source_url=url), paste(b, p, f"Second. {uuid.uuid4()}")
    copy = paste(b, p, " ".join(read(b, two["id"])["text"].upper().split()))
    for i in (one_, two):
        good(judge(b, i))
    good(b.post(f"/items/{one_['id']}/seal", json={}))
    with tx() as conn:
        c = make.claim(conn, p, u, one_, two)
        make.grade(conn, u, c, "HIGH")
    assert groups_of(tx, one_, two, copy) == 2
    good(b.patch(f"/items/{two['id']}", json={"source_url": url}))
    assert groups_of(tx, one_, two, copy) == 1, "and what is a copy of it goes along"
    with tx() as conn:
        assert value(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],)) == "MODERATE"


def test_a_page_stays_together_when_part_of_it_turns_out_to_be_a_copy(tx, desk):  # noqa: F811
    b, u, p = desk
    words, url = f"The same words {uuid.uuid4()}", f"https://forum.example.test/t/{uuid.uuid4().hex}"
    older, passage = paste(b, p, words), paste(b, p, f"Another part. {uuid.uuid4()}", source_url=url)
    file = sent(b, p, words.upper().encode(), source_url=url)
    run_jobs()
    assert groups_of(tx, older, passage, file) == 1


# -- two readings ---------------------------------------------------------------------------------------------------------

def test_a_reading_that_was_overtaken_twice_saves_nothing(tx, desk, monkeypatch):  # noqa: F811
    b, u, p = desk
    card, found = dump(b, p, {"a.txt": "bit_forge was here\n", "b.txt": "vexmarrow too\n"})
    assert [m["title"] for m in found] == ["d.zip/a.txt"]
    good(b.post(f"/profiles/{p['id']}/aliases", json={"value": "vexmarrow"}))
    good(b.post(f"/items/{card['id']}/search-again", json={}), 202)
    real, once = items._store_matches, []

    def slow(conn, dump_, result):
        out = real(conn, dump_, result)
        if not once:
            once.append(1)
            for kind in ("FILE", "DUMP"):
                good(b.patch(f"/items/{card['id']}", json={"kind": kind}))
        return out
    monkeypatch.setattr(items, "_store_matches", slow)
    run_jobs()
    assert sorted(m["title"] for m in matches(b, p)) == ["d.zip/a.txt", "d.zip/b.txt"]
    assert read(b, card["id"])["processing"] == "DONE"


# -- what a move changes ------------------------------------------------------------------------------------------------------

def test_a_move_records_what_it_changed(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u, classification="RED")
    i = paste(b, p, "words of his", written_by_subject=True)
    good(judge(b, i))
    move(b, i, q)
    with tx() as conn:
        rows = [r["detail"] for r in all_rows(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'ITEM_MOVED'", (i["id"],))]
    assert len(rows) == 2 and rows[0]["was"] == rows[1]["was"] and rows[0]["now"] == rows[1]["now"]
    was, now = rows[0]["was"], rows[0]["now"]
    assert was == {"state": "LINKED", "classification": "AMBER", "written_by_subject": True, "relevance": "HIGH", "retention_until": None}
    assert now | {"retention_until": None} == {"state": "POSSIBLE", "classification": "RED", "written_by_subject": False, "relevance": None,
                                               "retention_until": None} and now["retention_until"]


def test_an_event_is_as_secret_as_the_match_under_it(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u, classification="RED")
    card, (m,) = dump(b, p, classification="RED")
    good(b.patch(f"/items/{m['id']}", json={"classification": "AMBER"}))
    e = good(b.post("/events", json={"title": "Sale", "kind": "SALE", "starts_on": "2026-03-01", "precision": "DAY", "classification": "AMBER",
                                     "participants": [{"profile_id": str(p["id"]), "part": "seller"}], "item_ids": [m["id"]]}))
    move(b, card, q)
    with tx() as conn:
        assert value(conn, "SELECT classification FROM event WHERE id = %s", (e["id"],)) == "RED"
