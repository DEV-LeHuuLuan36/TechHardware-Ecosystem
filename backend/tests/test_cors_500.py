"""Tests for the 500 → JSON-with-CORS-headers behaviour.

The endpoint is provided by the test module itself (registered as a
test-only debug route) so the existing app surface stays untouched.
The fix lives in :class:`ErrorEnvelopeMiddleware` plus the FastAPI
``_generic_handler`` — both add the request id and a JSON body.

What we assert:

- the response is 500 (status preserved);
- the body is ``{"error": {"code": "INTERNAL_ERROR", ...}}``;
- the response carries an ``Access-Control-Allow-Origin`` matching
  the request's ``Origin`` header (the very thing the user reported
  was missing, which is why the browser showed "Network Error").
"""
from __future__ import annotations

import pytest
import pytest_asyncio
import httpx

from app.main import app
from core.database import connect_to_mongo, close_mongo_connection


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest_asyncio.fixture
async def debug_route_and_client():
    """Mount a route that always 500s, build an ASGI client for it."""
    @app.get("/_test/debug_force_500")
    async def debug_force_500():
        raise RuntimeError("debug-forced failure for tests")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c

    # Clean up so re-running tests doesn't pile debug routes onto the
    # shared ``app`` (pytest-asyncio default fixture lives at function
    # scope, so the route stays until app reload).
    for route in list(app.router.routes):
        if getattr(route, "path", "") == "/_test/debug_force_500":
            app.router.routes.remove(route)


@pytest.mark.asyncio
async def test_500_response_is_json_with_cors_header(debug_route_and_client):
    """Raising a bare Exception must return 500 JSON with the CORS
    header echoed from the request's Origin."""
    res = await debug_route_and_client.get(
        "/_test/debug_force_500",
        headers={"Origin": "http://localhost:5174"},
    )
    assert res.status_code == 500
    body = res.json()
    assert "error" in body, body
    env = body["error"]
    assert env["code"] == "INTERNAL_ERROR"
    # The fix attaches a request id so support can correlate user
    # reports to server-side traces. Accept any 12-char hex prefix.
    assert env.get("request_id") and len(env["request_id"]) == 12
    # The CORS header is the whole reason for this fix.
    assert res.headers.get("Access-Control-Allow-Origin") == "http://localhost:5174"
    assert res.headers.get("Access-Control-Allow-Credentials") == "true"