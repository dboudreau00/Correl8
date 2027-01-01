"""Putting things right without starting over: another kind, another profile, a name joined to its page, and alerts worth reading."""
from __future__ import annotations

import datetime as dt
import json
import uuid

import make
import psycopg
import pytest
from api import Browser, browser, error
from test_evidence import contract, desk, judge, read, run_jobs, send, sent  # noqa: F401
from test_sandbox import TELEGRAM, archive, picture

from correl8 import groups, items
from correl8.db import all_rows, one, transaction, value


def key() -> str:
    return (uuid.uuid4().hex * 2).upper()


def good(r, status: int = 200):
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def paste(b, p, body, **more):
    return good(b.post(f"/profiles/{p['id']}/items/text", json={"body": body, **more}))


def holds(conn, p, u, tox, **more):
    row = {"profile_id": p["id"], "type": "TOX_PK", "value": tox, "norm": tox, "strong": True, "created_by": u.id} | more
    return one(conn, f"INSERT INTO account ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING *", tuple(row.values()))


def told(b) -> list[dict]:
    rows = good(b.get("/alerts"))["rows"]
    assert all(set(r) == contract("Alert") for r in rows)
    return [r for r in rows if r["kind"] == "SHARED_IDENTIFIER"]


# -- another kind ---------------------------------------------------------------------------------------------

def test_a_picture_added_as_a_file_becomes_a_picture_and_back(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, picture(), "FILE", "page.png")
    run_jobs()
    assert "Change its kind to Image" in read(b, card["id"])["processing_note"]
    r = good(b.patch(f"/items/{card['id']}", json={"kind": "IMAGE", "branding": "AVATAR", "source_url": "https://forum.example.test/t/7"}))
    assert (r["kind"], r["processing"], r["branding"], r["state"], r["source_url"][-2:]) == ("IMAGE", "PENDING", "AVATAR", "POSSIBLE", "/7")
    run_jobs()
    d = read(b, card["id"])
    assert d["has_image"] and d["image"]["width"] == 640 and d["processing_note"] == ""
    change = next(c for c in d["custody"] if c["action"] == "ITEM_CHANGED")["detail"]
    assert (change["was"]["kind"], change["now"]["kind"]) == ("FILE", "IMAGE")

    good(b.patch(f"/profiles/{p['id']}", json={"avatar_item_id": card["id"]}), 204)
    good(b.patch(f"/items/{card['id']}", json={"kind": "FILE"}))
    run_jobs()
    d = read(b, card["id"])
    assert (d["has_image"], d["branding"], d["image"]) == (False, None, None)
    with tx() as conn:
        assert value(conn, "SELECT avatar_item_id FROM profile WHERE id = %s", (p["id"],)) is None
    error(b.patch(f"/items/{card['id']}", json={"branding": "LOGO"}), 400, "invalid")
    pasted = paste(b, p, "words")
    error(b.patch(f"/items/{pasted['id']}", json={"kind": "CHAT", "provenance_class": "PARTY"}), 400, "invalid")
    assert good(b.post(f"/items/{card['id']}/seal", json={"relevance": "HIGH", "reason": "Theirs."}))["state"] == "SEALED"
    error(b.patch(f"/items/{card['id']}", json={"kind": "IMAGE"}), 409, "conflict")


