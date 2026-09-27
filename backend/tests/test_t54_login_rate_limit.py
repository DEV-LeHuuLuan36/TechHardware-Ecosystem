"""T5.4 — Login route rate limiting + reset on success.

Both tests send ``CF-Connecting-IP`` (not just ``X-Forwarded-For``)
because :func:`core.client_ip.real_client_ip` prefers the Cloudflare
header and only falls back to ``X-Forwarded-For`` when no valid CF
header is present. Without the CF header the helper falls back to
``request.client.host`` — Starlette's ``TestClient`` uses the literal
string ``"testclient"`` for that field, so every test that omits the
CF header shares a single bucket. That made the suite pass when
``_reset_rate_limiters`` cleared the dict at every test but fail in
the original single-test invocation order: an earlier test had
already burned the bucket under the key ``"testclient"``.

Using a unique CF-Connecting-IP per test isolates the bucket and
makes the assertion order-independent.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1 import auth as auth_module
from core.security import create_access_token
from middleware.rate_limit import login_fail_limiter


class _FakeUser:
    def __init__(self):
        self.username = "alice"
        self.email = "alice@techhardware.com"
        self.full_name = "Alice"
        self.role = "SALES"
        self.is_active = True
        self.id = "u-alice"
        self._id = "u-alice"
        self.hashed_password = (
            "$2b$12$abcdefghijklmnopqrstuvC9KwK3o1d6BfVjBfXz9Z5wGf3wFk3.G"
        )


@pytest.fixture
def app(monkeypatch):
    """Build a minimal FastAPI app with the auth router and an
    in-memory users collection that always returns ``_FakeUser``."""
    from core import database as db_mod

    class _Coll:
        def __init__(self):
            self.store: dict[str, dict] = {
                "alice": {
                    "username": "alice",
                    "email": "alice@techhardware.com",
                    "full_name": "Alice",
                    "role": "SALES",
                    "is_active": True,
                    "_id": "u-alice",
                    "hashed_password": (
                        "$2b$12$abcdefghijklmnopqrstuvC9KwK3o1d6BfVjBfXz9Z5wGf3wFk3.G"
                    ),
                }
            }

        async def find_one(self, query):
            or_clause = query.get("$or") or []
            for clause in or_clause:
                if "username" in clause and clause["username"] in self.store:
                    return self.store[clause["username"]]
                if "email" in clause and any(
                    u["email"] == clause["email"] for u in self.store.values()
                ):
                    return next(
                        u for u in self.store.values() if u["email"] == clause["email"]
                    )
            return None

    coll = _Coll()
    fake_db = {"users": coll}

    def _fake_get_db():
        return fake_db

    monkeypatch.setattr(db_mod, "get_database", _fake_get_db)
    # ``auth`` imported its own reference to the function at module
    # load time. Patch the binding on the auth module so the route
    # picks up the override.
    monkeypatch.setattr(auth_module, "get_database", _fake_get_db)
    monkeypatch.setattr(auth_module, "verify_password", lambda p, h: p == "goodpwd")

    app = FastAPI()
    app.include_router(auth_module.router, prefix="/api/v1")
    return app


def test_login_fails_three_times_then_resets_on_success(app, monkeypatch):
    """After 3 failed attempts from the same IP, a SUCCESSFUL login
    MUST clear the bucket (the route calls
    ``login_fail_limiter.reset(ip)`` on success).

    We use a fresh CF-Connecting-IP so this test's bucket is
    isolated from any other test's bucket.
    """
    client = TestClient(app)
    # Use a unique CF header so this test's bucket cannot collide
    # with other tests that fall through to ``request.client.host``.
    headers = {"CF-Connecting-IP": "203.0.113.7"}

    # Three wrong passwords → three 401s. The bucket now holds 3
    # timestamps (the dep increments on every call).
    for _ in range(3):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": "WRONG"},
            headers=headers,
        )
        assert r.status_code == 401, r.text

    # A successful login MUST call ``login_fail_limiter.reset(ip)``
    # so the counter is cleared. The fixture's verify_password
    # stub accepts ``password == "goodpwd"``; every other value is
    # rejected as a wrong password.
    r = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "goodpwd"},
        headers=headers,
    )
    assert r.status_code == 200, r.text

    # After the reset, the bucket for this IP MUST be empty, so the
    # next 4 wrong attempts return 401 — NOT 429. (The 5th still
    # fits the 5/15min budget; the 6th would 429.) This is the
    # property the test name promises: "fails three times then
    # resets on success".
    for i in range(4):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": "WRONG"},
            headers=headers,
        )
        assert r.status_code == 401, (
            f"After successful login reset, attempt {i + 1} of 4 "
            f"should fit the 5-call budget and return 401, got "
            f"{r.status_code}: {r.text}"
        )


def test_login_ip_buckets_are_independent(app, monkeypatch):
    """Different IPs must have separate buckets — an attacker cannot
    exhaust someone else's budget."""
    client = TestClient(app)

    for _ in range(5):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": "WRONG"},
            headers={"CF-Connecting-IP": "198.51.100.1"},
        )
        assert r.status_code == 401

    # Same IP is now over-budget.
    r = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "WRONG"},
        headers={"CF-Connecting-IP": "198.51.100.1"},
    )
    assert r.status_code == 429

    # A different IP still has its full budget.
    r = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "WRONG"},
        headers={"CF-Connecting-IP": "198.51.100.2"},
    )
    assert r.status_code == 401
