"""Accounts on forums: what a forum showed and when, why a changed one is still the same, and nothing more than that."""
from __future__ import annotations

import uuid

import psycopg
import pytest
from api import Browser, browser, error
from test_gates_versions import start, stored
from test_gates_versions import submit as hand_in
from test_payments import item
from test_profiles import new, page, table
from test_reports_exports import fetch, objects, order, text

from correl8 import capture, forums, links
from correl8.db import transaction, value

KEY, OTHER_KEY = "A1B2" * 10, "C3D4" * 10


def forum() -> str:
    return f"forum-{uuid.uuid4().hex[:10]}"


def submit(u, p, **more):
    """With the accounts looked through again, which a new one on a forum asks for."""
    with transaction() as conn:
        conn.execute("UPDATE profile SET accounts_reviewed_at = clock_timestamp(), accounts_reviewed_by = %s WHERE id = %s", (u.id, p["id"]))
    return hand_in(u, p, **more)


def call(b, method, path, status=200, **body):
    r = getattr(b, method)(path, json=body) if method != "delete" else b.delete(path)
    assert r.status_code == status, r.text
    return r.json() if r.content else None


def add(b, pid, name, status=200, **more) -> dict:
    return call(b, "post", f"/profiles/{pid}/forums", status, **({"forum": name, "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z"} | more))


def see(b, a, status=200, **more) -> dict:
    return call(b, "post", f"/forums/{a['id']}/sightings", status, **({"uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-10T00:00:00Z"} | more))


def link(b, a, basis, confidence, status=200, **more):
    c = next(c for c in a["changes"] if not c["link"])
    return call(b, "post", f"/forums/{a['id']}/links", status, **({"before": c["before"], "after": c["after"], "basis": basis, "confidence": confidence, "reason": "He signed a message."} | more))


# -- what was seen --------------------------------------------------------------------------------------------

def test_an_id_that_changed_is_two_sightings_and_both_are_found(tx):
    b = browser()
    pid, name = new(b), forum()
    old, late = uuid.uuid4().hex[:12], uuid.uuid4().hex[:12]
    a = add(b, pid, name, uid=old, item_id=str(item(tx, pid, b.user)["id"]))
    a = see(b, a, uid=late, handle="", item_id=str(item(tx, pid, b.user)["id"]))
    assert [s["uid"] for s in a["sightings"]] == [late, old]                       # newest first, and nothing was written over
    [c] = a["changes"]
    assert c["what"] == [{"name": "user ID", "was": old, "now": late}] and c["link"] is None
    assert any("nothing on record says why" in d for d in a["doubts"])
    for u in (old, late):
        assert [f["profile"]["id"] for f in b.get("/search", params={"q": u}).json()["forums"]] == [pid]
        assert pid in [r["id"] for r in b.get("/profiles", params={"q": u}).json()["rows"]]
    told = [e for e in b.get(f"/profiles/{pid}/timeline").json() if e["kind"] == "FORUM"]
    assert len(told) == 2 and any(f"was {old} and is {late}" in e["detail"] for e in told) and not any(e["suggested"] for e in told)
    sheet = table(b.get(f"/profiles/{pid}/export.csv", params={"table": "forums"}))
    assert [r[2] for r in sheet[1:]] == [old, late] and sheet[1][1] == "2026-05-03"


def test_the_same_id_on_two_forums_is_two_accounts_and_matches_nobody(tx):
    b = browser()
    pid, other, one_, two = new(b), new(b), forum(), forum()
    add(b, pid, one_), add(b, pid, two), add(b, other, forum())
    assert len(page(b, pid)["forums"]) == 2 and all(a["possible"] == [] for a in page(b, pid)["forums"])
    # And so for an identifier that was added by hand, where the second was lost before.
    uid = str(uuid.uuid4().int)[:9]
    for where in (one_, two):
        call(b, "post", f"/profiles/{pid}/accounts", type="FORUM_UID", value=uid, platform=where)
    call(b, "post", f"/profiles/{other}/accounts", type="FORUM_UID", value=uid, platform=forum())
    rows = [x for x in page(b, pid)["accounts"] if x["type"] == "FORUM_UID"]
    assert {x["platform"] for x in rows} == {one_, two} and all(x["shared_with"] == [] for x in rows)
    error(b.patch(f"/accounts/{rows[0]['id']}", json={"platform": rows[1]["platform"]}), 409)


