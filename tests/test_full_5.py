"""Full review of 0.5.0, area 5: where the product said more than the evidence does."""
from __future__ import annotations

import uuid

import make
from api import Browser, browser
from test_forums import KEY, OTHER_KEY, add, call, forum, link, see, submit
from test_gates_versions import start, stored
from test_payments import item
from test_profiles import new, page
from test_reports_exports import fetch, objects, order, text

from correl8 import claims, forums, versions
from correl8.db import one, value


class Anew:
    """Somebody who signs in again for each request: every `Browser(u)` in a helper ends the session of the one before."""

    def __init__(self, user):
        self.user = user

    def __getattr__(self, name):
        return getattr(Browser(self.user), name)


def setup(tx, **more):
    u, p, _ = start(tx, **more)
    return u, p, Anew(u), str(p["id"])


def real(tx, p, u, **more) -> str:
    with tx() as conn:
        return str(stored(conn, p, u, uuid.uuid4().bytes, **more)["id"])


def frozen(tx, v) -> dict:
    with tx() as conn:
        return value(conn, "SELECT content FROM profile_version WHERE id = %s", (v["id"],))["forums"]


def superseded(tx, pid) -> list:
    with tx() as conn:
        return [r["superseded_at"] is not None for r in conn.execute("SELECT r.superseded_at FROM report r WHERE r.profile_id = %s ORDER BY r.created_at", (pid,)).fetchall()]


# -- a reason is attached to a change it was not given for --------------------------------------------------------

def test_a_reason_covers_only_the_change_it_was_given_for(tx):
    """The page shows a key that changed and nobody explained. In the report the reason given for the ID covers the key as well."""
    u, p, b, pid = setup(tx)
    a = add(b, pid, forum(), uid="4242", key_fpr=KEY, item_id=real(tx, p, u))
    a = see(b, a, uid="", key_fpr=OTHER_KEY, seen_at="2026-05-06T00:00:00Z")           # no evidence: on the page, never in a report
    a = see(b, a, uid="9001", key_fpr=OTHER_KEY, seen_at="2026-05-10T00:00:00Z", item_id=real(tx, p, u))
    c = next(c for c in a["changes"] if c["what"][0]["name"] == "user ID")
    assert [w["name"] for w in c["what"]] == ["user ID"]                               # all that the analyst was shown and answered
    a = call(b, "post", f"/forums/{a['id']}/links", before=c["before"], after=c["after"], basis=["PROVIDER"], confidence="HIGH", item_id=real(tx, p, u), reason="The host's log has the new ID.")
    assert any("PGP key changed" in d for d in a["doubts"])
    [f] = frozen(tx, submit(u, p))
    told = {w["name"]: c["link"] for c in f["changes"] for w in c["what"]}
    assert told["user ID"]["confidence"] == "HIGH" and told["PGP key"] is None and any("PGP key changed" in d for d in f["doubts"]), f


def test_taking_a_sighting_back_does_not_widen_a_reason(tx):
    b = browser()
    pid = new(b)
    a = add(b, pid, forum(), uid="4242", key_fpr=KEY)
    a = see(b, a, uid="", key_fpr=OTHER_KEY, seen_at="2026-05-06T00:00:00Z")
    middle = a["sightings"][0]["id"]
    a = see(b, a, uid="9001", key_fpr=OTHER_KEY, seen_at="2026-05-10T00:00:00Z")
    c = next(c for c in a["changes"] if c["what"][0]["name"] == "user ID")
    call(b, "post", f"/forums/{a['id']}/links", before=c["before"], after=c["after"], basis=["PROVIDER"], confidence="HIGH", item_id=str(item(tx, pid, b.user)["id"]), reason="The host's log has the new ID.")
    a = call(b, "post", f"/forums/sightings/{middle}/take-back", reason="Read off another page.")
    told = {w["name"]: c["link"] for c in a["changes"] for w in c["what"]}
    assert told["user ID"]["confidence"] == "HIGH" and told["PGP key"] is None and any("PGP key" in d for d in a["doubts"]), a
    # And the rest can be given a reason of its own beside it.
    c = next(c for c in a["changes"] if not c["link"])
    a = call(b, "post", f"/forums/{a['id']}/links", before=c["before"], after=c["after"], what=["PGP key"], basis=["STAFF"], confidence="LOW", reason="They said so.")
    assert sorted(c["link"]["confidence"] for c in a["changes"]) == ["HIGH", "LOW"]


