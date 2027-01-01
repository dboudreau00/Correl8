"""Review 1: transport and trust. Each test says what should be so, and fails where it is not."""
from __future__ import annotations

import base64
import json

import firms
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from correl8 import capture, partners, signing
from correl8.db import one

MALLORY = "https://mallory.example.test"


def inside(invitation: str) -> dict:
    body = invitation.removeprefix("correl8-invite-1.")
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def written(said: dict) -> str:
    return "correl8-invite-1." + base64.urlsafe_b64encode(json.dumps(said).encode()).decode().rstrip("=")


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def call(firm, line: partners.Channel, what: str, said: dict) -> tuple[int, dict]:
    """What anybody with the token and the secret can do, without an installation."""
    sealed = line.seal(what, json.dumps(said).encode())
    got = firms.serve(firm, f"{partners.PREFIX}/{what}", sealed, auth(line.token))
    return got.status, json.loads(line.open(what, got.body, answers=sealed[12:24])[0]) if got.status == 200 else {}


def titles(states: list[dict]) -> list[str]:
    return [json.loads(base64.b64decode(s["body"]))["title"] for s in states]


def start(firm, at: str, name: str) -> str:
    """A profile with a name and an account, put on a thread for that partner. Gives the thread."""
    pid = firms.profile(firm, name)
    keys = [e["key"] for e in _rows(firm.good("GET", f"/profiles/{pid}/sharing"))]
    return firm.good("POST", f"/profiles/{pid}/sharing", json={"partner_id": at, "keys": keys or ["summary"]})["id"]


