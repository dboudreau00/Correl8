"""The chain catches every way of rewriting it. Damage is done as a superuser with the triggers off."""
from __future__ import annotations

import threading

import pytest

from correl8 import ledger

SAM = ledger.Actor(None, "Sam")


@pytest.fixture
def book(scratch, connect):
    app, owner = scratch
    with connect(app) as conn:
        for n in range(1, 9):
            ledger.record(conn, SAM, "TESTED", "thing", None, number=n, text="кириллица \u202e \"quoted\"", ratio=0.10)

    class Book:
        def damage(self, *statements):
            with connect(owner) as conn:
                conn.execute("SET session_replication_role = replica")      # every trigger off
                for s in statements:
                    conn.execute(s)

        def verdict(self):
            with connect(app) as conn:
                return ledger.verify(conn)

        def anchor(self):
            with connect(app) as conn:
                return ledger.anchor(conn)

        def add(self, n=1):
            with connect(app) as conn:
                for _ in range(n):
                    ledger.record(conn, SAM, "TESTED")
    return Book()


def test_an_untouched_ledger_is_intact(book):
    assert (book.verdict().rows, book.verdict().problems) == (8, [])
    assert book.anchor() == 8 and book.anchor() is None
    v = book.verdict()
    assert v.intact and v.anchors == 1


@pytest.mark.parametrize("change", ["detail = '{\"number\": 99}'", "actor_name = 'Alex'", "action = 'OTHER'",
                                    "at = at + interval '1 microsecond'", "object_type = NULL", "profile_id = gen_random_uuid()"])
def test_an_edited_row_is_caught(book, change):
    book.damage(f"UPDATE ledger SET {change} WHERE seq = 4")
    assert book.verdict().problems == ["Row 4 was changed after it was written."]


def test_an_edited_row_with_a_fresh_hash_is_caught(book):
    book.damage("UPDATE ledger SET action = 'OTHER' WHERE seq = 4",
                "UPDATE ledger l SET hash = sha256(l.prev_hash || convert_to(ledger_payload(l), 'UTF8')) WHERE seq = 4")
    assert book.verdict().problems == ["Row 5 does not follow the row before it."]


def test_an_altered_payload_function_does_not_hide_an_edit(book):
    book.damage("UPDATE ledger SET action = 'OTHER' WHERE seq = 4",
                """CREATE OR REPLACE FUNCTION ledger_payload(l ledger) RETURNS text LANGUAGE sql STABLE AS
                   $$ SELECT 'whatever you like' $$""")
    assert not book.verdict().intact


def test_a_missing_row_is_caught(book):
    book.damage("DELETE FROM ledger WHERE seq = 4")
    assert "Row 4 is missing." in book.verdict().problems


def test_missing_first_rows_are_caught(book):
    book.damage("DELETE FROM ledger WHERE seq <= 2")
    assert not book.verdict().intact


def test_cutting_off_the_end_is_caught(book):
    book.anchor()
    book.damage("DELETE FROM ledger WHERE seq > 5")
    assert book.verdict().problems == ["Row 8 was anchored and is no longer in the ledger."]
    book.add(5)               # growing back past the anchor does not help
    assert book.verdict().problems == ["Row 8 does not match its locked anchor: the ledger was rebuilt."]


REBUILD = """DO $$ DECLARE r ledger; p bytea := '\\x00'; BEGIN
               FOR r IN SELECT * FROM ledger ORDER BY seq LOOP
                 IF r.seq = 4 THEN r.action := 'OTHER'; END IF;
                 r.prev_hash := p; r.hash := sha256(p || convert_to(ledger_payload(r), 'UTF8')); p := r.hash;
                 UPDATE ledger SET action = r.action, prev_hash = r.prev_hash, hash = r.hash WHERE seq = r.seq;
               END LOOP; END $$"""


def test_rebuilding_the_whole_chain_is_caught(book):
    book.anchor()
    book.damage(REBUILD)
    assert book.verdict().problems == ["Row 8 does not match its locked anchor: the ledger was rebuilt."]


def test_rebuilding_the_chain_and_forgetting_the_anchor_is_caught(book):
    book.anchor()
    book.damage(REBUILD, "DELETE FROM ledger_anchor")
    (problem,) = book.verdict().problems
    assert "is in locked storage but not in the database" in problem


def test_rebuilding_the_chain_and_the_anchor_row_is_caught(book):
    """The locked copy wins over whatever the database says it holds."""
    book.anchor()
    book.damage(REBUILD, "UPDATE ledger_anchor a SET hash = l.hash FROM ledger l WHERE l.seq = a.seq")
    assert book.verdict().problems == ["Row 8 does not match its locked anchor: the ledger was rebuilt."]


def test_a_second_anchor_under_the_same_name_does_not_replace_the_first(book):
    import json

    from correl8 import store
    book.anchor()
    key = next(iter(store.list_anchors()))
    store.write_anchor(8, json.dumps({"seq": 8, "hash": "00", "at": ""}).encode())
    assert json.loads(store.read_anchor(key))["hash"] != "00"
    assert book.verdict().intact


def cut_short(book, monkeypatch):
    """The locked copy is written, and the worker stops before its row is committed."""
    from correl8 import store
    real = store.write_anchor
    monkeypatch.setattr(store, "write_anchor", lambda *a: (real(*a), 1 / 0))
    with pytest.raises(ZeroDivisionError):
        book.anchor()
    monkeypatch.setattr(store, "write_anchor", real)


def test_an_anchor_cut_short_confirms_the_chain(book, monkeypatch):
    cut_short(book, monkeypatch)
    book.add()
    assert book.anchor() == 9
    v = book.verdict()
    assert v.intact and v.anchors == 2, v.problems


@pytest.mark.parametrize("damage", [(REBUILD,), ("DELETE FROM ledger WHERE seq > 5",)])
def test_an_anchor_cut_short_still_catches_tampering(book, monkeypatch, damage):
    cut_short(book, monkeypatch)
    book.damage(*damage)
    (problem,) = book.verdict().problems
    assert "not in the database" in problem and "ow 8 " in problem


def test_an_anchor_nobody_can_read_or_that_names_another_row_is_a_problem(book):
    import json

    from correl8 import store
    for seq, body in ((3, b"junk"), (4, json.dumps({"seq": 5, "hash": "00"}).encode())):
        store.write_anchor(seq, body)
    assert len(book.verdict().problems) == 2


def test_a_row_that_may_still_be_rolled_back_is_never_anchored(scratch, connect):
    app, _ = scratch
    with connect(app) as conn, pytest.raises(RuntimeError, match="changed nothing"):
        ledger.record(conn, SAM, "TESTED")
        ledger.anchor(conn)
    from correl8 import store
    assert not store.list_anchors()


def test_many_writers_make_one_chain(scratch, connect):
    app, _ = scratch

    def write(n):
        for _ in range(10):
            with connect(app) as conn:
                ledger.record(conn, ledger.Actor(None, f"w{n}"), "TESTED")

    threads = [threading.Thread(target=write, args=(n,)) for n in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    with connect(app) as conn:
        v = ledger.verify(conn)
    assert (v.rows, v.problems) == (60, [])


def test_a_refused_change_leaves_no_row(scratch, connect):
    app, _ = scratch
    with pytest.raises(ZeroDivisionError), connect(app) as conn:
        ledger.record(conn, SAM, "TESTED")
        1 / 0  # noqa: B018
    with connect(app) as conn:
        assert ledger.verify(conn).rows == 0