# -- weak points that go missing ----------------------------------------------------------------------------------

def test_a_lower_file_still_says_that_the_id_changed(tx):
    """The sighting between two others is labelled higher, so the change is cut out with it and nobody is told."""
    u, p, b, pid = setup(tx, classification="GREEN")
    a = add(b, pid, forum(), uid="4242", key_fpr=KEY, item_id=real(tx, p, u))
    a = see(b, a, uid="9001", key_fpr=OTHER_KEY, seen_at="2026-05-06T00:00:00Z", classification="RED", item_id=real(tx, p, u))
    see(b, a, uid="9001", key_fpr=OTHER_KEY, seen_at="2026-05-10T00:00:00Z", item_id=real(tx, p, u))
    accounts = frozen(tx, submit(u, p))
    [f] = forums.low(accounts, "AMBER")
    assert {s["uid"] for s in f["sightings"]} == {"4242", "9001"}
    assert f["changes"] and any("PGP key changed" in d for d in f["doubts"]), (f["changes"], f["doubts"])


def test_one_firm_reason_does_not_vouch_for_everything_else_on_the_account():
    b = browser()
    a = see(b, add(b, new(b), forum()), uid="9001")
    a = link(b, a, ["CONTACT"], "LOW")
    a = see(b, a, uid="777", handle="someone__else", seen_at="2026-05-20T00:00:00Z")
    a = link(b, a, ["STAFF"], "LOW")
    assert any("whoever runs it can change it" in d for d in a["doubts"]), a["doubts"]


def test_a_join_date_that_changed_without_a_reason_is_a_weak_point():
    b = browser()
    a = see(b, add(b, new(b), forum(), joined_on="2019-04-02"), joined_on="2025-11-30")
    assert a["changes"][0]["what"][0]["name"] == "join date"
    assert any("nothing on record says why" in d for d in a["doubts"]), a["doubts"]


def test_a_remark_made_after_a_version_reaches_what_is_made_from_it(tx):
    u, p, b, pid = setup(tx)
    a = add(b, pid, forum(), item_id=real(tx, p, u))
    v = submit(u, p)
    order(u, v, "ACTOR")
    call(b, "post", f"/forums/{a['id']}/remarks", reason="An administrator was arrested for selling user IDs.")
    with tx() as conn:
        row = versions.load(conn, v["id"])
        stale = versions.outdated(conn, row, versions.content_of(conn, row))
    assert stale or "Staff of this forum are on record" in text(fetch(u, order(u, v, "ACTOR")))


# -- reports that stand or fall for the wrong reason ----------------------------------------------------------------

def test_evidence_accepted_later_reaches_the_report_it_contradicts(tx):
    u, p, b, pid = setup(tx)
    a = add(b, pid, forum(), key_fpr=KEY, item_id=real(tx, p, u))
    waits = real(tx, p, u)
    with tx() as conn:
        conn.execute("UPDATE item SET state = 'POSSIBLE', relevance = NULL WHERE id = %s", (waits,))
    see(b, a, uid="9001", key_fpr=OTHER_KEY, item_id=waits)
    v = submit(u, p)
    order(u, v, "ACTOR")
    call(b, "post", f"/items/{waits}/state", state="LINKED", relevance="HIGH", reason="It is his page.")
    with tx() as conn:
        row = versions.load(conn, v["id"])
        assert versions.outdated(conn, row, versions.content_of(conn, row)) != []
    assert superseded(tx, pid) == [True]


