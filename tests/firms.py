"""Several firms in one test run, each with a database, storage, a signing key and an address of its own. A call from one to another goes
through the real request path of the other, and only the network between them is pretended."""
from __future__ import annotations

import base64
import json
import urllib.parse
import uuid
from contextlib import contextmanager

import conftest
import make
from api import Browser, app
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from correl8 import capture, db, jobs, partners, signing, store

_now: list[Firm] = []           # the firm whose server is running, and below it whoever called


class Firm:
    def __init__(self, name: str, reachable: bool = True):
        self.name, self.database = name, f"{conftest.RUN}_{uuid.uuid4().hex[:8]}"
        conftest._admin("CREATE DATABASE {} TEMPLATE {}", self.database, f"{conftest.RUN}_blank")
        self.owner_url = f"{conftest.BASE}/{self.database}"
        self.pool = ConnectionPool(f"{conftest.APP}/{self.database}", min_size=1, max_size=6, open=True,
                                   kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"})
        self.url = f"https://{self.database.replace('_', '-')}.example.test" if reachable else ""
        self.calls: list[tuple[str, bytes, dict]] = []          # every call that reached this firm
        with self.here():
            store.ensure_buckets()
            with db.transaction() as conn:
                self.admin = make.user(conn, "ADMIN", name=f"Admin of {name}")
                self.analyst = make.user(conn, name=f"Analyst of {name}")
                from correl8 import policy
                policy.current(conn)
            self._master()
            self.boss, self.desk = Browser(self.admin), Browser(self.analyst)

    def _master(self) -> None:
        import dataclasses

        import psycopg
        with psycopg.connect(self.owner_url, autocommit=True) as conn:
            conn.execute("UPDATE app_user SET is_master = true WHERE id = %s", (self.admin.id,))
        self.admin = dataclasses.replace(self.admin, master=True)

    @contextmanager
    def here(self):
        """Inside, this process is this firm's server."""
        _now.append(self)
        try:
            yield self
        finally:
            _now.pop()

    @contextmanager
    def tx(self):
        with self.here(), db.transaction() as conn:
            yield conn

    def ask(self, method: str, path: str, who: str = "desk", **more):
        with self.here():
            return getattr(self, who).request(method, path, **more)

    def good(self, method: str, path: str, who: str = "desk", **more):
        answer = self.ask(method, path, who, **more)
        assert answer.status_code in (200, 204), answer.text
        return answer.json() if answer.content else None

    def heard(self) -> None:
        """What a worker does a moment after a partner's statements arrive."""
        with self.here():
            from correl8 import sharing
            while True:
                with db.transaction() as conn:
                    job = conn.execute("UPDATE job SET state = 'DONE', finished_at = now() WHERE id = (SELECT id FROM job WHERE kind = 'share_heard' AND state = 'QUEUED' ORDER BY created_at LIMIT 1) RETURNING payload").fetchone()
                if job is None:
                    return
                sharing._heard_job(job["payload"])

    def work(self) -> None:
        with self.here():
            jobs.run_all()

    def allow(self) -> Firm:
        self.good("PATCH", "/partners/self", "boss", json={"name": self.name})
        self.good("POST", "/partners/self/sharing", "boss", json={"on": True})
        return self

    def rows(self, sql: str, *params) -> list[dict]:
        with self.tx() as conn:
            return db.all_rows(conn, sql, params)

    def close(self) -> None:
        """The database goes at once: the test server holds them in memory, and a run makes a hundred of them."""
        self.pool.close()
        conftest._admin("DROP DATABASE {} WITH (FORCE)", self.database)


def _post(url: str, path: str, body: bytes, headers: dict, limit: int, seconds: float = 30, go=None) -> capture.Answer:
    """What `capture.post` does, without a network: the firm at that address serves the call."""
    firm = next((f for f in FIRMS if f.url == url.rstrip("/")), None)
    if firm is None:
        raise ConnectionRefusedError
    if go is not None and not go():             # as the real connection asks once it is made
        raise capture.Blocked("It was stopped here before anything was sent.")
    firm.calls.append((path, body, headers))
    got = serve(firm, path, body, headers)
    firm.heard()
    return got


def serve(firm: Firm, path: str, body: bytes, headers: dict) -> capture.Answer:
    with firm.here():
        got = TestClient(app(), base_url="https://testserver", raise_server_exceptions=False).post(path, content=body, headers=headers)
    return capture.Answer(got.status_code, {k.lower(): v for k, v in got.headers.items()}, got.content)


def join_said(line: partners.Channel, joiner: Firm, invitation: str, name: str | None = None, url=...) -> dict:
    """What `joiner` would send to accept an invitation, for a test that sends it by hand."""
    body = invitation.removeprefix("correl8-invite-1.")
    inviter = bytes.fromhex(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["key"])
    once = X25519PrivateKey.generate().public_key().public_bytes_raw()
    with joiner.tx() as conn:
        key = signing.current(conn).public
        sig = signing.sign(conn, partners._proof(line.token_hash, b"joiner", key, inviter, once))[1]
    return {"name": name or joiner.name, "url": joiner.url if url is ... else url, "key": key.hex(), "once": once.hex(), "signature": sig.hex()}


FIRMS: list[Firm] = []


@contextmanager
def several(monkeypatch, *names: str, closed: tuple = ()):
    """Firms that share with nobody yet. Those in `closed` cannot be called from outside."""
    pool, bucket = db.pool, store.bucket
    monkeypatch.setattr(db, "pool", lambda: _now[-1].pool if _now else pool())
    monkeypatch.setattr(store, "bucket", lambda b: f"{_now[-1].database.replace('_', '-')}-{b}" if _now else bucket(b))
    monkeypatch.setattr(partners, "our_url", lambda: _now[-1].url if _now else "")
    monkeypatch.setattr(capture, "post", _post)
    FIRMS[:] = []
    for n in names:
        FIRMS.append(Firm(n, n not in closed))
    try:
        yield list(FIRMS)
    finally:
        for f in FIRMS:
            f.close()
        FIRMS[:] = []


def connect(a: Firm, b: Firm, most: str | None = "AMBER", **chosen) -> tuple[str, str]:
    """A invites, B joins, both confirm. Gives the id of the connection at each end. Without `scope`, both choose every profile for the other."""
    chosen = chosen or {"everything": True}
    made = a.good("POST", "/partners", "boss", json={"name": b.name, "most": most} | chosen)
    at_b = b.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"], "most": most, "everything": True})
    at_a = partner(a, made["partner"]["id"])
    a.good("POST", f"/partners/{at_a['id']}/confirm", "boss", json={"fingerprint": at_a["fingerprint"]})
    at_b = partner(b, at_b["id"])
    if at_b["state"] == "WAITING":         # whoever joins compares the key too
        b.good("POST", f"/partners/{at_b['id']}/confirm", "boss", json={"fingerprint": at_b["fingerprint"]})
    b.good("POST", f"/partners/{at_b['id']}/call", "boss")
    b.work()
    a.work()
    return at_a["id"], at_b["id"]


def partner(firm: Firm, id_: str) -> dict:
    return next(p for p in firm.good("GET", "/partners", "boss")["partners"] if p["id"] == id_)


def profile(firm: Firm, name: str, **more) -> str:
    body = {"kind": "INDIVIDUAL", "display_name": name, "subject_basis": "Sells access to networks, in this story.", "classification": "AMBER"} | more
    got = firm.good("POST", "/profiles", json=body)
    return got["id"]


def send(firm: Firm, thread: str) -> dict:
    """Preview, then release what the preview showed, and let the worker call."""
    seen = firm.good("GET", f"/sharing/{thread}/preview")
    assert seen["why_not"] is None, seen
    out = firm.good("POST", f"/sharing/{thread}/release", json={"mark": seen["mark"]})
    firm.work()
    return out


def quoted(path: str) -> str:
    return urllib.parse.quote(path, safe="")
