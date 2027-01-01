"""Connections between firms: off until allowed, nothing before people compared the key, and nothing for anybody without the secret."""
from __future__ import annotations

import base64
import json
import re

import firms
import psycopg
import pytest
from api import error

from correl8 import capture, config, partners, signing
from correl8.db import one, value


@pytest.fixture
def two(monkeypatch):
    with firms.several(monkeypatch, "Ash Intelligence", "Birch Research") as made:
        yield made


@pytest.fixture
def joined(two):
    a, b = two
    a.allow(), b.allow()
    return a, b, *firms.connect(a, b)


# -- off by default --------------------------------------------------------------------------------------------

def test_sharing_is_off_on_a_new_installation_and_nothing_starts_it_by_itself(two):
    a, b = two
    got = a.good("GET", "/partners", "boss")
    assert got["self"]["sharing"] is False and got["partners"] == []
    a.good("PATCH", "/partners/self", "boss", json={"name": a.name})
    assert a.good("GET", "/partners", "boss")["self"]["sharing"] is False       # a name is not a yes
    assert "off" in error(a.ask("POST", "/partners", "boss", json={"name": "Birch"}), 409, "conflict")["message"]
    made = partners.Channel("t" * 43, b"s" * 20, True)
    e = firms.serve(a, f"{partners.PREFIX}/sync", made.seal("sync", b"{}"), {"Authorization": "Bearer " + "t" * 43})
    assert e.status == 404                      # as if there were nothing at that address


def test_only_the_master_administrator_allows_it_and_with_a_fresh_code(two):
    a, _ = two
    a.good("PATCH", "/partners/self", "boss", json={"name": a.name})
    with a.tx() as conn:
        import make
        other = make.user(conn, "ADMIN")
    with a.here():
        from api import Browser
        error(Browser(other).post("/partners/self/sharing", json={"on": True}), 403)
    error(a.ask("POST", "/partners/self/sharing", "desk", json={"on": True}), 403)
    with a.here():
        a.boss.stale()
    error(a.ask("POST", "/partners/self/sharing", "boss", json={"on": True}), 403, "confirm")
    assert a.good("GET", "/partners", "boss")["self"]["sharing"] is False


def test_the_database_itself_refuses_a_connection_while_it_is_off(two):
    a, _ = two
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="sharing with other firms is off"), a.tx() as conn:
        conn.execute("""INSERT INTO partner (name, state, we_invited, token_hash, sealed, kek_id, created_by)
                        VALUES ('Birch', 'INVITED', true, sha256('x'), 'x', 'k1', %s)""", (a.admin.id,))


def test_turning_it_off_stops_every_connection_and_turning_it_on_goes_on(joined):
    a, b, at_a, at_b = joined
    a.good("POST", "/partners/self/sharing", "boss", json={"on": False})
    b.good("POST", f"/partners/{at_b}/call", "boss")
    b.work()
    assert "turned sharing off" in firms.partner(b, at_b)["last_problem"]
    a.good("POST", "/partners/self/sharing", "boss", json={"on": True})
    b.good("POST", f"/partners/{at_b}/call", "boss")
    b.work()
    assert firms.partner(b, at_b)["last_problem"] == "" and firms.partner(a, at_a)["state"] == "ACTIVE"
    said = [r["action"] for r in a.rows("SELECT action FROM ledger WHERE action LIKE 'SHARING%%' ORDER BY seq")]
    assert said == ["SHARING_ALLOWED", "SHARING_STOPPED", "SHARING_ALLOWED"]


def test_a_new_connection_starts_with_nothing_allowed_to_leave(two):
    a, b = two
    a.allow(), b.allow()
    at_a, at_b = firms.connect(a, b, most=None)
    assert firms.partner(a, at_a)["most"] is None and firms.partner(b, at_b)["most"] is None


# -- connecting ------------------------------------------------------------------------------------------------