def test_a_sighting_that_counts_for_nothing_ends_no_report(tx):
    u, p, b, pid = setup(tx)
    a = add(b, pid, forum(), item_id=real(tx, p, u))
    v = submit(u, p)
    order(u, v, "ACTOR")
    see(b, a, uid="9001")                                                              # no evidence: it stays out of versions and reports
    with tx() as conn:
        row = versions.load(conn, v["id"])
        assert versions.outdated(conn, row, versions.content_of(conn, row)) == []
    assert superseded(tx, pid) == [False]


def test_a_working_version_is_not_out_of_date_the_moment_it_is_made(tx):
    """A sighting above its author makes every working version of theirs stale at once, which also says that it is there."""
    b = browser(clearance="RED")
    low = browser(clearance="GREEN")
    pid, name = new(b, classification="GREEN"), forum()
    call(b, "post", f"/profiles/{pid}/accounts", type="TOX_PK", value=(uuid.uuid4().hex * 2).upper())
    a = add(b, pid, name, item_id=str(item(tx, pid, b.user, classification="GREEN")["id"]))
    see(b, a, uid="9001", item_id=str(item(tx, pid, b.user, classification="RED")["id"]))
    with tx() as conn:
        v = versions.working(conn, low.user, pid)
        assert versions.outdated(conn, v, versions.content_of(conn, v)) == []


# -- order, time and number ----------------------------------------------------------------------------------------

def test_two_days_without_a_time_are_not_put_in_an_order_nobody_knows():
    """08:00 showed 1, and later that day, with no time written down, 2. The record says that it went from 2 to 1."""
    b = browser()
    a = add(b, new(b), forum(), uid="1", seen_at="2026-05-03T08:00:00Z", precision="TIME")
    a = see(b, a, uid="2", seen_at="2026-05-03T21:00:00Z", precision="DAY")
    [c] = a["changes"]
    assert (c["what"][0]["was"], c["what"][0]["now"]) != ("2", "1") or "order" in " ".join(a["doubts"]), c


def test_the_timeline_tells_every_change():
    b = browser()
    pid = new(b)
    a = add(b, pid, forum(), uid="1", handle="one__name")
    a = see(b, a, uid="", handle="two__name", seen_at="2026-05-06T00:00:00Z")
    a = see(b, a, uid="2", handle="three__name", seen_at="2026-05-10T00:00:00Z")
    told = " ".join(e["detail"] for e in b.get(f"/profiles/{pid}/timeline").json() if e["kind"] == "FORUM")
    assert "user ID was 1 and is 2" in told and "name was two__name and is three__name" in told, told


def test_an_account_seen_very_often_still_shows_the_latest(tx, monkeypatch):
    monkeypatch.setattr(forums, "MOST", 20)
    b = browser()
    a = add(b, new(b), forum())
    with tx() as conn:
        conn.execute("""INSERT INTO forum_sighting (account_id, seen_at, uid, uid_norm, classification, created_by)
                        SELECT %s, timestamptz '2026-05-04Z' + n * interval '1 hour', '4242', '4242', 'AMBER', %s FROM generate_series(1, 20) n""", (a["id"], b.user.id))
    a = see(b, a, uid="9001", seen_at="2026-06-10T00:00:00Z")
    assert a["sightings"][0]["uid"] == "9001", "the newest sighting is cut off, and nothing says so"


def test_a_banned_account_is_on_the_timeline():
    b = browser()
    pid = new(b)
    a = add(b, pid, forum())
    assert b.post(f"/forums/{a['id']}/sightings", json={"uid": "4242", "handle": "glass__otter", "seen_at": "2026-05-10T00:00:00Z", "status": "BANNED"}).status_code == 200
    told = [e for e in b.get(f"/profiles/{pid}/timeline").json() if e["kind"] == "FORUM"]
    assert any("Banned" in e["detail"] for e in told), told


# -- which forum -----------------------------------------------------------------------------------------------------

def test_one_address_with_or_without_its_scheme_is_one_forum():
    assert forums.key("forum.example.test:8080") == forums.key("http://forum.example.test:8080/")
    assert forums.key("forum.example.test.") == forums.key("https://forum.example.test./")


