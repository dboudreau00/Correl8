"""Where the modules meet: what one of them does to keep the promises of another."""
from __future__ import annotations

import make
import pytest
from api import Browser, error

from correl8 import config, items, jobs
from correl8.db import Jsonb, one, value


def test_an_exported_table_come_back_supports_nothing(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u, "bit_forge")
        make.item(conn, p, u)
        for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
            conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'Declared for a test', %s)", (key, u.id))
    b = Browser(u)
    table = b.get(f"/profiles/{p['id']}/export.csv", params={"table": "evidence"})
    assert table.status_code == 200
    r = b.post(f"/profiles/{p['id']}/items/upload", data={"kind": "FILE"}, files={"file": ("x.csv", table.content, "text/csv")})
    assert r.status_code < 300, r.text
    with tx() as conn:
        assert one(conn, "SELECT origin FROM item WHERE id = %s", (r.json()["id"],))["origin"] == "CORREL8_EXPORT"


def test_ruling_out_a_text_ends_the_comparison_made_from_it(tx):
    with tx() as conn:
        u = make.user(conn)
        p, other = make.profile(conn, u), make.profile(conn, u)
        text = make.item(conn, p, u)
        made = make.item(conn, p, u, kind="ANALYSIS", origin="ANALYSIS_STYLE")
        c = make.claim(conn, p, u, made, section="ATTRIBUTION", label="Same writer")
        make.grade(conn, u, c, "LOW")
        row = one(conn, """INSERT INTO style_comparison (profile_id, other_id, language, words, other_words, background, score, band, reasons,
                                                         inputs, created_by)
                           VALUES (%s, %s, 'en', 5000, 5000, 9, 0.9, 'CONSISTENT', '[]', %s, %s) RETURNING id""",
                  (p["id"], other["id"], Jsonb([str(text["id"])]), u.id))
        conn.execute("INSERT INTO style_saved (comparison_id, item_id) VALUES (%s, %s)", (row["id"], made["id"]))
    with tx() as conn:
        assert items.set_state(conn, u, text["id"], "RULED_OUT", reason="Somebody else wrote it.")["lowered"] == ["Same writer"]
    with tx() as conn:
        assert one(conn, "SELECT state FROM item WHERE id = %s", (made["id"],))["state"] == "RULED_OUT"
        assert one(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],))["confidence"] is None


@pytest.mark.parametrize("change", [{"profile_id": None, "incidental": False}, {"incidental": True}])
def test_taking_a_speaker_off_a_profile_ends_the_comparison_that_read_them(tx, change):
    with tx() as conn:
        u = make.user(conn)
        p, other = make.profile(conn, u), make.profile(conn, u)
        chat = make.item(conn, p, u, kind="CHAT", provenance_class="OPEN_GROUP")
        for key, who in (("k", p), ("other", None)):
            conn.execute("INSERT INTO chat_speaker (item_id, speaker_key, speaker, profile_id, message_count) VALUES (%s, %s, %s, %s, 9)",
                         (chat["id"], key, key, who and who["id"]))
        made = make.item(conn, p, u, kind="ANALYSIS", origin="ANALYSIS_STYLE")
        c = make.claim(conn, p, u, made, section="ATTRIBUTION", label="Same writer")
        make.grade(conn, u, c, "LOW")
        row = one(conn, """INSERT INTO style_comparison (profile_id, other_id, language, words, other_words, background, score, band, reasons,
                                                         inputs, created_by)
                           VALUES (%s, %s, 'en', 5000, 5000, 9, 0.9, 'CONSISTENT', '[]', %s, %s) RETURNING id""",
                  (p["id"], other["id"], Jsonb([str(chat["id"])]), u.id))
        conn.execute("INSERT INTO style_saved (comparison_id, item_id) VALUES (%s, %s)", (row["id"], made["id"]))

    def confidence():
        with tx() as conn:
            return value(conn, "SELECT confidence FROM claim WHERE id = %s", (c["id"],))

    put = lambda **f: Browser(u).put(f"/items/{chat['id']}/speakers", json=f).status_code  # noqa: E731
    assert put(key="other", profile_id=str(other["id"]), incidental=False) == 200 and confidence() == "LOW"
    assert put(**({"key": "k", "profile_id": str(p["id"])} | change)) == 200 and confidence() is None


def test_a_job_whose_worker_keeps_dying_is_reported(tx, monkeypatch):
    told = []
    monkeypatch.setitem(jobs._handlers, "odd", (lambda p: None, lambda p, m: told.append((p, m))))
    with tx() as conn:
        for attempts in (1, 3):
            conn.execute("""INSERT INTO job (kind, payload, state, attempts, started_at)
                            VALUES ('odd', %s, 'RUNNING', %s, now() - interval '1 hour')""", (Jsonb({"n": attempts}), attempts))
    jobs.run_all()
    assert [p for p, _ in told] == [{"n": 3}]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM job WHERE kind = 'odd' AND state = 'DONE'") == 1


def test_a_nul_character_is_refused_in_words(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
    b = Browser(u)
    e = error(b.post(f"/profiles/{p['id']}/notes", json={"body": "a\x00b"}), 400, "invalid")
    assert "NUL" in " ".join(e["reasons"])
    assert b.post(f"/profiles/{p['id']}/notes", json={"body": "typed \\x00 is fine"}).status_code < 300


def test_who_may_change_an_item_is_said(tx):
    with tx() as conn:
        u, viewer = make.user(conn), make.user(conn, "VIEWER")
        i = make.item(conn, make.profile(conn, u), u)
    assert Browser(u).get(f"/items/{i['id']}").json()["can_write"] is True
    assert Browser(viewer).get(f"/items/{i['id']}").json()["can_write"] is False


def test_a_damaged_key_is_explained(monkeypatch):
    monkeypatch.setenv("CORREL8_KEK", "not base64!")
    with pytest.raises(config.ConfigError, match="not valid base64"):
        config._key_ring()