def _rows(page: dict) -> list[dict]:
    out = []
    def walk(x):
        if isinstance(x, dict):
            if "key" in x and "type" in x:
                out.append(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(page)
    return out


@pytest.fixture
def evil(monkeypatch):
    """`evil(handler)`: a server of the attacker's at MALLORY, beside the firms of the run."""
    def go(handler):
        real = capture.post
        monkeypatch.setattr(capture, "post", lambda url, path, body, headers, limit, seconds=30, go=None: handler(path, body, headers)
                            if url.rstrip("/") == MALLORY else real(url, path, body, headers, limit, seconds, go))
    return go


# -- who is at the other end -----------------------------------------------------------------------------------

def test_an_invitation_handed_on_with_another_address_does_not_put_its_reader_between_two_firms(monkeypatch, evil):
    """Ash and Birch are connected. Ash invites Mallory, who passes that very invitation on to Birch as Ash's renewal, with only the address changed."""
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        _, at_b = firms.connect(a, b)
        made = a.good("POST", "/partners", "boss", json={"name": "Mallory Ltd"})
        said, raw, own, read = inside(made["invitation"]), partners.read_secret(made["secret"]), Ed25519PrivateKey.generate(), []
        up, down = partners.Channel(said["token"], raw, False), partners.Channel(said["token"], raw, True)       # to Ash, and as Ash

        def server(path, body, headers):
            what = path.rsplit("/", 1)[1]
            asked, nonce = down.open(what, body)
            if what == "join":          # Ash signs for Mallory, as it should, and the signature is good for Birch too
                status, got = call(a, up, "join", {"name": "Mallory Ltd", "key": own.public_key().public_bytes_raw().hex(),
                                                   "signature": own.sign(partners._proof(up.token_hash, b"joiner")).hex()})
                assert status == 200
                out = {"name": "Ash", "key": got["key"], "signature": got["signature"], "state": "ACTIVE"}
            else:
                read.extend(titles(json.loads(asked)["states"]))
                out = {"v": 1, "name": "Ash", "states": [], "files": {}, "got": {}}
            return capture.Answer(200, {}, down.seal(what, json.dumps(out).encode(), answers=nonce))
        evil(server)
        got = b.ask("POST", "/partners/join", "boss", json={"invitation": written(said | {"url": MALLORY}), "secret": made["secret"], "most": "AMBER"})
        if got.status_code == 200:
            row = got.json()
            with a.tx() as conn:        # comparing by telephone with the real Ash does not help: it is Ash's own fingerprint
                assert row["id"] == at_b and row["state"] == "ACTIVE" and row["fingerprint"] == signing.current(conn).fingerprint
            firms.send(b, start(b, at_b, "dusk__lantern"))
        assert read == []


def test_what_was_pasted_to_connect_is_no_key_for_ever(monkeypatch):
    """Birch calls Ash. Somebody finds the two texts in old mail, holds no signing key of anybody's, and calls first."""
    with firms.several(monkeypatch, "Ash", "Birch", closed=("Birch",)) as (a, b):
        a.allow(), b.allow()
        made = a.good("POST", "/partners", "boss", json={"name": "Birch", "most": "AMBER", "everything": True})
        at_b = b.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"], "most": "AMBER"})["id"]
        at_a = firms.partner(a, made["partner"]["id"])
        a.good("POST", f"/partners/{at_a['id']}/confirm", "boss", json={"fingerprint": at_a["fingerprint"]})
        b.good("POST", f"/partners/{at_b}/confirm", "boss", json={"fingerprint": firms.partner(b, at_b)["fingerprint"]})
        b.good("POST", f"/partners/{at_b}/call", "boss"), b.work()
        tid = start(a, at_a["id"], "dusk__lantern")
        firms.send(a, tid)
        thief = partners.Channel(inside(made["invitation"])["token"], partners.read_secret(made["secret"]), False)
        status, got = call(a, thief, "sync", {"v": 1, "states": [], "got": {}})
        read = titles(got.get("states", []))
        call(a, thief, "sync", {"v": 1, "states": [], "got": {tid: 1}})             # and says that Birch has it
        b.good("POST", f"/partners/{at_b}/call", "boss"), b.work()
        arrived = b.rows("SELECT 1 FROM share_state WHERE NOT ours")
        assert (status, read, len(arrived)) == (401, [], 1)


def test_the_firm_that_joins_compares_the_key_too(monkeypatch, evil):
    """Nobody invited Birch but an impostor who calls himself Ash. Nothing on the way asks a person at Birch to compare anything."""
    with firms.several(monkeypatch, "Birch") as (b,):
        b.allow()
        own, token, (raw, secret), read = Ed25519PrivateKey.generate(), "m" * 43, partners.new_secret(), []
        line, public = partners.Channel(token, raw, True), own.public_key().public_bytes_raw().hex()

        def server(path, body, headers):
            what = path.rsplit("/", 1)[1]
            asked, nonce = line.open(what, body)
            read.extend(titles(json.loads(asked).get("states", [])))
            if what == "join":          # an impostor with its own key can do all of the handshake
                said, once = json.loads(asked), X25519PrivateKey.generate().public_key().public_bytes_raw()
                proof = partners._proof(line.token_hash, b"inviter", bytes.fromhex(public), bytes.fromhex(said["key"]), bytes.fromhex(said["once"]), once, MALLORY.encode())
                out = {"name": "Ash", "key": public, "once": once.hex(), "url": MALLORY, "signature": own.sign(proof).hex()}
            else:
                out = {"v": 1, "name": "Ash", "states": [], "files": {}, "got": {}}
            return capture.Answer(200, {}, line.seal(what, json.dumps(out).encode(), answers=nonce))
        evil(server)
        text = written({"url": MALLORY, "token": token, "name": "Ash", "key": public, "expires": "2099-01-01T00:00:00+00:00"})
        at_b = b.good("POST", "/partners/join", "boss", json={"invitation": text, "secret": secret, "most": "AMBER"})
        if at_b["state"] == "ACTIVE":
            firms.send(b, start(b, at_b["id"], "dusk__lantern"))
        assert (at_b["state"], read) == ("WAITING", [])


def test_a_key_that_nobody_compared_does_not_come_up_by_itself_later(monkeypatch):
    """Ash renews, and a stranger uses it. Ash sees a wrong fingerprint and ends the connection, as the portal offers. Then it renews once more."""
    with firms.several(monkeypatch, "Ash", "Birch", "Cedar") as (a, b, c):
        a.allow(), b.allow(), c.allow()
        at_a, _ = firms.connect(a, b)
        birch = firms.partner(a, at_a)["fingerprint"]
        made = a.good("POST", f"/partners/{at_a}/renew", "boss")
        c.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"]})
        row = firms.partner(a, at_a)
        assert row["state"] == "WAITING" and row["fingerprint"] == birch and row["offered_fingerprint"] not in (None, birch)     # asked about, and not confirmed
        a.good("POST", f"/partners/{at_a}/end", "boss", json={"reason": "That was not their fingerprint."})
        made = a.good("POST", f"/partners/{at_a}/renew", "boss")
        c.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"]})
        row = firms.partner(a, at_a)
        print(row["state"], a.rows("SELECT message FROM alert ORDER BY created_at DESC LIMIT 1"))
        assert row["state"] == "WAITING"


def test_a_state_that_one_firm_signed_is_no_proof_of_another_firms_key(monkeypatch):
    """Cedar left Ash with something of Ash's undelivered. Mallory, a partner of both, shows Ash a state that Cedar once signed for Mallory."""
    with firms.several(monkeypatch, "Ash", "Cedar", "Mallory", closed=("Cedar",)) as (a, c, m):
        a.allow(), c.allow(), m.allow()
        ac, ca = firms.connect(a, c)
        mc, cm = firms.connect(m, c)
        am, ma = firms.connect(a, m)
        firms.send(a, start(a, ac, "dusk__lantern"))                                            # released for Cedar, who has not called yet
        a.good("POST", f"/partners/{ac}/end", "boss", json={"reason": "The contract is over."})
        firms.send(c, start(c, cm, "brass__heron"))
        [state] = m.rows("SELECT * FROM share_state WHERE NOT ours")
        with m.tx() as conn:
            line = partners.channel(one(conn, "SELECT * FROM partner WHERE id = %s", (ma,)))
        call(a, line, "sync", {"v": 1, "got": {}, "files": {}, "states": [
            {"body": base64.b64encode(bytes(state["body"])).decode(), "signature": bytes(state["signature"]).hex(), "key": bytes(state["signed_by"]).hex()}]})
        row, read = firms.partner(a, am), []
        if row["offered_fingerprint"]:      # Ash's administrator asks Mallory for "the new fingerprint", and Mallory reads out Cedar's
            a.good("POST", f"/partners/{am}/confirm", "boss", json={"fingerprint": row["offered_fingerprint"]})
            read = titles(call(a, line, "sync", {"v": 1, "states": [], "got": {}})[1]["states"])
        assert (row["offered_fingerprint"], read) == (None, [])


def test_an_address_that_was_changed_in_an_invitation_is_found_out(monkeypatch, evil):
    """Somebody on the way who knows no secret changes only the address, and passes on everything."""
    with firms.several(monkeypatch, "Ash", "Birch") as (a, b):
        a.allow(), b.allow()
        made, seen = a.good("POST", "/partners", "boss", json={"name": "Birch"}), []
        evil(lambda path, body, headers: seen.append(path) or firms.serve(a, path, body, headers))
        got = b.ask("POST", "/partners/join", "boss", json={"invitation": written(inside(made["invitation"]) | {"url": MALLORY}), "secret": made["secret"]})
        assert got.status_code == 409 or got.json()["url"] == a.url, got.text


def test_a_connection_that_was_ended_after_a_stranger_joined_still_belongs_to_the_firm_it_was_with(monkeypatch):
    """What was shared with Birch goes on when Birch connects again, and never with whoever used the renewal in between."""
    with firms.several(monkeypatch, "Ash", "Birch", "Cedar") as (a, b, c):
        a.allow(), b.allow(), c.allow()
        at_a, _ = firms.connect(a, b)
        tid = start(a, at_a, "dusk__lantern")
        firms.send(a, tid)
        made = a.good("POST", f"/partners/{at_a}/renew", "boss")
        c.good("POST", "/partners/join", "boss", json={"invitation": made["invitation"], "secret": made["secret"]})
        a.good("POST", f"/partners/{at_a}/end", "boss", json={"reason": "That was not their fingerprint."})
        new, _ = firms.connect(a, c)                # later, Cedar is connected as Cedar
        [row] = a.rows("SELECT partner_id, title FROM share_thread WHERE id = %s", tid)
        assert str(row["partner_id"]) != new
