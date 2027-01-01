from __future__ import annotations

import time
import uuid

import pytest

from correl8 import accounts, ledger, security
from correl8.db import one, value
from correl8.errors import Refused


def new(tx, role="ANALYST", **more):
    email = f"{uuid.uuid4().hex[:10]}@example.test"
    with tx() as conn:
        made = accounts.create(conn, ledger.SYSTEM, email=email, name=f"Dana {email[:10]}", role=role, **more)
    return made | {"email": email, "secret": _secret(made["otpauth"])}


def _secret(uri: str) -> bytes:
    import base64
    key = uri.split("secret=")[1].split("&")[0]
    return base64.b32decode(key + "=" * (-len(key) % 8))


def code(who, ahead=0) -> str:
    return security.totp_code(who["secret"], int(time.time()) // 30 + ahead)


def sign_in(tx, who, password=None, code_=None):
    with tx() as conn:
        return accounts.sign_in(conn, who["email"].upper() + " ", password or who["password"], code_ or code(who))


def session(tx, token):
    with tx() as conn:
        return accounts.session_user(conn, token)


def test_totp_matches_the_published_vectors():
    """RFC 6238, appendix B, SHA-1, last six digits."""
    for at, expected in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"),
                         (2000000000, "279037"), (20000000000, "353130")):
        assert security.totp_code(b"12345678901234567890", at // 30) == expected


def test_a_code_works_once():
    secret, now = security.new_totp_secret(), 1_800_000_000
    step = security.totp_match(secret, security.totp_code(secret, now // 30), 0, now)
    assert step == now // 30
    assert security.totp_match(secret, security.totp_code(secret, now // 30), step, now) is None
    assert security.totp_match(secret, security.totp_code(secret, now // 30 - 5), 0, now) is None


def test_signing_in(tx):
    who = new(tx)
    token, row = sign_in(tx, who)
    user = session(tx, token)
    assert user.id == who["id"] and user.must_change_password and user.fresh
    assert session(tx, token + "x") is None
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM session WHERE token_hash = %s", (token.encode(),)) == 0
        sealed = one(conn, "SELECT totp_secret FROM app_user WHERE id = %s", (who["id"],))["totp_secret"]
    assert who["secret"] not in bytes(sealed)


def test_wrong_parts_are_counted_recorded_and_lock_the_account(tx):
    who = new(tx)
    assert sign_in(tx, who, code_="000000") is None
    for _ in range(4):
        assert sign_in(tx, who, password="wrong password") is None
    assert sign_in(tx, who) is None, "the right answer does not open a locked account"
    with tx() as conn:
        reasons = [r["detail"]["reason"] for r in conn.execute(
            "SELECT detail FROM ledger WHERE object_id = %s AND action = 'SIGN_IN_FAILED' ORDER BY seq", (who["id"],))]
        accounts.unlock(conn, ledger.SYSTEM, who["email"])
    assert reasons == ["wrong code"] + ["wrong password"] * 4 + ["locked after repeated failures"]
    assert sign_in(tx, who)


def test_an_unknown_account_answers_the_same(tx):
    with tx() as conn:
        assert accounts.sign_in(conn, "nobody@example.test", "x" * 20, "123456") is None


def test_a_code_cannot_be_replayed_to_sign_in(tx):
    who, same = new(tx), None
    same = code(who)
    assert sign_in(tx, who, code_=same)
    assert sign_in(tx, who, code_=same) is None


def test_recovery_codes_work_once(tx):
    who = new(tx)
    first = who["recovery_codes"][0]
    assert sign_in(tx, who, code_=first.upper())
    assert sign_in(tx, who, code_=first) is None
    assert sign_in(tx, who, code_=who["recovery_codes"][1])


@pytest.mark.parametrize("change", ["expires_at = now()", "last_seen_at = now() - interval '31 minutes'", "revoked_at = now()"])
def test_a_finished_session_is_over(tx, change):
    token, _ = sign_in(tx, new(tx))
    with tx() as conn:
        conn.execute(f"UPDATE session SET {change} WHERE token_hash = %s", (security.token_hash(token),))
    assert session(tx, token) is None


def test_turning_an_account_off_ends_its_sessions(tx):
    who, admin = new(tx), new(tx, "ADMIN")
    token, _ = sign_in(tx, who)
    boss = session(tx, sign_in(tx, admin)[0])
    with tx() as conn:
        accounts.update(conn, boss, who["id"], is_active=False)
    assert session(tx, token) is None and sign_in(tx, who, code_=code(who, 1)) is None


def test_confirming_again(tx):
    who = new(tx)
    user = session(tx, sign_in(tx, who)[0])
    with pytest.raises(Refused) as e, tx() as conn:
        accounts.confirm_again(conn, user, "000000")
    assert e.value.code == "bad_code"
    for _ in range(5):
        with tx() as conn:
            accounts.count_bad_code(conn, user.id)
    with pytest.raises(Refused) as e, tx() as conn:
        accounts.confirm_again(conn, user, code(who, 1))
    assert e.value.status == 429
    with tx() as conn:
        conn.execute("UPDATE app_user SET locked_until = NULL WHERE id = %s", (user.id,))
        accounts.confirm_again(conn, user, code(who, 1))


def test_a_good_confirmation_clears_earlier_mistakes(tx):
    who = new(tx)
    user = session(tx, sign_in(tx, who)[0])
    with tx() as conn:
        accounts.count_bad_code(conn, user.id)
        accounts.confirm_again(conn, user, code(who, 1))
        assert value(conn, "SELECT failed_logins FROM app_user WHERE id = %s", (user.id,)) == 0


def test_changing_a_password(tx):
    who = new(tx)
    here, there = sign_in(tx, who)[0], sign_in(tx, who, code_=who["recovery_codes"][0])[0]
    user = session(tx, here)
    for current, chosen in (("wrong", "a good long password"), (who["password"], "short"), (who["password"], "a" * 20),
                            (who["password"], who["email"].split("@")[0] + "-and-more"), (who["password"], who["password"])):
        with pytest.raises(Refused), tx() as conn:
            accounts.change_password(conn, user, current, chosen)
    with tx() as conn:
        accounts.change_password(conn, user, who["password"], "a good long password")
    assert not session(tx, here).must_change_password
    assert session(tx, there) is None, "other sessions end"


def test_resetting_an_account(tx):
    who, admin = new(tx), new(tx, "ADMIN")
    token, _ = sign_in(tx, who)
    with tx() as conn:
        again = accounts.reset(conn, ledger.Actor(admin["id"], "Boss"), who["id"])
    assert session(tx, token) is None and sign_in(tx, who, code_=code(who, 1)) is None
    assert sign_in(tx, who | again | {"secret": _secret(again["otpauth"])})


def test_the_last_administrator_stays(scratch, connect):
    app, _ = scratch
    with connect(app) as conn:
        made = accounts.create(conn, ledger.SYSTEM, email="only@example.test", name="Only", role="ADMIN")
        boss = ledger.Actor(made["id"], "Only")
        for change in ({"role": "ANALYST"}, {"is_active": False}):
            with pytest.raises(Refused, match="only active administrator"):
                accounts.update(conn, boss, made["id"], **change)
        accounts.update(conn, boss, made["id"], clearance="RED")


@pytest.mark.parametrize("bad", [{"email": "nope"}, {"role": "KING"}, {"clearance": "PINK"}, {"name": " "}, {"sections": ["ALL"]}])
def test_a_malformed_account_is_refused(tx, bad):
    with pytest.raises(Refused), tx() as conn:
        accounts.create(conn, ledger.SYSTEM, **{"email": f"{uuid.uuid4().hex}@example.test", "name": f"Dana {uuid.uuid4().hex[:8]}",
                                                "role": "ANALYST"} | bad)
