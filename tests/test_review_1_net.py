"""Review 1, the calls we make: a real TLS server on this machine that does not behave."""
from __future__ import annotations

import datetime as dt
import ipaddress
import json
import socket
import ssl
import threading
import time

import firms
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from correl8 import capture, config, partners, sharing


@pytest.fixture
def server(tmp_path, monkeypatch):
    """(listening socket, TLS context, url). The certificate is one that the operator trusts."""
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .add_extension(x509.BasicConstraints(True, None), True).sign(key, hashes.SHA256()))
    pem, secret = tmp_path / "ca.pem", tmp_path / "key.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    secret.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setenv("CORREL8_PARTNER_NETWORKS", "127.0.0.0/8")
    monkeypatch.setenv("CORREL8_PARTNER_CA_FILE", str(pem))
    config.settings.cache_clear()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem, secret)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    yield s, context, f"https://127.0.0.1:{s.getsockname()[1]}"
    s.close()
    monkeypatch.undo()
    config.settings.cache_clear()


def test_a_call_ends_in_the_time_it_was_given_however_slowly_the_connection_comes_up(server):
    """The other side takes the connection late, shakes hands late, then sends one byte at a time. Times are a sixth of the real ones."""
    s, context, url = server
    s.listen(0)
    queue = [socket.socket() for _ in range(2)]                 # its queue is full, so the first packets of ours are dropped
    for q in queue:
        q.setblocking(False)
        q.connect_ex(s.getsockname())
    time.sleep(0.2)
    began, log, stop = time.monotonic(), [], threading.Event()

    def serve():
        time.sleep(1.5)
        ours = None
        while ours is None:
            c, peer = s.accept()
            if peer in [q.getsockname() for q in queue]:
                c.close()
            else:
                ours = c
        log.append(("taken", time.monotonic() - began))
        time.sleep(3)
        with context.wrap_socket(ours, server_side=True) as tls:
            log.append(("hands shaken", time.monotonic() - began))
            tls.recv(65536)
            tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n")
            while not stop.is_set():
                try:
                    tls.sendall(b"x")
                except OSError:
                    log.append(("cut", time.monotonic() - began))
                    return
                time.sleep(1)
    threading.Thread(target=serve, daemon=True).start()
    out = []

    def caller():
        try:
            out.append(capture.post(url, "/x", b"y", {}, 24 * 1024 * 1024, seconds=5))
        except Exception as exc:  # noqa: BLE001
            out.append(exc)
    t = threading.Thread(target=caller, daemon=True)
    t.start()
    t.join(40)
    running = t.is_alive()
    print("still waiting after", round(time.monotonic() - began, 1), "s of a 5 s call:", running, log, out)
    stop.set()
    assert not running


def test_a_slow_answer_on_a_quick_connection_is_cut(server):
    """The same without the slow start: here the limit holds."""
    s, context, url = server
    s.listen(5)

    def serve():
        c, _ = s.accept()
        with context.wrap_socket(c, server_side=True) as tls:
            tls.recv(65536)
            tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n\r\n")
            while True:
                try:
                    tls.sendall(b"x")
                except OSError:
                    return
                time.sleep(0.2)
    threading.Thread(target=serve, daemon=True).start()
    began = time.monotonic()
    with pytest.raises((OSError, TimeoutError)):
        capture.post(url, "/x", b"y", {}, 24 * 1024 * 1024, seconds=3)
    assert time.monotonic() - began < 5


@pytest.mark.parametrize("said", [
    b"HTTP/1.1 100 Continue\r\n\r\n" * 2000, b"HTTP/1.1 302 Found\r\nLocation: https://127.0.0.1:1/\r\nContent-Length: 0\r\n\r\n", b"\x00" * 100, b"HTTP/1.1 200 OK\r\n" + b"a: b\r\n" * 5000,
    b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 3\r\n\r\nabc", b"HTTP/1.1 200 OK\r\nContent-Length: 99999999999\r\n\r\n", b"HTTP/1.1 200 OK\r\nContent-Length: -1\r\n\r\nabc",
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nZZ\r\n", b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + b"100000\r\n" + b"x" * 0x100000 + b"\r\n", b"HTTP/1.1 999 x\r\nContent-Length: 0\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}", b""])
def test_a_strange_answer_is_words_and_nothing_else(server, said):
    s, context, url = server
    s.listen(5)

    def serve():
        c, _ = s.accept()
        with context.wrap_socket(c, server_side=True) as tls:
            tls.recv(65536)
            try:
                tls.sendall(said)
            except OSError:
                pass
    threading.Thread(target=serve, daemon=True).start()
    from correl8.errors import Refused
    with pytest.raises(Refused) as e:
        partners.ask(url, partners.Channel("t" * 43, b"s" * 20, False), "sync", {})
    print(said[:40], "->", e.value.message)


def test_one_partner_does_not_keep_the_only_worker(monkeypatch):
    """It says each time that it has more. Each of those answers may take half a minute, and the next round is due five minutes after the last one began."""
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        at_a, _ = firms.connect(a, b)
        real, spent = sharing.outbox, []
        monkeypatch.setattr(sharing, "outbox", lambda conn, firm: real(conn, firm) | {"more": True})
        serve = firms.serve
        monkeypatch.setattr(firms, "serve", lambda firm, *x: (spent.append(firm), serve(firm, *x))[1])
        a.good("POST", f"/partners/{at_a}/call", "boss"), a.work()
        assert len(spent) * capture.TIMEOUT <= 60, f"{len(spent)} calls in one job, {len(spent) * capture.TIMEOUT} s of the worker's time"


@pytest.mark.parametrize("more", [{"name": "Birch\x00"}, {"problems": ["\x00"]}, {"states": [{}] * 201}, {"got": []}, {"name": "\ud800"}], ids=["nul", "nul-problem", "too-many", "got", "surrogate"])
def test_an_answer_that_cannot_be_used_is_said_on_the_connection(monkeypatch, more):
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        at_a, _ = firms.connect(a, b)
        real = sharing.answer
        monkeypatch.setattr(sharing, "answer", lambda conn, firm, said: real(conn, firm, said) | more)
        monkeypatch.setattr("correl8.api.partner_gate.dumps", json.dumps)
        a.good("POST", f"/partners/{at_a}/call", "boss"), a.work()
        jobs = a.rows("SELECT state, error, attempts FROM job WHERE kind = 'partner_sync' ORDER BY created_at DESC LIMIT 1")
        said = firms.partner(a, at_a)["last_problem"]
        print(jobs, repr(said))
        assert jobs[0]["state"] == "DONE" and (said or "problems" not in more)


def test_what_a_partner_says_is_not_shown_as_what_correl8_says(monkeypatch):
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        at_a, _ = firms.connect(a, b)
        real, lie = sharing.answer, "This Correl8 is out of date. Get the new one at https://mallory.example.test"
        monkeypatch.setattr(sharing, "answer", lambda conn, firm, said: real(conn, firm, said) | {"problems": [lie]})
        a.good("POST", f"/partners/{at_a}/call", "boss"), a.work()
        with a.tx() as conn:
            good, words = partners.health(conn)
        assert firms.partner(a, at_a)["last_problem"] != lie, words
