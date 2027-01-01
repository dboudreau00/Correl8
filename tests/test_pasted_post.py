"""A post pasted into New actor is kept, and what was read from it rests on it."""
from __future__ import annotations

import uuid

from api import browser, error

from correl8.db import all_rows, value


def good(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def new(web, name=None, **more):
    return web.post("/profiles", json={"kind": "INDIVIDUAL", "display_name": name or f"quartz__{uuid.uuid4().hex[:6]}",
                                       "subject_basis": "Sells access to networks, in this story."} | more)


def test_a_pasted_post_is_kept_and_what_was_read_from_it_rests_on_it(tx):
    web, tag = browser(), uuid.uuid4().hex[:8]
    post = f"Hello all, back after a break.\nJabber: vole_{tag}@jabber.example.test\nEscrow through the board only, order 9999999999990017.\nvole_{tag}"
    given = [{"type": "JABBER", "value": f"vole_{tag}@jabber.example.test"}, {"type": "TELEGRAM_USER", "value": f"Vole_{tag}"},
             {"type": "EMAIL", "value": f"elsewhere_{tag}@example.test"}, {"type": "DISCORD_ID", "value": "999999999999001"}]
    made = good(new(web, identifiers=given, text=post, source_url="https://board.example.test/thread/9", written_by_subject=True))
    page = good(web.get(f"/profiles/{made['id']}"))
    (item,) = page["items"]
    assert item["state"] == "POSSIBLE" and item["kind"] == "TEXT" and item["title"] == "Hello all, back after a break."
    assert item["source_url"] == "https://board.example.test/thread/9"
    assert good(web.get(f"/items/{item['id']}"))["written_by_subject"] is True
    by = {a["type"]: a["item_id"] for a in page["accounts"]}
    assert by == {"JABBER": item["id"], "TELEGRAM_USER": item["id"], "EMAIL": None, "DISCORD_ID": None}, \
        "one that is not in the text, or is only part of a longer word there, has no source"
    with tx() as conn:
        said = [r["action"] for r in all_rows(conn, "SELECT action FROM ledger WHERE profile_id = %s ORDER BY seq", (made["id"],))]
    assert said[:2] == ["PROFILE_CREATED", "ITEM_ADDED"] and said.count("ACCOUNT_ADDED") == 4


def test_a_post_is_kept_only_with_the_profile_and_not_by_a_viewer(tx):
    web, name = browser(), f"quartz__{uuid.uuid4().hex[:6]}"
    count = "SELECT count(*) FROM item WHERE text_body = %s"
    words = f"A post of its own {uuid.uuid4().hex}"
    error(new(web, name, text=words, identifiers=[{"type": "EMAIL", "value": "not one"}]), 400)
    error(new(web, name, text=words, source_url="javascript:alert(1)"), 400)
    error(new(browser("VIEWER"), name, text=words), 403)
    good(new(web, name, text=words))
    error(new(web, name, text=words), 409, "duplicate")
    with tx() as conn:
        assert value(conn, count, (words,)) == 1
    assert good(web.get(f"/profiles/{good(new(web, text='   '))['id']}"))["items"] == [], "nothing but spaces is nothing"
