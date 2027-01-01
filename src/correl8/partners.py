"""Connections to other firms that run their own Correl8: invitations, the secret both sides hold, and the calls between them.

A firm does not share until its master administrator allows it. Until then nothing here starts, no call is made, and the address a partner
would call answers as if it were not there. Each connection then carries only the profiles and groups that were chosen for it, up to the label that was set for it. Both start empty.

An invitation (where we are, our key's fingerprint and an access token) and a shared secret go to the other firm by two
different ways. The token says which connection a call belongs to. The secret is never sent: each call and each answer is
sealed under a key made from it, one for each direction. What is said on a connection is `sharing.py`'s.

Everything that serves a partner runs in a transaction marked by `guarded`, in which the database refuses any change to a
profile. docs/design/partners.md says why it is all so.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import json
import logging
import os
import re
import struct
import time
from contextlib import contextmanager
from dataclasses import dataclass

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from correl8 import access, alerts, capture, crypto, ledger, security, signing, views
from correl8.accounts import User
from correl8.config import settings
from correl8.db import Conn, all_rows, one, transaction, value
from correl8.errors import Refused, conflict, invalid, not_found
from correl8.jsonutil import bounded, dumps

log = logging.getLogger("correl8.partners")
#: The address a partner's Correl8 calls. Nothing here asks who is signed in: nobody is.
PREFIX = "/api/partner/v1"
#: One call, in either direction. A state with its pictures fits, and a stranger cannot send more before the token is known.
LIMIT = 24 * 1024 * 1024
LASTS = dt.timedelta(days=7)
#: How far two clocks may be apart, and so how long the number of a call is remembered.
SKEW = 300
SHARED = ("CLEAR", "GREEN", "AMBER")
MOST_CHOSEN = 500
_MAGIC, _INVITE, _PURPOSE = b"C8P1", "correl8-invite-1.", b"correl8/partner/v1"
STATES = {"INVITED": "Waiting for them to join", "WAITING": "Waiting to be confirmed", "ACTIVE": "Connected", "PAUSED": "Paused", "ENDED": "Ended"}


class Unfit(Exception):
    """What arrived is not from the partner it says, or not for now. The caller is told nothing more than that."""


@contextmanager
def guarded(conn: Conn):
    """From here to the end of the transaction the database refuses every change to a profile, whatever is tried."""
    conn.execute("SELECT set_config('correl8.partner', 'on', true)")
    yield conn


def actor(row: dict) -> ledger.Actor:
    """Who a ledger row names for something a partner did. It is no account here."""
    return ledger.Actor(None, f"{row['name']} (partner)")


# -- the secret, and what is sealed with it --------------------------------------------------------------------

def new_secret() -> tuple[bytes, str]:
    """160 bits, and how they are written down: eight groups of four that can be read out over a telephone."""
    raw = os.urandom(20)
    text = base64.b32encode(raw).decode()
    return raw, "-".join(text[i:i + 4] for i in range(0, 32, 4))


def read_secret(text: str) -> bytes:
    squeezed = re.sub(r"[\s-]+", "", text or "").upper().replace("0", "O").replace("1", "I").replace("8", "B")
    try:
        raw = base64.b32decode(squeezed)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) != 20:
        raise invalid("That is not a whole secret. It has eight groups of four letters and digits.")
    return raw


def _key(secret: bytes, token_hash: bytes, from_inviter: bool) -> bytes:
    """One key for each direction, so that nothing said by one side can be played back as the other's."""
    return HKDF(algorithm=SHA256(), length=32, salt=token_hash, info=_PURPOSE + (b"/from-inviter" if from_inviter else b"/from-joiner")).derive(secret)


@dataclass(frozen=True)
class Channel:
    """What both ends of a connection know."""
    token: str
    secret: bytes
    we_invited: bool

    @property
    def token_hash(self) -> bytes:
        return security.token_hash(self.token)

    def seal(self, what: str, body: bytes, answers: bytes = b"") -> bytes:
        """`what` is the call it belongs to, and `answers` the number of the call it replies to, '' for a call itself."""
        at, nonce = struct.pack(">Q", int(time.time())), os.urandom(12)
        return _MAGIC + at + nonce + AESGCM(_key(self.secret, self.token_hash, self.we_invited)).encrypt(nonce, body, self._bound(what, at, answers))

    def open(self, what: str, sealed: bytes, answers: bytes = b"") -> tuple[bytes, bytes]:
        """(what was said, its number), or `Unfit`."""
        if len(sealed) < 40 or sealed[:4] != _MAGIC:
            raise Unfit("not a sealed message")
        at, nonce, box = sealed[4:12], sealed[12:24], sealed[24:]
        try:
            body = AESGCM(_key(self.secret, self.token_hash, not self.we_invited)).decrypt(nonce, box, self._bound(what, at, answers))
        except InvalidTag:
            raise Unfit("it does not open with the secret of this connection") from None
        if abs(struct.unpack(">Q", at)[0] - time.time()) > SKEW:       # after the seal: the time is the sender's only then
            raise Unfit("the clocks of the two firms are more than five minutes apart")
        return body, nonce

    def _bound(self, what: str, at: bytes, answers: bytes) -> bytes:
        return b"|".join((b"correl8-partner/1", what.encode(), self.token_hash, at, answers))


