"""T5.4 — In-memory rate limiter semantics.

We exercise the limiter through a tiny FastAPI app so the
integration with ``Depends`` and the unified error envelope is
covered too. The two contract values that matter:

* ``/auth/login`` — 5 failed attempts per IP per 15 minutes. We use a
  smaller window inside the test (5 calls / 2 seconds) so the
  test stays under a second.
* ``/assistant/ask`` — 10 calls per user per hour through the
  tunnel, 60 calls per hour locally. Same trick.

All tests run with ``monkeypatch.setenv`` to reduce the production
windows — the production constants are tested separately via the
``Settings`` class in ``test_t54_jwt_guard``.
"""
from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from core.config import settings
from middleware.rate_limit import (
    RateLimiter,
    rate_limit_assistant_dep,
    rate_limit_login_dep,
)


# ---------------------------------------------------------------------------
# Pure unit tests — the RateLimiter data structure.
# ---------------------------------------------------------------------------


async def test_rate_limiter_allows_up_to_max():
    rl = RateLimiter(max_calls=3, window_seconds=10)
    for _ in range(3):
        d = await rl.allow("k")
        assert d.allowed is True
    d = await rl.allow("k")
    assert d.allowed is False
    assert d.retry_after_seconds >= 1


async def test_rate_limiter_resets_after_window():
    """A sleep longer than the window MUST let the next call through."""
    import asyncio
    rl = RateLimiter(max_calls=1, window_seconds=0.2)
    assert (await rl.allow("k")).allowed is True
    assert (await rl.allow("k")).allowed is False
    await asyncio.sleep(0.25)
    assert (await rl.allow("k")).allowed is True


async def test_rate_limiter_keys_are_independent():
    rl = RateLimiter(max_calls=1, window_seconds=10)
    assert (await rl.allow("alice")).allowed is True
    assert (await rl.allow("alice")).allowed is False
    # A different key MUST still be allowed.
    assert (await rl.allow("bob")).allowed is True


async def test_rate_limiter_reset_clears_bucket():
    rl = RateLimiter(max_calls=1, window_seconds=10)
    assert (await rl.allow("k")).allowed is True
    assert (await rl.allow("k")).allowed is False
    await rl.reset("k")
    assert (await rl.allow("k")).allowed is True


# ---------------------------------------------------------------------------
# Integration tests — FastAPI dependency + tunnel/local branches.
# ---------------------------------------------------------------------------


@pytest.fixture
def app(monkeypatch):
    """Build a minimal app that exercises the two deps."""
    from middleware.rate_limit import rate_limit_login_dep, rate_limit_assistant_dep

    # Tighten the limits so the test stays fast.
    monkeypatch.setattr(settings, "LOGIN_FAIL_LIMIT", 5)
    monkeypatch.setattr(settings, "LOGIN_FAIL_WINDOW_SECONDS", 30)
    monkeypatch.setattr(settings, "ASSISTANT_HOURLY_LIMIT_TUNNEL", 2)
    monkeypatch.setattr(settings, "ASSISTANT_HOURLY_LIMIT", 4)

    # Tighten the LIVE singletons in place instead of replacing them.
    # Previously the fixture re-bound ``rl_mod.login_fail_limiter =
    # RateLimiter(...)`` to pick up the new max_calls/window. The auth
    # router (``api/v1/auth.py``) keeps the OLD limiter because it
    # captured the name at import time, so the test app and the real
    # /auth/login route ended up driving different instances — leaving
    # the OLD bucket full across tests and breaking
    # ``test_login_fails_three_times_then_resets_on_success``.
    import middleware.rate_limit as rl_mod

    for limit_attr, max_attr, window_attr, new_max, new_window in (
        ("login_fail_limiter", None, None, 5, 30),
        ("assistant_call_limiter", None, None, 2, 60),
        ("assistant_local_limiter", None, None, 4, 60),
    ):
        rl = getattr(rl_mod, limit_attr)
        rl._max = new_max
        rl._window = float(new_window)
        rl._buckets.clear()

    a = FastAPI()

    @a.post("/login")
    async def _login(_=Depends(rate_limit_login_dep)):
        # Stub: every call is treated as a FAILED attempt so we can
        # exercise the rate-limit dep without a real Mongo.
        return {"ok": True}

    @a.post("/ask")
    async def _ask(_=Depends(rate_limit_assistant_dep)):
        return {"ok": True}

    # Mirror the production handler from ``app.main`` so the rate-limit
    # dep — which already produces an envelope via HTTPException — is
    # returned at the top level instead of being wrapped in
    # ``{"detail": ...}``.
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from fastapi.responses import JSONResponse

    @a.exception_handler(StarletteHTTPException)
    async def _http_exc_handler(_request, exc):
        raw = exc.detail
        headers = getattr(exc, "headers", None)
        if (
            isinstance(raw, dict)
            and isinstance(raw.get("error"), dict)
            and "code" in raw["error"]
            and "message" in raw["error"]
        ):
            return JSONResponse(
                status_code=exc.status_code,
                content={"error": raw["error"]},
                headers=headers,
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": f"HTTP_{exc.status_code}",
                    "message": str(raw) if raw is not None else "Error",
                    "detail": None if isinstance(raw, str) else raw,
                }
            },
        )

    return a


