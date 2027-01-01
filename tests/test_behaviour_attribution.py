"""Behaviour, motivation, "not assessed, because..." and competing hypotheses."""
from __future__ import annotations

import make
import psycopg
import pytest
from api import Browser, error

from correl8 import attribution, behaviour
from correl8.db import value

SAID = ("First line of talk.\nPay me   now or the\nprice goes up. Nobody ever finds me, I am careful.\n"
        "You call me a scammer again and I post your name. I do this for the money and nothing else.")


@pytest.fixture
def world(tx):
    with tx() as conn:
        u, plain = make.user(conn), make.user(conn, sections=())
        p = make.profile(conn, u)
        item = make.item(conn, p, u, text_body=SAID)
        red = make.item(conn, p, u, text_body=SAID, classification="RED")
        out = make.item(conn, p, u, "RULED_OUT", text_body=SAID)
    return {"u": u, "web": Browser(u), "plain": plain, "plainweb": Browser(plain), "p": p, "item": item, "red": red, "out": out}


def indicator(w, **more):
    quote = lambda q, item=None: {"item_id": str((item or w["item"])["id"]), "quote": q, "said_at": "2026-03-01T10:00:00Z"}  # noqa: E731
    return {"dimension": "INFLUENCE", "statement": "Presses buyers with deadlines and threats.", "mode": "OBSERVED",
            "counter_evidence": "Two sales went through without any pressure.",
            "excerpts": [quote("Pay me now or the price goes up."), quote("I post your name"), quote("You call me a scammer again")]} | more


def test_an_indicator_rests_on_three_quotes_and_has_a_claim(tx, world):
    w, web, at = world, world["web"], f"/profiles/{world['p']['id']}/indicators"
    made = web.post(at, json=indicator(w))
    assert made.status_code == 200, made.text
    i = made.json()
    assert len(i["excerpts"]) == 3 and i["excerpts"][0]["item_title"] == w["item"]["title"]
    assert i["claim"]["section"] == "BEHAVIOUR" and i["claim"]["confidence"] is None and i["claim"]["stance"] == "OBSERVED"
    assert [x["id"] for x in i["claim"]["items"]] == [str(w["item"]["id"])]

    good = indicator(w)["excerpts"]
    error(web.post(at, json=indicator(w, excerpts=good[:2])), 400)
    error(web.post(at, json=indicator(w, excerpts=[*good[:2], good[0]])), 400)
    error(web.post(at, json=indicator(w, excerpts=[*good[:2], good[2] | {"quote": "I love my customers"}])), 409)
    error(web.post(at, json=indicator(w, excerpts=[*good[:2], good[2] | {"item_id": str(w["out"]["id"])}])), 409)
    error(web.post(at, json=indicator(w, counter_evidence="")), 400)
    refused = error(web.post(at, json=indicator(w, statement="A narcissist who needs applause.")), 400)
    assert "clinical term" in refused["message"]
    error(w["plainweb"].post(at, json=indicator(w)), 403)
    error(w["plainweb"].delete(f"/indicators/{i['id']}"), 404)
    with tx() as conn:
        assert behaviour.indicators(conn, w["plain"], w["p"]["id"]) is None
    assert web.delete(f"/indicators/{i['id']}").status_code == 204
    with tx() as conn:
        assert behaviour.indicators(conn, w["u"], w["p"]["id"]) == []
        assert value(conn, "SELECT withdrawn_at FROM claim WHERE id = %s", (i["claim"]["id"],)) is not None


