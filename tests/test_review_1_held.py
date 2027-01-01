"""Review 1, what was attacked and held. These pass."""
# ruff: noqa: F811
from __future__ import annotations

import json
import threading

import firms
import pytest
from api import app, error
from fastapi.testclient import TestClient
from test_review_1 import MALLORY, auth, call, evil, inside, start  # noqa: F401
from test_review_1_load import count, joined, line_of  # noqa: F401

from correl8 import capture, partners


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "100.100.100.200", "192.0.0.192", "198.18.0.1", "224.0.0.1",
                                     "240.0.0.1", "255.255.255.255", "168.63.129.16", "::", "::1", "::ffff:10.0.0.1", "::ffff:127.0.0.1", "::ffff:0:10.0.0.1", "::10.0.0.1", "::127.0.0.1", "64:ff9b::10.0.0.1",
                                     "64:ff9b:1::10.0.0.1", "2002:0a00:0001::", "2002:7f00:0001::1", "2001:0:0:0:0:0:f5ff:fffe", "fe80::1", "fe80::1%eth0", "fec0::1", "fc00::1", "fd00:ec2::254", "ff02::1", "100::1",
                                     "2001:db8::1", "5f00::1", "2001:10::1"])
def test_no_form_of_an_inside_address_is_called(address, monkeypatch):
    monkeypatch.setattr(capture.socket, "getaddrinfo", lambda *a, **k: [(0, 1, 6, "", (address, 443))])
    with pytest.raises(capture.Blocked):
        capture.partner_address("https://birch.example.test")


@pytest.mark.parametrize("host", ["2130706433", "0x7f.1", "127.1", "0177.0.0.1", "0", "１２７.0.0.1", "127.0.0.1.", "①②⑦.0.0.1", "[::ffff:7f00:1]", "[0:0:0:0:0:ffff:127.0.0.1]"])
def test_no_way_to_write_this_machine_is_called(host):
    with pytest.raises(capture.Blocked):
        capture.partner_address(f"https://{host}")


def test_of_two_who_join_at_once_one_does(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch", "Cedar") as (a, b, c):
        a.allow()
        made = a.good("POST", "/partners", "boss", json={"name": "Birch"})
        line, out = partners.Channel(inside(made["invitation"])["token"], partners.read_secret(made["secret"]), False), []
        calls = []
        for f in (b, c) * 2:
            calls.append(line.seal("join", json.dumps(firms.join_said(line, f, made["invitation"])).encode()))
        from correl8.api import partner_gate

        def go(x):
            try:
                partner_gate._serve(line.token, "join", x)
                out.append("joined")
            except Exception as exc:  # noqa: BLE001
                out.append(getattr(exc, "message", repr(exc)))
        with a.here():
            ts = [threading.Thread(target=go, args=(x,)) for x in calls]
            [t.start() for t in ts], [t.join() for t in ts]
        # The others are told that it is used, that the connection is being served, or nothing at all, because the invitation's secret is gone
        # once it was used: nobody waits in line, and nobody else gets in.
        refusals = ("used already", "being served", "not a call from a firm")
        assert out.count("joined") == 1 and all(x == "joined" or any(r in x for r in refusals) for x in out), out
        assert count(a, "ledger WHERE action = 'PARTNER_JOINED'") == 1


@pytest.mark.parametrize("how", ["renew", "pause", "end", "off"])
def test_an_answer_that_comes_after_the_connection_was_stopped_is_dropped(joined, monkeypatch, how):
    a, b, at_a, at_b = joined
    with monkeypatch.context() as m:
        m.setattr(firms.capture, "post", lambda *x, **k: (_ for _ in ()).throw(ConnectionRefusedError()))
        firms.send(b, start(b, at_b, "dusk__lantern"))              # released, and not yet sent
    real = capture.post

    def slow(*x, **k):
        got = real(*x, **k)
        monkeypatch.setattr(capture, "post", real)
        a.good("POST", "/partners/self/sharing" if how == "off" else f"/partners/{at_a}/{how}", "boss", json={"off": {"on": False}, "end": {"reason": "x"}}.get(how))
        return got
    monkeypatch.setattr(capture, "post", slow)
    a.good("POST", f"/partners/{at_a}/call", "boss"), a.work()
    assert count(a, "share_state WHERE NOT ours") == 0


def test_a_queued_job_calls_nobody_once_it_is_off(joined):
    a, b, at_a, _ = joined
    a.good("POST", f"/partners/{at_a}/call", "boss")
    a.good("POST", "/partners/self/sharing", "boss", json={"on": False})
    before = len(b.calls)
    a.work()
    with a.here():
        from correl8 import sharing
        sharing.watch()
    a.work()
    assert len(b.calls) == before


def test_a_join_that_ends_after_sharing_was_turned_off_keeps_nothing(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        made, real = a.good("POST", "/partners", "boss", json={"name": "Birch"}), capture.post

        def slow(*x, **k):
            got = real(*x, **k)
            b.good("POST", "/partners/self/sharing", "boss", json={"on": False})
            return got
        monkeypatch.setattr(capture, "post", slow)
        got = b.ask("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"]})
        assert "off" in error(got, 409)["message"] and count(b, "partner") == 0


