"""Notes, tasks, views, compare, home and search through HTTP, and what they leave out."""
from __future__ import annotations

import uuid

import make
from api import Browser, browser, error

from correl8 import ledger
from correl8.db import one, value


def word() -> str:
    return "w" + uuid.uuid4().hex[:14]


def tox() -> str:
    return (uuid.uuid4().hex + uuid.uuid4().hex).upper()


def new(b: Browser, **more) -> str:
    body = {"kind": "INDIVIDUAL", "display_name": word(), "subject_basis": "Sells access to networks, in this story."} | more
    r = b.post("/profiles", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def material(tx, pid, user, identifier=None, **more) -> dict:
    with tx() as conn:
        item = make.item(conn, one(conn, "SELECT * FROM profile WHERE id = %s", (pid,)), user, **more)
        if identifier:
            conn.execute("INSERT INTO item_identifier (item_id, type, value, norm, strong) VALUES (%s, 'TOX_PK', %s, %s, true)",
                         (item["id"], identifier, identifier))
    return item


def test_notes_and_tasks(tx):
    b, reader, outsider = browser(), browser("VIEWER"), browser(clearance="GREEN")
    pid = new(b)
    note = b.post(f"/profiles/{pid}/notes", json={"body": "  Ask about the escrow.  "}).json()
    assert note["body"] == "Ask about the escrow." and note["by"]["name"] == b.user.name
    error(reader.post(f"/profiles/{pid}/notes", json={"body": "x"}), 403)
    error(outsider.delete(f"/notes/{note['id']}"), 404, "not_found")

    e = error(b.post(f"/profiles/{pid}/tasks", json={"title": "Check", "assignee_id": str(outsider.user.id)}), 409, "conflict")
    assert "cannot open" in e["message"]
    task = b.post(f"/profiles/{pid}/tasks", json={"title": "Check the wallet", "due": "2027-01-10",
                                                    "assignee_id": str(b.user.id)}).json()
    assert task["profile"]["id"] == pid and task["assignee"]["id"] == str(b.user.id) and task["done_at"] is None
    assert [t["id"] for t in b.get("/tasks", params={"mine": True}).json()] == [task["id"]]
    assert outsider.get("/tasks").json() == [] or task["id"] not in str(outsider.get("/tasks").json())
    assert b.patch(f"/tasks/{task['id']}", json={"done": True}).json()["done_at"]
    assert b.get("/tasks", params={"mine": True}).json() == []
    assert [t["id"] for t in b.get("/tasks", params={"mine": True, "done": True}).json()] == [task["id"]]
    page = b.get(f"/profiles/{pid}").json()
    assert [n["id"] for n in page["notes"]] == [note["id"]] and [t["id"] for t in page["tasks"]] == [task["id"]]
    assert b.delete(f"/notes/{note['id']}").status_code == 204
    assert b.get(f"/profiles/{pid}").json()["notes"] == []


def test_saved_views():
    b, other, reader = browser(), browser(), browser("VIEWER")
    mine = b.post("/views", json={"name": "Brokers", "kind": "INDIVIDUAL", "params": {"role": "broker"}}).json()
    assert mine["mine"] and mine["params"] == {"role": "broker"} and not mine["shared"]
    ours = b.post("/views", json={"name": "Crews", "kind": "GROUP", "params": {}, "shared": True}).json()
    seen = {v["id"]: v for v in other.get("/views").json()}
    assert ours["id"] in seen and mine["id"] not in seen and seen[ours["id"]]["mine"] is False
    error(other.delete(f"/views/{ours['id']}"), 404, "not_found")
    error(reader.post("/views", json={"name": "All", "kind": "GROUP", "params": {}, "shared": True}), 403)
    assert b.delete(f"/views/{ours['id']}").status_code == 204


def test_compare(tx):
    b, key, name = browser(), tox(), word()
    first = new(b, display_name=name, aliases=["night heron"], identifiers=[{"type": "TOX_PK", "value": key}])
    second = new(b, display_name=name + "x", aliases=["Night Heron"], identifiers=[{"type": "TOX_PK", "value": key}], force=True)
    group = uuid.uuid4()
    x, y = material(tx, first, b.user, group=group), material(tx, second, b.user, group=group)
    got = b.get("/compare", params={"a": first, "b": second}).json()
    assert got["a"]["id"] == first and got["b"]["id"] == second and got["style"] is None and got["previous_merge"] is None
    assert [a["norm"] for a in got["shared_accounts"]] == [key] and got["shared_aliases"] == ["night heron"]
    assert got["similar_aliases"][0] == {"a": name, "b": name + "x"}
    assert [(p["a"]["id"], p["b"]["id"]) for p in got["shared_sources"]] == [(str(x["id"]), str(y["id"]))]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'PROFILES_COMPARED' AND actor_id = %s", (b.user.id,)) == 2
    error(b.get("/compare", params={"a": first, "b": first}), 400, "invalid")
    closed = new(b, visibility="RESTRICTED")
    error(browser().get("/compare", params={"a": first, "b": closed}), 404, "not_found")


def test_search_finds_by_any_of_it_and_only_what_may_be_opened(tx):
    b, low = browser(), browser(clearance="AMBER", sections=())
    open_key, red_key, mark, handle = tox(), tox(), word(), word()
    pid = new(b, identifiers=[{"type": "TOX_PK", "value": open_key}, {"type": "HANDLE", "value": handle}])
    red = new(b, display_name=f"red {mark}", classification="RED", identifiers=[{"type": "TOX_PK", "value": red_key}])
    item = material(tx, pid, b.user, identifier=open_key, title=f"Thread {mark}", text_body=f"they mention {mark} here")
    material(tx, pid, b.user, identifier=open_key, title=f"Sealed away {mark}", classification="RED")
    r = b.post("/events", json={"title": f"Sale {mark}", "kind": "SALE", "starts_on": "2026-12-01", "precision": "DAY",
                                  "classification": "AMBER", "participants": [{"profile_id": pid, "part": "seller"}]})
    assert r.status_code == 200, r.text

    got = b.get("/search", params={"q": mark}).json()
    assert {p["id"] for p in got["profiles"]} == {pid, red} and got["totals"] == {"actors": 2, "groups": 0, "events": 1, "items": 2}
    assert next(p for p in got["profiles"] if p["id"] == red)["match"] == "name"
    assert got["events"][0]["title"] == f"Sale {mark}" and got["items"][0]["profile"]["id"] == pid
    assert b.get("/search", params={"q": open_key}).json()["identifiers"][0]["profiles"][0]["id"] == pid

    seen = low.get("/search", params={"q": mark}).json()
    assert [p["id"] for p in seen["profiles"]] == [pid] and [i["id"] for i in seen["items"]] == [str(item["id"])]
    assert seen["totals"] == {"actors": 1, "groups": 0, "events": 1, "items": 1} and "Sealed away" not in str(seen) and red not in str(seen)

    pasted = f"Contact me\nTox: {open_key}\n{red_key}\n{handle}\nthanks"
    hits = {h["norm"]: h for h in b.post("/search/identifiers", json={"text": pasted}).json()}
    assert hits[open_key]["items"] == 2 and hits[open_key]["profiles"][0]["id"] == pid and hits[open_key]["strong"]
    assert hits[red_key]["profiles"][0]["id"] == red and hits[handle]["profiles"][0]["id"] == pid
    hidden = {h["norm"]: h for h in low.post("/search/identifiers", json={"text": pasted}).json()}
    assert hidden[open_key]["items"] == 1 and all(h["profiles"] == [] for h in hidden.values() if h["norm"] == red_key)
    with tx() as conn:
        row = one(conn, "SELECT detail FROM ledger WHERE action = 'IDENTIFIERS_SEARCHED' AND actor_id = %s LIMIT 1", (b.user.id,))
        assert open_key not in str(row["detail"]), "what was pasted is not kept"

    timeline = b.get(f"/profiles/{pid}/timeline").json()
    assert {"EVENT", "EVIDENCE", "ACCOUNT"} <= {e["kind"] for e in timeline} and timeline[0]["at"] >= timeline[-1]["at"]
    assert next(e for e in timeline if e["kind"] == "EVENT")["precision"] == "day"


def test_why_a_profile_was_reopened_is_told_only_to_those_who_may_read_the_claim(tx):
    b, low = browser(), browser(clearance="AMBER", sections=())
    pid = new(b)
    item = material(tx, pid, b.user)
    with tx() as conn:
        make.claim(conn, {"id": pid}, b.user, item, section="BEHAVIOUR", label="Quarrels often", stance="INFERRED")
        conn.execute("UPDATE profile SET work_state = 'REOPENED' WHERE id = %s", (pid,))
        ledger.record(conn, b.user, "PROFILE_REOPENED", "profile", pid, pid, reason="“Quarrels often” was withdrawn")
    assert "Quarrels often" in b.get(f"/profiles/{pid}").json()["profile"]["reopened_reason"]
    for url in (f"/profiles/{pid}", f"/profiles/{pid}/history"):
        assert "Quarrels often" not in low.get(url).text, url
    assert low.get(f"/profiles/{pid}").json()["profile"]["reopened_reason"]


def test_home(tx):
    b = browser()
    pid = new(b)
    item = material(tx, pid, b.user, state="POSSIBLE", retention_until="2027-01-05T00:00:00Z")
    b.post(f"/profiles/{pid}/tasks", json={"title": "Judge the possible", "assignee_id": str(b.user.id)})
    with tx() as conn:
        conn.execute("UPDATE profile SET work_state = 'REOPENED' WHERE id = %s", (pid,))
    home = b.get("/home").json()
    assert set(home) == {"tasks", "reviews", "reopened", "recent", "possibles", "expiring", "events", "totals"}
    assert [t["title"] for t in home["tasks"]] == ["Judge the possible"] and home["reopened"][0]["id"] == pid
    assert home["possibles"]["total"] >= 1 and str(item["id"]) in str(home["expiring"]["rows"])
    assert home["totals"]["actors"] >= 1 and home["recent"]
    low = browser(clearance="GREEN")
    assert pid not in str(low.get("/home").json())
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'HOME_OPENED' AND actor_id = %s", (b.user.id,)) == 1
