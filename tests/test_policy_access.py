from __future__ import annotations

import make
import pytest

from correl8 import access, alerts, policy
from correl8.errors import Refused
from correl8.ledger import SYSTEM


def test_the_default_policy_is_valid():
    assert policy.parse(policy.default_text())["version"]


@pytest.mark.parametrize("old, new, why", [
    ('version = "2027.1"', "", "version is missing"),
    ("possible_days = 90", "possible_days = 0", "retention.possible_days"),
    ("possible_days = 90", 'possible_days = "90"', "retention.possible_days"),
    ("possible_days = 90", "possible_days = true", "retention.possible_days"),
    ('style_only = "LOW"', 'style_only = "HIGH"', "caps.style_only"),
    ("no_independent_sources = 2", "no_independent_sources = 1", "caps.no_independent_sources"),
    ('subject_basis        = ["required", "required", "required", "required"]',
     'subject_basis        = ["off", "required", "required", "required"]', "gates.subject_basis"),
    ('reviewed             = ["off", "off", "required", "off"]', "", "gates.reviewed"),
    ('never_overridden = ["subject_basis", ', "never_overridden = [", "never_overridden"),
    ("[caps]", "[caps", "not valid TOML")])
def test_a_policy_that_weakens_the_rules_is_refused(old, new, why):
    text = policy.default_text()
    assert old in text
    with pytest.raises(Refused) as e:
        policy.parse(text.replace(old, new))
    assert why in " ".join([e.value.message, *e.value.reasons])


def test_editions_are_kept_and_never_reused(scratch, connect):
    app, _ = scratch
    with connect(app) as conn:
        first = policy.current(conn)
        assert policy.load(conn, policy.default_text(), SYSTEM)["id"] == first["id"]
        second = policy.load(conn, policy.default_text().replace("2027.1", "2027.2"), SYSTEM)
        assert policy.current(conn)["id"] == second["id"] != first["id"]
        with pytest.raises(Refused, match="loaded before"):
            policy.load(conn, policy.default_text(), SYSTEM)
        with pytest.raises(Refused, match="loaded before"):
            policy.load(conn, policy.default_text().replace("2027.1", "2027.2") + "\n# edited", SYSTEM)


def test_who_may_open_a_profile(tx):
    with tx() as conn:
        owner, reader, low = make.user(conn), make.user(conn), make.user(conn, clearance="GREEN")
        viewer = make.user(conn, "VIEWER")
        team = make.profile(conn, owner)
        private = make.profile(conn, owner, visibility="RESTRICTED")
        secret = make.profile(conn, owner, classification="RED")
        mid = make.user(conn, clearance="AMBER")

        assert access.open_profile(conn, reader, team["id"], write=True)
        for who, p in ((low, team), (reader, private), (mid, secret)):
            with pytest.raises(Refused) as e:
                access.open_profile(conn, who, p["id"])
            assert e.value.status == 404, "nobody is told that it exists"
        with pytest.raises(Refused) as e:
            access.open_profile(conn, viewer, team["id"], write=True)
        assert e.value.status == 403

        conn.execute("INSERT INTO profile_access (profile_id, user_id, can_write, granted_by) VALUES (%s, %s, false, %s)",
                     (private["id"], reader.id, owner.id))
        assert access.open_profile(conn, reader, private["id"])
        with pytest.raises(Refused, match="not change it"):
            access.open_profile(conn, reader, private["id"], write=True)
        conn.execute("UPDATE profile_access SET can_write = true WHERE profile_id = %s", (private["id"],))
        assert access.open_profile(conn, reader, private["id"], write=True)


def test_a_merged_profile_is_read_only(tx):
    with tx() as conn:
        u = make.user(conn)
        kept, gone = make.profile(conn, u), make.profile(conn, u)
        conn.execute("UPDATE profile SET merged_into_id = %s WHERE id = %s", (kept["id"], gone["id"]))
        assert access.open_profile(conn, u, gone["id"])
        with pytest.raises(Refused, match="merged into another"):
            access.open_profile(conn, u, gone["id"], write=True)


def test_labels_are_ordered_and_held_to_clearance(tx):
    assert access.strictest("GREEN", "AMBER_STRICT", "AMBER") == "AMBER_STRICT"
    with tx() as conn:
        u = make.user(conn, clearance="AMBER", sections=())
    access.need_clearance(u, "AMBER")
    for check, arg in ((access.need_clearance, "AMBER_STRICT"), (access.need_clearance, "PINK"), (access.need_section, "IDENTITY")):
        with pytest.raises(Refused):
            check(u, arg)
    access.need_section(u, "OVERVIEW")


def account(conn, p, u, type_="TOX_PK", norm="AB" * 32, strong=True):
    conn.execute("INSERT INTO account (profile_id, type, value, norm, strong, created_by) VALUES (%s, %s, %s, %s, %s, %s)",
                 (p["id"], type_, norm, norm, strong, u.id))


def told(conn, u):
    return [r["message"] for r in conn.execute("SELECT message FROM alert WHERE user_id = %s ORDER BY created_at", (u.id,))]


def test_both_owners_hear_about_a_shared_identifier(tx):
    with tx() as conn:
        a, b = make.user(conn), make.user(conn, clearance="AMBER")
        pa, pb = make.profile(conn, a, "secret_actor", classification="RED"), make.profile(conn, b, "open_actor")
        key = make.os.urandom(32).hex().upper()
        account(conn, pa, a, norm=key)
        account(conn, pb, b, norm=key)
        for _ in range(2):          # telling twice says it once
            assert [o["id"] for o in alerts.shared_identifier(conn, pb["id"], "TOX_PK", key, "Tox key")] == [pa["id"]]
        (to_a,), (to_b,) = told(conn, a), told(conn, b)
    assert "open_actor" in to_a
    assert "secret_actor" not in to_b and "cannot open" in to_b


def test_an_alert_returns_once_the_first_was_read(tx):
    with tx() as conn:
        u = make.user(conn)
        p = make.profile(conn, u)
        for _ in range(3):
            alerts.tell_owner(conn, p["id"], "T", "Something happened.")
        assert len(told(conn, u)) == 1
        conn.execute("UPDATE alert SET read_at = now() WHERE user_id = %s", (u.id,))
        alerts.tell_owner(conn, p["id"], "T", "Something happened.")
        assert len(told(conn, u)) == 2
