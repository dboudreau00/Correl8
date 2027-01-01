"""Review 1, what one caller costs: before it is known, with the token alone, and with the secret."""
from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
import uuid

import firms
import pytest
from api import app
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_review_1 import auth, call, inside, start

from correl8 import capture, partners, sharing
from correl8.db import one

MB = 1024 * 1024


@pytest.fixture
def joined(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        yield a, b, *firms.connect(a, b)


def line_of(firm, at) -> partners.Channel:
    with firm.tx() as conn:
        return partners.channel(one(conn, "SELECT * FROM partner WHERE id = %s", (at,)))


def count(firm, sql, *params) -> int:
    return firm.rows(f"SELECT count(*) AS n FROM {sql}", *params)[0]["n"]


def test_a_partner_cannot_write_rows_without_end_by_offering_keys(joined):
    a, b, at_a, at_b = joined
    line, before = line_of(b, at_b), count(a, "ledger")
    for _ in range(3):
        states = []
        for n in range(200):
            key, body = Ed25519PrivateKey.generate(), b"x"
            states.append({"body": base64.b64encode(body).decode(), "signature": key.sign(sharing._SIGNED + body).hex(), "key": key.public_key().public_bytes_raw().hex()})
        assert call(a, line, "sync", {"v": 1, "states": states})[0] == 200
    added = count(a, "ledger") - before
    print("rows for three calls:", added, "sync bytes each:", len(json.dumps(states)))
    assert added <= 10


def test_a_call_that_was_turned_away_is_not_served_when_it_comes_again(joined):
    """The number of a call is remembered only when the call was answered."""
    a, b, at_a, at_b = joined
    tid = start(b, at_b, "dusk__lantern")
    a.good("POST", f"/partners/{at_a}/pause", "boss")
    firms.send(b, tid)
    path, body, headers = a.calls[-1]                                   # refused: paused
    b.good("PATCH", f"/partners/{at_b}", "boss", json={"most": None})   # and Birch now lets nothing leave
    a.good("POST", f"/partners/{at_a}/resume", "boss")
    b.good("POST", f"/partners/{at_b}/call", "boss"), b.work()
    assert count(a, "share_state WHERE NOT ours") == 0
    got = firms.serve(a, path, body, headers)
    assert (got.status, count(a, "share_state WHERE NOT ours")) == (401, 0)


@pytest.mark.parametrize("how", ["sharing off", "ended", "nothing may leave"])
def test_nothing_leaves_after_it_was_stopped_while_the_call_was_being_set_up(joined, monkeypatch, how):
    """The partner answers the name lookup, takes the connection and shakes hands as slowly as it likes. What is sent was chosen before."""
    a, b, at_a, at_b = joined
    tid, real = start(a, at_a, "dusk__lantern"), capture.post

    def slow(*x, **k):
        monkeypatch.setattr(capture, "post", real)
        if how == "sharing off":
            a.good("POST", "/partners/self/sharing", "boss", json={"on": False})
        elif how == "ended":
            a.good("POST", f"/partners/{at_a}/end", "boss", json={"reason": "They were broken into."})
        else:
            a.good("PATCH", f"/partners/{at_a}", "boss", json={"most": None})
        return real(*x, **k)
    monkeypatch.setattr(capture, "post", slow)
    firms.send(a, tid)
    assert count(b, "share_state WHERE NOT ours") == 0


held: list[int] = []


def _held(firm, token: str, n: int, size: int, path: str = "sync") -> int:
    """Open `n` calls that send `size` bytes and never finish. Gives how many bytes the server took and keeps."""
    taken = 0

    async def one_call(stop):
        nonlocal taken
        left = [size]

        async def receive():
            nonlocal taken
            if left[0] <= 0:
                await stop.wait()
                return {"type": "http.disconnect"}
            left[0] -= MB
            taken += MB
            return {"type": "http.request", "body": b"x" * MB, "more_body": True}

        async def send(message):
            pass
        await app()({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "path": f"{partners.PREFIX}/{path}", "raw_path": b"", "root_path": "", "scheme": "https",
                     "query_string": b"", "headers": [(b"authorization", f"Bearer {token}".encode())], "client": ("198.51.100.7", 1), "server": ("testserver", 443), "state": {}}, receive, send)

    async def go():
        stop = asyncio.Event()
        tasks = [asyncio.create_task(one_call(stop)) for _ in range(n)]
        await asyncio.sleep(3)
        held.append(int(next(x for x in open("/proc/self/status") if x.startswith("VmRSS")).split()[1]) // 1024)
        stop.set()
        await asyncio.wait(tasks, timeout=10)
    with firm.here():
        asyncio.run(go())
    return taken


def test_the_token_of_an_invitation_alone_does_not_fill_the_memory(monkeypatch):
    with firms.several(monkeypatch, "Ash") as (a,):
        a.allow()
        token = inside(a.good("POST", "/partners", "boss", json={"name": "Birch"})["invitation"])["token"]
        before = int(next(x for x in open("/proc/self/status") if x.startswith("VmRSS")).split()[1]) // 1024
        taken = _held(a, token, 20, 23 * MB, "join")
        print("taken and kept:", taken // MB, "MB. The process grew by", held[-1] - before, "MB")
        assert taken <= 20 * MB


def test_a_lapsed_invitation_is_a_strangers(monkeypatch):
    with firms.several(monkeypatch, "Ash") as (a,):
        a.allow()
        token = inside(a.good("POST", "/partners", "boss", json={"name": "Birch"})["invitation"])["token"]
        with a.tx() as conn:
            conn.execute("UPDATE partner SET expires_at = now() - interval '300 days'")
        assert _held(a, "x" * 43, 1, 23 * MB) == 0
        assert _held(a, token, 1, 23 * MB) == 0


def _heavy(b, at_b, states: int = 200) -> dict:
    """What a partner with the secret and its own key may send: new shares, each within every limit."""
    from correl8 import signing
    from correl8.jsonutil import canonical
    with b.tx() as conn:
        key = signing.current(conn)
        to = signing.fingerprint(bytes(one(conn, "SELECT public_key FROM partner WHERE id = %s", (at_b,))["public_key"]))
        out = []
        for n in range(states):
            entries = [{"type": "alias", "value": f"{uuid.uuid4().hex}__", "origin": [key.fingerprint], "label": "GREEN"} for _ in range(400)]
            body = canonical({"thread": str(uuid.uuid4()), "number": 1, "label": "GREEN", "to": to, "from": key.fingerprint, "title": f"made__up{n}", "kind": "INDIVIDUAL", "entries": entries})
            out.append({"body": base64.b64encode(body).decode(), "signature": signing.sign(conn, sharing._SIGNED + body)[1].hex(), "key": key.public.hex()})
    return {"v": 1, "states": out, "got": {}, "files": {}}


def test_a_partner_that_calls_many_times_at_once_does_not_stop_the_portal(joined):
    """Each call waits for the one before it, and holds a connection to the database while it waits. Here there are 6 for everybody, in production 16. A
    request waits 20 seconds for one, as in production, and then fails."""
    a, b, at_a, at_b = joined
    a.pool.timeout = 20
    line, body = line_of(b, at_b), json.dumps(_heavy(b, at_b)).encode()
    took = []

    def one_call():
        from correl8.api import partner_gate
        began, said = time.monotonic(), "served"
        try:
            partner_gate._serve(line.token, "sync", line.seal("sync", body))
        except Exception as exc:  # noqa: BLE001
            said = type(exc).__name__
        took.append((said, round(time.monotonic() - began, 1)))

    def timed(ask) -> str:
        began = time.monotonic()
        return f"{ask().status_code} after {time.monotonic() - began:.1f} s"
    with a.here():
        threads = [threading.Thread(target=one_call, daemon=True) for _ in range(40)]
        for t in threads:
            t.start()
        time.sleep(1)
        page = timed(lambda: a.desk.request("GET", "/auth/me"))
        end = timed(lambda: a.boss.request("POST", f"/partners/{at_a}/end", json={"reason": "They were broken into."}))
        for t in threads:
            t.join(60)
    print(f"{len(body) // MB} MB in each of 40 calls. One page: {page}. End: {end}. The calls: {took}")
    assert page.startswith("200 after 0")


def test_one_call_within_the_size_limit_does_not_take_half_a_gigabyte(joined):
    import tracemalloc
    a, b, at_a, at_b = joined
    line = line_of(b, at_b)
    sealed = line.seal("sync", b'{"a":[' + b'{"":0},' * (24 * MB // 7 - 100) + b"{}]}")
    tracemalloc.start()
    got = firms.serve(a, f"{partners.PREFIX}/sync", sealed, auth(line.token))
    peak = tracemalloc.get_traced_memory()[1] // MB
    tracemalloc.stop()
    print("sent", len(sealed) // MB, "MB, status", got.status, "peak", peak, "MB")
    assert peak < 200