def test_a_match_on_one_forum_is_a_possible_and_ties_nothing(tx):
    b = browser()
    name, uid = forum(), uuid.uuid4().hex[:10]
    first, second = new(b), new(b)
    add(b, first, name, uid=uid, handle="one__name"), add(b, second, name.upper(), uid=uid, handle="two__name")
    [a] = page(b, second)["forums"]
    assert [(p["profile"]["id"], p["what"]) for p in a["possible"]] == [(first, ["user ID"])]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM relationship WHERE %s IN (source_id, target_id)", (second,)) == 0
        assert value(conn, "SELECT count(*) FROM alert WHERE profile_id = ANY(%s::uuid[])", ([first, second],)) == 0
    shut = browser(clearance="GREEN")
    error(shut.get(f"/profiles/{first}"), 404)
    assert shut.get("/search", params={"q": uid}).json()["forums"] == []


def test_a_key_that_changed_under_the_same_id_says_it_may_have_been_sold():
    b = browser()
    pid = new(b)
    a = add(b, pid, forum(), key_fpr=KEY)
    a = see(b, a, key_fpr=OTHER_KEY)
    assert a["changes"][0]["what"][0]["name"] == "PGP key" and any("sold or taken over" in d for d in a["doubts"])


# -- why it is the same -----------------------------------------------------------------------------------------

def test_only_what_a_forum_cannot_forge_carries_more_than_low(tx):
    b = browser()
    pid = new(b)
    a = see(b, add(b, pid, forum()), uid="9001", handle="")
    for soft in (["JOINED"], ["STAFF", "POSTS", "KEY_SHOWN", "STYLE", "CAPTURES"]):
        assert "low grade at most" in error(b.post(f"/forums/{a['id']}/links", json={"before": a["changes"][0]["before"], "after": a["changes"][0]["after"], "basis": soft,
                                                                                    "confidence": "MODERATE", "reason": "Same date."}), 409)["message"]
    low = link(b, a, ["JOINED"], "LOW")
    assert low["changes"][0]["link"]["confidence"] == "LOW" and any("whoever runs it can change it" in d for d in low["doubts"])
    c = low["changes"][0]
    high = call(b, "post", f"/forums/{a['id']}/links", before=c["before"], after=c["after"], basis=["SIGNED_KEY", "JOINED"], confidence="HIGH", reason="He signed today's date.",
                item_id=str(item(tx, pid, b.user)["id"]))
    assert high["changes"][0]["link"]["confidence"] == "HIGH" and high["doubts"] == []
    with tx() as conn, pytest.raises(psycopg.errors.CheckViolation):              # whoever writes the row
        conn.execute("INSERT INTO forum_link (account_id, before_id, after_id, basis, confidence, reason, created_by) VALUES (%s, %s, %s, '{STAFF}', 'HIGH', 'x', %s)".replace("basis,", "what, basis,").replace("'{STAFF}'", "'[{}]', '{STAFF}'"),
                     (a["id"], c["after"], c["before"], b.user.id))
    gone = b.delete(f"/forums/links/{high['changes'][0]['link']['id']}").json()
    assert gone["changes"][0]["link"] is None


def test_what_a_forum_showed_is_never_reworded_or_deleted(tx):
    b = browser()
    pid = new(b)
    a = add(b, pid, forum())
    s = a["sightings"][0]["id"]
    for sql in ("UPDATE forum_sighting SET uid = '1', uid_norm = '1' WHERE id = %s", "DELETE FROM forum_sighting WHERE id = %s",
                "UPDATE forum_sighting SET seen_at = now() WHERE id = %s"):
        with tx() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql, (s,))
    error(b.post(f"/forums/sightings/{s}/take-back", json={"reason": " "}), 400)
    assert call(b, "post", f"/forums/sightings/{s}/take-back", reason="Read off the wrong page.") is None and page(b, pid)["forums"] == []
    with tx() as conn:
        assert value(conn, "SELECT removed_reason FROM forum_sighting WHERE id = %s", (s,)) == "Read off the wrong page."
        assert value(conn, "SELECT count(*) FROM ledger WHERE object_id = %s AND action = 'FORUM_TAKEN_BACK'", (s,)) == 1


