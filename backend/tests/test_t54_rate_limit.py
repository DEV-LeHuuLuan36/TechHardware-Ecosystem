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


def test_assistant_local_has_no_hourly_cap(client, monkeypatch):
    """Local callers (no CF-Connecting-IP) are NOT throttled by an
    hourly cap. We send well past the tunnel limit to prove the
    dependency short-circuits for local traffic.

    The assistant queue still serialises requests to one-in-flight
    per user, but that is a separate layer (see
    ``services/assistant_queue.py``) — this test only exercises the
    HTTP rate-limit dep.
    """
    # Send 100 requests without any CF header. None should 429.
    for i in range(100):
        r = client.post("/ask")
        assert r.status_code == 200, (
            f"Local request #{i + 1} should not be throttled by the "
            f"hourly cap, got {r.status_code}: {r.text}"
        )


def test_tunnel_and_local_buckets_are_independent(client):
    """The tunnel bucket and the local bucket do not share state."""
    headers = {"CF-Connecting-IP": "203.0.113.42"}
    # Tunnel cap in this test fixture is 2.
    for _ in range(2):
        assert client.post("/ask", headers=headers).status_code == 200
    # Tunnel bucket exhausted.
    assert client.post("/ask", headers=headers).status_code == 429
    # Local bucket — no hourly cap, still allowed.
    assert client.post("/ask").status_code == 200


def test_invalid_cf_ip_is_treated_as_local_and_passes(client):
    """A bogus CF-Connecting-IP is treated as 'no tunnel' — the
    local branch short-circuits, so the request passes even though
    the tunnel branch would have rejected it. The earlier
    'falls through to local branch' behaviour is now 'falls through
    to local and bypasses the hourly cap entirely'.
    """
    headers = {"CF-Connecting-IP": "not-an-ip"}
    # Send 100 requests — none should 429, because the bogus header
    # routes us to the local branch which has no hourly cap.
    for i in range(100):
        r = client.post("/ask", headers=headers)
        assert r.status_code == 200, (
            f"Invalid CF-Connecting-IP request #{i + 1} should be "
            f"routed to local and not throttled, got "
            f"{r.status_code}: {r.text}"
        )


# ---------------------------------------------------------------------------
# Acceptance tests — production caps (60/hour tunnel, no cap local).
#
# These tests use the PRODUCTION settings (60/hour tunnel) and a
# separate FastAPI app that does NOT shorten the cap via monkeypatch.
# The point is to lock in the approved spec: tunnel 60/h, local no
# hourly cap. They use a stub LLM pipeline so the test does not
# require a live Ollama daemon.
# ---------------------------------------------------------------------------


@pytest.fixture
def prod_cap_app(monkeypatch):
    """A FastAPI app that uses the real production caps
    (ASSISTANT_HOURLY_LIMIT_TUNNEL = 60) and a stub LLM pipeline so
    the test does not talk to Ollama.
    """
    from api.v1 import assistant as a
    from middleware import rate_limit as rl_mod

    # 1. Reset live limiters; do NOT shorten the tunnel cap.
    rl_mod.assistant_call_limiter._buckets.clear()
    rl_mod.assistant_local_limiter._buckets.clear()
    rl_mod.assistant_call_limiter._max = settings.ASSISTANT_HOURLY_LIMIT_TUNNEL
    rl_mod.assistant_call_limiter._window = 60 * 60

    # 2. Build the assistant route with stubbed user + stub pipeline.
    app = FastAPI()

    async def _fake_user():
        return {"id": "u-test", "username": "alice", "role": "SALES"}

    app.dependency_overrides[a.get_current_user] = _fake_user

    # 3. Stub the queue so the test does not deadlock on "one in
    #    flight per user" while we fire 100 sequential requests.
    #    The real AssistantQueue calls ``upstream()`` (the route's
    #    async generator), forwards each yielded event verbatim AND
    #    captures ``final.response`` into the closure. Our stub
    #    mirrors that contract: it invokes ``upstream`` and forwards
    #    the events the route expects to see (``queued`` then
    #    ``final``).
    class _AlwaysReadyQueue:
        async def stream(self, *, user_id, upstream, receive):
            # 1. Emit the same ``queued`` event the real queue does
            #    so the route's bookkeeping matches production.
            yield {"type": "queued", "position": 1}
            # 2. Drain upstream — the route's _upstream closure
            #    sets ``final_response`` from the ``final`` event.
            async for ev in upstream():
                yield ev

        async def cancel(self, key):
            return None

    monkeypatch.setattr(a, "get_assistant_queue", lambda: _AlwaysReadyQueue())

    # 4. Stub ``_run_ask_pipeline`` so we never call Ollama. The
    #    real pipeline builds a snapshot, runs CAA and the LLM
    #    gateway; we just emit one ``final`` event with a valid
    #    AssistantAskResponse-shaped value.
    async def _fake_run_ask_pipeline(*, payload, user):
        fake_response = {
            "answer": "stubbed",
            "citations": [],
            "context_build_id": "stub-cb",
            "message_id": None,
            "outcome": "OK",
            "mode": "FULL_CONTEXT",
            "snapshot_version": 1,
            "latency_ms": 1,
            "prompt_tokens": None,
            "completion_tokens": None,
        }
        yield {"type": "final", "response": fake_response}

    monkeypatch.setattr(a, "_run_ask_pipeline", _fake_run_ask_pipeline)

    # 4. Mount the router (it carries the rate-limit dep + /ask route).
    app.include_router(a.router, prefix="/api/v1")

    # 5. Mirror the production envelope handler so 429s come back as
    #    {"error": {...}} instead of {"detail": ...}.
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from fastapi.responses import JSONResponse

    @app.exception_handler(StarletteHTTPException)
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

    return app


@pytest.fixture
def prod_cap_client(prod_cap_app):
    return TestClient(prod_cap_app)


def test_tunnel_61st_request_returns_429(prod_cap_client):
    """Approved spec: tunnel is capped at 60 requests per hour. The
    61st request from the same CF-Connecting-IP MUST be 429 with
    the structured error envelope. No Ollama is involved — the
    pipeline is stubbed.
    """
    headers = {"CF-Connecting-IP": "203.0.113.61"}
    # Requests 1..60 must all pass through the rate-limit gate.
    for i in range(60):
        r = prod_cap_client.post(
            "/api/v1/assistant/ask",
            json={"query": f"q{i}", "qty": 1},
            headers=headers,
        )
        assert r.status_code == 200, (
            f"Tunnel request #{i + 1} of 60 must pass (got "
            f"{r.status_code}: {r.text})"
        )
    # Request #61 is over the budget.
    r = prod_cap_client.post(
        "/api/v1/assistant/ask",
        json={"query": "q61", "qty": 1},
        headers=headers,
    )
    assert r.status_code == 429, (
        f"61st tunnel request must be 429, got "
        f"{r.status_code}: {r.text}"
    )
    body = r.json()
    assert body["error"]["code"] == "RATE_LIMITED"
    assert body["error"]["detail"]["limit"] == 60


def test_local_100_requests_never_return_429(prod_cap_client):
    """Approved spec: local callers have NO hourly cap. We send 100
    requests without any CF header — none should 429. The T6
    experiment runner relies on this; capping local at 60/h would
    429 the runner and corrupt the experiment numbers.
    """
    for i in range(100):
        r = prod_cap_client.post(
            "/api/v1/assistant/ask",
            json={"query": f"q{i}", "qty": 1},
        )
        assert r.status_code == 200, (
            f"Local request #{i + 1} of 100 must not 429 "
            f"(got {r.status_code}: {r.text})"
        )
