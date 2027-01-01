"""Where the packages of 0.2.0 meet: what one of them hides or protects, another must still treat rightly."""
from __future__ import annotations

import os

import make
import psycopg
from psycopg.rows import dict_row

from correl8 import backup_set, items
from correl8.db import value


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
