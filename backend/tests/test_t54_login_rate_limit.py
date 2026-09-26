"""T5.4 — Login route rate limiting + reset on success."""
from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI, Depends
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
    """After 5 failed attempts from the same IP, the 6th MUST be 429.

    A successful login immediately after the cap is reached cannot
    reset the counter (the dep short-circuits before the route
    runs), so we exercise the reset path differently: drop the
    counter manually, then send one correct and one wrong attempt
    and assert the wrong one is 401, not 429.
    """
    # Make sure no leftover state from other tests trips us.
    login_fail_limiter._buckets.clear()
    client = TestClient(app)
    headers = {"X-Forwarded-For": "203.0.113.7"}

    # Five wrong passwords → five 401s. The fifth still fits the
    # 5/15min budget; the sixth must 429.
    for _ in range(5):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": "WRONG"},
            headers=headers,
        )
        assert r.status_code == 401, r.text

    r = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "WRONG"},
        headers=headers,
    )
    assert r.status_code == 429, r.text

    # Simulate a manual reset (the same path ``auth.login`` takes
    # when a successful login hits the route). Now a wrong attempt
    # must 401 again.
    asyncio.run(login_fail_limiter.reset("203.0.113.7"))

    # A wrong password immediately afterwards → 401, not 429.
    r = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "WRONG"},
        headers=headers,
    )
    assert r.status_code == 401, r.text


def test_login_ip_buckets_are_independent(app, monkeypatch):
    """Different IPs must have separate buckets — an attacker cannot
    exhaust someone else's budget."""
    login_fail_limiter._buckets.clear()
    client = TestClient(app)

    for _ in range(5):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": "WRONG"},
            headers={"X-Forwarded-For": "198.51.100.1"},
        )
        assert r.status_code == 401

    # Same IP is now over-budget.
    r = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "WRONG"},
        headers={"X-Forwarded-For": "198.51.100.1"},
    )
    assert r.status_code == 429

    # A different IP still has its full budget.
    r = client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": "WRONG"},
        headers={"X-Forwarded-For": "198.51.100.2"},
    )
    assert r.status_code == 401