def test_invitation_and_secret_are_shown_once_and_kept_sealed(two):
    a, _ = two
    a.allow()
    made = a.good("POST", "/partners", "boss", json={"name": "Birch", "most": "GREEN"})
    assert re.fullmatch(r"([A-Z2-7]{4}-){7}[A-Z2-7]{4}", made["secret"])
    inside = json.loads(base64.urlsafe_b64decode(made["invitation"].removeprefix("correl8-invite-1.") + "=="))
    assert inside["url"] == a.url and inside["key"] and "secret" not in inside
    again = a.ask("GET", "/partners", "boss").text
    assert made["secret"] not in again and inside["token"] not in again
    [row] = a.rows("SELECT * FROM partner")
    assert inside["token"].encode() not in bytes(row["sealed"]) and inside["token"] not in str(a.rows("SELECT * FROM ledger"))


def test_nothing_flows_until_somebody_here_compared_the_key(two):
    a, b = two
    a.allow(), b.allow()
    made = a.good("POST", "/partners", "boss", json={"name": b.name, "most": "AMBER"})
    at_b = b.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"], "most": "AMBER"})
    assert at_b["state"] == "WAITING"
    b.work()
    b.good("POST", f"/partners/{at_b['id']}/call", "boss")
    b.work()
    assert firms.partner(b, at_b["id"])["state"] == "WAITING"
    at_a = firms.partner(a, made["partner"]["id"])
    with b.tx() as conn:
        assert at_a["fingerprint"] == signing.current(conn).fingerprint and at_a["state"] == "WAITING"
    error(a.ask("POST", f"/partners/{at_a['id']}/confirm", "boss", json={"fingerprint": "0" * 64}), 409)
    assert firms.partner(a, at_a["id"])["state"] == "WAITING"
    a.good("POST", f"/partners/{at_a['id']}/confirm", "boss", json={"fingerprint": at_a["fingerprint"]})
    b.good("POST", f"/partners/{at_b['id']}/call", "boss")
    b.work()
    assert firms.partner(b, at_b["id"])["state"] == "WAITING"         # whoever joined has compared nothing yet
    b.good("POST", f"/partners/{at_b['id']}/confirm", "boss", json={"fingerprint": at_b["fingerprint"]})
    b.good("POST", f"/partners/{at_b['id']}/call", "boss")
    b.work()
    assert firms.partner(b, at_b["id"])["state"] == "ACTIVE"


def test_a_wrong_secret_connects_nobody(two):
    a, b = two
    a.allow(), b.allow()
    made = a.good("POST", "/partners", "boss", json={"name": b.name})
    other = a.good("POST", "/partners", "boss", json={"name": "Cedar"})
    error(b.ask("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": other["secret"]}), 409)
    assert firms.partner(a, made["partner"]["id"])["state"] == "INVITED" and b.good("GET", "/partners", "boss")["partners"] == []
    b.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"].lower().replace("-", " ")})


def test_an_invitation_works_once_and_not_after_it_lapsed(two):
    a, b = two
    a.allow(), b.allow()
    made = a.good("POST", "/partners", "boss", json={"name": b.name})
    both = {"invitation": made["invitation"], "secret": made["secret"]}
    with a.tx() as conn:
        conn.execute("UPDATE partner SET expires_at = now() - interval '1 minute'")
    error(b.ask("POST", "/partners/join", "boss", json=both), 409)
    with a.tx() as conn:
        conn.execute("UPDATE partner SET expires_at = now() + interval '1 day'")
    b.good("POST", "/partners/join", "boss", json=both)
    error(b.ask("POST", "/partners/join", "boss", json=both), 409)             # what was pasted opens nothing any more
    error(a.ask("POST", "/partners/join", "boss", json=both), 409)              # nor by the firm that made it


def test_an_invitation_that_was_altered_on_the_way_is_found_out(two):
    a, b = two
    a.allow(), b.allow()
    made = a.good("POST", "/partners", "boss", json={"name": b.name})
    inside = json.loads(base64.urlsafe_b64decode(made["invitation"].removeprefix("correl8-invite-1.") + "=="))
    forged = "correl8-invite-1." + base64.urlsafe_b64encode(json.dumps(inside | {"key": "11" * 32}).encode()).decode()
    assert "did not accept" in error(b.ask("POST", "/partners/join", "boss", json={"invitation": forged, "secret": made["secret"]}), 409)["message"]
    assert b.good("GET", "/partners", "boss")["partners"] == [] and firms.partner(a, made["partner"]["id"])["state"] == "INVITED"