def test_a_chat_added_as_a_file_is_read_as_one_until_somebody_judged_its_speakers(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, json.dumps(TELEGRAM).encode(), "FILE", "result.json")
    run_jobs()
    assert "Change its kind to Chat" in read(b, card["id"])["processing_note"]
    at = f"/items/{card['id']}"
    assert "footing" in error(b.patch(at, json={"kind": "CHAT"}), 400, "invalid")["message"]
    error(b.patch(at, json={"kind": "CHAT", "provenance_class": "SEIZED"}), 400, "invalid")
    good(b.patch(at, json={"kind": "CHAT", "provenance_class": "OPEN_GROUP"}))
    run_jobs()
    assert len(read(b, card["id"])["chat"]["speakers"]) == 3
    error(b.patch(at, json={"provenance_class": None}), 400, "invalid")

    with tx() as conn:
        closed = make.profile(conn, make.user(conn), "undercover_one", visibility="RESTRICTED")
        conn.execute("UPDATE chat_speaker SET profile_id = %s WHERE item_id = %s AND speaker_key = 'user88'", (closed["id"], card["id"]))
    good(b.put(f"{at}/speakers", json={"key": "user77", "profile_id": str(p["id"]), "incidental": False}))
    e = error(b.patch(at, json={"kind": "FILE"}), 409, "conflict")
    assert len(e["reasons"]) == 2 and "bit_forge" in e["reasons"][0] and "lathe" not in str(e) and "cannot open" in e["reasons"][1]
    with tx() as conn:
        conn.execute("UPDATE chat_speaker SET profile_id = NULL WHERE item_id = %s", (card["id"],))
    good(b.patch(at, json={"kind": "FILE"}))
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM chat_message WHERE item_id = %s", (card["id"],)) == 0


def test_a_dump_read_as_something_else_loses_only_what_nobody_judged(tx, desk):  # noqa: F811
    b, u, p = desk
    card = sent(b, p, archive({"a.txt": "bit_forge was here\n"}), "DUMP", "d.zip")
    with tx() as conn:
        queued = value(conn, "SELECT payload FROM job WHERE payload->>'item_id' = %s", (card["id"],))
    run_jobs()
    at = f"/items/{card['id']}"
    matches = lambda: good(b.get("/items", params={"profile_id": str(p["id"]), "kind": "DUMP_MATCH", "state": "POSSIBLE"}))["rows"]  # noqa: E731
    (match,) = matches()
    good(judge(b, match))
    assert "a.txt" in error(b.patch(at, json={"kind": "FILE"}), 409)["reasons"][0]
    good(judge(b, match, "POSSIBLE"))
    good(b.patch(at, json={"kind": "FILE"}))
    items.read_item(queued)                 # the worker comes late with the reading that was asked for first
    assert good(b.get(f"{at}/processing")) == {"processing": "PENDING", "processing_note": ""}
    run_jobs()
    d = read(b, card["id"])
    assert d["dump"] is None and "Change its kind to Dump" in d["processing_note"] and matches() == []
    assert read(b, match["id"])["purged_at"] and read(b, match["id"])["text"] == ""
    good(b.patch(at, json={"kind": "DUMP"}))
    run_jobs()
    (again,) = matches()
    assert again["id"] != match["id"] and read(b, again["id"])["text"].startswith("bit_forge")

    # What the database itself holds to, whoever asks.
    for change in ("kind = 'FILE'", "kind = 'TEXT', processing = 'PENDING'"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="what an item is"), tx() as conn:
            conn.execute(f"UPDATE item SET {change} WHERE id = %s", (card["id"],))
    good(judge(b, card))
    with tx() as conn:
        make.claim(conn, p, u, {"id": card["id"]}, label="Sells logs")
    assert "Sells logs" in error(b.patch(at, json={"kind": "FILE"}), 409)["reasons"][0]
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="what an item is"), tx() as conn:
        conn.execute("UPDATE item SET kind = 'FILE', processing = 'PENDING' WHERE id = %s", (card["id"],))


# -- another profile ------------------------------------------------------------------------------------------

