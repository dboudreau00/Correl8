"""Crew lists as people really paste them: what reads, what becomes of a line that does not, and a list pasted on an actor's page."""
from __future__ import annotations

import uuid

import make
import pytest
from api import Browser, error
from psycopg.types.json import Jsonb
from test_sandbox import run

from correl8 import groups, migrate
from correl8.db import all_rows, one


def read(tmp_path, text, source="STAFF_LIST", group="Crew A"):
    r = run(tmp_path, "roster", text, source=source, group=group)
    names = {p["key"]: p["name"] for p in r["parties"]}
    return [(names[t["source"]], t["role"], t["type"]) for t in r["ties"]], r["unread"]


def test_any_words_after_a_dash_are_a_role(tmp_path):
    ties, unread = read(tmp_path, "umber__lark - owner\nquartz__vole - money, cash-out\n* fescue__oak \u2013 runs the chat\nlarch__ten | drops\n")
    assert ties == [("umber__lark", "owner", "LEADS"), ("quartz__vole", "money, cash-out", "MEMBER_OF"),
                    ("fescue__oak", "runs the chat", "MEMBER_OF"), ("larch__ten", "drops", "MEMBER_OF")]
    assert unread == []


def test_the_side_the_rest_of_the_list_uses_decides(tmp_path):
    ties, unread = read(tmp_path, "owner - umber__lark\nsupport - fescue__oak\nmoney - quartz__vole\n")
    assert ("quartz__vole", "money", "MEMBER_OF") in ties and not unread


def test_names_alone_and_names_under_a_heading(tmp_path):
    ties, unread = read(tmp_path, "Crew A\number__lark\n\nMoney:\nquartz__vole\nlarch__ten\n")
    assert ties == [("umber__lark", "", "MEMBER_OF"), ("quartz__vole", "Money", "MEMBER_OF"), ("larch__ten", "Money", "MEMBER_OF")]
    assert unread == [], "the group's own name at the top is its name"


def test_prose_is_not_a_person_and_comes_back_word_for_word(tmp_path):
    lines = ["We have been working together since the spring of last year", "No refunds - if it is broken that is not our problem at all",
             "ask for larch ten"]
    ties, unread = read(tmp_path, "\n".join([*lines, "umber__lark - owner"]))
    assert [t[0] for t in ties] == ["umber__lark"] and unread == lines
    _, unread = read(tmp_path, "\n".join(f"nobody could read line {n} of this" for n in range(900)) + "\n" + "x y " * 500)
    assert len(unread) == 500 and all(len(line) <= 300 for line in unread)


def test_a_row_without_a_name_is_shown(tmp_path):
    ties, unread = read(tmp_path, "name,role\number__lark,owner\n,money\n,\n", "ROSTER")
    assert [t[0] for t in ties] == ["umber__lark"] and unread == ["role: money"]


def test_lines_are_counted_in_words_that_agree(tmp_path):
    r = run(tmp_path, "roster", '{"type": "bundle", "objects": [{"type": "threat-actor", "id": "threat-actor--1", "name": "a"}, '
                                '{"type": "relationship", "source_ref": "x", "target_ref": "y", "relationship_type": "uses"}]}', source="STIX")
    assert r["notes"] == ["1 other relationship was not about actors and was left out."]


# -- through the API -------------------------------------------------------------------------------------------

