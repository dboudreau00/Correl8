"""Review 1: whether off stays off when a backup is put back."""
from __future__ import annotations

from test_backup import back, folder, furnish, installs  # noqa: F401

from correl8 import backup, capture, jobs, partners, sharing
from correl8.db import value


def test_a_backup_that_is_put_back_calls_nobody_until_somebody_allows_it_again(installs, folder, monkeypatch):  # noqa: F811
    """A backup was made while the firm shared. Afterwards the connection was ended and sharing turned off. Then the backup is put back, or tried on a second machine."""
    i, called = installs(), []
    case = furnish(i)
    with i.tx() as conn:
        uid = case["user"].id
        conn.execute("INSERT INTO installation (name, sharing, sharing_by, sharing_at) VALUES ('Ash', true, %s, now())", (uid,))
        sealed, kek_id = partners._wrap("t" * 43, b"s" * 20)
        conn.execute("""INSERT INTO partner (name, state, we_invited, url, most, public_key, token_hash, sealed, kek_id, created_by, confirmed_by, confirmed_at)
                        VALUES ('Birch', 'ACTIVE', true, 'https://birch.example.test', 'AMBER', sha256('k'), sha256('t'), %s, %s, %s, %s, now())""", (sealed, kek_id, uid, uid))
    backup.run()
    with i.tx() as conn:
        conn.execute("UPDATE partner SET state = 'ENDED', token_hash = NULL, sealed = NULL, kek_id = NULL, ended_at = now()")
        conn.execute("UPDATE installation SET sharing = false")
    other = installs(template=None)
    back(folder, other)

    def post(url, *x, **k):
        called.append(url)
        raise ConnectionRefusedError
    monkeypatch.setattr(capture, "post", post)
    with other.tx() as conn:
        on = value(conn, "SELECT sharing_allowed()")
    sharing.watch()         # what the worker does 20 seconds after it starts
    jobs.run_all()
    assert (on, called) == (False, [])
