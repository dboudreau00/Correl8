"""Relationships, the network, and group maps from review to profiles."""
from __future__ import annotations

import json
import uuid

import make
import pytest
from api import Browser, browser, error

from correl8 import groups, jobs
from correl8.db import all_rows, one, value

TOX = "A1" * 32


@pytest.fixture
def world(tx):
    """An analyst, a group and an actor, and a second analyst with a low clearance."""
    with tx() as conn:
        u, low = make.user(conn), make.user(conn, clearance="AMBER")
        crew = make.profile(conn, u, f"Crew {uuid.uuid4().hex[:6]}", kind="GROUP")
        actor = make.profile(conn, u, f"lathe_{uuid.uuid4().hex[:6]}")
    return {"u": u, "low": low, "web": Browser(u), "lowweb": Browser(low), "crew": crew, "actor": actor}


def tie(web, profile, **more):
    r = web.post(f"/profiles/{profile['id']}/relationships", json=more)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_relationship_reads_from_both_sides_and_has_its_own_ungraded_claim(tx, world):
    web, crew, actor = world["web"], world["crew"], world["actor"]
    with tx() as conn:
        item = make.item(conn, actor, world["u"])
    r = tie(web, actor, type="MEMBER_OF", direction="OUT", other_id=str(crew["id"]), role="coder", valid_from="2026-01-02", item_ids=[str(item["id"])])
    assert r["direction"] == "OUT" and r["other"] == {"id": str(crew["id"]), "name": crew["display_name"], "kind": "GROUP"}
    assert r["claim"]["confidence"] is None and r["suggested"] is False and r["sign"] == 1
    with tx() as conn:
        c = one(conn, "SELECT * FROM claim WHERE id = %s", (r["claim"]["id"],))
        assert c["section"] == "GROUPS" and crew["display_name"] not in c["value"] and "coder" not in c["value"], "the page's readers differ"
        assert value(conn, "SELECT item_id FROM claim_item WHERE claim_id = %s", (c["id"],)) == item["id"]
        assert [x["value"] for x in groups.named(conn, world["u"], [dict(c)])] == [f"{crew['display_name']} (coder)"]
        seen = groups.for_profile(conn, world["u"], crew["id"])
        assert [(x["label"], x["direction"], x["other"]["id"]) for x in seen] == [("has member", "IN", actor["id"])]
        cards = groups.brief(conn, world["u"], [crew["id"], actor["id"]])
    assert cards[crew["id"]] == {"groups": [], "member_count": 1}
    assert cards[actor["id"]] == {"groups": [{"id": crew["id"], "name": crew["display_name"], "role": "coder"}], "member_count": None}

    again = web.post(f"/profiles/{crew['id']}/relationships", json={"type": "MEMBER_OF", "direction": "IN", "other_id": str(actor["id"])})
    error(again, 409, "conflict")
    changed = web.patch(f"/relationships/{r['id']}", json={"role": "owner", "valid_to": "2026-02-01"}).json()
    assert changed["role"] == "owner" and changed["valid_from"] == "2026-01-02" and changed["valid_to"] == "2026-02-01"
    error(web.patch(f"/relationships/{r['id']}", json={"valid_to": "2025-01-01"}), 400)
    assert web.delete(f"/relationships/{r['id']}").status_code == 204
    with tx() as conn:
        assert groups.for_profile(conn, world["u"], crew["id"]) == []
        assert value(conn, "SELECT withdrawn_at FROM claim WHERE id = %s", (r["claim"]["id"],)) is not None


def test_what_a_relationship_may_not_be(world):
    web, crew, actor = world["web"], world["crew"], world["actor"]
    at = f"/profiles/{actor['id']}/relationships"
    error(web.post(at, json={"type": "REBRAND_OF", "direction": "OUT", "other_id": str(crew["id"])}), 400)
    error(web.post(at, json={"type": "MEMBER_OF", "direction": "BOTH", "other_id": str(crew["id"])}), 400)
    error(web.post(at, json={"type": "RIVAL_OF", "direction": "BOTH", "other_id": str(actor["id"])}), 400)
    error(web.post(at, json={"type": "RIVAL_OF", "direction": "BOTH"}), 400)
    error(web.post(at, json={"type": "SAME_AS", "direction": "BOTH", "other_name": "x"}), 400)
    named = tie(web, actor, type="RIVAL_OF", direction="BOTH", other_name="forge2")
    assert named["other"] == {"id": None, "name": "forge2", "kind": None} and named["direction"] == "BOTH"
    viewer = browser("VIEWER")
    error(viewer.post(at, json={"type": "RIVAL_OF", "direction": "BOTH", "other_name": "z"}), 403)