def test_the_database_itself_refuses_fewer_than_three_excerpts(tx, world):
    w = world
    i = w["web"].post(f"/profiles/{w['p']['id']}/indicators", json=indicator(w)).json()
    with pytest.raises(psycopg.errors.CheckViolation, match="three dated excerpts"), tx() as conn:
        conn.execute("DELETE FROM indicator_excerpt WHERE id = (SELECT id FROM indicator_excerpt WHERE indicator_id = %s LIMIT 1)", (i["id"],))
    with pytest.raises(psycopg.errors.CheckViolation, match="three dated excerpts"), tx() as conn:
        c = make.claim(conn, w["p"], w["u"], section="BEHAVIOUR")
        conn.execute("""INSERT INTO indicator (profile_id, dimension, statement, mode, counter_evidence, claim_id, created_by)
                        VALUES (%s, 'RISK', 'Careless.', 'OBSERVED', 'None found.', %s, %s)""", (w["p"]["id"], c["id"], w["u"].id))


def test_an_indicator_needs_three_accepted_excerpts_to_keep_a_grade(tx, world):
    w, web = world, world["web"]
    with tx() as conn:
        more = [make.item(conn, w["p"], w["u"], text_body=SAID) for _ in range(2)]
    x = indicator(w)["excerpts"]
    i = web.post(f"/profiles/{w['p']['id']}/indicators", json=indicator(w, excerpts=[x[0], *(
        e | {"item_id": str(m["id"])} for e, m in zip(x[1:], more, strict=True))])).json()
    grade = {"confidence": "MODERATE", "reliability": "B", "credibility": "2", "basis": "DIRECT_OBSERVATION", "rationale": "Three posts."}
    url = f"/claims/{i['claim']['id']}"
    assert web.post(f"{url}/grade", json=grade).json()["confidence"] == "MODERATE"
    r = web.post(f"/items/{more[0]['id']}/state", json={"state": "RULED_OUT", "reason": "Somebody else."})
    assert r.status_code == 200, r.text
    with tx() as conn:
        (c,) = [x["claim"] for x in behaviour.indicators(conn, w["u"], w["p"]["id"])]
    assert c["confidence"] is None and c["cap"] is None and "2 of its indicator's excerpts" in c["cap_reasons"][0]
    error(web.post(f"{url}/grade", json=grade), 409)
    web.post(f"/items/{more[0]['id']}/state", json={"state": "LINKED", "relevance": "HIGH", "reason": "It was them."})
    assert web.post(f"{url}/grade", json=grade).json()["confidence"] == "MODERATE"


def test_the_general_claim_routes_keep_the_behaviour_rules(tx, world):
    w, web, at = world, world["web"], f"/profiles/{world['p']['id']}"
    says = {"section": "BEHAVIOUR", "label": "Manner", "value": "Has narcissistic personality disorder"}
    assert "clinical term" in error(web.post(f"{at}/claims", json=says), 400)["message"]
    error(web.post(f"{at}/claims", json=says | {"section": "IDEOLOGY"}), 400)
    assert web.post(f"{at}/claims", json=says | {"section": "ACTIVITY", "value": "Broke into a clinical laboratory"}).status_code == 200
    url = f"/claims/{web.post(f'{at}/claims', json=says | {'value': 'Answers in minutes'}).json()['id']}"
    for body in ({"value": "A psychopath"}, {"label": "Bipolar"}, {"contradiction_note": "He is manic"}):
        error(web.patch(url, json=body), 400)
    error(web.post(f"{url}/grade", json={"confidence": "LOW", "reliability": "B", "credibility": "2", "basis": "DIRECT_OBSERVATION",
                                         "rationale": "A textbook sociopath."}), 400)

    i = web.post(f"{at}/indicators", json=indicator(w)).json()
    m = web.post(f"{at}/motivations", json={"value": "revenge", "rank": "PRIMARY", "stance": "INFERRED"}).json()
    for claim in (i["claim"], m["claim"]):
        assert "Remove the" in error(web.patch(f"/claims/{claim['id']}", json={"value": "Is polite to everybody"}), 409)["message"]
        assert web.patch(f"/claims/{claim['id']}", json={"key_judgement": True}).status_code == 200
        assert web.post(f"/claims/{claim['id']}/withdraw", json={"reason": "It was a joke."}).status_code == 204
    with tx() as conn:
        for table in ("indicator", "motivation"):
            assert value(conn, f"SELECT count(*) FROM {table} WHERE profile_id = %s AND removed_at IS NULL", (w["p"]["id"],)) == 0
        assert value(conn, "SELECT count(*) FROM ledger WHERE action IN ('INDICATOR_REMOVED', 'MOTIVATION_REMOVED') AND profile_id = %s", (w["p"]["id"],)) == 2