def test_two_boards_on_one_host_are_two_forums():
    """By port. What follows the host is passed over, because people paste the address of a page: two boards under one host need names."""
    assert forums.key("http://host.example.test:8080/") != forums.key("http://host.example.test:9090/")
    assert forums.key("https://host.example.test:443/boarda") == forums.key("host.example.test") != forums.key("Board A on host.example.test")


def test_the_database_compares_forums_as_the_code_does(tx):
    names = ["Example Forum", "  Two   WORDS ", "http://www.Forum.example.test/u/1?a=b", "forum.example.test:8080", "https://forum.example.test.:443", "localhost", "http://localhost:81/x",
             "www.com", "www.a.test", "a@b.test", "dr. x", "x.", "[::1]:80", "forum.example.test\u00a0", "\uff26orum", "tor://abc.onion:80", "host.example.test:808080", ""]
    with tx() as conn:
        assert [value(conn, "SELECT forum_key(%s)", (n,)) for n in names] == [forums.key(n) for n in names]


def test_an_old_id_and_a_sighting_name_the_forum_alike(tx):
    """FORUM_UID compares the forum as text, a sighting by its host: the one person is never offered as a possible."""
    from correl8 import identifiers as ids
    u = ids.on_forum(ids.make("FORUM_UID", "4242"), "https://www.forum.example.test/")
    assert u.norm == ids.on_forum(ids.make("FORUM_UID", "4242"), "forum.example.test").norm


# -- naming a person ------------------------------------------------------------------------------------------------

def test_a_strong_identifier_read_from_what_was_ruled_out_names_nobody(tx):
    from test_gates_versions import account, hypotheses
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        sealed, linked, page_ = stored(conn, p, u, uuid.uuid4().bytes, "SEALED"), stored(conn, p, u, uuid.uuid4().bytes), stored(conn, p, u, uuid.uuid4().bytes)
        account(conn, p, u, item_id=page_["id"])                     # the only strong identifier, read from `page_`
        hypotheses(conn, p, u)
        c = make.claim(conn, p, u, sealed, linked, section="IDENTITY", label="Real name")
        make.grade(conn, u, c)
        reviewer = make.user(conn, "REVIEWER")
        claims.second_review(conn, reviewer, c["id"])
        make.grade(conn, u, c, "HIGH")
        assert claims._loaded(conn, c["id"])["cap"] == "HIGH"
    call(Browser(u), "post", f"/items/{page_['id']}/state", state="RULED_OUT", reason="Somebody else's page.")
    with tx() as conn:
        now = claims._loaded(conn, c["id"])
    assert (now["cap"], now["confidence"]) == ("MODERATE", "MODERATE"), (now["cap"], now["confidence"])


def test_one_remark_copied_three_times_is_no_habit(tx):
    b = browser()
    pid = new(b)
    ids = [str(item(tx, pid, b.user, text_body=f"Capture {n}\nglass__otter: I never forgive a late payment.\nend {n}")["id"]) for n in range(3)]
    r = b.post(f"/profiles/{pid}/indicators", json={"dimension": "CONFLICT", "statement": "Holds a grudge over money.", "mode": "OBSERVED",
                                                    "counter_evidence": "Looked and found nothing.",
                                                    "excerpts": [{"item_id": i, "quote": "I never forgive a late payment.", "said_at": "2026-05-03T10:00:00Z"} for i in ids]})
    assert r.status_code == 400, r.text


# -- other things a report goes on saying ---------------------------------------------------------------------------