def _agreed(secret: bytes, mine: X25519PrivateKey, theirs: bytes) -> bytes:
    """The key a connection has once the two have met: the shared secret and what only the two ends of that meeting can work out. What was
    pasted to connect opens nothing afterwards, also for somebody who finds it later."""
    try:
        shared = mine.exchange(X25519PublicKey.from_public_bytes(theirs))
    except ValueError:
        raise invalid("The key exchange of the other side does not add up.") from None
    return HKDF(algorithm=SHA256(), length=20, salt=secret, info=_PURPOSE + b"/agreed").derive(shared)


def _wrap(token: str, secret: bytes) -> tuple[bytes, str]:
    return crypto.wrap(json.dumps({"token": token, "secret": base64.b64encode(secret).decode()}).encode(), _PURPOSE)


def channel(row: dict) -> Channel:
    """The channel of a connection that has not ended."""
    try:
        held = json.loads(crypto.unwrap(bytes(row["sealed"]), row["kek_id"], _PURPOSE))
    except (crypto.Tampered, TypeError, ValueError):
        raise Unfit("the secret kept here does not open with the key-encryption key. Renew the connection") from None
    return Channel(held["token"], base64.b64decode(held["secret"]), row["we_invited"])


def rewrap(conn: Conn) -> None:
    """Put every secret under the key-encryption key in use now. For `correl8 rotate-keys`."""
    for row in all_rows(conn, "SELECT id, sealed, kek_id FROM partner WHERE sealed IS NOT NULL AND kek_id <> %s", (settings().kek_id,)):
        try:
            sealed, kek_id = crypto.wrap(crypto.unwrap(bytes(row["sealed"]), row["kek_id"], _PURPOSE), _PURPOSE)
        except crypto.Tampered:         # its old key is gone: the connection says that it has to be renewed
            continue
        conn.execute("UPDATE partner SET sealed = %s, kek_id = %s WHERE id = %s", (sealed, kek_id, row["id"]))


# -- who we are to them ----------------------------------------------------------------------------------------

def our_name(conn: Conn) -> str:
    return value(conn, "SELECT name FROM installation") or ""


def our_url() -> str:
    """Where a partner can call us, or '' while we answer only on this computer."""
    url = settings().base_url
    return url if url.startswith("https://") else ""


def _firm(text: str) -> str:
    from correl8 import shared_entries
    text = " ".join(shared_entries.clean(text or "").split())
    if not 1 <= len(text) <= 120:
        raise invalid("Give the firm a name of up to 120 characters.")
    if text.casefold() in ("us", "you", "we", "ours"):          # beside what they said it would read as our own
        raise invalid("Call them something else: beside what they share, that word means this firm.")
    return text


def _may(user: User) -> None:
    access.need_admin(user)
    access.need_fresh(user)


def set_name(conn: Conn, user: User, name: str) -> dict:
    _may(user)
    name = _firm(name)
    was = our_name(conn)
    conn.execute("""INSERT INTO installation (name, updated_by) VALUES (%s, %s)
                    ON CONFLICT (one) DO UPDATE SET name = EXCLUDED.name, updated_by = EXCLUDED.updated_by, updated_at = now()""", (name, user.id))
    ledger.record(conn, user, "INSTALLATION_NAMED", was=was, now=name)
    return us(conn)


def us(conn: Conn) -> dict:
    """PartnerSelf: what other firms are told of this installation."""
    row = one(conn, """SELECT i.name, i.sharing, i.sharing_at, u.name AS sharing_by FROM installation i LEFT JOIN app_user u ON u.id = i.sharing_by""")
    return {"name": "", "sharing": False, "sharing_at": None, "sharing_by": None} | (row or {}) | {
        "url": our_url(), "fingerprint": signing.current(conn).fingerprint}


def allowed(conn: Conn) -> bool:
    """Whether this firm shares at all. Off until somebody who answers for the installation has said so."""
    return bool(value(conn, "SELECT sharing_allowed()"))


def need_allowed(conn: Conn) -> None:
    if not allowed(conn):
        raise conflict("Sharing with other firms is off.", ["A master administrator can allow it under Sharing, API access."])


def allow(conn: Conn, user: User, on: bool) -> dict:
    """The switch for the whole firm. Turning it off stops every connection at once and ends none of them."""
    access.need_master(user)
    access.need_fresh(user)
    _need_name(conn)
    if allowed(conn) != on:
        conn.execute("""UPDATE installation SET sharing = %(on)s, sharing_by = %(u)s, sharing_at = now() WHERE one""", {"on": on, "u": user.id})
        ledger.record(conn, user, "SHARING_ALLOWED" if on else "SHARING_STOPPED")
        alerts.tell_admins(conn, "SHARING", f"{user.name} {'allowed' if on else 'stopped'} sharing with other firms.")
    return us(conn)


def _need_name(conn: Conn) -> str:
    name = our_name(conn)
    if not name:
        raise conflict("Say first what other firms should call this installation.")
    return name


# -- reading ---------------------------------------------------------------------------------------------------

def fingerprint(row: dict, column: str = "public_key") -> str | None:
    return signing.fingerprint(bytes(row[column])) if row[column] else None