def test_an_end_the_reader_may_not_open_is_left_out_everywhere(tx, world):
    web, low, actor, crew = world["web"], world["low"], world["actor"], world["crew"]
    with tx() as conn:
        hidden = make.profile(conn, world["u"], f"hidden_{uuid.uuid4().hex[:6]}", classification="RED")
        private = make.profile(conn, world["u"], f"private_{uuid.uuid4().hex[:6]}", visibility="RESTRICTED")
    for p in (hidden, private):
        r = tie(web, actor, type="RIVAL_OF", direction="BOTH", other_id=str(p["id"]))
        tie(web, crew, type="MEMBER_OF", direction="IN", other_id=str(p["id"]))
        error(world["lowweb"].patch(f"/relationships/{r['id']}", json={"role": "x"}), 404)
    with tx() as conn:
        assert len(groups.for_profile(conn, world["u"], actor["id"])) == 2
        assert groups.for_profile(conn, low, actor["id"]) == []
        assert groups.brief(conn, low, [crew["id"]])[crew["id"]]["member_count"] == 0
        # The claim is on the actor's own page, which more people read than the restricted one.
        said = [c["value"] for c in all_rows(conn, "SELECT value FROM claim WHERE profile_id = %s AND classification <= 'AMBER'", (actor["id"],))]
    assert said == ["An actor with a profile of their own"]
    net = world["lowweb"].get(f"/profiles/{actor['id']}/network?depth=2")
    assert [n["name"] for n in net.json()["nodes"]] == [actor["display_name"]] and net.json()["edges"] == []