def good(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def start(web, profile, **body):
    return web.post(f"/profiles/{profile['id']}/imports", json=body)


@pytest.fixture
def world(tx):
    with tx() as conn:
        u = make.user(conn)
        actor = make.profile(conn, u, f"quartz__{uuid.uuid4().hex[:6]}")
        crew = make.profile(conn, u, f"Crew {uuid.uuid4().hex[:6]}", kind="GROUP")
    return {"u": u, "web": Browser(u), "actor": actor, "crew": crew}


def test_a_crew_list_pasted_on_an_actors_page_needs_a_group_and_makes_it(tx, world):
    web, actor = world["web"], world["actor"]
    name, listed = f"Tin Kestrel {uuid.uuid4().hex[:5]}", f"umber__lark - owner\n{actor['display_name']} - money, cash-out\n"
    assert "group" in error(start(web, actor, source="STAFF_LIST", text=listed), 400)["message"]
    b = good(start(web, actor, source="STAFF_LIST", text=listed, group=name))
    by = {p["name"]: p for p in b["parties"]}
    assert by[name]["decision"] == "NEW" and by[name]["kind"] == "GROUP", "its name was typed for that"
    assert by[actor["display_name"]]["decision"] == "MATCH" and by["umber__lark"]["decision"] is None
    assert {t["source_name"]: t["role"] for t in b["ties"]} == {"umber__lark": "owner", actor["display_name"]: "money, cash-out"}
    at = f"/imports/{b['id']}"
    good(web.put(at + "/decisions", json={"parties": [{"id": by["umber__lark"]["id"], "decision": "NAME_ONLY"}],
                                          "ties": [{"id": t["id"], "decision": "ACCEPT"} for t in b["ties"]]}))
    assert good(web.post(at + "/apply")) == {"created": 1, "matched": 0, "ties": 2}
    with tx() as conn:
        assert [(r["other"]["name"], r["role"]) for r in groups.for_profile(conn, world["u"], actor["id"])] == [(name, "money, cash-out")]


def test_a_group_that_exists_is_matched_by_the_name_given_and_a_group_page_takes_no_other(world):
    web, actor, crew = world["web"], world["actor"], world["crew"]
    b = good(start(web, actor, source="ROSTER", text="name,role\number__lark,coder\n", group=crew["display_name"]))
    party = next(p for p in b["parties"] if p["kind"] == "GROUP")
    assert party["decision"] == "MATCH" and party["decided"]["id"] == str(crew["id"])
    error(start(web, crew, source="STAFF_LIST", text="umber__lark - owner", group="Another crew"), 400)
    # A roster that names its groups itself needs none.
    b = good(start(web, actor, source="ROSTER", text="name,role,crew\number__lark,coder,Tin Kestrel\n"))
    assert {p["name"]: p["decision"] for p in b["parties"]} == {"umber__lark": None, "Tin Kestrel": None}


def test_lines_that_do_not_read_are_shown_and_corrected_in_place(tx, world):
    web, crew = world["web"], world["crew"]
    lines = ["Our people since the spring of last year", "umber__lark - owner", "write to larch ten about the money"]
    b = good(start(web, crew, source="STAFF_LIST", text="\n".join(lines)))
    assert b["unread"] == [lines[0], lines[2]] and not any("line" in n for n in b["notes"])
    at = f"/imports/{b['id']}"
    now = good(web.post(at + "/lines", json={"line": lines[2], "name": "larch ten", "role": "money"}))
    assert now["unread"] == [lines[0]]
    added = next(p for p in now["parties"] if p["name"] == "larch ten")
    assert added["decision"] is None and added["evidence"] == lines[2]
    tie = next(t for t in now["ties"] if t["source_name"] == "larch ten")
    assert (tie["target_name"], tie["type"], tie["role"], tie["decision"]) == (crew["display_name"], "MEMBER_OF", "money", None)
    assert good(web.post(at + "/lines", json={"line": lines[0], "name": None}))["unread"] == []
    error(web.post(at + "/lines", json={"line": lines[0], "name": "larch ten"}), 404)
    error(web.post(at + "/lines", json={"line": "never there", "name": "x"}), 404)
    with tx() as conn:
        low = make.user(conn, "VIEWER")
        said = [r["detail"] for r in all_rows(conn, "SELECT detail FROM ledger WHERE object_id = %s AND action = 'IMPORT_LINE_SETTLED' ORDER BY seq",
                                              (b["id"],))]
    assert [d["added"] for d in said] == [True, False]
    error(Browser(low).post(at + "/lines", json={"line": lines[0], "name": None}), 403)
    good(web.post(at + "/discard"))
    error(web.post(at + "/lines", json={"line": lines[0], "name": None}), 409)


def test_a_corrected_line_is_matched_like_any_other(tx, world):
    web, u, crew = world["web"], world["u"], world["crew"]
    with tx() as conn:
        known = make.profile(conn, u, f"larch__{uuid.uuid4().hex[:6]}")
        hidden = make.profile(conn, u, f"fescue__{uuid.uuid4().hex[:6]}", classification="RED")
        other = make.user(conn, clearance="AMBER")
    low = Browser(other)
    b = good(start(low, crew, source="STAFF_LIST", text="umber__lark - owner\nask the first one\nask the second one"))
    at = f"/imports/{b['id']}/lines"
    now = good(low.post(at, json={"line": "ask the first one", "name": known["display_name"], "role": "boss"}))
    assert next(p for p in now["parties"] if p["name"] == known["display_name"])["match"]["id"] == str(known["id"])
    assert next(t for t in now["ties"] if t["source_name"] == known["display_name"])["type"] == "LEADS"
    now = good(low.post(at, json={"line": "ask the second one", "name": hidden["display_name"]}))
    assert next(p for p in now["parties"] if p["name"] == hidden["display_name"])["match"] is None, "it says nothing about a closed profile"
    again = web.get(f"/imports/{b['id']}").json()
    assert next(p for p in again["parties"] if p["name"] == hidden["display_name"])["match"] is None


def test_unread_lines_go_with_the_text_they_came_from(tx, world):
    web, crew = world["web"], world["crew"]
    b = good(start(web, crew, source="STAFF_LIST", text="umber__lark - owner\nsomething nobody can read"))
    assert b["unread"]
    with tx() as conn:
        conn.execute("UPDATE item SET purged_at = now(), text_body = '' WHERE id = %s", (b["item_id"],))
    assert good(web.get(f"/imports/{b['id']}"))["unread"] == []


# -- the schema ------------------------------------------------------------------------------------------------

def test_the_migration_reaches_a_database_that_holds_imports(tx, scratch, connect, monkeypatch):
    """An installation from before 0026, with an import under review in it."""
    app, owner = scratch
    files = migrate.migration_files()
    (mine,) = [f for f in files if f[0].startswith("0026")]
    with connect(owner) as conn:
        conn.execute("DROP TABLE first_steps_hidden")
        conn.execute("ALTER TABLE import_batch DROP COLUMN unread")
        conn.execute("DELETE FROM schema_migration WHERE name = %s", (mine[0],))
        u = make.user(conn)
        p = make.profile(conn, u, kind="GROUP")
        i = make.item(conn, p, u, "POSSIBLE")
        conn.execute("INSERT INTO import_batch (profile_id, source, item_id, notes, created_by) VALUES (%s, 'STAFF_LIST', %s, %s, %s)",
                     (p["id"], i["id"], Jsonb(["1 lines did not read as a person and a role."]), u.id))
    assert migrate.migrate(owner, app) == [mine[0]]
    with connect(app) as conn:
        assert one(conn, "SELECT unread, state FROM import_batch") == {"unread": [], "state": "REVIEW"}
        conn.execute("INSERT INTO first_steps_hidden (user_id) VALUES (%s)", (u.id,))
        conn.execute("DELETE FROM first_steps_hidden")