def shown(row: dict, scope: list[dict] = ()) -> dict:
    """Partner, for an administrator. `scope` is as far as that person may open it."""
    return {"scope": list(scope), **{k: row[k] for k in ("id", "name", "their_name", "state", "we_invited", "url", "most", "everything", "expires_at", "created_at", "confirmed_at", "ended_at",
                                   "last_ok_at", "last_problem")},
            "fingerprint": fingerprint(row), "offered_fingerprint": fingerprint(row, "offered_key"), "token_hint": row["token_hint"],
            "mark": _mark(row, scope), "follows": row["follows"], "calls": "WE" if row["url"] else "THEY", "threads": row["threads"],
            "expired": row["state"] == "INVITED" and row["expires_at"] is not None and row["expires_at"] < dt.datetime.now(dt.UTC)}


def _mark(row: dict, scope) -> str:
    """Of what may leave for them, as this person was shown it."""
    said = [row["name"], row["most"], row["everything"], sorted([str(s["profile"]["id"]), s["members"]] for s in scope)]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()[:32]


_ROWS = """SELECT p.*, left(encode(p.token_hash, 'hex'), 8) AS token_hint, (SELECT count(*) FROM share_thread t WHERE t.partner_id = p.id) AS threads
             FROM partner p"""


def listing(conn: Conn, user: User) -> list[dict]:
    access.need_admin(user)
    rows = all_rows(conn, _ROWS + " ORDER BY p.state = 'ENDED', lower(p.name), p.created_at")
    scope = _scope(conn, user, [r["id"] for r in rows])
    return [shown(r, scope[r["id"]]) for r in rows]


def for_sharing(conn: Conn, user: User, profile_id=None) -> list[dict]:
    """Those a person here may share with, and those paused just now: a name, a limit and whether this profile was chosen for them. Nothing of how
    we are connected."""
    return all_rows(conn, """SELECT id, name, state, most, partner_may_get(id, %s) AS covers FROM partner WHERE state IN ('ACTIVE', 'PAUSED') AND sharing_allowed()
                              ORDER BY lower(name), id""", (profile_id,))


# -- what is chosen for them -----------------------------------------------------------------------------------

def _scope(conn: Conn, user: User, partner_ids: list) -> dict:
    """{partner id: [{profile, members}]}. A profile this reader may not open is absent, and nothing says so."""
    rows = all_rows(conn, """SELECT s.partner_id, s.profile_id, s.members FROM partner_scope s JOIN profile p ON p.id = s.profile_id
                              WHERE s.partner_id = ANY(%s) ORDER BY lower(p.display_name), p.id""", (list(partner_ids),))
    refs = views.refs(conn, user, [r["profile_id"] for r in rows])
    out: dict = {i: [] for i in partner_ids}
    now = _members(conn, user, [r["profile_id"] for r in rows if refs.get(r["profile_id"], {}).get("kind") == "GROUP"])
    for r in rows:
        if r["profile_id"] in refs:
            out[r["partner_id"]].append({"profile": refs[r["profile_id"]], "members": r["members"], "count": now.get(r["profile_id"], 0)})
    return out


def _members(conn: Conn, user: User, group_ids: list) -> dict:
    """{group id: how many members it has now that this person may open}, counted as partner_may_get counts them."""
    return {r["id"]: r["n"] for r in all_rows(conn, f"""
        SELECT r.target_id AS id, count(DISTINCT p.id) AS n FROM relationship r JOIN profile p ON p.id = r.source_id LEFT JOIN claim c ON c.id = r.claim_id
         WHERE r.target_id = ANY(%(groups)s) AND p.kind = 'INDIVIDUAL' AND r.type IN ('MEMBER_OF', 'LEADS', 'AFFILIATE_OF') AND NOT r.suggested AND r.removed_at IS NULL
           AND c.withdrawn_at IS NULL AND NOT only_told(c.id) AND (r.valid_to IS NULL OR r.valid_to >= current_date) AND {access.VISIBLE} GROUP BY 1""",
        access.params(user, groups=group_ids))} if group_ids else {}


def covers(conn: Conn, partner_id, profile_id) -> bool:
    """Whether this profile was chosen for this partner, by itself, as a member of a chosen group, or with every other."""
    return bool(value(conn, "SELECT partner_may_get(%s, %s)", (partner_id, profile_id)))


def choose(conn: Conn, user: User, partner_id, scope: list[dict], name: str) -> None:
    """The choice as it should now be: [{profile_id, members}]. What is chosen and this person may not open stays as it is."""
    wanted = {str(s["profile_id"]): bool(s.get("members")) for s in scope}
    if len(wanted) > MOST_CHOSEN:
        raise invalid(f"Choose up to {MOST_CHOSEN} profiles for one firm.", ["A group can stand for all of its members."])
    had = {str(s["profile"]["id"]): s["members"] for s in _scope(conn, user, [partner_id])[partner_id]}
    for pid in sorted(wanted):
        if wanted[pid] == had.get(pid):
            continue
        p = access.open_profile(conn, user, pid)
        if p["merged_into_id"]:
            raise conflict(f"{p['display_name']} was merged into another profile. Choose the one it became.")
        if wanted[pid] and p["kind"] != "GROUP":
            raise invalid(f"{p['display_name']} is an actor and has no members. Choose the group.")
        conn.execute("""INSERT INTO partner_scope (partner_id, profile_id, members, added_by) VALUES (%s, %s, %s, %s)
                        ON CONFLICT (partner_id, profile_id) DO UPDATE SET members = EXCLUDED.members, added_by = EXCLUDED.added_by, added_at = now()""",
                     (partner_id, pid, wanted[pid], user.id))
    for pid in sorted(set(had) - set(wanted)):
        conn.execute("DELETE FROM partner_scope WHERE partner_id = %s AND profile_id = %s", (partner_id, pid))
    # One row in the history of each profile, and no names among the details of the connection, which more people may read.
    for pid in sorted(k for k in set(had) | set(wanted) if had.get(k) != wanted.get(k)):
        ledger.record(conn, user, "PARTNER_SCOPE", "partner", partner_id, pid, name=name, chosen=pid in wanted, **({"members": wanted[pid]} if pid in wanted else {}))


