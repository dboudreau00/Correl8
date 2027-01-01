"""Profiles through HTTP: list, page, duplicates, identifiers, access, merge and split, and what stays hidden."""
from __future__ import annotations

import csv
import io
import os
import uuid

import make
from api import Browser, browser, error

from correl8 import claims, store
from correl8.db import all_rows, one, value


def word() -> str:
    return "q" + uuid.uuid4().hex[:14]


def tox() -> str:
    return (uuid.uuid4().hex + uuid.uuid4().hex).upper()


def new(b: Browser, **more) -> str:
    body = {"kind": "INDIVIDUAL", "display_name": word(), "subject_basis": "Sells access to networks, in this story.",
            "classification": "AMBER"} | more
    r = b.post("/profiles", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def page(b: Browser, pid) -> dict:
    r = b.get(f"/profiles/{pid}")
    assert r.status_code == 200, r.text
    return r.json()


def table(response) -> list[list[str]]:
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"].startswith("attachment")
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))


def material(tx, pid, user, **more) -> dict:
    with tx() as conn:
        return make.item(conn, one(conn, "SELECT * FROM profile WHERE id = %s", (pid,)), user, **more)


def graded(tx, pid, user, *items, section="OVERVIEW", label="Role", **more) -> dict:
    with tx() as conn:
        c = make.claim(conn, {"id": pid}, user, *items, section=section, label=label, **more)
        make.grade(conn, user, c, "MODERATE")
        return c


def test_create_open_and_list(tx):
    b = browser()
    name, alias, key, tag = word(), word(), tox(), word()
    pid = new(b, display_name=name, aliases=[alias], roles=["Broker"], languages=["ru"],
              identifiers=[{"type": "TOX_PK", "value": key}, {"type": "TELEGRAM_USER", "value": f"@{word()}"}])
    got = page(b, pid)
    assert got["profile"]["display_name"] == name and got["profile"]["aliases"] == [alias] and got["profile"]["work_state"] == "DRAFT"
    assert got["profile"]["can_write"] and got["profile"]["can_manage"] and got["profile"]["merges"] == []
    assert {a["type"] for a in got["accounts"]} == {"TOX_PK", "TELEGRAM_USER"} and got["accounts"][0]["strong"]
    assert got["gates"] and got["behaviour"] == [] and got["ideology"] == {"motivations": []} and not got["attribution"]["identity_locked"]
    page(b, pid)
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE profile_id = %s AND action = 'PROFILE_OPENED'", (pid,)) == 1

    assert b.patch(f"/profiles/{pid}", json={"tags": [tag], "summary": "Seen on two forums."}).status_code == 204
    found = b.get("/profiles", params={"tag": tag, "language": "RU", "sort": "-completeness", "min_completeness": 1}).json()
    assert found["total"] == 1 and found["rows"][0]["id"] == pid and found["rows"][0]["completeness"] > 0
    assert b.get("/profiles", params={"tag": tag, "min_completeness": 100}).json() == {"rows": [], "total": 0}
    hit = b.get("/profiles", params={"q": alias[:10]}).json()["rows"]
    assert [h["id"] for h in hit] == [pid] and hit[0]["match"] == f"alias {alias}"
    rows = table(b.get("/profiles.csv", params={"tag": tag}))
    assert rows[0][:3] == ["id", "kind", "name"] and rows[1][0] == pid and len(rows) == 2
    error(b.get("/profiles", params={"sort": "name; drop"}), 400, "invalid")
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'PROFILES_EXPORTED' AND actor_id = %s", (b.user.id,)) == 1


def test_duplicates_are_shown_only_to_those_who_may_open_them(tx):
    b, key, name = browser(), tox(), word()
    first = new(b, display_name=name, classification="RED", identifiers=[{"type": "TOX_PK", "value": key}])
    same = {"kind": "INDIVIDUAL", "display_name": word(), "subject_basis": "A second sighting of the same key.",
            "identifiers": [{"type": "TOX_PK", "value": key}]}
    e = error(b.post("/profiles", json=same), 409, "duplicate")
    assert [s["id"] for s in e["similar"]] == [first] and e["reasons"]
    error(b.post("/profiles", json=same | {"identifiers": [], "display_name": name.upper()}), 409, "duplicate")
    assert [s["id"] for s in b.get("/profiles/similar", params={"name": name}).json()] == [first]
    assert b.post("/profiles", json=same | {"force": True}).status_code == 200
    e = error(b.post("/profiles", json=same | {"identifiers": [{"type": "TOX_PK", "value": "ABC"}]}), 400, "invalid")
    assert "Tox" in e["reasons"][0]
    # Somebody not cleared for RED learns nothing from trying the same name.
    low = browser(clearance="AMBER")
    assert low.get("/profiles/similar", params={"name": name}).json() == []
    new(low, display_name=name)


