"""A browser's worth of HTTP for tests: cookies, the CSRF header, and a person signed in without the sign-in form."""
from __future__ import annotations

from functools import lru_cache

import make
from fastapi.testclient import TestClient

from correl8 import security
from correl8.api import create_app
from correl8.api.core import CSRF, SESSION, csrf_for


@lru_cache
def app():
    return create_app()


class Browser(TestClient):
    """`Browser(user)` is signed in as a `make.user` and has just entered a code. Every path starts after /api/v1."""

    def __init__(self, user=None):
        super().__init__(app(), base_url="https://testserver", raise_server_exceptions=False)
        self.user = user
        if user:
            token = security.new_token()
            from correl8.db import transaction
            with transaction() as conn:
                conn.execute("UPDATE session SET token_hash = %s WHERE id = %s", (security.token_hash(token), user.session_id))
            self.cookies.set(SESSION, token)
            self.cookies.set(CSRF, csrf_for(token))

    def request(self, method, url, **more):
        headers = {"X-CSRF-Token": self.cookies.get(CSRF) or ""} | (more.pop("headers", None) or {})
        return super().request(method, "/api/v1" + url, headers=headers, **more)

    def stale(self):
        """The code was entered too long ago for the routes marked with the confirm sign."""
        from correl8.db import transaction
        with transaction() as conn:
            conn.execute("UPDATE session SET mfa_at = now() - interval '1 hour' WHERE id = %s", (self.user.session_id,))
        return self


def browser(role="ANALYST", **more) -> Browser:
    from correl8.db import transaction
    with transaction() as conn:
        user = make.user(conn, role, **more)
    return Browser(user)


def error(response, status: int, code: str | None = None) -> dict:
    """The one shape every failure has."""
    assert response.status_code == status, response.text
    e = response.json()["error"]
    assert set(e) >= {"code", "message", "reasons"} and e["message"].strip()
    assert code is None or e["code"] == code, e
    return e


__all__ = ["Browser", "app", "browser", "error"]
