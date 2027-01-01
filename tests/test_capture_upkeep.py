"""Where link capture may go, what it keeps, and the daily job."""
from __future__ import annotations

import datetime as dt
import io
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlsplit

import make
import pytest
from api import browser
from PIL import Image
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from correl8 import capture, db, jobs, store, upkeep
from correl8.db import all_rows, one, value

PUBLIC = "93.184.216.34"


@pytest.fixture
def aside(scratch, monkeypatch):
    """A database and buckets of its own: the daily job works on everything it finds."""
    pool = ConnectionPool(scratch[0], min_size=1, max_size=6, open=True,
                          kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"})
    monkeypatch.setattr(db, "pool", lambda: pool)
    yield
    pool.close()


@pytest.fixture
def names(monkeypatch):
    """Looking a name up gives what the test says, and an address written out means itself."""
    answers = {"shop.example.test": [PUBLIC], "inside.example.test": [PUBLIC, "10.1.2.3"]}
    real = socket.getaddrinfo

    def lookup(host, port, *a, **k):
        if host in answers:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in answers[host]]
        if host.endswith(".test"):
            raise socket.gaierror("no such name")
        return real(host, port, *a, **k)

    monkeypatch.setattr(capture.socket, "getaddrinfo", lookup)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://shop.example.test/x", "gopher://shop.example.test/", "//shop.example.test/x",
    "http://127.0.0.1/", "http://127.1/", "http://2130706433/", "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/",
    "http://10.0.0.5/", "http://172.16.9.9/", "http://192.168.1.1/", "http://[fd00:ec2::254]/", "http://[fe80::1]/",
    "http://169.254.169.254/latest/meta-data/", "http://100.100.100.200/", "http://168.63.129.16/", "http://[64:ff9b::a9fe:a9fe]/",
    "http://localhost:8080/", "http://LOCALHOST./", "http://minio:9000/", "http://printer.local/", "http://metadata.google.internal/",
    "http://inside.example.test/", "http://nowhere.example.test/", "http://shop.example.test@127.0.0.1/",
    "http://shop.example.test\\@127.0.0.1/", "http://shop.example.test/ x", "http://%31%32%37.0.0.1/", "http://shop.example.test:99999/"])
def test_addresses_that_are_not_fetched(url, names):
    with pytest.raises(capture.Blocked):
        capture.check(url)


def test_addresses_that_are(names):
    assert capture.check("HTTP://Shop.Example.Test.?a=1#part") == "http://shop.example.test/?a=1"
    assert capture.check("https://shop.example.test:8443/thread/7") == "https://shop.example.test:8443/thread/7"


def answer(status=200, location=None):
    return capture.Answer(status, {"set-cookie": "a=1", "content-type": "text/html"} | ({"location": location} if location else {}), b"page")


class Route:
    def __init__(self, url, method="GET"):
        self.request = SimpleNamespace(url=url, method=method)
        self.got = self.aborted = None

    def fulfill(self, status, headers, body):
        self.got = (status, headers)

    def abort(self):
        self.aborted = True


def test_every_redirect_is_checked_before_it_is_asked_for(names):
    pages = {"http://shop.example.test/": answer(302, "/next"), "http://shop.example.test/next": answer(301, "http://169.254.169.254/x"),
             "http://shop.example.test/fine": answer(302, "https://shop.example.test/here"), "https://shop.example.test/here": answer()}
    asked = []

    def get(url):
        asked.append(url)
        return pages.get(url) or answer(302, url)

    with pytest.raises(capture.Blocked, match="private"):
        capture.follow("http://shop.example.test/", get)
    assert asked == ["http://shop.example.test/", "http://shop.example.test/next"]
    assert capture.follow("http://shop.example.test/fine", get)[0] == "https://shop.example.test/here"
    with pytest.raises(capture.Blocked, match="too many"):
        capture.follow("http://shop.example.test/loop", get)

    for route in (Route("http://127.0.0.1/admin"), Route("http://shop.example.test/"), Route("ftp://shop.example.test/"),
                  Route("http://shop.example.test/fine", method="POST")):
        capture.guard(get)(route)
        assert route.aborted and route.got is None, route.request
    fine = Route("http://shop.example.test/fine")
    capture.guard(get)(fine)
    assert fine.got[0] == 200 and "set-cookie" not in fine.got[1]