def test_evidence_taken_off_an_event_reaches_the_report(tx):
    """As for a claim, where a version that cites an item nobody rests it on any more is out of date."""
    u, p, b, pid = setup(tx)
    first, second = real(tx, p, u), real(tx, p, u)
    e = call(b, "post", "/events", title="A sale", kind="SALE", precision="DAY", starts_on="2026-05-03", classification="AMBER", participants=[{"profile_id": pid, "part": "Seller"}], item_ids=[first, second])
    v = submit(u, p)
    order(u, v, "ACTOR")
    call(b, "patch", f"/events/{e['id']}", item_ids=[second])
    with tx() as conn:
        row = versions.load(conn, v["id"])
        assert versions.outdated(conn, row, versions.content_of(conn, row)) != [] and superseded(tx, pid) == [True]


def test_an_identifier_moved_to_another_forum_reaches_the_report(tx):
    u, p, b, pid = setup(tx)
    a = call(b, "post", f"/profiles/{pid}/accounts", type="FORUM_UID", value="4242", platform="Forum One")
    call(b, "post", f"/profiles/{pid}/accounts/reviewed", 204)
    v = submit(u, p)
    order(u, v, "ACTOR")
    call(b, "patch", f"/accounts/{a['id']}", platform="Forum Two")
    with tx() as conn:
        row = versions.load(conn, v["id"])
        assert versions.outdated(conn, row, versions.content_of(conn, row)) != []
    assert superseded(tx, pid) == [True]


def test_an_event_known_to_the_month_ends_in_a_month():
    from correl8 import reports
    assert reports._event_day({"starts_on": "2026-05-01", "ends_on": "2026-07-01", "precision": "MONTH"}) == "May 2026 to July 2026"


def test_stix_counts_a_forum_page_as_what_it_is(tx):
    u, p, b, pid = setup(tx)
    add(b, pid, forum(), uid="", handle="", url="https://forum.example.test/x", item_id=real(tx, p, u))
    v = submit(u, p)
    [r] = objects(fetch(u, order(u, v, "STIX")))["report"]
    assert "transaction ids, invoices and payments" not in r["description"], r["description"]


def test_undoing_a_merge_parts_a_sighting_from_what_is_on_the_other_page(tx):
    """The winner is closed to most people. After the undo everybody reads the name of its evidence on the loser's open page."""
    b = browser()
    keep, lose, name = new(b), new(b), forum()
    a = add(b, lose, name, item_id=str(item(tx, lose, b.user)["id"]))
    assert b.patch(f"/profiles/{keep}", json={"visibility": "RESTRICTED"}).status_code in (200, 204)
    call(b, "post", f"/profiles/{keep}/merge", 204, loser_id=lose, reason="The same person.")
    see(b, a, uid="9001", item_id=str(item(tx, keep, b.user, title="Informer's own words")["id"]))
    [m] = page(b, keep)["profile"]["merges"]
    call(b, "post", f"/merges/{m['id']}/undo", 204)
    stranger = browser()
    assert stranger.get(f"/profiles/{keep}").status_code == 404
    assert "Informer's own words" not in stranger.get(f"/profiles/{lose}").text


def test_a_review_of_who_one_subject_is_does_not_cover_another(tx):
    """The reviewer agreed that the one is this person. One person then merges that page into another, and it says so of the other, as reviewed."""
    from test_gates_versions import account, hypotheses
    with tx() as conn:
        u, reviewer = make.user(conn), make.user(conn, "REVIEWER")
        p, q = make.profile(conn, u), make.profile(conn, u)
        account(conn, q, u)
        hypotheses(conn, q, u)
        c = make.claim(conn, q, u, make.item(conn, q, u, "SEALED"), make.item(conn, q, u), section="IDENTITY", label="Real name")
        make.grade(conn, u, c)
        claims.second_review(conn, reviewer, c["id"])
        make.grade(conn, u, c, "HIGH")
    call(Browser(u), "post", f"/profiles/{p['id']}/merge", 204, loser_id=str(q["id"]), reason="Same way of writing.")
    with tx() as conn:
        now = one(conn, "SELECT * FROM claim WHERE id = %s", (c["id"],))
    assert now["profile_id"] == p["id"]
    assert now["second_review_by"] is None and now["confidence"] == "MODERATE", (now["second_review_by"], now["confidence"])