def test_the_words_of_a_relationship_are_changed_on_the_relationship(world):
    web, at = world["web"], f"/profiles/{world['p']['id']}/relationships"
    t = web.post(at, json={"type": "COMMUNICATES_WITH", "direction": "BOTH", "other_name": "somebody"}).json()
    error(web.patch(f"/claims/{t['claim']['id']}", json={"value": "nobody"}), 409)
    assert web.patch(f"/relationships/{t['id']}", json={"role": "buyer"}).status_code == 200


def test_the_actors_own_words_about_a_motive_may_hold_any_term(tx, world):
    with tx() as conn:
        i = make.item(conn, world["p"], world["u"], text_body="my depression pays no bills, I do this for the money")
    r = world["web"].post(f"/profiles/{world['p']['id']}/motivations", json={
        "value": "personal-gain", "rank": "PRIMARY", "stance": "STATED", "quote": "my depression pays no bills", "item_ids": [str(i["id"])]})
    assert r.status_code == 200, r.text


def test_an_excerpt_above_the_clearance_hides_the_indicator(tx, world):
    w = world
    x = indicator(w)["excerpts"]
    assert w["web"].post(f"/profiles/{w['p']['id']}/indicators", json=indicator(w, excerpts=[*x[:2], x[2] | {"item_id": str(w["red"]["id"])}])).status_code == 200
    with tx() as conn:
        low = make.user(conn, clearance="AMBER")
        assert behaviour.indicators(conn, low, w["p"]["id"]) == [] and len(behaviour.indicators(conn, w["u"], w["p"]["id"])) == 1


def test_words_somebody_else_wrote_in_the_chat_are_not_the_actors(tx, world):
    w = world
    with tx() as conn:
        other = make.profile(conn, w["u"])
        chat = make.item(conn, w["p"], w["u"], kind="CHAT", provenance_class="OPEN_GROUP", text_body=SAID)
        conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, profile_id, message_count) VALUES (%s, 'k', 'k', %s, 1)", (chat["id"], other["id"]))
        conn.execute("INSERT INTO chat_message (item_id, seq, speaker, speaker_key, body, clean) VALUES (%s, 0, 'k', 'k', %s, %s)", (chat["id"], SAID, SAID))
    x = indicator(w)["excerpts"]
    e = error(w["web"].post(f"/profiles/{w['p']['id']}/indicators", json=indicator(w, excerpts=[*x[:2], x[2] | {"item_id": str(chat["id"])}])), 409)
    assert "someone else" in e["message"]


def test_motivations(tx, world):
    w, web, at = world, world["web"], f"/profiles/{world['p']['id']}/motivations"
    stated = {"value": "personal-gain", "rank": "PRIMARY", "stance": "STATED", "quote": "I do this for the money", "item_ids": [str(w["item"]["id"])]}
    error(web.post(at, json=stated | {"quote": None}), 400)
    error(web.post(at, json=stated | {"quote": "I do this for fame"}), 409)
    m = web.post(at, json=stated).json()
    assert m["label"] == "Personal gain" and m["claim"]["section"] == "IDEOLOGY" and "for the money" in m["claim"]["value"]
    error(web.post(at, json={"value": "revenge", "rank": "PRIMARY", "stance": "INFERRED"}), 409)
    error(web.post(at, json=stated | {"rank": "SECONDARY"}), 409)
    assert web.post(at, json={"value": "revenge", "rank": "SECONDARY", "stance": "INFERRED"}).status_code == 200
    error(w["plainweb"].post(at, json=stated), 403)
    assert web.delete(f"/motivations/{m['id']}").status_code == 204
    with tx() as conn:
        assert [x["value"] for x in behaviour.motivations(conn, w["u"], w["p"]["id"])] == ["revenge"]