@pytest.mark.parametrize("more, words", [
    ({"uid": "", "handle": ""}, "what the forum showed"), ({"seen_at": "2999-01-01T00:00:00Z"}, "future"), ({"key_fpr": "ABCD"}, "40 or 64"),
    ({"url": "javascript:alert(1)"}, "http"), ({"joined_on": "2999-01-01"}, "future"), ({"forum": "   "}, "which forum")])
def test_what_makes_no_sense_is_refused_in_words(more, words):
    b = browser()
    r = b.post(f"/profiles/{new(b)}/forums", json={"forum": forum(), "uid": "4242", "seen_at": "2026-05-03T00:00:00Z"} | more)
    assert r.status_code == 400 and words in r.text, r.text


def test_forums_are_compared_by_name_or_address():
    assert forums.key(" Example  Forum ") == forums.key("example forum") and forums.key("https://www.forum.example.test/members/1") == forums.key("forum.example.test") == "forum.example.test"


# -- who may see and do ------------------------------------------------------------------------------------------

def test_labels_and_closed_profiles_hide_it_all(tx):
    b = browser()
    pid, uid = new(b, classification="GREEN"), uuid.uuid4().hex[:10]
    a = add(b, pid, forum(), uid=uid, item_id=str(item(tx, pid, b.user, classification="RED")["id"]))
    assert a["sightings"][0]["classification"] == "RED"                            # never looser than its evidence
    low = browser(clearance="GREEN")
    assert page(low, pid)["forums"] == [] and low.get("/search", params={"q": uid}).json()["forums"] == []
    assert uid not in low.get(f"/profiles/{pid}/history").text and a["forum"] not in low.get(f"/profiles/{pid}/history").text
    assert a["forum"] not in low.get("/forums").json() and a["forum"] in b.get("/forums").json()
    error(low.post(f"/forums/{a['id']}/sightings", json={"uid": "1", "seen_at": "2026-05-10T00:00:00Z"}), 404)
    viewer = browser("VIEWER")
    assert viewer.post(f"/forums/{a['id']}/sightings", json={"uid": "1", "seen_at": "2026-05-10T00:00:00Z"}).status_code == 403


def test_a_remark_on_staff_stands_beside_every_account_there(tx):
    b = browser()
    name, first, second = forum(), new(b), new(b)
    a = add(b, first, name, handle="one__name", uid="1"), add(b, second, name, handle="two__name", uid="2")
    got = call(b, "post", f"/forums/{a[0]['id']}/remarks", reason="An administrator offered to change IDs for a fee.")
    assert len(got["remarks"]) == 1
    [other] = page(b, second)["forums"]
    assert other["remarks"][0]["reason"].startswith("An administrator offered") and any("Staff of this forum" in d for d in other["doubts"])
    stranger = browser()
    error(stranger.delete(f"/forums/remarks/{got['remarks'][0]['id']}"), 403)
    assert b.delete(f"/forums/remarks/{got['remarks'][0]['id']}").status_code == 204 and page(b, second)["forums"][0]["remarks"] == []


# -- evidence, reports and what leaves ------------------------------------------------------------------------------

def test_a_report_says_what_was_shown_and_names_its_weak_points(tx):
    u, p, _ = start(tx)
    b, pid, name = Browser(u), str(p["id"]), forum()

    def real() -> str:
        with tx() as conn:
            return str(stored(conn, p, u, uuid.uuid4().bytes)["id"])
    plain = add(b, pid, forum(), uid="777000", handle="")                          # nothing behind it: it stays out
    a = add(b, pid, name, url="https://forum.example.test/u/4242", item_id=real())
    a = see(b, a, uid="9001", item_id=real())
    a = link(b, a, ["SIGNED_KEY", "JOINED"], "MODERATE", item_id=real())
    call(b, "post", f"/forums/{a['id']}/remarks", reason="They sell changes.")
    v = submit(u, p)
    said = text(fetch(u, order(u, v, "ACTOR")))
    assert name in said.replace("- ", "-")
    for words in ("none of this says by itself who the subject is", "the user ID from 4242 to 9001", "Outside the forum's control: a message signed with the same key",
                  "Within the forum's control: the same join date", "Staff of this forum are on record"):
        assert words in said, words
    assert "777000" not in said and not plain["sightings"][0]["counts"]
    accounts = [o for o in objects(fetch(u, order(u, v, "STIX")))["user-account"] if o.get("account_type") == "forum"]
    assert {o["user_id"] for o in accounts} == {"4242", "9001"}
    see(Browser(u), a, uid="9002", seen_at="2026-05-20T00:00:00Z", item_id=real())
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM report r JOIN profile_version x ON x.id = r.version_id WHERE x.profile_id = %s AND r.superseded_at IS NULL", (pid,)) == 0