def test_moving_takes_everything_along_and_leaves_nothing_resting_on_it(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u, f"lathe_{uuid.uuid4().hex[:6]}", classification="AMBER_STRICT")
    card = sent(b, p, archive({"a.txt": f"bit_forge {key()}\n"}), "DUMP", "d.zip")
    run_jobs()
    (match,) = good(b.get("/items", params={"profile_id": str(p["id"]), "kind": "DUMP_MATCH"}))["rows"]
    good(judge(b, card))
    good(judge(b, match))
    with tx() as conn:
        c = make.claim(conn, p, u, match, label="Sells logs")
        make.grade(conn, u, c, "LOW")
        loose = make.claim(conn, p, u, match, label="Lives online")
        h = value(conn, "INSERT INTO hypothesis (profile_id, statement, created_by) VALUES (%s, 'Two people.', %s) RETURNING id", (p["id"], u.id))
        conn.execute("INSERT INTO hypothesis_item VALUES (%s, %s, 'CONSISTENT', %s)", (h, match["id"], u.id))
        group = value(conn, "SELECT origin_group FROM item WHERE id = %s", (card["id"],))
    at = f"/items/{card['id']}/move"
    assert "with its dump" in error(b.post(f"/items/{match['id']}/move", json={"profile_id": str(q["id"]), "reason": "x"}), 409)["message"]
    error(b.post(at, json={"profile_id": str(q["id"]), "reason": " "}), 400)
    error(b.post(at, json={"profile_id": str(p["id"]), "reason": "x"}), 400)
    r = good(b.post(at, json={"profile_id": str(q["id"]), "reason": "The seller is lathe."}))
    assert r["lowered"] == ["Sells logs"] and r["item"]["profile_id"] == str(q["id"])
    assert (r["item"]["state"], r["item"]["relevance"], r["item"]["relevance_reason"], r["item"]["classification"]) == ("POSSIBLE", None, "", "AMBER_STRICT")
    assert r["item"]["retention_until"] and r["item"]["children"] == 1
    with tx() as conn:
        for row in all_rows(conn, "SELECT * FROM item WHERE id = ANY(%s::uuid[])", ([card["id"], match["id"]],)):
            assert (row["profile_id"], row["state"], row["origin_group"], row["classification"]) == (q["id"], "POSSIBLE", group, "AMBER_STRICT")
            assert row["retention_until"]
        assert value(conn, "SELECT count(*) FROM claim_item WHERE claim_id = ANY(%s)", ([c["id"], loose["id"]],)) == 0
        assert value(conn, "SELECT count(*) FROM hypothesis_item WHERE hypothesis_id = %s", (h,)) == 0
        assert value(conn, "SELECT classification FROM claim WHERE id = %s", (c["id"],)) == "AMBER", "what it left keeps its label"
    for page, other in ((p, q), (q, p)):
        rows = [x for x in good(b.get(f"/profiles/{page['id']}/history"))["rows"] if x["action"] == "ITEM_MOVED"]
        assert len(rows) == 2 and all(str(other["id"]) in json.dumps(x["detail"]) and "lathe" in x["detail"]["reason"] for x in rows)
        assert rows[0]["label"] == "Item moved to another profile"