def test_not_assessed_needs_a_reason_and_a_cleared_person(tx, world):
    w, at = world, f"/profiles/{world['p']['id']}/assessments"
    error(w["web"].put(at + "/STYLE", json={"assessed": False, "reason": ""}), 400)
    error(w["web"].put(at + "/OVERVIEW", json={"assessed": False, "reason": "Too little to go on."}), 400)
    a = w["web"].put(at + "/BEHAVIOUR", json={"assessed": False, "reason": "Too little to go on."}).json()
    assert a["section"] == "BEHAVIOUR" and a["assessed"] is False and a["by"]["id"] == str(w["u"].id)
    error(w["plainweb"].put(at + "/BEHAVIOUR", json={"assessed": False, "reason": "Too little to go on."}), 403)
    with tx() as conn:
        assert len(behaviour.assessments(conn, w["p"]["id"])) == 1
        assert behaviour.assessments(conn, w["p"]["id"], w["plain"]) == []


def test_hypotheses_are_ranked_by_what_speaks_against_them(tx, world):
    w, web, at = world, world["web"], f"/profiles/{world['p']['id']}/hypotheses"
    a, b, named = (web.post(at, json=body).json() for body in (
        {"statement": "One person runs both accounts."}, {"statement": "Two people share one account."},
        {"statement": "The actor is Jo Example.", "names_person": True}))
    weigh = lambda h, i, s: web.put(f"/hypotheses/{h['id']}/items/{i['id']}", json={"stance": s})  # noqa: E731
    assert weigh(a, w["item"], "INCONSISTENT").json()["inconsistent"] == 1
    got = weigh(b, w["item"], "CONSISTENT").json()
    assert got["stances"] == {str(w["item"]["id"]): "CONSISTENT"} and got["unanswered"] == 1
    error(weigh(b, w["out"], "CONSISTENT"), 409)
    with tx() as conn:
        ours = make.item(conn, w["p"], w["u"], origin="CORREL8_EXPORT")
    assert "exported by Correl8" in error(weigh(b, ours, "CONSISTENT"), 409)["message"]
    assert weigh(b, w["item"], "CONSISTENT").json()["unanswered"] == 1, "it does not wait for an answer either"
    with pytest.raises(psycopg.errors.CheckViolation, match="exported by Correl8"), tx() as conn:
        conn.execute("INSERT INTO hypothesis_item (hypothesis_id, item_id, stance, updated_by) VALUES (%s, %s, 'CONSISTENT', %s)",
                     (b["id"], ours["id"], w["u"].id))
    error(web.patch(f"/hypotheses/{a['id']}", json={"status": "REJECTED"}), 400)
    assert web.patch(f"/hypotheses/{a['id']}", json={"status": "LEADING"}).json()["status"] == "LEADING"
    assert web.patch(f"/hypotheses/{b['id']}", json={"status": "LEADING"}).json()["status"] == "LEADING"
    with tx() as conn:
        rows = attribution.hypotheses(conn, w["u"], w["p"]["id"])
        assert [h["status"] for h in rows if str(h["id"]) == a["id"]] == ["OPEN"], "only one leads"
        assert str(rows[-1]["id"]) == a["id"] and len(rows) == 3
        assert {str(h["id"]) for h in attribution.hypotheses(conn, w["plain"], w["p"]["id"])} == {a["id"], b["id"]}
    error(w["plainweb"].post(at, json={"statement": "The actor is Sam Example.", "names_person": True}), 403)
    error(w["plainweb"].patch(f"/hypotheses/{named['id']}", json={"status": "OPEN"}), 404)
    assert web.patch(f"/hypotheses/{a['id']}", json={"status": "REJECTED", "reason": "Both wrote at the same minute."}).status_code == 200
    assert weigh(b, w["item"], None).json()["stances"] == {}
    assert web.delete(f"/hypotheses/{b['id']}").status_code == 204
