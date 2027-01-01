"""What a forum showed, told to another firm: it arrives as theirs, rests on a text, and proves nothing by itself."""
from __future__ import annotations

import pytest
from test_sharing import _actor, _decide, _rows, _share, pair  # noqa: F401

from correl8 import shared_entries


def _seen(f, pid, **more) -> dict:
    return f.good("POST", f"/profiles/{pid}/forums", json={"forum": "Example Forum", "uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-03T00:00:00Z",
                                                           "url": "https://forum.example.test/u/4242", "joined_on": "2024-02-11"} | more)


def _key(f, pid) -> str:
    return next(r["key"] for r in f.good("GET", f"/profiles/{pid}/sharing")["rows"] if r["type"] == "forum" and r["ours"])


def test_a_sighting_is_shared_and_taken_as_theirs(pair):  # noqa: F811
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    _seen(a, pa)
    tid = _share(a, pa, [_key(a, pa)])
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    [row] = [r for r in _rows(b, tid).values() if r["type"] == "forum"]
    entry = row["cells"][0]["entry"]
    assert entry["words"] == "Example Forum showed user ID 4242, name glass__otter on 2026-05-03"
    assert {(m["name"], m["text"]) for m in entry["more"]} == {("Address", "https://forum.example.test/u/4242"), ("The forum says", "Active"), ("Joined", "2024-02-11")}
    _decide(b, tid, "take", {"keys": [row["key"]]})
    [x] = b.good("GET", f"/profiles/{pb}")["forums"]
    [s] = x["sightings"]
    assert (s["uid"], s["counts"], s["item"]["title"]) == ("4242", False, "Shared by Ash Intelligence")       # somebody here has to judge it first
    [row] = [r for r in _rows(b, tid).values() if r["type"] == "forum"]
    assert row["cells"][0]["same"]
    mine = next(r["ours"] for r in b.good("GET", f"/profiles/{pb}/sharing")["rows"] if r["type"] == "forum")
    assert mine["origin"] == ["Ash Intelligence"]


@pytest.mark.parametrize("uid", ["4242", ""])
def test_one_that_we_know_gets_their_sighting_and_ours_stays(pair, uid):  # noqa: F811
    a, b = pair
    pa, pb = _actor(a), _actor(b, "other_name__")
    _seen(a, pa, seen_at="2026-06-01T00:00:00Z", uid=uid)
    _seen(b, pb, forum="EXAMPLE forum", joined_on=None)
    tid = _share(a, pa, [_key(a, pa)])
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    _decide(b, tid, "take", {"keys": [next(r["key"] for r in _rows(b, tid).values() if r["cells"][0]["to_do"] == "DECIDE")]})
    [x] = b.good("GET", f"/profiles/{pb}")["forums"]
    assert [s["seen_at"][:10] for s in x["sightings"]] == ["2026-06-01", "2026-05-03"] and x["changes"] == []


def test_what_a_partner_sends_as_a_forum_has_to_have_its_shape():
    good = {"type": "forum", "label": "AMBER", "origin": ["a" * 64], "forum": "Example Forum", "uid": "4242", "seen_on": "2026-05-03", "status": "ACTIVE"}
    assert shared_entries.read(good, "AMBER")["key"].startswith("forum:example forum:2026-05-03")
    for bad in ({"uid": ""}, {"forum": ""}, {"status": "NICE"}, {"seen_on": "soon"}, {"url": "javascript:alert(1)"}, {"key_fpr": "abcd"}, {"forum": "x" * 101}):
        try:
            shared_entries.read(good | bad, "AMBER")
        except shared_entries.Unreadable:
            continue
        raise AssertionError(bad)


def test_user_ids_on_named_forums_are_the_same_at_both_ends(pair):  # noqa: F811
    a, b = pair
    pa, pb = _actor(a, identifiers=[]), _actor(b, "other_name__", identifiers=[])
    for f, pid in ((a, pa), (b, pb)):
        f.good("POST", f"/profiles/{pid}/accounts", json={"type": "FORUM_UID", "value": "4242", "platform": "Example Forum"})
    key = next(r["key"] for r in a.good("GET", f"/profiles/{pa}/sharing")["rows"] if r["type"] == "id")
    tid = _share(a, pa, [key])
    b.good("POST", f"/sharing/{tid}/place", json={"profile_id": pb})
    [row] = [r for r in _rows(b, tid).values() if r["type"] == "id"]
    assert row["ours"] and row["cells"][0]["same"]