def test_what_cannot_be_moved_and_what_that_gives_away(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        q, red = make.profile(conn, low, "gull"), make.profile(conn, u, "red_gull", classification="RED")
        closed = make.profile(conn, low, "closed_gull", visibility="RESTRICTED")
        sealed = make.item(conn, p, u, "SEALED")
    a = Browser(low)
    move = lambda who, i, to: who.post(f"/items/{i['id']}/move", json={"profile_id": str(to["id"]), "reason": "Another actor."})  # noqa: E731
    assert "Sealed" in error(move(b, sealed, q), 409)["message"]
    data = uuid.uuid4().bytes.hex().encode()
    mine, theirs = sent(b, p, data), sent(b, q, data, title="The same")
    error(move(b, mine, q), 409)            # still being read
    run_jobs()
    assert error(move(b, mine, q), 409, "conflict")["existing"] == {"id": theirs["id"], "title": "The same", "state": "POSSIBLE"}
    good(judge(b, theirs, "RULED_OUT"))
    e = error(send(b, q, data), 409)
    assert e["existing"]["state"] == "RULED_OUT" and "return it to possible" in e["message"]
    error(move(a, mine, red), 404, "not_found")
    error(move(b, mine, closed), 404, "not_found")
    # One that this reader may not open is not in the way, as with an upload.
    with tx() as conn:
        conn.execute("UPDATE item SET classification = 'RED' WHERE id = %s", (theirs["id"],))
    assert good(move(a, mine, q))["item"]["profile_id"] == str(q["id"])
    other = paste(a, closed, "from a closed case")
    assert "open to more people" in error(move(a, other, q), 409)["message"]
    error(move(Browser(viewer(tx)), mine, p), 403)


def viewer(tx):
    with tx() as conn:
        return make.user(conn, "VIEWER")


def test_an_indicator_holds_what_it_quotes(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        q = make.profile(conn, u)
    posts = [paste(b, p, f"I never pay late, deal {n}") for n in range(3)]
    for i in posts:
        good(judge(b, i))
    good(b.post(f"/profiles/{p['id']}/indicators", json={
        "dimension": "TRUST", "statement": "Stresses that debts are paid.", "mode": "OBSERVED", "counter_evidence": "Looked, found none.",
        "excerpts": [{"item_id": i["id"], "quote": "I never pay late", "said_at": f"2026-03-0{n}T00:00:00Z"} for n, i in enumerate(posts, 1)]}))
    at, body = f"/items/{posts[0]['id']}/move", {"profile_id": str(q["id"]), "reason": "Another actor."}
    assert "debts are paid" in error(b.post(at, json=body), 409)["reasons"][0]
    with tx() as conn:
        conn.execute("UPDATE app_user SET sections = '{}' WHERE id = %s", (u.id,))
    e = error(b.post(at, json=body), 409)
    assert "debts" not in str(e) and "cannot open" in e["reasons"][0]


# -- small things ---------------------------------------------------------------------------------------------

def test_waiting_is_not_opening_and_lists_know_when(tx, desk):  # noqa: F811
    b, u, p = desk
    i = paste(b, p, "\n  First words of a post  \nand more", source_url="https://forum.example.test/t/8")
    assert i["title"] == "First words of a post" and i["source_url"].endswith("/8")
    assert len(paste(b, p, "x" * 200)["title"]) == 80
    for _ in range(3):
        assert good(b.get(f"/items/{i['id']}/processing")) == {"processing": "DONE", "processing_note": ""}
    error(browser(clearance="CLEAR").get(f"/items/{i['id']}/processing"), 404)
    assert [c["action"] for c in read(b, i["id"])["custody"]] == ["ITEM_OPENED", "ITEM_ADDED"]
    with tx() as conn:
        conn.execute("UPDATE item SET retention_until = now() + interval '9 days' WHERE id = %s", (i["id"],))
    day = lambda n: (dt.datetime.now(dt.UTC) + dt.timedelta(days=n)).date().isoformat()  # noqa: E731
    n = lambda **q: good(b.get("/items", params={"profile_id": str(p["id"]), **q}))["total"]  # noqa: E731
    assert (n(), n(added_from=day(-1), added_to=day(1)), n(added_from=day(2)), n(added_to=day(-2))) == (2, 2, 0, 0)
    error(b.get("/items?added_from=yesterday"), 400, "invalid")
    record = good(b.post(f"/profiles/{p['id']}/items/link", json={"url": "https://forum.example.test/t/9"}))
    error(b.patch(f"/items/{record['id']}", json={"source_url": "https://forum.example.test/t/10"}), 409)


# -- alerts ---------------------------------------------------------------------------------------------------

def test_a_mention_is_told_as_one_and_a_pair_once(tx, desk):  # noqa: F811
    b, u, p = desk
    tox = key()
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        q, theirs = make.profile(conn, u, "fernlock"), make.profile(conn, low, "brackwell")
        for x, who in ((q, u), (theirs, low)):
            holds(conn, x, who, tox)
    i = paste(b, p, f"Tox: {tox}", title="shot of a sale")
    mine, (his,) = told(b), told(Browser(low))
    assert {r["message"] for r in mine} == {f"{tox}, held by {n}, is mentioned in “shot of a sale” on bit_forge." for n in ("fernlock", "brackwell")}
    assert all(r["item_id"] == i["id"] and r["profile"]["id"] == str(p["id"]) for r in mine) and len(mine) == 2, "one for the two that are both mine"
    assert (his["other"]["id"], his["item_id"]) == (str(p["id"]), i["id"])
    good(b.patch(f"/items/{i['id']}", json={"classification": "RED"}))
    (his,) = told(Browser(low))
    assert his["item_id"] is None and his["other"] is None and "shot" not in his["message"] and "bit_forge" not in his["message"]

    good(b.post(f"/profiles/{p['id']}/accounts", json={"type": "TOX_PK", "value": tox}))
    both = next(r for r in told(b) if r["other"]["display_name"] == "fernlock")
    assert "fernlock also has it. Compare the two." in both["message"] and both["item_id"] is None
    with tx() as conn:
        conn.execute("DELETE FROM account WHERE profile_id = %s", (q["id"],))
    assert sum("no longer has it" in r["message"] for r in told(b)) == 1


def test_a_groups_own_map_raises_nothing_between_it_and_its_people(tx, desk):  # noqa: F811
    b, u, p = desk
    tox, tag = key(), uuid.uuid4().hex[:6]
    with tx() as conn:
        crew, known = make.profile(conn, u, f"Crew {tag}", kind="GROUP"), make.profile(conn, u, f"lathe_{tag}")
        holds(conn, known, u, tox)
    roster = f"nick,role,tox_id\nlathe_{tag},coder,{tox}\n"
    good(b.post(f"/profiles/{crew['id']}/imports", json={"source": "ROSTER", "text": roster}))
    assert told(b) == []
    paste(b, crew, f"Support is now on Tox: {tox}", title="Notice")
    (r,) = told(b)
    assert r["item_id"] and f"held by lathe_{tag}, is mentioned in “Notice”" in r["message"], "other evidence on the group's page still tells"


# -- a name joined to its page --------------------------------------------------------------------------------

def test_a_name_in_a_tie_is_joined_to_its_profile(tx, desk):  # noqa: F811
    b, u, p = desk
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        crew = make.profile(conn, low, "Night crew", kind="GROUP")
        actor, red = make.profile(conn, low, "brackwell"), make.profile(conn, u, "red_one", classification="RED")
        source = make.item(conn, crew, low)
    a = Browser(low)
    add = lambda **more: good(a.post(f"/profiles/{crew['id']}/relationships", json={  # noqa: E731
        "type": "MEMBER_OF", "direction": "IN", "role": "seller", "item_ids": [str(source["id"])], **more}))
    r = add(other_name="brackwell")
    at = f"/relationships/{r['id']}"
    with tx() as conn:
        make.grade(conn, low, r["claim"], "LOW")
    error(a.patch(at, json={"other_id": str(red["id"])}), 404, "not_found")
    error(a.patch(at, json={"other_id": str(crew["id"])}), 400)
    joined = good(a.patch(at, json={"other_id": str(actor["id"])}))
    assert joined["other"] == {"id": str(actor["id"]), "name": "brackwell", "kind": "INDIVIDUAL"} and joined["role"] == "seller"
    assert joined["claim"] == {"id": r["claim"]["id"], "confidence": None}, "the same claim. Its grade was given to a name"
    with transaction() as conn:
        assert value(conn, "SELECT item_id FROM claim_item WHERE claim_id = %s", (r["claim"]["id"],)) == source["id"]
        assert "brackwell" not in value(conn, "SELECT value FROM claim WHERE id = %s", (r["claim"]["id"],))
        assert [x["id"] for x in groups.for_profile(conn, low, actor["id"])] == [uuid.UUID(r["id"])]
    row = next(x for x in good(a.get(f"/profiles/{crew['id']}/history"))["rows"] if x["action"] == "RELATIONSHIP_CHANGED")
    assert row["detail"]["other"] == str(actor["id"]) and row["detail"]["grade_removed"] == "LOW"
    error(a.patch(at, json={"other_id": str(actor["id"])}), 409)
    second = add(other_name="brackwell_2")
    assert "already" in error(a.patch(f"/relationships/{second['id']}", json={"other_id": str(actor["id"])}), 409)["message"]
    # A label above the tie's comes with the profile.
    assert good(b.patch(f"/relationships/{second['id']}", json={"other_id": str(red["id"])}))["other"]["id"] == str(red["id"])
    error(a.patch(f"/relationships/{second['id']}", json={"role": "x"}), 404)