def _load(conn: Conn, user: User, partner_id) -> dict:
    _may(user)
    row = one(conn, "SELECT * FROM partner WHERE id = %s FOR UPDATE", (partner_id,))
    if row is None:
        raise not_found("That connection")
    return row


def _again(conn: Conn, user: User, partner_id) -> dict:
    return shown(one(conn, _ROWS + " WHERE p.id = %s", (partner_id,)), _scope(conn, user, [partner_id])[partner_id])


# -- connecting ------------------------------------------------------------------------------------------------

def _invitation(conn: Conn, token: str, expires: dt.datetime) -> str:
    said = {"url": our_url(), "token": token, "name": our_name(conn), "key": signing.current(conn).public.hex(), "expires": expires.isoformat()}
    return _INVITE + base64.urlsafe_b64encode(json.dumps(said).encode()).decode().rstrip("=")


def _most(label: str | None) -> str | None:
    """None is how every connection starts: nothing may leave for them."""
    if label is not None and label not in SHARED:
        raise invalid("TLP:AMBER is the strictest label that can leave for another firm.")
    return label


def _need_reachable() -> None:
    if not our_url():
        raise conflict("Other firms cannot call this installation: its address is not an https one that they can reach.",
                       ["Ask the other firm to invite you instead. You then call them, and nobody has to reach you.",
                        "Or put Correl8 behind an HTTPS reverse proxy: ./install.sh --configure."])