@pytest.fixture
def client(app):
    return TestClient(app)


def test_login_rate_limit_blocks_after_n_failures(client):
    """After 5 attempts from the same IP the 6th MUST be 429.

    The stub ``_login`` endpoint in ``app`` always succeeds, so we
    treat every successful response as "an attempt was counted" and
    assert that the 6th attempt is rejected.
    """
    headers = {"CF-Connecting-IP": "203.0.113.1"}
    for _ in range(5):
        res = client.post("/login", headers=headers)
        assert res.status_code == 200, res.text
    res = client.post("/login", headers=headers)
    assert res.status_code == 429
    body = res.json()
    envelope = body.get("detail") or body
    assert envelope["error"]["code"] == "RATE_LIMITED"
    assert envelope["error"]["detail"]["ip"] == "203.0.113.1"
    assert "Retry-After" in res.headers


def test_login_rate_limit_is_per_ip(client):
    """Two different CF-Connecting-IPs MUST have independent budgets."""
    # Exhaust budget on the first IP.
    for _ in range(5):
        r1 = client.post("/login", headers={"CF-Connecting-IP": "203.0.113.1"})
        assert r1.status_code == 200
    # Different IP -> still allowed.
    r2 = client.post("/login", headers={"CF-Connecting-IP": "198.51.100.7"})
    assert r2.status_code == 200, "IP 198.51.100.7 still has budget"


def test_assistant_tunnel_limit_uses_stricter_cap(client):
    """Tunnel requests get the 2/hour cap; the 3rd MUST be 429."""
    headers = {"CF-Connecting-IP": "203.0.113.99"}
    for _ in range(2):
        r = client.post("/ask", headers=headers)
        assert r.status_code == 200, r.text
    r = client.post("/ask", headers=headers)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "RATE_LIMITED"


def test_assistant_local_limit_uses_looser_cap(client):
    """Local callers (no CF-Connecting-IP) get the higher 4-hour cap."""
    for _ in range(4):
        r = client.post("/ask")
        assert r.status_code == 200, r.text
    r = client.post("/ask")
    assert r.status_code == 429


def test_tunnel_and_local_buckets_are_independent(client):
    """The tunnel bucket and the local bucket do not share state."""
    headers = {"CF-Connecting-IP": "203.0.113.42"}
    for _ in range(2):
        assert client.post("/ask", headers=headers).status_code == 200
    # Tunnel bucket exhausted.
    assert client.post("/ask", headers=headers).status_code == 429
    # Local bucket untouched.
    assert client.post("/ask").status_code == 200


def test_invalid_cf_ip_falls_through_to_local_branch(client):
    """A bogus CF-Connecting-IP is treated as 'no tunnel' so the
    local (looser) branch applies. The guard layer in
    ``runtime_guard.py`` already drops invalid IPs from the allowlist;
    this dependency is more permissive on purpose — a missing or
    malformed CF header means we do not know whether the request
    went through the tunnel, so we fall back to the looser budget."""
    headers = {"CF-Connecting-IP": "not-an-ip"}
    for _ in range(4):
        r = client.post("/ask", headers=headers)
        assert r.status_code == 200, r.text
    r = client.post("/ask", headers=headers)
    assert r.status_code == 429
