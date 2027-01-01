"""A declaration stands until somebody who has read it changes it."""
from __future__ import annotations

from api import browser, error

from correl8.db import value


def good(r, status=200):
    assert r.status_code == status, r.text
    return r.json()


def test_a_declaration_is_not_replaced_unseen(tx):
    admin, at = browser("ADMIN"), "/settings/declarations"
    key = "LAWFUL_BASIS"

    def now():
        return next(d for d in admin.get("/settings").json()["declarations"] if d["key"] == key)

    if now()["value"] is None:
        good(admin.post(at, json={"key": key, "value": "Legitimate interest: defending our customers"}))
    first = now()
    e = error(admin.post(at, json={"key": key, "value": "Morgan Reyes, head of intelligence"}), 409, "conflict")
    assert "already" in e["message"] and now() == first
    good(admin.post(at, json={"key": key, "value": "Consent of the victims", "replaces": first["at"]}))
    assert now()["value"] == "Consent of the victims"
    error(admin.post(at, json={"key": key, "value": "From a page opened before that", "replaces": first["at"]}), 409)
    with tx() as conn:
        assert value(conn, "SELECT count(*) FROM declaration WHERE key = %s AND value = %s", (key, first["value"])) >= 1, "the old one stays"