def test_what_a_reader_may_not_open_stays_hidden(tx):
    owner = browser()
    pid, secret = new(owner), word()
    linked = material(tx, pid, owner.user)
    material(tx, pid, owner.user, classification="RED", title=f"Red {secret}")
    graded(tx, pid, owner.user, linked, section="BEHAVIOUR", label=f"Habit {secret}", stance="INFERRED")

    other = browser(clearance="AMBER", sections=())
    got = page(other, pid)
    assert got["behaviour"] is None and got["ideology"] is None and got["attribution"]["identity_locked"]
    assert [i["id"] for i in got["items"]] == [str(linked["id"])] and got["claims"] == []
    assert secret not in str(got), "neither the restricted claim nor the item above clearance is named"
    assert other.get("/profiles", params={"q": secret}).json()["total"] == 0
    assert owner.get("/profiles", params={"q": secret}).json()["total"] == 1
    history = other.get(f"/profiles/{pid}/history").json()
    assert history["total"] == len(history["rows"]) and secret not in str(history)
    assert secret in str(owner.get(f"/profiles/{pid}/history").json())
    for url in (f"/profiles/{pid}/timeline", f"/profiles/{pid}/export.csv?table=claims", f"/profiles/{pid}/export.csv?table=evidence",
                f"/profiles/{pid}/export.csv?table=timeline"):
        assert secret not in other.get(url).text, url
    assert secret in owner.get(f"/profiles/{pid}/timeline").text
    error(other.get("/profiles", params={"motivation": "ideology"}), 403)

    closed = new(owner, visibility="RESTRICTED", classification="AMBER")
    for url in (f"/profiles/{closed}", f"/profiles/{closed}/timeline", f"/profiles/{closed}/history", f"/profiles/{closed}/avatar",
                f"/profiles/{closed}/export.csv?table=claims", f"/profiles/{closed}/access"):
        error(other.get(url), 404, "not_found")
    assert closed not in str(other.get("/profiles", params={"limit": 200}).json())


def test_access_and_who_may_change_it(tx):
    owner, analyst, viewer = browser(), browser(clearance="AMBER"), browser("VIEWER")
    pid = new(owner)
    error(analyst.patch(f"/profiles/{pid}", json={"classification": "GREEN"}), 403)
    error(analyst.patch(f"/profiles/{pid}", json={"visibility": "RESTRICTED"}), 403)
    error(analyst.patch(f"/profiles/{pid}", json={"owner_id": str(analyst.user.id)}), 403)
    error(analyst.get(f"/profiles/{pid}/access"), 403)
    assert analyst.patch(f"/profiles/{pid}", json={"status": "DORMANT"}).status_code == 204
    error(viewer.patch(f"/profiles/{pid}", json={"status": "ACTIVE"}), 403)
    assert not page(viewer, pid)["profile"]["can_write"]

    assert owner.patch(f"/profiles/{pid}", json={"visibility": "RESTRICTED"}).status_code == 204
    error(analyst.get(f"/profiles/{pid}"), 404)
    r = owner.put(f"/profiles/{pid}/access", json={"people": [{"user_id": str(analyst.user.id), "can_write": False}]})
    assert r.status_code == 200 and r.json()["people"][0]["name"] == analyst.user.name
    assert owner.get(f"/profiles/{pid}/access").json() == r.json()
    assert page(analyst, pid)["profile"]["can_write"] is False
    error(analyst.patch(f"/profiles/{pid}", json={"status": "ACTIVE"}), 403)
    error(owner.put(f"/profiles/{pid}/access", json={"people": [{"user_id": str(uuid.uuid4())}]}), 400, "invalid")
    # A label above what somebody holds would lock them out without a word, so it is said.
    with tx() as conn:
        conn.execute("UPDATE profile SET classification = 'RED' WHERE id = %s", (pid,))
    error(owner.put(f"/profiles/{pid}/access", json={"people": [{"user_id": str(analyst.user.id)}]}), 409, "conflict")
    error(owner.patch(f"/profiles/{pid}", json={"owner_id": str(analyst.user.id)}), 409, "conflict")


