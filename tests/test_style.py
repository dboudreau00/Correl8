"""Typing signature. The writers here are made by a small program, so this proves the code and not the method."""
from __future__ import annotations

import datetime as dt
import random
import time
import uuid

import make
import numpy as np
import pytest
from api import Browser, error

from correl8 import style
from correl8.db import value

START = dt.datetime(2026, 1, 5, 18, tzinfo=dt.UTC)
SUBJECTS = "price access shop panel build server domain ticket channel client order week market sample window review batch".split()
VERBS = "send check sell update move finish open close ask wait pay test confirm offer build answer".split()


class Writer:
    """Somebody with habits of their own: which small words they reach for, and how they type."""

    def __init__(self, seed: int):
        r = self.r = random.Random(seed)
        pool = list(style.FUNCTION_WORDS["en"])
        self.small = r.sample(pool, 40)
        self.weights = [r.paretovariate(1.1) for _ in self.small]
        self.nouns, self.verbs = r.sample(SUBJECTS, 9), r.sample(VERBS, 9)
        self.ends = r.choice([".", "", "!!", "...", " .", "))"])
        self.lower, self.slang, self.comma = r.random() < 0.5, r.choice([None, "thx", "pls", "u", "gonna"]), r.choice([", ", ",", " , "])
        self.length = r.randint(7, 16)

    def line(self, r: random.Random) -> str:
        words = []
        for _ in range(max(3, int(r.gauss(self.length, 2)))):
            words.append(r.choices(self.small, self.weights)[0] if r.random() < 0.62 else r.choice(self.nouns if r.random() < 0.5 else self.verbs))
        if self.slang and r.random() < 0.35:
            words.append(self.slang)
        text = " ".join(words)
        if r.random() < 0.5:
            text = text.replace(" ", self.comma, 1)
        return (text if self.lower else text.capitalize()) + (self.ends if r.random() < 0.7 else "")


def talk(conn, u, page, who, key, writer, words=1300, seed=0, start=START, **more):
    """One chat on `page` in which `who` wrote about `words` words as `key`."""
    item = make.item(conn, page, u, kind="CHAT", provenance_class="OPEN_GROUP", **more)
    r, lines, n = random.Random(seed or uuid.uuid4().int), [], 0
    while n < words:
        lines.append(writer.line(r))
        n += len(lines[-1].split())
    conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, profile_id, message_count) VALUES (%s, %s, %s, %s, %s)",
                 (item["id"], key, key, who["id"], len(lines)))
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO chat_message (item_id, seq, speaker, speaker_key, sent_at, body, clean) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        [(item["id"], i, key, key, start + dt.timedelta(minutes=7 * i), t, t) for i, t in enumerate(lines)])
    return item


def confirmed(conn, u, p, key):
    conn.execute("""INSERT INTO account (profile_id, type, value, norm, strong, control, created_by)
                    VALUES (%s, 'TELEGRAM_USER', %s, %s, false, 'CONFIRMED', %s)""", (p["id"], key, key, u.id))


@pytest.fixture(scope="module")
def world():
    """Nine actors with two confirmed accounts each, and one pair of profiles that are secretly one writer."""
    from correl8.db import transaction
    with transaction() as conn:
        u, admin = make.user(conn), make.user(conn, "ADMIN")
        people, tag = [], uuid.uuid4().hex[:5]
        for n in range(9):
            p, w = make.profile(conn, u, tags=["demo"]), Writer(100 + n)
            for k in "ab":
                key = f"w{n}{k}_{tag}"
                talk(conn, u, p, p, key, w, seed=1000 + n * 2 + (k == "b"))
                confirmed(conn, u, p, key)
            people.append(p)
        one, two, far = make.profile(conn, u), make.profile(conn, u), make.profile(conn, u)
        for n, (p, w) in enumerate(((one, 500), (two, 500), (far, 501))):
            talk(conn, u, p, p, f"x{n}_{tag}", Writer(w), words=2500, seed=2000 + n)
    return {"u": u, "web": Browser(u), "admin": Browser(admin), "people": people, "one": one, "two": two, "far": far}