def test_evidence_under_a_sighting_is_kept_and_one_that_is_ruled_out_counts_no_more(tx):
    b = browser()
    pid = new(b)
    kept = item(tx, pid, b.user, state="POSSIBLE")
    a = add(b, pid, forum(), item_id=str(kept["id"]))
    assert a["sightings"][0]["counts"] is False
    got = b.post("/items/trash", json={"ids": [str(kept["id"])], "reason": "Cleaning up."}).json()
    assert got["trashed"] == 0 and a["forum"] in got["refused"][0]["why"]


def test_merging_and_splitting_take_the_account_with_its_evidence(tx):
    b = browser()
    keep, lose, name = new(b), new(b), forum()
    seen = item(tx, lose, b.user)
    add(b, lose, name, item_id=str(seen["id"]))
    call(b, "post", f"/profiles/{keep}/merge", 204, loser_id=lose, reason="The same person.")
    assert [a["forum"] for a in page(b, keep)["forums"]] == [name]
    made = call(b, "post", f"/profiles/{keep}/split", display_name=uuid.uuid4().hex[:16], subject_basis="Somebody else after all.", item_ids=[str(seen["id"])])
    assert page(b, keep)["forums"] == [] and [a["forum"] for a in page(b, made["id"])["forums"]] == [name]


# -- links that go ---------------------------------------------------------------------------------------------------

def saved(b) -> tuple[str, str]:
    pid = new(b)
    return pid, call(b, "post", f"/profiles/{pid}/items/link", url=f"https://forum.example.test/post/{uuid.uuid4().hex}")["id"]


def test_a_person_says_whether_a_post_is_still_there(tx):
    b = browser()
    pid, i = saved(b)
    error(b.post(f"/items/{i}/checks", json={"result": "CHANGED"}), 400)
    call(b, "post", f"/items/{i}/checks", result="THERE")
    call(b, "post", f"/items/{i}/checks", result="CHANGED", note="The price was taken out.")
    got = b.get(f"/items/{i}").json()["checks"]
    assert [(c["result"], c["by_person"], c["note"]) for c in got] == [("CHANGED", True, "The price was taken out."), ("THERE", True, "")]
    with tx() as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("UPDATE link_check SET result = 'THERE' WHERE item_id = %s", (i,))


def test_the_address_is_asked_only_when_somebody_presses_it_and_that_says_little(tx, monkeypatch):
    b = browser()
    _, i = saved(b)
    assert "not set up" in error(b.post(f"/items/{i}/checks/ask", json={}), 409)["message"]
    monkeypatch.setattr(capture, "enabled", lambda: True)
    assert call(b, "post", f"/items/{i}/checks/ask") == []
    for status, result in ((200, "ANSWERS"), (404, "NO_ANSWER")):
        monkeypatch.setattr(capture, "follow", lambda url, get, status=status: (url, capture.Answer(status, {}, b"")))
        links.check_link({"item_id": i, "user_id": str(b.user.id)})
        c = b.get(f"/items/{i}").json()["checks"][0]
        assert (c["result"], c["by_person"], c["status"]) == (result, False, status)


def test_old_ids_get_their_forum_when_the_database_is_updated(tx):
    """The migration and the code have to agree on the compared form."""
    b = browser()
    pid = new(b)
    call(b, "post", f"/profiles/{pid}/accounts", type="FORUM_UID", value="4242", platform="  Example   FORUM ")
    with tx() as conn:
        assert value(conn, r"SELECT lower(regexp_replace(btrim('  Example   FORUM '), '\s+', ' ', 'g')) || ' 4242'") == value(
            conn, "SELECT norm FROM account WHERE profile_id = %s", (pid,))


def test_dates_are_days_unless_a_time_was_given():
    b = browser()
    a = add(b, new(b), forum(), seen_at="2026-05-03T21:45:00+03:00", precision="TIME")
    assert a["sightings"][0]["seen_at"] == "2026-05-03T18:45:00Z"
    a = see(b, a, uid="1", seen_at="2026-05-04T21:45:00Z")
    assert a["sightings"][0]["seen_at"] == "2026-05-04T00:00:00Z"