@pytest.fixture
def proxy(monkeypatch):
    """A proxy that answers each address by its path, without asking anybody."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            path = urlsplit(self.path).path
            self.send_response(200)
            if path == "/said-large":
                self.send_header("content-length", str(10 ** 9))
            elif path == "/cut":
                self.send_header("content-length", "50")
            elif path == "/packed":
                self.send_header("content-encoding", "gzip")
            self.end_headers()
            try:
                if path == "/large":
                    for _ in range(400):
                        self.wfile.write(b"x" * 65536)
                elif path == "/slow":
                    for _ in range(100):
                        self.wfile.write(b"x")
                        time.sleep(0.05)
                else:
                    self.wfile.write(b"some words")
            except OSError:
                asked.append("hung up")

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(capture, "settings", lambda: SimpleNamespace(capture_proxy=f"http://127.0.0.1:{server.server_port}"))
    yield asked
    server.shutdown()
    server.server_close()


def test_an_answer_is_read_only_as_far_and_as_long_as_allowed(proxy):
    ok = capture.ask("http://shop.example.test/fine?a=1", 1000)
    assert (ok.status, ok.body) == (200, b"some words") and proxy == ["http://shop.example.test/fine?a=1"]
    for path, why in (("large", "larger"), ("said-large", "larger"), ("packed", "compressed")):
        with pytest.raises(capture.Blocked, match=why):
            capture.ask(f"http://shop.example.test/{path}", 1_000_000)
    with pytest.raises(OSError, match="cut short"):
        capture.ask("http://shop.example.test/cut", 1000)
    began = time.monotonic()
    with pytest.raises(OSError):
        capture.ask("http://shop.example.test/slow", 1000, 0.5)
    assert time.monotonic() - began < 2


def test_a_page_has_a_ration_for_its_parts(proxy, monkeypatch):
    monkeypatch.setattr(capture, "MAX_REQUESTS", 3)
    parts = capture.Ration()
    for _ in range(3):
        parts.get("http://shop.example.test/a.png")
    with pytest.raises(capture.Blocked):
        parts.get("http://shop.example.test/a.png")
    assert len(proxy) == 3
    monkeypatch.setattr(capture, "MAX_PARTS", 15)
    parts = capture.Ration()
    parts.get("http://shop.example.test/a.png")
    with pytest.raises(capture.Blocked):
        parts.get("http://shop.example.test/a.png")          # five bytes are left, and it has ten
    monkeypatch.setattr(capture, "PARTS_TIMEOUT", 0)
    with pytest.raises(capture.Blocked):
        capture.Ration().get("http://shop.example.test/a.png")


def _link(b, tx, url="http://shop.example.test/thread/7"):
    with tx() as conn:
        p = make.profile(conn, b.user)
    r = b.post(f"/profiles/{p['id']}/items/link", json={"url": url, "title": "Sale thread"})
    assert r.status_code == 200, r.text
    return p, r.json()


def _declare(conn, user):
    for key in ("PROHIBITED_CONTENT_POLICY", "RESPONSIBLE_PERSON"):
        conn.execute("INSERT INTO declaration (key, value, declared_by) VALUES (%s, 'Recorded for the test.', %s)", (key, user.id))


def _picture() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, "PNG")
    return out.getvalue()


def test_a_captured_link_becomes_two_files_of_one_source(aside, tx, monkeypatch):
    monkeypatch.setattr(capture, "enabled", lambda: True)
    fetched = []

    def fetch(url):
        fetched.append(url)
        return capture.Captured(url, 200, "text/html", b"<html><body>Access for sale, in this story.</body></html>", _picture())

    monkeypatch.setattr(capture, "fetch", fetch)
    b = browser()
    p, link = _link(b, tx)
    jobs.run_all()                                   # no declarations yet, so no files are kept
    assert "not accepted yet" in b.get(f"/items/{link['id']}").json()["processing_note"]

    with tx() as conn:
        _declare(conn, b.user)
        jobs.enqueue(conn, "capture_link", {"item_id": link["id"]})
        jobs.enqueue(conn, "capture_link", {"item_id": link["id"]})       # a job may run twice
    jobs.run_all()
    with tx() as conn:
        rows = all_rows(conn, "SELECT * FROM item WHERE profile_id = %s ORDER BY kind", (p["id"],))
        assert [r["kind"] for r in rows] == ["FILE", "IMAGE", "LINK"]
        assert len({r["origin_group"] for r in rows}) == 1
        assert {r["acquisition"] for r in rows if r["kind"] != "LINK"} == {"LINK_CAPTURE"}
        assert {r["state"] for r in rows} == {"POSSIBLE"}
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'LINK_CAPTURED' AND object_id = %s", (link["id"],)) == 1
    assert len(fetched) == 2, "once refused for the declarations, once kept"


@pytest.mark.parametrize(("change", "kept"), [({"classification": "RED"}, ["RED"]), (None, [])])
def test_what_happens_to_a_link_while_its_page_is_fetched_counts(aside, tx, monkeypatch, change, kept):
    monkeypatch.setattr(capture, "enabled", lambda: True)
    b = browser()
    with tx() as conn:
        _declare(conn, b.user)
    p, link = _link(b, tx)

    def fetch(url):
        r = b.patch(f"/items/{link['id']}", json=change) if change else \
            b.post(f"/items/{link['id']}/state", json={"state": "RULED_OUT", "reason": "Another shop."})
        assert r.status_code == 200, r.text
        return capture.Captured(url, 200, "text/html", b"<p>Words of the page, in this story.</p>", None)

    monkeypatch.setattr(capture, "fetch", fetch)
    jobs.run_all()
    with tx() as conn:
        rows = all_rows(conn, "SELECT classification FROM item WHERE profile_id = %s AND kind <> 'LINK'", (p["id"],))
    assert [r["classification"] for r in rows] == kept
    if not kept:
        assert "ruled out" in b.get(f"/items/{link['id']}").json()["processing_note"]


def test_a_refused_address_is_noted_and_nothing_else_happens(aside, tx, monkeypatch, names):
    monkeypatch.setattr(capture, "enabled", lambda: True)
    monkeypatch.setattr(capture, "fetch", lambda url: capture.check(url))
    b = browser()
    p, link = _link(b, tx, "http://169.254.169.254/latest/meta-data/")
    jobs.run_all()
    assert "cloud metadata" in b.get(f"/items/{link['id']}").json()["processing_note"]
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM item WHERE profile_id = %s", (p["id"],)) == 1
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'LINK_CAPTURE_REFUSED'") == 1


def test_capture_is_off_without_a_proxy():
    assert capture.enabled() is False


def test_the_daily_job(aside, tx, monkeypatch):
    b = browser()
    with tx() as conn:
        p = make.profile(conn, b.user)
        due = make.item(conn, p, b.user, "POSSIBLE", retention_until="2020-01-01T00:00:00Z")
        claim = make.claim(conn, p, b.user, make.item(conn, p, b.user))
        make.grade(conn, b.user, claim)
        conn.execute("UPDATE claim SET last_reviewed_at = now() - interval '400 days' WHERE id = %s", (claim["id"],))
        idle = make.user(conn)
        conn.execute("UPDATE session SET last_seen_at = now() - interval '2 hours' WHERE id = %s", (idle.session_id,))
    made = b.post(f"/profiles/{p['id']}/items/text", json={"title": "Forum post", "body": "Selling access, in this story."})
    sealed = b.post(f"/items/{made.json()['id']}/seal", json={"relevance": "MODERATE", "reason": "Same handle."})
    assert sealed.status_code == 200, sealed.text

    upkeep.daily({})
    upkeep.daily({})
    with tx() as conn:
        kinds = [r["kind"] for r in all_rows(conn, "SELECT kind FROM alert WHERE user_id = %s ORDER BY kind", (b.user.id,))]
        assert kinds == ["RETENTION_DUE", "STALE_CLAIM"], "each said once"
        assert one(conn, "SELECT purged_at FROM item WHERE id = %s", (due["id"],))["purged_at"] is None, "a person confirms"
        assert value(conn, "SELECT revoked_at FROM session WHERE id = %s", (idle.session_id,)) is not None
        assert value(conn, "SELECT revoked_at FROM session WHERE id = %s", (b.user.session_id,)) is None
        assert value(conn, "SELECT count(*) FROM ledger_anchor") >= 1
        assert value(conn, "SELECT count(*) FROM integrity_check") == 1
        assert value(conn, "SELECT count(*) FROM ledger WHERE action = 'ITEM_VERIFIED'") == 2
        health = {h["key"]: h for h in upkeep.health(conn)}
        assert health["anchor"]["ok"] and health["ledger"]["ok"], health

    monkeypatch.setattr(store, "matches", lambda blob: False)
    upkeep.daily({})
    with tx() as conn:
        assert one(conn, "SELECT integrity_failed_at FROM item WHERE id = %s", (made.json()["id"],))["integrity_failed_at"]
        assert value(conn, "SELECT count(*) FROM alert WHERE user_id = %s AND kind = 'INTEGRITY_FAILED'", (b.user.id,)) >= 1


def test_one_failing_step_does_not_skip_the_others(aside, tx, monkeypatch):
    monkeypatch.setattr(store, "write_anchor", lambda *a: (_ for _ in ()).throw(OSError("storage is away")))
    b = browser()
    with tx() as conn:
        p = make.profile(conn, b.user)
        make.item(conn, p, b.user, "POSSIBLE", retention_until="2020-01-01T00:00:00Z")
    with pytest.raises(RuntimeError, match="anchor"):
        upkeep.daily({})
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM alert WHERE kind = 'RETENTION_DUE'") == 1


def test_the_owner_hears_before_the_original_of_a_dump_goes(aside, tx):
    with tx() as conn:
        u = make.user(conn)
        p, calm = make.profile(conn, u), make.profile(conn, u)
        soon, later = dt.datetime.now(dt.UTC) + dt.timedelta(days=5), dt.datetime.now(dt.UTC) + dt.timedelta(days=60)
        make.item(conn, p, u, kind="DUMP", retention_until=soon)
        make.item(conn, calm, u, kind="DUMP", retention_until=later)
    upkeep._due_for_deletion()
    upkeep._due_for_deletion()
    with tx() as conn:
        said = all_rows(conn, "SELECT profile_id, message FROM alert WHERE user_id = %s", (u.id,))
    assert [r["profile_id"] for r in said] == [p["id"]]
    assert f"{soon:%Y-%m-%d}" in said[0]["message"] and "The original of a dump will be deleted" in said[0]["message"]