def test_names_and_identifiers(tx):
    b = browser()
    pid, other, key = new(b), new(b), tox()
    alias = b.post(f"/profiles/{pid}/aliases", json={"value": "Night Heron", "note": "on the forum"}).json()
    assert b.post(f"/profiles/{pid}/aliases", json={"value": "night  heron"}).json()["id"] == alias["id"]
    assert b.delete(f"/aliases/{alias['id']}").status_code == 204

    assert b.post(f"/profiles/{other}/accounts", json={"type": "TOX_PK", "value": key}).status_code == 200
    a = b.post(f"/profiles/{pid}/accounts", json={"type": "TOX_PK", "value": key, "platform": "Forum"}).json()
    assert a["strong"] and [p["id"] for p in a["shared_with"]] == [other] and a["type_label"]
    assert b.post(f"/profiles/{pid}/accounts", json={"type": "TOX_PK", "value": key.lower()}).json()["id"] == a["id"]
    error(b.post(f"/profiles/{pid}/accounts", json={"type": "TOX_PK", "value": "not a key"}), 400, "invalid")
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'SHARED_IDENTIFIER' AND profile_id = %s", (pid,)) == 1

    assert b.patch(f"/accounts/{a['id']}", json={"control": "CONFIRMED", "last_seen": "2026-12-01"}).json()["control"] == "CONFIRMED"
    error(b.patch(f"/accounts/{a['id']}", json={"first_seen": "2026-12-20"}), 400, "invalid")
    assert b.post(f"/profiles/{pid}/accounts/reviewed").status_code == 204
    assert page(b, pid)["profile"]["accounts_reviewed_at"]

    # A grade that rested on the identifier drops when the identifier goes.
    sources = [material(tx, pid, b.user, state="SEALED"), material(tx, pid, b.user)]
    claim = graded(tx, pid, b.user, *sources, section="IDENTITY", label="Real name")
    with tx() as conn:
        for statement in ("One person runs both accounts.", "Two people share them."):
            conn.execute("INSERT INTO hypothesis (profile_id, statement, created_by) VALUES (%s, %s, %s)", (pid, statement, b.user.id))
        claims.second_review(conn, make.user(conn, "REVIEWER"), claim["id"])
        assert make.grade(conn, b.user, claim, "HIGH")["confidence"] == "HIGH"
    assert b.delete(f"/accounts/{a['id']}").status_code == 204
    with tx() as conn:
        assert value(conn, "SELECT confidence FROM claim WHERE id = %s", (claim["id"],)) == "MODERATE"


def test_export_tables_and_a_file_that_stopped_matching(tx):
    b = browser()
    pid = new(b, aliases=["=HYPERLINK(1)"])
    for name in ("identifiers", "claims", "evidence", "timeline", "relationships"):
        assert table(b.get(f"/profiles/{pid}/export.csv", params={"table": name}))[0]
    assert "'=HYPERLINK(1)" in [r[3] for r in table(b.get(f"/profiles/{pid}/export.csv?table=identifiers"))]
    error(b.get(f"/profiles/{pid}/export.csv?table=ledger"), 400, "invalid")
    material(tx, pid, b.user, integrity_failed_at="2026-12-01T00:00:00Z")
    error(b.get(f"/profiles/{pid}/export.csv?table=evidence"), 409, "conflict")


def picture(tx, tmp_path, pid, user, **more) -> dict:
    data = b"RIFF" + os.urandom(60)          # stands in for the re-encoded copy: only its bytes and type matter here
    path = tmp_path / word()
    path.write_bytes(data)
    with open(path, "rb") as f:
        received = store.receive(f)
    with tx() as conn:
        shown = store.put(conn, received, where="possibles", media_type="image/webp", filename=None, created_by=user.id)
    os.unlink(received.path)
    return material(tx, pid, user, display_blob_id=shown["id"], **more) | {"data": data}


def test_avatar(tx, tmp_path):
    b = browser()
    pid = new(b)
    error(b.get(f"/profiles/{pid}/avatar"), 404, "not_found")
    item = picture(tx, tmp_path, pid, b.user, classification="RED")
    assert b.patch(f"/profiles/{pid}", json={"avatar_item_id": str(item["id"])}).status_code == 204
    r = b.get(f"/profiles/{pid}/avatar")
    assert r.status_code == 200 and r.content == item["data"] and r.headers["content-type"] == "image/webp"
    assert page(b, pid)["profile"]["avatar"]
    low = browser(clearance="AMBER")
    assert not page(low, pid)["profile"]["avatar"]
    error(low.get(f"/profiles/{pid}/avatar"), 404, "not_found")
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'ITEM_IMAGE_SHOWN' AND object_id = %s", (item["id"],)) == 1
    elsewhere = material(tx, new(b), b.user)
    error(b.patch(f"/profiles/{pid}", json={"avatar_item_id": str(elsewhere["id"])}), 400, "invalid")


def filled(tx, b: Browser, **more) -> tuple[str, dict]:
    """A profile with one of everything a merge or a split moves."""
    pid = new(b, **more)
    alias = b.post(f"/profiles/{pid}/aliases", json={"value": word()}).json()
    account = b.post(f"/profiles/{pid}/accounts", json={"type": "TOX_PK", "value": tox()}).json()
    item = material(tx, pid, b.user)
    claim = graded(tx, pid, b.user, item, label=f"Role {word()}")
    note = b.post(f"/profiles/{pid}/notes", json={"body": "Check the second key."}).json()
    task = b.post(f"/profiles/{pid}/tasks", json={"title": "Ask about the second key"}).json()
    return pid, {"alias": alias["id"], "account": account["id"], "item": str(item["id"]), "claim": str(claim["id"]),
                 "note": note["id"], "task": task["id"]}


