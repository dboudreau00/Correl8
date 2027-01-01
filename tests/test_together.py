"""Where the packages of 0.2.0 meet: what one of them hides or protects, another must still treat rightly."""
from __future__ import annotations

import dataclasses
import datetime as dt
import os

import make
import psycopg
import wallets
from psycopg.rows import dict_row

from correl8 import audit, backup_set, items, payments, profiles
from correl8.db import all_rows, value


def test_a_backup_holds_what_is_in_the_trash_and_nothing_else_sees_it(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        kept, gone = make.item(conn, p, u, state="POSSIBLE"), make.item(conn, p, u, state="POSSIBLE")
        items.trash(conn, u, [gone["id"]], "Taken in twice")
    with psycopg.connect(os.environ["CORREL8_DATABASE_URL"], row_factory=dict_row) as conn:
        seen = lambda table: value(conn, f"SELECT count(*) FROM {table} WHERE id = ANY(%s)", ([kept["id"], gone["id"]],))  # noqa: E731
        assert seen("item") == 1 and seen("labelled") == 1, "the trash is out of sight, also through the view that labels things"
        conn.rollback()
        copy = b"".join(backup_set.dump(conn))
    assert str(kept["id"]).encode() in copy and str(gone["id"]).encode() in copy, "until its day comes it is evidence, and is backed up"


def _payment(conn, u, p, item):
    return payments.add(conn, u, p["id"], sender={"value": wallets.btc("a")}, receiver={"value": wallets.btc("b")}, amount="3", asset="BTC",
                        item_ids=[item["id"]])


def test_what_a_payment_rests_on_is_kept_from_the_trash_and_from_the_clock(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        under, free = make.item(conn, p, u, state="POSSIBLE"), make.item(conn, p, u, state="POSSIBLE")
        _payment(conn, u, p, under)
    with tx() as conn:
        out = items.trash(conn, u, [under["id"], free["id"]], "Not needed")
        assert out["trashed"] == 1 and "A payment of 3 BTC rests on it" in out["refused"][0]["why"]
        held = {r["id"]: r["held"] for r in all_rows(conn, f"SELECT i.id, {items.RESTED_ON} AS held FROM item i WHERE i.id = ANY(%s)",
                                                       ([under["id"], free["id"]],))}
        assert held == {under["id"]: True}, "the daily job asks the same question, and the other one is in the trash"
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'ITEM_DELETE_REFUSED' AND object_id = %s AND actor_id = %s",
                     (under["id"], u.id)) == 1, "a refused deletion is on record"


def test_an_identifier_read_from_an_item_keeps_it_from_the_clock(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        i = make.item(conn, p, u)
        conn.execute("""INSERT INTO account (profile_id, type, value, norm, item_id, created_by, strong)
                        VALUES (%s, 'JABBER', 'a__b@jabber.example.test', 'a__b@jabber.example.test', %s, %s, true)""", (p["id"], i["id"], u.id))
        assert value(conn, f"SELECT {items.RESTED_ON} FROM item i WHERE i.id = %s", (i["id"],)) is True


def test_the_trash_goes_with_a_merge_and_can_be_restored_there(tx):
    with tx() as conn:
        u = make.user(conn, "ADMIN")
        winner, loser = make.profile(conn, u), make.profile(conn, u)
        gone = make.item(conn, loser, u, state="POSSIBLE")
        items.trash(conn, u, [gone["id"]], "Taken in twice")
    with tx() as conn:
        profiles.merge(conn, dataclasses.replace(u, mfa_at=dt.datetime.now(dt.UTC)), winner["id"], loser["id"], "One and the same")
    with tx() as conn:
        with items._trash_seen(conn):
            assert value(conn, "SELECT profile_id FROM item WHERE id = %s AND trashed_at IS NOT NULL", (gone["id"],)) == winner["id"], \
                "it is in the trash of the profile the rest went to"
        assert items.restore(conn, u, [gone["id"]])["restored"] == 1
        assert value(conn, "SELECT profile_id FROM item WHERE id = %s", (gone["id"],)) == winner["id"]


def test_the_log_names_a_trashed_item_for_those_who_could_open_it(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        gone = make.item(conn, p, u, state="POSSIBLE", title="A namesake on another forum")
        items.trash(conn, u, [gone["id"]], "Not them")
    with tx() as conn:
        assert audit._labels(conn, [("item", gone["id"])]) == {("item", gone["id"]): "A namesake on another forum"}


def test_a_long_run_of_question_marks_or_digits_is_read_at_once():
    import time

    from correl8 import identifiers
    began = time.monotonic()
    assert identifiers.make("BTC_ADDR", "?" * 200_000 + "\n" + "x" * 10) is None
    assert payments._amount_in("9" * 200_000 + " BTC")[1] in ("BTC", "")
    assert payments._amount_in("paid 1,5 BTC and 1,250 USDT")[0] == "1.5"
    assert payments._amount_in("paid 1,250 USDT")[0] == "1250" and payments._amount_in("paid 0,4821 BTC")[0] == "0.4821"
    assert time.monotonic() - began < 2


def test_only_a_cookie_of_our_own_shape_is_handed_back(tx):
    from correl8 import accounts
    with tx() as conn:
        u = make.user(conn)
        other = make.user(conn)
        ours = accounts.remember_device(conn, u.id, "")
        assert accounts.remember_device(conn, u.id, ours) is None, "a browser that is known keeps its cookie"
        assert accounts.remember_device(conn, other.id, ours) is None, "a second account in that browser is remembered under the same one"
        assert value(conn, "SELECT count(*) FROM known_device WHERE user_id = ANY(%s)", ([u.id, other.id],)) == 2
        odd = "a" * 19 + "; Domain=example.test"
        fresh = accounts.remember_device(conn, u.id, odd)
        assert fresh and fresh != odd and "Domain" not in fresh