def test_the_network_goes_one_or_two_steps_and_suggests_clusters(tx, world):
    web, u, actor, crew = world["web"], world["u"], world["actor"], world["crew"]
    with tx() as conn:
        knot = [make.profile(conn, u) for _ in range(4)]
    tie(web, actor, type="MEMBER_OF", direction="OUT", other_id=str(crew["id"]))
    tie(web, crew, type="MEMBER_OF", direction="IN", other_id=str(knot[0]["id"]))
    for a in range(4):
        for b in range(a):
            tie(web, knot[a], type="MET_WITH", direction="BOTH", other_id=str(knot[b]["id"]))
    tie(web, knot[0], type="RIVAL_OF", direction="BOTH", other_name="forge2")
    near, far = (web.get(f"/profiles/{crew['id']}/network?depth={d}").json() for d in (1, 2))
    assert len(near["nodes"]) == 3 and len(near["edges"]) == 2
    assert {n["id"] for n in far["nodes"] if n["profiled"]} == {str(p["id"]) for p in (*knot, actor, crew)}
    assert [n["name"] for n in far["nodes"] if not n["profiled"]] == ["forge2"]
    assert [n["id"] for n in far["nodes"] if n["centre"]] == [str(crew["id"])]
    ids = {n["id"] for n in far["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in far["edges"])
    assert [set(c["ids"]) for c in far["clusters"]] == [{str(p["id"]) for p in knot}] and "suggests" in far["clusters"][0]["explanation"]
    error(web.get(f"/profiles/{crew['id']}/network?depth=3"), 400)


# -- imports --------------------------------------------------------------------------------------------------

def start(web, profile, **body):
    r = web.post(f"/profiles/{profile['id']}/imports", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_roster_goes_through_review_and_creates_only_what_was_decided(tx, world):
    web, u, crew = world["web"], world["u"], world["crew"]
    tag = uuid.uuid4().hex[:6]
    tox = uuid.uuid4().hex * 2
    with tx() as conn:
        known = make.profile(conn, u, f"other_name_{tag}")
        conn.execute("INSERT INTO account (profile_id, type, value, norm, strong, created_by) VALUES (%s, 'TOX_PK', %s, %s, true, %s)",
                     (known["id"], tox, tox.upper(), u.id))
        hidden = make.profile(conn, u, f"secret_{tag}", classification="RED")
    text = (f"nick,role,since,tox_id,jabber\nlathe_{tag},coder,2026-01-02,{tox},\nnew_{tag},Affiliate,,,new_{tag}@example.test\n"
            f"secret_{tag},support,,,\nskip_{tag},member,,,\n")
    b = start(web, crew, source="ROSTER", text=text)
    assert b["state"] == "REVIEW" and b["item_id"] and len(b["ties"]) == 4
    by = {p["name"]: p for p in b["parties"]}
    strong = by[f"lathe_{tag}"]
    assert strong["match"]["id"] == str(known["id"]) and "strong" in strong["match_reason"] and strong["decision"] is None
    assert strong["identifiers"][0]["type"] == "TOX_PK" and strong["identifiers"][0]["also_on"][0]["id"] == str(known["id"])
    assert by[crew["display_name"]]["decision"] == "MATCH" and by[crew["display_name"]]["decided"]["id"] == str(crew["id"])

    at = f"/imports/{b['id']}"
    unseen = {p["name"]: p for p in world["lowweb"].get(at).json()["parties"]}[f"secret_{tag}"]
    assert by[f"secret_{tag}"]["match"]["id"] == str(hidden["id"])
    assert unseen["match"] is None and unseen["match_reason"] is None
    error(web.post(at + "/apply"), 409)
    with tx() as conn:
        assert one(conn, "SELECT 1 FROM profile WHERE display_name = %s", (f"new_{tag}",)) is None

    choice = {f"lathe_{tag}": "MATCH", f"new_{tag}": "NEW", f"secret_{tag}": "NAME_ONLY", f"skip_{tag}": "IGNORE"}
    b = web.put(at + "/decisions", json={"parties": [{"id": by[n]["id"], "decision": d} for n, d in choice.items()]}).json()
    assert [t["decision"] for t in b["ties"] if t["source_name"] == f"skip_{tag}"] == ["IGNORE"], "a tie goes with the name it needs"
    assert "ties have no decision" in " ".join(error(web.post(at + "/apply"), 409)["reasons"])
    web.put(at + "/decisions", json={"ties": [{"id": t["id"], "decision": "ACCEPT"} for t in b["ties"] if t["decision"] is None]})
    done = web.post(at + "/apply")
    assert done.status_code == 200 and done.json() == {"created": 1, "matched": 1, "ties": 3}, done.text
    with tx() as conn:
        seen = {r["other"]["name"]: r for r in groups.for_profile(conn, u, crew["id"])}
        assert seen[f"new_{tag}"]["other"]["id"] and seen[f"new_{tag}"]["type"] == "AFFILIATE_OF"
        assert seen[f"secret_{tag}"]["other"]["id"] is None, "an unmatched person stays a name"
        assert all(r["claim"]["confidence"] is None and not r["suggested"] for r in seen.values())
        assert str(seen[known["display_name"]]["valid_from"]) == "2026-01-02"
        assert value(conn, "SELECT count(*) FROM alias WHERE profile_id = %s AND norm = %s", (known["id"], f"lathe_{tag}")) == 1
        assert value(conn, "SELECT count(*) FROM account WHERE profile_id = %s", (seen[f"new_{tag}"]["other"]["id"],)) == 1
    error(web.post(at + "/apply"), 409)
    error(web.put(at + "/decisions", json={"ties": []}), 409)


def test_imports_that_are_refused(tx, world):
    web, crew, actor = world["web"], world["crew"], world["actor"]
    at = f"/profiles/{crew['id']}/imports"
    error(web.post(at, json={"source": "ROSTER"}), 400)
    error(web.post(at, json={"source": "STIX", "text": '{"type": "bundle", "obj'}), 400)
    error(web.post(at, json={"source": "CHAT", "text": "a: b"}), 400)
    error(web.post(f"/profiles/{actor['id']}/imports", json={"source": "STAFF_LIST", "text": "lathe - owner"}), 400)
    with tx() as conn:
        elsewhere = make.item(conn, actor, world["u"])
        before = value(conn, "SELECT count(*) FROM item WHERE profile_id = %s", (crew["id"],))
    error(web.post(at, json={"source": "ROSTER", "item_id": str(elsewhere["id"])}), 404)
    assert before == 0, "text that could not be read is not kept"
    b = start(web, crew, source="STAFF_LIST", text="lathe - owner\nforge2 - support\n")
    wrong = next(p for p in b["parties"] if p["name"] == "lathe")
    error(web.put(f"/imports/{b['id']}/decisions", json={"parties": [{"id": wrong["id"], "decision": "MATCH", "profile_id": str(crew["id"])}]}), 409)
    assert web.post(f"/imports/{b['id']}/discard").json() == {"created": 0, "matched": 0, "ties": 0}
    error(web.post(f"/imports/{b['id']}/apply"), 409)


def test_a_chat_suggests_who_talks_to_whom_and_no_membership(tx, world):
    web, u, crew, actor = world["web"], world["u"], world["crew"], world["actor"]
    with tx() as conn:
        chat = make.item(conn, crew, u, kind="CHAT", provenance_class="OPEN_GROUP")
        for key, name, who, aside in (("user111222", "lathe", actor["id"], False), ("user333444", "forge2", None, False),
                                      ("user555666", "passer", None, False), ("user777888", "child", None, True)):
            conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, profile_id, incidental, message_count) VALUES (%s, %s, %s, %s, %s, 4)",
                         (chat["id"], key, name, who, aside))
        said = [("user111222", None), ("user333444", 0), ("user111222", 1), ("user333444", 2), ("user555666", 0), ("user777888", 0)]
        for n, (key, reply) in enumerate(said):
            conn.execute("""INSERT INTO chat_message (item_id, seq, speaker, speaker_key, sent_at, body, clean, reply_to)
                            VALUES (%s, %s, %s, %s, '2026-03-01 10:00+00', 'ok', 'ok', %s)""", (chat["id"], n, key, key, reply))
    b = start(web, crew, source="CHAT", item_id=str(chat["id"]))
    by = {p["name"]: p for p in b["parties"]}
    assert set(by) == {"lathe", "forge2", "passer"} and by["lathe"]["match"]["id"] == str(actor["id"])
    assert by["forge2"]["identifiers"][0]["norm"] == "u:333444" and "not membership" in " ".join(b["notes"])
    (t,) = b["ties"]
    assert t["type"] == "COMMUNICATES_WITH" and {t["source_name"], t["target_name"]} == {"lathe", "forge2"}
    at = f"/imports/{b['id']}"
    web.put(at + "/decisions", json={"ties": [{"id": t["id"], "decision": "ACCEPT"}], "parties": [
        {"id": p["id"], "decision": "MATCH" if n == "lathe" else "NAME_ONLY"} for n, p in by.items()]})
    assert web.post(at + "/apply").json() == {"created": 0, "matched": 1, "ties": 1}
    with tx() as conn:
        (r,) = groups.for_profile(conn, u, actor["id"])
        assert r["suggested"] and r["claim"] is None and "answered" in r["explanation"]
        assert groups.for_profile(conn, u, crew["id"]) == []
    accepted = web.patch(f"/relationships/{r['id']}", json={"suggested": False}).json()
    assert accepted["suggested"] is False and accepted["claim"]["confidence"] is None


def test_a_telegram_export_becomes_a_reviewed_group_map(tx, world):
    web, u, crew = world["web"], world["u"], world["crew"]
    with tx() as conn:
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'Recorded for the test.', %s)", (key, u.id))
    people = {"user900111": f"lathe_{uuid.uuid4().hex[:5]}", "user900222": f"forge_{uuid.uuid4().hex[:5]}"}
    messages = [{"id": 50 + n, "type": "message", "date_unixtime": str(1772359200 + 60 * n), "from": people[k], "from_id": k, "text": f"message {n}",
                 **({"reply_to_message_id": 49 + n} if n else {})} for n, k in enumerate(list(people) * 3)]
    sent = web.post(f"/profiles/{crew['id']}/items/upload", data={"kind": "CHAT", "provenance_class": "OPEN_GROUP"},
                    files={"file": ("result.json", json.dumps({"name": "a", "messages": messages}), "application/json")})
    assert sent.status_code == 200, sent.text
    jobs.run_all()
    b = start(web, crew, source="CHAT", item_id=sent.json()["id"])
    assert len(b["ties"]) == 1 and {p["name"] for p in b["parties"]} == set(people.values())
    at = f"/imports/{b['id']}"
    web.put(at + "/decisions", json={"ties": [{"id": t["id"], "decision": "ACCEPT"} for t in b["ties"]],
                                     "parties": [{"id": p["id"], "decision": "NEW"} for p in b["parties"]]})
    assert web.post(at + "/apply").json() == {"created": 2, "matched": 0, "ties": 1}
    with tx() as conn:
        rows = all_rows(conn, """SELECT s.speaker, p.display_name, a.norm FROM chat_speaker s JOIN profile p ON p.id = s.profile_id
                                   JOIN account a ON a.profile_id = p.id WHERE s.item_id = %s""", (sent.json()["id"],))
        assert {(r["speaker"], r["display_name"], r["norm"]) for r in rows} == {(n, n, k.replace("user", "u:")) for k, n in people.items()}
    page = web.get(f"/profiles/{crew['id']}").json()
    assert page["relationships"] == [], "being in the channel is not membership"