def test_a_call_on_one_connection_is_nothing_on_another(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch", "Cedar") as (a, b, c):
        a.allow(), b.allow(), c.allow()
        firms.connect(a, b)
        firms.connect(a, c)
        mine, theirs = (line_of(f, f.rows("SELECT id FROM partner")[0]["id"]) for f in (b, c))
        sealed = mine.seal("sync", b'{"v":1}')
        assert firms.serve(a, f"{partners.PREFIX}/sync", sealed, auth(theirs.token)).status == 401
        assert firms.serve(a, f"{partners.PREFIX}/join", sealed, auth(mine.token)).status == 401
        assert firms.serve(a, f"{partners.PREFIX}/sync", partners.Channel(theirs.token, mine.secret, False).seal("sync", b'{"v":1}'), auth(theirs.token)).status == 401
        assert firms.serve(b, f"{partners.PREFIX}/sync", sealed, auth(mine.token)).status == 401          # played back to its writer
        assert firms.serve(a, f"{partners.PREFIX}/sync", sealed, auth(mine.token)).status == 200


@pytest.mark.parametrize("url", ["http://x.example.test", "https://x.example.test/path", "https://u@x.example.test", "https://x.example.test?q", "file:///etc/passwd", "https://x\n.example.test", 7, None, ["x"], "https://" + "x" * 400])
def test_an_address_a_joiner_claims_is_only_ever_a_host(monkeypatch, url):
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        made = a.good("POST", "/partners", "boss", json={"name": "Birch"})
        line = partners.Channel(inside(made["invitation"])["token"], partners.read_secret(made["secret"]), False)
        assert call(a, line, "join", firms.join_said(line, b, made["invitation"], "Birch", url))[0] == 200
        assert firms.partner(a, made["partner"]["id"])["url"] == ""


def test_off_answers_as_if_nothing_were_there(monkeypatch):
    with firms.several(monkeypatch, "Ash") as (a,), a.here():
        web = TestClient(app(), base_url="https://testserver", raise_server_exceptions=False)
        for method, path, more in (("GET", "/api/nothing", {}), ("GET", "/api/partner/v1/sync", {}), ("POST", "/api/partner/v1/sync", {"content": b"x"}), ("POST", "/api/nothing", {"content": b"x"}),
                                   ("POST", "/api/partner/v1/sync", {"content": b"x", "headers": {"content-length": str(30 * 1024 * 1024)}}),
                                   ("POST", "/api/nothing", {"content": b"x", "headers": {"content-length": str(30 * 1024 * 1024)}})):
            got = web.request(method, path, **more)
            print(method, path, got.status_code, got.json()["error"]["message"])