def owned(tx, pid) -> dict:
    with tx() as conn:
        return {t: sorted(str(r["id"]) for r in all_rows(conn, f"SELECT id FROM {t} WHERE profile_id = %s", (pid,)))
                for t in ("alias", "account", "item", "claim", "note", "task")}


def test_merge_moves_everything_and_undo_puts_it_back(tx):
    b = browser()
    winner, _ = filled(tx, b)
    loser, moved = filled(tx, b, classification="RED")
    before = owned(tx, winner), owned(tx, loser)
    body = {"loser_id": loser, "reason": "The same key signs both."}
    error(b.stale().post(f"/profiles/{winner}/merge", json=body), 403, "confirm")
    with tx() as conn:
        conn.execute("UPDATE session SET mfa_at = now() WHERE id = %s", (b.user.session_id,))
    error(browser().post(f"/profiles/{winner}/merge", json=body), 403, "refused")        # not the owner of either
    assert b.post(f"/profiles/{winner}/merge", json=body).status_code == 204

    after = owned(tx, winner)
    assert all(moved[t] in after[t] for t in moved) and owned(tx, loser) == {t: [] for t in moved}
    got = page(b, winner)
    assert got["profile"]["classification"] == "RED" and got["profile"]["accounts_reviewed_at"] is None
    merge = got["profile"]["merges"][0]
    assert merge["loser"]["id"] == loser and not merge["reversed"]
    assert page(b, loser)["profile"]["merged_into"]["id"] == winner
    assert loser not in str(b.get("/profiles", params={"limit": 200}).json()["rows"])
    error(b.patch(f"/profiles/{loser}", json={"status": "DORMANT"}), 409, "conflict")

    assert b.post(f"/merges/{merge['id']}/undo").status_code == 204
    assert (owned(tx, winner), owned(tx, loser)) == before
    got = page(b, winner)
    assert got["profile"]["classification"] == "AMBER" and got["profile"]["merges"][0]["reversed"]
    assert page(b, loser)["profile"]["merged_into"] is None
    error(b.post(f"/merges/{merge['id']}/undo"), 409, "conflict")


def test_a_merge_never_opens_a_restricted_profile(tx):
    b, friend = browser(), browser()
    open_, _ = filled(tx, b)
    closed = new(b, visibility="RESTRICTED")
    e = error(b.post(f"/profiles/{open_}/merge", json={"loser_id": closed, "reason": "Same."}), 409, "conflict")
    assert "restricted" in e["message"]
    # Restricted too, but shared with somebody who could not open the other one.
    assert b.patch(f"/profiles/{open_}", json={"visibility": "RESTRICTED"}).status_code == 204
    b.put(f"/profiles/{open_}/access", json={"people": [{"user_id": str(friend.user.id)}]})
    error(b.post(f"/profiles/{open_}/merge", json={"loser_id": closed, "reason": "Same."}), 409, "conflict")
    b.put(f"/profiles/{open_}/access", json={"people": []})
    assert b.post(f"/profiles/{open_}/merge", json={"loser_id": closed, "reason": "Same."}).status_code == 204


def test_split_keeps_claims_with_their_material(tx):
    b = browser()
    pid, ids = filled(tx, b, visibility="RESTRICTED", classification="RED")
    body = {"display_name": word(), "subject_basis": "A second person used the same account.", "account_ids": [ids["account"]],
            "claim_ids": [ids["claim"]]}
    e = error(b.post(f"/profiles/{pid}/split", json=body), 409, "conflict")
    assert "rests on" in e["reasons"][0]
    assert owned(tx, pid)["claim"] == [ids["claim"]] and ids["account"] in owned(tx, pid)["account"], "nothing moved"
    error(b.post(f"/profiles/{pid}/split", json=body | {"item_ids": [str(uuid.uuid4())]}), 404, "not_found")

    r = b.post(f"/profiles/{pid}/split", json=body | {"item_ids": [ids["item"]]})
    assert r.status_code == 200, r.text
    made = page(b, r.json()["id"])
    assert made["profile"]["classification"] == "RED" and made["profile"]["visibility"] == "RESTRICTED"
    assert [c["id"] for c in made["claims"]] == [ids["claim"]] and [i["id"] for i in made["items"]] == [ids["item"]]
    assert [a["id"] for a in made["accounts"]] == [ids["account"]]
    assert page(b, pid)["claims"] == [] and page(b, pid)["items"] == []