def test_evidence_taken_off_a_payment_reaches_the_report(tx):
    import wallets
    from test_profiles import word
    u, p, b, pid = setup(tx)
    first, second = real(tx, p, u), real(tx, p, u)
    x = call(b, "post", f"/profiles/{pid}/payments", sender={"type": "BTC_ADDR", "value": wallets.btc(word())}, receiver={"type": "BTC_ADDR", "value": wallets.btc(word())},
             amount="0.5", asset="BTC", paid_at="2026-05-03T00:00:00Z", precision="DAY", item_ids=[first, second])
    v = submit(u, p)
    order(u, v, "ACTOR")
    call(b, "patch", f"/payments/{x['id']}", item_ids=[second])
    with tx() as conn:
        row = versions.load(conn, v["id"])
        assert versions.outdated(conn, row, versions.content_of(conn, row)) != [] and superseded(tx, pid) == [True]


def test_what_is_printed_of_a_lower_report_through_the_api(tx):
    """The same as `test_a_lower_file...`, in the file that leaves: a STIX bundle, which stops at AMBER."""
    u, p, b, pid = setup(tx, classification="GREEN")
    a = add(b, pid, forum(), uid="4242", item_id=real(tx, p, u))
    a = see(b, a, uid="9001", seen_at="2026-05-06T00:00:00Z", classification="RED", item_id=real(tx, p, u))
    see(b, a, uid="9001", seen_at="2026-05-10T00:00:00Z", item_id=real(tx, p, u))
    ties = [o for o in objects(fetch(u, order(u, submit(u, p), "STIX")))["relationship"] if "Shown by" in o.get("description", "")]
    assert len(ties) == 2 and all("nothing on record says why" in o["description"] for o in ties), [o["description"] for o in ties]


def test_a_reason_is_not_lost_when_an_older_sighting_turns_up(tx):
    """What was explained was that 4242 became 9001. A sighting between the two changes the pair, and the record says that nothing explains it."""
    b = browser()
    pid = new(b)
    a = see(b, add(b, pid, forum()), uid="9001", seen_at="2026-05-10T00:00:00Z")
    a = link(b, a, ["PROVIDER"], "HIGH", item_id=str(item(tx, pid, b.user)["id"]))
    assert a["doubts"] == []
    a = see(b, a, uid="9001", seen_at="2026-05-07T00:00:00Z")
    [c] = a["changes"]
    assert [(w["was"], w["now"]) for w in c["what"]] == [("4242", "9001")]
    assert c["link"] and not any("nothing on record says why" in d for d in a["doubts"]), a["doubts"]


def test_what_the_page_did_not_say_is_not_recorded_as_active():
    b = browser()
    a = add(b, new(b), forum())                                                        # nobody said anything of its status
    assert a["sightings"][0]["status"] == "UNKNOWN", "the report prints “Active” under what the forum said of it"


def test_a_user_id_is_never_printed_without_its_forum(tx):
    u, p, b, pid = setup(tx)
    for where in ("Forum One", "Forum Two"):
        call(b, "post", f"/profiles/{pid}/accounts", type="FORUM_UID", value="424242", platform=where)
    call(b, "post", f"/profiles/{pid}/accounts/reviewed", 204)
    said = text(fetch(u, order(u, submit(u, p), "ONE_PAGE")))
    assert said.count("424242") == 2 and "Forum One" in said and "Forum Two" in said, said