def compare(w, a, b, who=None):
    r = (who or w["web"]).post(f"/profiles/{a['id']}/style/compare", json={"other_id": str(b["id"])})
    assert r.status_code == 200, r.text
    return r.json()


def test_without_a_calibration_it_decides_nothing_and_with_one_it_does(tx, world):
    w = world
    before = compare(w, w["one"], w["two"])
    assert before["band"] == "INCONCLUSIVE" and before["calibration"] is None and before["background"] >= 5
    error(w["web"].post(f"/style/comparisons/{before['id']}/save"), 409)

    error(w["web"].post("/style/calibrations", json={"language": "en"}), 403)
    error(w["admin"].post("/style/calibrations", json={"language": "ru"}), 409)
    made = w["admin"].post("/style/calibrations", json={"language": "en"})
    assert made.status_code == 200, made.text
    k = made.json()
    assert k["accounts"] == 18 and k["same_pairs"] == 9 and k["different_pairs"] == 144 and k["synthetic"] is True
    assert k["false_match"]["STRONGLY_CONSISTENT"] <= k["false_match"]["CONSISTENT"] <= 0.05
    assert set(k["missed_match"]) == {"CONSISTENT", "STRONGLY_CONSISTENT"}

    began = time.monotonic()
    same, other = compare(w, w["one"], w["two"]), compare(w, w["one"], w["far"])
    assert time.monotonic() - began < 8
    assert same["band"] in ("CONSISTENT", "STRONGLY_CONSISTENT") and same["provisional"] and same["calibration"]["id"] == k["id"]
    assert other["band"] in ("INCONSISTENT", "INCONCLUSIVE")
    assert same["reasons"] and set(same["reasons"][0]) == {"label", "this_profile", "other_profile", "typical"}
    assert any("as in “" in r["this_profile"] for r in same["reasons"] + other["reasons"])

    saved = w["web"].post(f"/style/comparisons/{same['id']}/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["kind"] == "ANALYSIS" and saved.json()["state"] == "LINKED"
    assert w["web"].post(f"/style/comparisons/{same['id']}/save").json()["id"] == saved.json()["id"]
    with tx() as conn:
        assert value(conn, "SELECT origin FROM item WHERE id = %s", (saved.json()["id"],)) == "ANALYSIS_STYLE"
        c = make.claim(conn, w["one"], w["u"], saved.json(), section="STYLE")
        with pytest.raises(Exception, match="low confidence at most"):
            make.grade(conn, w["u"], c, "MODERATE")
        back = style.comparison_between(conn, w["u"], w["two"]["id"], w["one"]["id"])
        assert back["other"]["id"] == w["one"]["id"] and back["saved_item_id"] and back["reasons"][0]["this_profile"] == same["reasons"][0]["other_profile"]
        assert [x["language"] for x in style.calibrations(conn)] == ["en"]


def test_a_fingerprint_says_how_they_write_and_when(tx, world):
    w = world
    r = w["web"].post(f"/profiles/{w['one']['id']}/style/fingerprint").json()
    (f,) = r["fingerprints"]
    assert f["language"] == "en" and f["sufficiency"] == "PROVISIONAL" and f["words"] >= 2000 and f["habits"]
    assert sum(f["rhythm"]["hours_utc"]) == f["rhythm"]["timed"] == f["messages"] and r["sources"]["items"] == 1
    got = w["web"].get(f"/profiles/{w['one']['id']}/style").json()
    assert [x["id"] for x in got["fingerprints"]] == [f["id"]]


def test_it_declines(tx, world):
    w = world
    with tx() as conn:
        short, quiet = make.profile(conn, w["u"]), make.profile(conn, w["u"])
        talk(conn, w["u"], short, short, f"s_{uuid.uuid4().hex[:6]}", Writer(7), words=300)
        talk(conn, w["u"], quiet, quiet, f"q_{uuid.uuid4().hex[:6]}", Writer(8), words=1500, state="POSSIBLE")
    e = error(w["web"].post(f"/profiles/{short['id']}/style/fingerprint"), 409)
    assert "1,000 words" in e["message"] and "words in en" in e["reasons"][0]
    error(w["web"].post(f"/profiles/{quiet['id']}/style/fingerprint"), 409)       # not accepted as evidence yet
    c = compare(w, w["one"], short)
    assert c["band"] == "INSUFFICIENT_TEXT" and c["reasons"] == [] and c["calibration"] is None and not c["provisional"]
    error(w["web"].post(f"/profiles/{short['id']}/style/compare", json={"other_id": str(short["id"])}), 400)


def test_text_above_the_clearance_is_neither_read_nor_quoted(tx, world):
    w = world
    with tx() as conn:
        p, low = make.profile(conn, w["u"]), make.user(conn, clearance="AMBER")
        talk(conn, w["u"], p, p, f"r_{uuid.uuid4().hex[:6]}", Writer(500), words=2000, classification="RED")
    web = Browser(low)
    full = w["web"].post(f"/profiles/{p['id']}/style/fingerprint").json()
    assert full["fingerprints"] and compare(w, w["one"], p)["words"]
    with tx() as conn:
        kept = style.frozen(conn, w["u"], p["id"])
        assert kept["fingerprints"][0]["classification"] == kept["comparisons"][0]["classification"] == "RED"
        assert "as in “" not in str(kept["comparisons"]) and style.frozen(conn, low, p["id"]) == {"fingerprints": [], "comparisons": []}
    mine = web.get(f"/profiles/{p['id']}/style").json()
    assert mine["fingerprints"] == [] and mine["comparisons"] == [] and mine["sources"] == {"items": 0, "words": 0}
    error(web.post(f"/profiles/{p['id']}/style/fingerprint"), 409)
    assert compare(w, w["one"], p, web)["band"] == "INSUFFICIENT_TEXT"
    with tx() as conn:
        assert style.comparison_between(conn, low, w["one"]["id"], p["id"])["band"] == "INSUFFICIENT_TEXT"


def test_the_same_advert_on_both_pages_is_not_a_match(tx, world):
    w = world
    with tx() as conn:
        a, b = make.profile(conn, w["u"]), make.profile(conn, w["u"])
        for p in (a, b):
            talk(conn, w["u"], p, p, f"ad_{uuid.uuid4().hex[:6]}", Writer(9), words=1500, seed=77)
    assert compare(w, a, b)["band"] == "INSUFFICIENT_TEXT"


def test_languages_are_told_apart():
    assert style.guess("the price is fixed and you can ask for it") == "en"
    assert style.guess("привет, пиши мне если что") == "ru" and style.guess("ghbdtn rfr ltkf") == "ru"
    assert style.guess("привіт, пиши якщо є питання") == "uk"
    assert style.guess("privet brat, kak dela, nado pogovorit") == "ru-Latn"
    assert style.guess("ich habe das nicht und will es auch nicht") == "de"
    assert style.guess("ok") is None and style.guess("lorem zzz qqq www xxx yyy vvv") == "und"


def test_the_score_is_repeatable_and_the_same_from_both_sides():
    def sample(seed, n):
        r, w = random.Random(n), Writer(seed)
        return style.Sample([style.Text(f"{seed}-{n}", "k", None, w.line(r)) for _ in range(140)], "en")
    others = [sample(s, 1) for s in range(20, 27)]
    a, b, c = sample(1, 1), sample(1, 2), sample(2, 1)
    assert style.score(a, b, others) == style.score(b, a, others[::-1])
    assert style.score(a, b, others) > style.score(a, c, others)


def test_a_threshold_is_out_of_reach_when_strangers_score_as_high():
    t = style._thresholds(np.array([0.9, 1.0, 1.0]), np.array([1.0] * 5 + [0.1] * 20))
    assert t["CONSISTENT"] == t["STRONGLY_CONSISTENT"] == style.NEVER
    assert style._band(1.0, {"thresholds": t}) == "INCONCLUSIVE"