def test_analysts_and_stale_codes_cannot_touch_connections(joined):
    a, _, at_a, _ = joined
    for method, path, body in (("GET", "/partners", None), ("POST", "/partners", {"name": "X"}), ("PATCH", f"/partners/{at_a}", {"most": "AMBER"}),
                               ("POST", f"/partners/{at_a}/renew", {}), ("POST", f"/partners/{at_a}/end", {"reason": "x"}), ("POST", f"/partners/{at_a}/call", {})):
        error(a.ask(method, path, "desk", json=body), 403)
    with a.here():
        a.boss.stale()
    for path, body in (("/partners", {"name": "X"}), (f"/partners/{at_a}/renew", {}), (f"/partners/{at_a}/end", {"reason": "x"}), (f"/partners/{at_a}/resume", {})):
        error(a.ask("POST", path, "boss", json=body), 403, "confirm")


def test_a_firm_nobody_can_reach_joins_and_cannot_invite(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch", closed=("Birch",)) as (a, b):
        a.allow(), b.allow()
        said = error(b.ask("POST", "/partners", "boss", json={"name": "Ash"}), 409)
        assert "cannot call this installation" in said["message"] and said["reasons"]
        at_a, at_b = firms.connect(a, b)
        assert firms.partner(a, at_a)["calls"] == "THEY" and firms.partner(b, at_b)["calls"] == "WE"
        error(a.ask("POST", f"/partners/{at_a}/call", "boss"), 409)


# -- the sealed call -------------------------------------------------------------------------------------------

def _last(firm) -> tuple[str, bytes, dict]:
    return firm.calls[-1]


def test_what_travels_is_sealed_and_names_nothing(joined):
    a, b, *_ = joined
    path, body, headers = _last(a)
    assert body[:4] == b"C8P1" and b"Birch" not in body and b"states" not in body
    assert a.calls and not any(b"secret" in k.lower().encode() for k in headers)


def test_a_call_is_good_once(joined):
    a, b, *_ = joined
    path, body, headers = _last(a)
    assert firms.serve(a, path, body, headers).status == 401


def test_a_call_cannot_be_altered_sent_elsewhere_or_late(joined, monkeypatch):
    a, b, at_a, at_b = joined
    with b.tx() as conn:
        row = one(conn, "SELECT * FROM partner WHERE id = %s", (at_b,))
        line = partners.channel(row)
    headers = {"Authorization": f"Bearer {line.token}"}
    good = line.seal("sync", b'{"v":1}')
    for bad in (good[:-1] + bytes([good[-1] ^ 1]), good[:11] + bytes([good[11] ^ 1]) + good[12:], b"", b"{}", good[:30], line.seal("join", b'{"v":1}')):
        assert firms.serve(a, f"{partners.PREFIX}/sync", bad, headers).status == 401
    # Neither played back as the other side's own words, nor written by somebody who only has the token.
    turned = partners.Channel(line.token, line.secret, not line.we_invited).seal("sync", b'{"v":1}')
    thief = partners.Channel(line.token, b"x" * 20, line.we_invited).seal("sync", b'{"v":1}')
    assert [firms.serve(a, f"{partners.PREFIX}/sync", x, headers).status for x in (turned, thief)] == [401, 401]
    real = partners.time.time
    for shift in (-partners.SKEW - 5, partners.SKEW + 5):
        monkeypatch.setattr(partners.time, "time", lambda s=shift: real() + s)
        late = line.seal("sync", b'{"v":1}')
        monkeypatch.setattr(partners.time, "time", real)
        assert firms.serve(a, f"{partners.PREFIX}/sync", late, headers).status == 401
    assert firms.serve(a, f"{partners.PREFIX}/sync", good, headers).status == 200


def test_an_answer_belongs_to_the_question_that_was_asked():
    ours, theirs = partners.Channel("t" * 43, b"s" * 20, False), partners.Channel("t" * 43, b"s" * 20, True)
    first, second = ours.seal("sync", b"1"), ours.seal("sync", b"2")
    answer = theirs.seal("sync", b"ok", answers=first[12:24])
    assert ours.open("sync", answer, answers=first[12:24])[0] == b"ok"
    with pytest.raises(partners.Unfit):
        ours.open("sync", answer, answers=second[12:24])
    with pytest.raises(partners.Unfit):
        ours.open("sync", answer)


def test_a_stranger_is_turned_away_before_the_body_is_read_and_is_recorded(joined):
    a, *_ = joined
    before = value_of(a, "SELECT count(*) AS n FROM ledger WHERE action = 'ACCESS_REFUSED'")
    for headers in ({}, {"Authorization": "Bearer " + "x" * 43}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer"}):
        got = firms.serve(a, f"{partners.PREFIX}/sync", b"x" * 100, headers)
        assert got.status == 401 and b"not a call from a firm" in got.body
    assert firms.serve(a, f"{partners.PREFIX}/other", b"", {}).status == 401
    assert value_of(a, "SELECT count(*) AS n FROM ledger WHERE action = 'ACCESS_REFUSED'") > before


def value_of(firm, sql, *params):
    return firm.rows(sql, *params)[0]["n"]


def test_pausing_stops_both_ways_and_ending_destroys_the_secret(joined):
    a, b, at_a, at_b = joined
    a.good("POST", f"/partners/{at_a}/pause", "boss")
    b.good("POST", f"/partners/{at_b}/call", "boss")
    b.work()
    assert "paused" in firms.partner(b, at_b)["last_problem"]
    a.good("POST", f"/partners/{at_a}/resume", "boss")
    error(a.ask("POST", f"/partners/{at_a}/end", "boss", json={"reason": " "}), 400)
    a.good("POST", f"/partners/{at_a}/end", "boss", json={"reason": "The contract is over."})
    [row] = a.rows("SELECT * FROM partner")
    assert (row["token_hash"], row["sealed"], row["kek_id"], row["state"]) == (None, None, None, "ENDED")
    b.good("POST", f"/partners/{at_b}/call", "boss")
    b.work()
    assert "has ended it" in firms.partner(b, at_b)["last_problem"]


def test_renewing_takes_the_old_secret_out_and_keeps_the_key_that_was_compared(joined):
    a, b, at_a, at_b = joined
    path, body, headers = _last(a)
    made = a.good("POST", f"/partners/{at_a}/renew", "boss")
    assert firms.serve(a, path, body, headers).status == 401
    got = b.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"], "most": "AMBER"})
    assert got["id"] == at_b and got["state"] == "ACTIVE"               # the same key, so nobody has to compare it again
    assert firms.partner(a, at_a)["state"] == "ACTIVE"


def test_rotating_the_key_encryption_key_keeps_the_connection(joined, monkeypatch):
    a, *_ = joined
    with a.tx() as conn:
        line = partners.channel(one(conn, "SELECT * FROM partner"))
        monkeypatch.setenv("CORREL8_KEK", base64.b64encode(b"n" * 32).decode())
        monkeypatch.setenv("CORREL8_KEK_ID", "k2")
        monkeypatch.setenv("CORREL8_KEK_RETIRED", "k1=" + base64.b64encode(b"k" * 32).decode())
        config.settings.cache_clear()
        try:
            partners.rewrap(conn)
            row = one(conn, "SELECT * FROM partner")
            assert row["kek_id"] == config.settings().kek_id and partners.channel(row) == line
        finally:
            monkeypatch.undo()
            config.settings.cache_clear()


# -- what a partner can never do -------------------------------------------------------------------------------

GUARDED = {"profile": "UPDATE profile SET summary = 'x'", "alias": "DELETE FROM alias", "account": "DELETE FROM account", "item": "UPDATE item SET title = 'x'",
           "claim": "UPDATE claim SET value = 'x'", "event": "UPDATE event SET title = 'x'", "relationship": "DELETE FROM relationship", "payment": "DELETE FROM payment",
           "app_user": "UPDATE app_user SET role = 'ADMIN'", "installation": "UPDATE installation SET sharing = true", "share_decision": "DELETE FROM share_decision",
           "partner name": "UPDATE partner SET name = 'x'", "partner most": "UPDATE partner SET most = 'AMBER'", "partner everything": "UPDATE partner SET everything = true", "partner_scope": "DELETE FROM partner_scope", "partner url": "UPDATE partner SET url = 'https://evil.example.test'",
           "partner key": "UPDATE partner SET public_key = sha256('x')", "partner state": "UPDATE partner SET state = 'PAUSED'"}


@pytest.mark.parametrize("what", GUARDED)
def test_the_database_refuses_whatever_a_partner_would_change(what, tx, monkeypatch):
    """Against the one database of the run: the guard is in the schema and asks nothing of who is connected."""
    import make
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="a partner"), tx() as conn:
        u = make.user(conn, "ADMIN")
        conn.execute("""INSERT INTO installation (name, sharing, sharing_by, sharing_at) VALUES ('Ash', true, %s, now())
                        ON CONFLICT (one) DO UPDATE SET sharing = true, sharing_by = EXCLUDED.sharing_by, sharing_at = now()""", (u.id,))
        conn.execute("""INSERT INTO partner (name, state, we_invited, most, public_key, token_hash, sealed, kek_id, created_by, confirmed_by)
                        VALUES ('Birch', 'ACTIVE', true, 'GREEN', sha256('k'), sha256('t'), 'x', 'k1', %s, %s)""", (u.id, u.id))
        with partners.guarded(conn):
            conn.execute(GUARDED[what])


def test_a_connection_is_never_deleted(tx):
    import make
    with pytest.raises(psycopg.errors.InsufficientPrivilege), tx() as conn:
        u = make.user(conn, "ADMIN")
        conn.execute("""INSERT INTO installation (name, sharing, sharing_by, sharing_at) VALUES ('Ash', true, %s, now())
                        ON CONFLICT (one) DO UPDATE SET sharing = true, sharing_by = EXCLUDED.sharing_by, sharing_at = now()""", (u.id,))
        conn.execute("INSERT INTO partner (name, state, we_invited, token_hash, sealed, kek_id, created_by) VALUES ('B', 'INVITED', true, sha256('q'), 'x', 'k1', %s)", (u.id,))
        conn.execute("DELETE FROM partner")


# -- where a call may go ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://partner.example.test", "https://127.0.0.1", "https://10.1.2.3", "https://169.254.169.254", "https://[::1]", "https://[::ffff:10.0.0.1]",
                                 "https://user@partner.example.test", "https://partner.example.test/path", "https://partner.example.test?x=1", "ftp://partner.example.test",
                                 "https://localhost", "https://partner.example.test\\@evil", "https://", ""])