def invite(conn: Conn, user: User, *, name: str, most: str | None = None, everything: bool = False, scope: list[dict] = ()) -> dict:
    """{partner, invitation, secret}: the one time both are shown. What may be sent with this key is chosen here: `scope`, or expressly everything."""
    _may(user)
    need_allowed(conn)
    name, most = _firm(name), _most(most)
    _need_name(conn)
    _need_reachable()
    token, (secret, written), expires = security.new_token(), new_secret(), dt.datetime.now(dt.UTC).replace(microsecond=0) + LASTS
    sealed, kek_id = _wrap(token, secret)
    row = one(conn, """INSERT INTO partner (name, state, we_invited, most, everything, token_hash, sealed, kek_id, expires_at, created_by)
                       VALUES (%s, 'INVITED', true, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              (name, most, everything, security.token_hash(token), sealed, kek_id, expires, user.id))
    text = _invitation(conn, token, expires)
    ledger.record(conn, user, "PARTNER_INVITED", "partner", row["id"], name=name, most=most, everything=everything, expires=expires.isoformat())
    choose(conn, user, row["id"], list(scope), name)
    return {"partner": _again(conn, user, row["id"]), "invitation": text, "secret": written}


def renew(conn: Conn, user: User, partner_id) -> dict:
    """A new token and secret for the same firm. What was there stops working now. The other side pastes the two as before, and a
    key that was compared once is not compared again."""
    row = _load(conn, user, partner_id)
    need_allowed(conn)
    _need_name(conn)
    _need_reachable()
    token, (secret, written), expires = security.new_token(), new_secret(), dt.datetime.now(dt.UTC).replace(microsecond=0) + LASTS
    sealed, kek_id = _wrap(token, secret)
    conn.execute("""UPDATE partner SET state = 'INVITED', we_invited = true, token_hash = %s, sealed = %s, kek_id = %s, expires_at = %s, offered_key = NULL,
                           ended_at = NULL, last_problem = '' WHERE id = %s""", (security.token_hash(token), sealed, kek_id, expires, row["id"]))
    text = _invitation(conn, token, expires)
    ledger.record(conn, user, "PARTNER_RENEWED", "partner", row["id"], name=row["name"], was=row["state"], expires=expires.isoformat())
    return {"partner": _again(conn, user, row["id"]), "invitation": text, "secret": written}


def read_invitation(text: str) -> dict:
    squeezed = re.sub(r"\s+", "", text or "")
    try:
        if not squeezed.startswith(_INVITE):
            raise ValueError
        body = squeezed.removeprefix(_INVITE)
        said = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        out = {"url": str(said["url"]), "token": str(said["token"]), "name": _firm(str(said["name"])), "key": bytes.fromhex(said["key"]),
               "expires": dt.datetime.fromisoformat(said["expires"])}
        if len(out["key"]) != 32 or not 20 <= len(out["token"]) <= 200 or out["expires"].tzinfo is None:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, Refused, RecursionError):
        raise invalid("That is not a whole invitation. Copy all of it: it starts with correl8-invite-1.") from None
    if out["expires"] < dt.datetime.now(dt.UTC):
        raise conflict("This invitation has lapsed. Ask the other firm for a new one.")
    return out


def join(user: User, *, invitation: str, secret: str, name: str = "", most: str | None = None, everything: bool = False, scope: list[dict] = ()) -> dict:
    """Accept another firm's invitation. Nothing is held open while they are called."""
    _may(user)
    said, raw, most = read_invitation(invitation), read_secret(secret), _most(most)
    line = Channel(said["token"], raw, we_invited=False)
    once = X25519PrivateKey.generate()
    mine = once.public_key().public_bytes_raw()
    with transaction() as conn:
        need_allowed(conn)
        key = signing.current(conn).public
        ours = {"name": _need_name(conn), "url": our_url(), "key": key.hex(), "once": mine.hex()}
        if said["key"] == key:
            raise conflict("That invitation was made by this installation. It is for the other firm.")
        # Signed for the one firm that the invitation names, so that a reader of the invitation cannot pass our answer on to somebody else.
        ours["signature"] = signing.sign(conn, _proof(line.token_hash, b"joiner", key, said["key"], mine))[1].hex()
    answer = ask(said["url"], line, "join", ours)
    theirs, url = _hex(answer.get("once")), str(answer.get("url") or "")
    proof = _proof(line.token_hash, b"inviter", said["key"], key, mine, theirs, url.encode())
    if answer.get("key") != said["key"].hex() or not signing.verifies(said["key"], _hex(answer.get("signature")), proof):
        raise conflict("Whoever answered does not hold the key in the invitation, so nothing was connected. Ask the other firm to check the invitation.")
    if url != said["url"]:
        raise conflict("The address in the invitation is not the one the other firm gives for itself, so nothing was connected. Ask them for a new invitation.")
    sealed, kek_id = _wrap(said["token"], _agreed(raw, once, theirs))
    with transaction() as conn:
        had = one(conn, "SELECT id, name, confirmed_by FROM partner WHERE public_key = %s ORDER BY state = 'ENDED', created_at DESC LIMIT 1 FOR UPDATE", (said["key"],))
        # An invitation can come from anybody. Unless somebody here compared this key before, this side waits for a comparison too.
        known_key = bool(had and had["confirmed_by"])
        fields = (_firm(name) if name.strip() else had["name"] if had else said["name"], said["name"], "ACTIVE" if known_key else "WAITING",
                  said["url"].rstrip("/"), said["key"], most, everything, line.token_hash, sealed, kek_id, user.id if known_key else None)
        # Joining again without choosing anything keeps what was chosen before: a renewed key is not a new choice.
        if had and not everything and not scope:
            kept = one(conn, "SELECT everything FROM partner WHERE id = %s", (had["id"],))["everything"]
            fields = (*fields[:6], kept, *fields[7:])
        if had:
            conn.execute("""UPDATE partner SET name = %s, their_name = %s, state = %s, url = %s, public_key = %s, most = %s, everything = %s, token_hash = %s, sealed = %s, kek_id = %s,
                                   confirmed_by = %s, confirmed_at = CASE WHEN %s THEN now() END, we_invited = false, offered_key = NULL, expires_at = NULL,
                                   ended_at = NULL, last_ok_at = now(), last_problem = '' WHERE id = %s""", (*fields, known_key, had["id"]))
            partner_id = had["id"]
        else:
            partner_id = value(conn, """INSERT INTO partner (name, their_name, state, url, public_key, most, everything, token_hash, sealed, kek_id, confirmed_by, confirmed_at,
                                                             we_invited, created_by, last_ok_at)
                                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, false, %s, now()) RETURNING id""", (*fields, user.id))
        ledger.record(conn, user, "PARTNER_JOINED", "partner", partner_id, name=fields[0], url=fields[3], most=most, everything=everything,
                      fingerprint=signing.fingerprint(said["key"]))
        if not had or everything or scope:
            choose(conn, user, partner_id, list(scope), fields[0])
        return _again(conn, user, partner_id)


def _proof(token_hash: bytes, side: bytes, *about: bytes) -> bytes:
    """What a side signs to show that it holds the key it names, for this connection, these two firms and this meeting, and no other."""
    return b"correl8-partner/1|" + side + b"|" + token_hash + b"".join(b"|%d:" % len(a) + a for a in about)


def _hex(text) -> bytes:
    try:
        return bytes.fromhex(text)
    except (ValueError, TypeError):
        return b""


def confirm(conn: Conn, user: User, partner_id, seen: str) -> dict:
    """Somebody here compared the fingerprint with the other firm by another way. `seen` is the fingerprint they were shown, so that
    what is confirmed is what was compared."""
    row = _load(conn, user, partner_id)
    column = "offered_key" if row["offered_key"] else "public_key"
    if row["state"] not in ("WAITING", "ACTIVE", "PAUSED") or row["state"] != "WAITING" and column == "public_key":
        raise conflict("There is nothing to confirm on this connection.")
    if (seen or "").strip().lower() != fingerprint(row, column):
        raise conflict("The fingerprint changed while you were comparing it. Look at it again.")
    other = one(conn, "SELECT name FROM partner WHERE public_key = %s AND id <> %s AND state <> 'ENDED'", (row[column], row["id"]))
    if other:
        raise conflict(f"That key already belongs to the connection with {other['name']}. End one of the two.")
    conn.execute(f"""UPDATE partner SET state = CASE WHEN state = 'WAITING' THEN 'ACTIVE' ELSE state END, public_key = {column}, offered_key = NULL,
                            confirmed_by = %s, confirmed_at = now(), last_problem = '' WHERE id = %s""", (user.id, row["id"]))
    # The same firm under a connection that ended: what was shared there goes on here.
    conn.execute("""UPDATE share_thread SET partner_id = %(id)s WHERE partner_id IN (
                           SELECT id FROM partner WHERE public_key = %(key)s AND state = 'ENDED' AND id <> %(id)s)""", {"id": row["id"], "key": row[column]})
    ledger.record(conn, user, "PARTNER_CONFIRMED", "partner", row["id"], name=row["name"], fingerprint=fingerprint(row, column),
                  **({"replaces": fingerprint(row)} if column == "offered_key" else {}))
    return _again(conn, user, row["id"])


def change(conn: Conn, user: User, partner_id, changes: dict) -> dict:
    """`changes` holds only what was sent: `most` as None is a limit too, and means nothing. `scope` is the whole choice as this person sees it."""
    row = _load(conn, user, partner_id)
    if changes.get("mark") and changes["mark"] != _mark(row, _scope(conn, user, [row["id"]])[row["id"]]):
        raise conflict("Somebody changed this connection while you had it open, so nothing was saved. Open it again.")
    new = ({"name": _firm(changes["name"])} if "name" in changes else {}) | ({"most": _most(changes["most"])} if "most" in changes else {}) \
        | ({"everything": bool(changes["everything"])} if "everything" in changes else {})
    new = {k: v for k, v in new.items() if v != row[k]}
    if new:
        conn.execute(f"UPDATE partner SET {', '.join(f'{k} = %({k})s' for k in new)} WHERE id = %(id)s", new | {"id": row["id"]})
        ledger.record(conn, user, "PARTNER_CHANGED", "partner", row["id"], name=row["name"], was={k: row[k] for k in new}, now=new)
    if "scope" in changes:
        choose(conn, user, row["id"], changes["scope"], new.get("name", row["name"]))
    return _again(conn, user, row["id"])


def same_firm(conn: Conn, user: User, partner_id, before_id) -> dict:
    """An administrator says that this is the firm of a connection that ended, which signs with another key now. What was shared there goes on here, and what began
    with either key is one source. It cannot be read off the keys: somebody who only claims to be that firm would look the same."""
    row = _load(conn, user, partner_id)
    before = one(conn, "SELECT * FROM partner WHERE id = %s FOR UPDATE", (before_id,))
    if before is None or before["id"] == row["id"]:
        raise not_found("That connection")
    if row["state"] not in ("ACTIVE", "PAUSED"):
        raise conflict("Compare the fingerprint and confirm this connection first.")
    if before["state"] != "ENDED":
        raise conflict(f"The connection with {before['name']} has not ended. Two that are up are two firms.")
    if row["follows"] or value(conn, "SELECT 1 FROM partner WHERE follows = %s", (before["id"],)):
        raise conflict("One of the two was joined to another connection already.")
    conn.execute("UPDATE partner SET follows = %s WHERE id = %s", (before["id"], row["id"]))
    moved = conn.execute("UPDATE share_thread SET partner_id = %s WHERE partner_id = %s", (row["id"], before["id"])).rowcount
    ledger.record(conn, user, "PARTNER_SAME_FIRM", "partner", row["id"], name=row["name"], before=str(before["id"]), before_name=before["name"],
                  fingerprint=fingerprint(row), was=fingerprint(before), shares=moved)
    alerts.tell_admins(conn, "SHARING", f"{user.name} said that {row['name']} is the firm of the connection with {before['name']} that ended. What was shared there goes on.")
    return _again(conn, user, row["id"])


def pause(conn: Conn, user: User, partner_id, on: bool) -> dict:
    row = _load(conn, user, partner_id)
    if row["state"] != ("ACTIVE" if on else "PAUSED"):
        raise conflict("Only a connection that is up can be paused." if on else "This connection is not paused.")
    if not on:
        need_allowed(conn)
    conn.execute("UPDATE partner SET state = %s WHERE id = %s", ("PAUSED" if on else "ACTIVE", row["id"]))
    ledger.record(conn, user, "PARTNER_PAUSED" if on else "PARTNER_RESUMED", "partner", row["id"], name=row["name"])
    return _again(conn, user, row["id"])


def end(conn: Conn, user: User, partner_id, reason: str) -> dict:
    """Nothing opens with the token or the secret again. What was shared stays, here and there."""
    row = _load(conn, user, partner_id)
    if row["state"] == "ENDED":
        raise conflict("This connection has ended already.")
    if not reason.strip():
        raise invalid("Say why the connection ends.")
    conn.execute("""UPDATE partner SET state = 'ENDED', token_hash = NULL, sealed = NULL, kek_id = NULL, expires_at = NULL, offered_key = NULL, ended_at = now(),
                           last_problem = '' WHERE id = %s""", (row["id"],))
    ledger.record(conn, user, "PARTNER_ENDED", "partner", row["id"], name=row["name"], was=row["state"], reason=reason.strip())
    return _again(conn, user, row["id"])


# -- calling them ----------------------------------------------------------------------------------------------

def ask(url: str, line: Channel, what: str, said: dict, go=None) -> dict:
    """One call, sealed, and its answer opened. `Refused` in words for a person, whatever went wrong."""
    sealed = line.seal(what, dumps(said).encode())
    try:
        answer = capture.post(url, f"{PREFIX}/{what}", sealed, {"Authorization": f"Bearer {line.token}", "Content-Type": "application/octet-stream"}, LIMIT, go=go)
    except capture.Blocked as exc:
        raise conflict(f"The other firm could not be called. {exc}") from None
    except (OSError, TimeoutError, ValueError) as exc:          # http.client's own errors are under ValueError or OSError, the rest below
        raise conflict(f"The other firm's Correl8 did not answer at {url[:200]} ({_why(exc)}).") from None
    except Exception as exc:  # noqa: BLE001 - http.client raises HTTPException for an answer that is not HTTP
        raise conflict(f"What answered at {url[:200]} is not a Correl8 ({type(exc).__name__}).") from None
    if answer.status == 404:
        raise conflict("Nobody shares at that address. The other firm may have turned sharing off. Ask them.")
    if answer.status == 401:
        raise conflict("The other firm does not know this connection, or has ended it. Ask them, and join again with a new invitation.")
    if answer.status in (400, 409) and what == "join":
        raise conflict("The other firm did not accept the invitation.", code_of(answer.body))
    if answer.status == 409:
        raise Refused(409, "The other firm has paused this connection, or has not confirmed it yet.", code="waiting")
    if answer.status != 200:
        raise conflict(f"The other firm's Correl8 answered with an error ({answer.status}). Try again later, or ask them to look at their log.")
    try:
        body, _ = line.open(what, answer.body, answers=sealed[12:24])
        out = bounded(body)
    except Unfit as exc:
        raise conflict(f"The answer could not be read: {exc}.", ["Check that the secret was copied whole. It goes with one invitation only."]) from None
    except (ValueError, RecursionError):
        raise conflict("The answer could not be read.") from None
    if not isinstance(out, dict):
        raise conflict("The answer could not be read.")
    return out


def _why(exc: BaseException) -> str:
    import socket
    import ssl
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "its certificate is not one this server trusts"
    if isinstance(exc, ssl.SSLError):
        return "no encrypted connection could be made"
    if isinstance(exc, TimeoutError | socket.timeout):
        return "it took too long"
    if isinstance(exc, ConnectionRefusedError):
        return "the connection was refused"
    return "the connection failed"


def code_of(body: bytes) -> list[str]:
    """The reasons in an unsealed refusal, if it is one of Correl8's. They are words for a person and decide nothing."""
    try:
        said = json.loads(body[:20_000])["error"]["message"]
        from correl8 import shared_entries
        return [f"Whoever answered says: “{' '.join(shared_entries.clean(str(said)).split())[:300]}”"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return []


# -- being called ----------------------------------------------------------------------------------------------

def known(token: str) -> dict | None:
    """The connection a token belongs to, asked before anything of the call is read. While this firm does not share there is nothing here, and
    an invitation that lapsed is a stranger's."""
    with transaction() as conn:
        if not allowed(conn):
            raise Refused(404, "There is nothing at that address.", code="not_found")
        if not 20 <= len(token or "") <= 200:
            return None
        return one(conn, "SELECT id, name, state FROM partner WHERE token_hash = %s AND (state <> 'INVITED' OR expires_at > now())", (security.token_hash(token),))


def stranger() -> Refused:
    return Refused(401, "This is not a call from a firm this Correl8 is connected to.", code="unauthenticated")


def opened(conn: Conn, token: str, what: str, sealed: bytes) -> tuple[dict, Channel, dict, bytes]:
    """(the connection, its channel, what was said, the number of the call). The connection is held until the transaction ends, so two
    calls of one partner are served one after the other, and no call is served twice."""
    seen = one(conn, "SELECT * FROM partner WHERE token_hash = %s AND sharing_allowed()", (security.token_hash(token),))
    if seen is None:
        raise stranger()
    try:
        line = channel(seen)
        body, nonce = line.open(what, sealed)       # before anything is held: a call that does not open waits for nobody
    except Unfit as exc:
        log.warning("a call for the connection %s was not served: %s", seen["id"], exc)
        raise stranger() from None
    try:
        row = one(conn, "SELECT * FROM partner WHERE id = %s AND token_hash = %s FOR NO KEY UPDATE NOWAIT", (seen["id"], seen["token_hash"]))
    except psycopg.errors.LockNotAvailable:
        raise Refused(429, "This connection is being served already. Call again in a moment.", code="too_many") from None
    if row is None:
        raise stranger()
    conn.execute("DELETE FROM partner_call WHERE at < now() - %s", (dt.timedelta(seconds=3 * SKEW),))
    if value(conn, "INSERT INTO partner_call (partner_id, nonce) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING 1", (row["id"], nonce)) is None:
        log.warning("a call for the connection %s came twice", row["id"])
        raise stranger()
    try:
        said = bounded(body)
        if not isinstance(said, dict):
            raise ValueError
    except (ValueError, RecursionError):
        raise invalid("That message could not be read.") from None
    return row, line, said, nonce


def again(conn: Conn, partner_id) -> dict:
    """The connection as it is now, for the second half of a call. It may have been stopped meanwhile."""
    row = one(conn, "SELECT * FROM partner WHERE id = %s AND state = 'ACTIVE' AND sharing_allowed()", (partner_id,))
    if row is None:
        raise conflict("This connection is paused, or nobody has confirmed it yet.")
    return row


def used(conn: Conn, partner_id, nonce: bytes) -> None:
    conn.execute("INSERT INTO partner_call (partner_id, nonce) VALUES (%s, %s) ON CONFLICT DO NOTHING", (partner_id, nonce))


def joined(conn: Conn, row: dict, line: Channel, said: dict) -> dict:
    """The other firm used our invitation. It waits for an administrator here, unless this key was compared before."""
    key, theirs = _hex(said.get("key")), _hex(said.get("once"))
    if row["state"] != "INVITED":
        raise conflict("This invitation was used already.")
    if row["expires_at"] and row["expires_at"] < dt.datetime.now(dt.UTC):
        raise conflict("This invitation has lapsed.")
    ours = signing.current(conn)
    if len(key) != 32 or len(theirs) != 32 or not signing.verifies(key, _hex(said.get("signature")), _proof(bytes(row["token_hash"]), b"joiner", key, ours.public, theirs)):
        raise invalid("The key and its proof do not fit.")
    if key == ours.public:
        raise conflict("An installation cannot join itself.")
    url = said.get("url") or ""
    if not isinstance(url, str) or url and not re.fullmatch(r"https://[^/?#@\s\\]{1,290}", url):
        url = ""
    their_name = " ".join(str(said.get("name") or "").split())[:120]
    compared = row["public_key"] is not None and row["confirmed_by"] is not None
    known_key = compared and bytes(row["public_key"]) == key
    if not known_key and value(conn, "SELECT 1 FROM partner WHERE public_key = %s AND id <> %s AND state <> 'ENDED'", (key, row["id"])):
        raise conflict("This firm is connected already. End that connection first, or renew it.")
    state = "ACTIVE" if known_key else "WAITING"
    once = X25519PrivateKey.generate()
    mine, url_of_us = once.public_key().public_bytes_raw(), our_url()
    sealed, kek_id = _wrap(line.token, _agreed(line.secret, once, theirs))
    # Another key than the one that was compared does not take its place: it is offered, and waits for a person.
    column = "offered_key" if compared and not known_key else "public_key"
    conn.execute(f"""UPDATE partner SET state = %s, url = %s, {column} = %s, their_name = %s, sealed = %s, kek_id = %s, expires_at = NULL, last_ok_at = now()
                      WHERE id = %s""", (state, url, key, their_name, sealed, kek_id, row["id"]))
    ledger.record(conn, actor(row), "PARTNER_JOINED", "partner", row["id"], name=row["name"], url=url, fingerprint=signing.fingerprint(key), state=state)
    alerts.tell_admins(conn, "PARTNER_JOINED", f"{row['name']} used your invitation. " + (
        "Its key is the one you compared before, so the connection is up." if known_key else
        "Compare the key's fingerprint with them by another way, then confirm it under Sharing, API access."))
    proof = _proof(bytes(row["token_hash"]), b"inviter", ours.public, key, theirs, mine, url_of_us.encode())
    return {"name": our_name(conn), "key": ours.public.hex(), "once": mine.hex(), "url": url_of_us, "signature": signing.sign(conn, proof)[1].hex()}


def key_proof(conn: Conn, token_hash: bytes) -> dict:
    """Sent with every call: that we hold the key we sign with now, for this connection. A statement alone proves it for no one."""
    key = signing.current(conn).public
    return {"key": key.hex(), "signature": signing.sign(conn, _proof(token_hash, b"key", key))[1].hex()}


def holds(row: dict, proof, key: bytes) -> bool:
    return isinstance(proof, dict) and _hex(proof.get("key")) == key and signing.verifies(key, _hex(proof.get("signature")), _proof(bytes(row["token_hash"]), b"key", key))


def offered(conn: Conn, row: dict, key: bytes) -> None:
    """They sign with another key than the one that was compared. Nothing signed with it is taken until somebody has. One waits at a time."""
    if row["offered_key"] is not None:
        return
    row["offered_key"] = key
    conn.execute("UPDATE partner SET offered_key = %s, last_problem = %s WHERE id = %s",
                 (key, "They sign with a new key. Compare its fingerprint with them, then confirm it.", row["id"]))
    ledger.record(conn, actor(row), "PARTNER_KEY_OFFERED", "partner", row["id"], name=row["name"], fingerprint=signing.fingerprint(key), pinned=fingerprint(row))
    alerts.tell_admins(conn, "PARTNER_KEY", f"{row['name']} signs with a new key. Nothing from them is accepted until you have compared its fingerprint and "
                       "confirmed it under Sharing, API access.")


def health(conn: Conn) -> tuple[bool, str]:
    if not allowed(conn):
        return True, "Sharing with other firms is off."
    rows = all_rows(conn, """SELECT name, url <> '' AS we_call, last_ok_at, last_problem, last_ok_at < now() - interval '1 day' AS silent
                               FROM partner WHERE state = 'ACTIVE' ORDER BY lower(name)""")
    if not rows:
        paused = value(conn, "SELECT count(*) FROM partner WHERE state = 'PAUSED'")
        return True, f"No other firm is connected now. Paused: {paused}." if paused else "No other firm is connected."
    bad = [f"{r['name']}: {r['last_problem'] or ('nothing heard for more than a day' if r['silent'] or not r['last_ok_at'] else '')}".rstrip()
           for r in rows if r["last_problem"] and r["we_call"] or r["silent"]]
    return not bad, ". ".join(bad)[:1000] if bad else f"{len(rows)} {'firm is' if len(rows) == 1 else 'firms are'} connected, and each was heard from in the last day."