def test_many_sightings_on_one_forum_do_not_push_another_out_of_the_report(tx, monkeypatch):
    monkeypatch.setattr(forums, "MOST", 20)
    u, p, b, pid = setup(tx)
    i = real(tx, p, u)
    a = add(b, pid, "a-" + forum(), item_id=i)
    with tx() as conn:
        conn.execute("""INSERT INTO forum_sighting (account_id, seen_at, uid, uid_norm, item_id, classification, created_by)
                        SELECT %s, timestamptz '2026-05-04Z' + n * interval '1 hour', '4242', '4242', %s, 'AMBER', %s FROM generate_series(1, 20) n""", (a["id"], i, u.id))
        conn.execute("""INSERT INTO forum_account (profile_id, forum, forum_norm, created_by) VALUES (%s, 'z-forum', 'z-forum', %s)""", (pid, u.id))
        conn.execute("""INSERT INTO forum_sighting (account_id, seen_at, uid, uid_norm, item_id, classification, created_by)
                        SELECT id, '2026-05-04Z', '77', '77', %s, 'AMBER', %s FROM forum_account WHERE profile_id = %s AND forum = 'z-forum'""", (i, u.id, pid))
    assert {x["forum"][:2] for x in frozen(tx, submit(u, p))} == {"a-", "z-"}


def test_seen_again_does_not_bring_along_what_was_seen_before():
    """The form fills in the join date and the PGP key of the last sighting, in a part that is folded shut, and sends them as seen on the new day."""
    import re
    from pathlib import Path
    form = (Path(__file__).parents[1] / "web/src/Forums.tsx").read_text(encoding="utf-8")
    folded = form[form.index("<summary>More that the page showed"):form.index("</details>")]
    assert not re.search(r"defaultValue=\{last", folded), re.findall(r'name="(\w+)"[^/]*defaultValue=\{last', folded)


def test_a_sighting_says_who_else_has_that_id_as_an_identifier(tx):
    """One profile has the ID as an identifier with its forum, the other as a sighting on the same forum. Neither page says so."""
    b = browser()
    one_, two, name, uid = new(b), new(b), forum(), str(uuid.uuid4().int)[:11]
    call(b, "post", f"/profiles/{one_}/accounts", type="FORUM_UID", value=uid, platform=name)
    a = add(b, two, name, uid=uid)
    assert [p["profile"]["id"] for p in a["possible"]] == [one_]


def test_naming_somebody_needs_explanations_that_were_tested(tx):
    """Two sentences that no item was ever held against count as two explanations tested."""
    from test_gates_versions import account, hypotheses
    with tx() as conn:
        u, reviewer = make.user(conn), make.user(conn, "REVIEWER")
        p = make.profile(conn, u)
        account(conn, p, u)
        hypotheses(conn, p, u, weighed=False)
        c = make.claim(conn, p, u, make.item(conn, p, u, "SEALED"), make.item(conn, p, u), section="IDENTITY", label="Real name")
        make.grade(conn, u, c)
        claims.second_review(conn, reviewer, c["id"])
        assert claims._loaded(conn, c["id"])["cap"] == "MODERATE"


def test_a_link_above_low_rests_on_evidence(tx):
    """Every other grade needs an accepted item. Here one tick and one sentence give HIGH, on a page that holds no evidence at all,
    with “a message signed with the same key” as the reason where the key itself is what changed."""
    b = browser()
    pid = new(b)
    a = see(b, add(b, pid, forum(), key_fpr=KEY), uid="9001", key_fpr=OTHER_KEY)
    c = a["changes"][0]
    r = b.post(f"/forums/{a['id']}/links", json={"before": c["before"], "after": c["after"], "basis": ["SIGNED_KEY", "WALLET"], "confidence": "HIGH", "reason": "I know it is him."})
    assert r.status_code == 409, r.json()["changes"][0]["link"]


def test_forum_accounts_added_since_the_review_ask_for_another(tx):
    u, p, b, pid = setup(tx)
    add(b, pid, forum(), item_id=real(tx, p, u))
    g = next(g for g in b.get(f"/profiles/{pid}/gates", params={"purpose": "ACTOR"}).json() if g["key"] == "accounts_reviewed")
    assert not g["ok"]


def test_a_report_says_what_was_noted_of_a_sighting(tx):
    u, p, b, pid = setup(tx)
    add(b, pid, forum(), rank="Moderator of sales", note="The page was a mirror and not the forum itself.", item_id=real(tx, p, u))
    said = text(fetch(u, order(u, submit(u, p), "ACTOR")))
    assert "mirror and not the forum itself" in said and "Moderator of sales" in said