def test_only_an_https_address_on_the_public_internet_is_called(url):
    with pytest.raises(capture.Blocked):
        capture.partner_address(url)


def test_a_private_network_is_reached_only_when_an_operator_named_it(monkeypatch):
    monkeypatch.setattr(capture.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.20.0.7", 443))])
    with pytest.raises(capture.Blocked, match="CORREL8_PARTNER_NETWORKS"):
        capture.partner_address("https://birch.example.test")
    monkeypatch.setenv("CORREL8_PARTNER_NETWORKS", "10.20.0.0/16")
    config.settings.cache_clear()
    try:
        assert capture.partner_address("https://birch.example.test:8443") == ("birch.example.test", 8443, "10.20.0.7")
        monkeypatch.setattr(capture.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.20.0.7", 443)), (2, 1, 6, "", ("192.168.0.1", 443))])
        with pytest.raises(capture.Blocked):                    # one of its addresses is somewhere else
            capture.partner_address("https://birch.example.test")
    finally:
        monkeypatch.undo()
        config.settings.cache_clear()


def test_a_bad_network_in_the_settings_is_said_and_not_ignored(monkeypatch):
    monkeypatch.setenv("CORREL8_PARTNER_NETWORKS", "10.20.0.0/99")
    config.settings.cache_clear()
    try:
        with pytest.raises(config.ConfigError, match="CORREL8_PARTNER_NETWORKS"):
            config.settings()
    finally:
        monkeypatch.undo()
        config.settings.cache_clear()


def test_the_secret_is_forgiving_to_read_and_strict_in_length():
    raw, text = partners.new_secret()
    assert partners.read_secret(text) == raw == partners.read_secret(text.lower().replace("-", " "))
    from correl8.errors import Refused
    for bad in ("", text[:-1], text + "A", "!" * 32):
        with pytest.raises(Refused):
            partners.read_secret(bad)


def test_health_is_quiet_while_sharing_is_off(two):
    a, _ = two
    with a.tx() as conn:
        assert partners.health(conn) == (True, "Sharing with other firms is off.")
        assert value(conn, "SELECT sharing_allowed()") is False
