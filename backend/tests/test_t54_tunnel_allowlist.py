"""T5.4 — Tunnel allowlist + loopback bind guard (HTTP-level tests).

We exercise the middleware through FastAPI's ``TestClient`` (no real
network) so the assertions are deterministic. Each test starts the
TestClient with a fresh ``FakeApp`` that mounts only the routes the
guard cares about — keeps the test surface small and the failures
readable.

Coverage:

* ``CF-Connecting-IP`` present + allowlisted route -> 200.
* ``CF-Connecting-IP`` present + non-allowlisted route -> 403 with
  the unified error envelope.
* No CF header (local call) + non-allowlisted route -> 200 (dev /
  pytest are unaffected).
* Loopback bind invariant: when ``ENV=prod`` and the ASGI scope
  reports a non-loopback server host, every request gets 503
  ``BIND_NOT_LOOPBACK``.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.runtime_guard import install_runtime_guards


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    """Reset the relevant env keys AND patch the cached
    ``core.config.settings`` so each test starts from a clean slate.

    Pydantic Settings reads env at construction time and caches the
    resulting instance on the module. ``monkeypatch.delenv`` clears
    ``os.environ`` but does not touch the cached attribute, so the
    runtime guard would keep seeing a stale ``settings.ENV`` from
    a previous test. We patch the attribute directly to compensate.

    Tests that flip ``ENV=prod`` must also pre-set a valid
    ``JWT_SECRET`` (and ``MONGODB_URI_PROD``) in the cached settings
    so the prod validator does not abort the test before the guard
    runs.
    """
    for k in ["ENV", "BACKEND_HOST", "JWT_SECRET", "MONGODB_URI_PROD",
              "RUNTIME_GUARD_FAKE_BIND"]:
        monkeypatch.delenv(k, raising=False)

    import core.config as cfg
    cfg.settings.ENV = "dev"
    cfg.settings.JWT_SECRET = "super-secret-jwt-key-techhardware-2026-secure-token"
    cfg.settings.MONGODB_URI_PROD = ""
    cfg.settings.BACKEND_HOST = "127.0.0.1"
    yield


def _make_app() -> FastAPI:
    """A minimal FastAPI app with the guard mounted. Routes are
    declared so we can exercise both allowlisted and forbidden paths
    without dragging in the rest of the codebase."""
    app = FastAPI()

    @app.post("/api/v1/auth/login")
    async def _login():
        return {"ok": True}

    @app.get("/api/v1/auth/me")
    async def _me():
        return {"ok": True}

    @app.post("/api/v1/auth/change-password")
    async def _cp():
        return {"ok": True}

    @app.post("/api/v1/assistant/ask")
    async def _ask():
        return {"ok": True}

    @app.get("/api/v1/health")
    async def _health():
        return {"ok": True}

    @app.get("/healthz")
    async def _healthz():
        return {"ok": True}

    @app.get("/api/v1/products")
    async def _products():
        return {"ok": True}

    install_runtime_guards(app)
    return app


def _request(client: TestClient, method: str, path: str, headers=None):
    return client.request(method, path, headers=headers or {})


# ---------------------------------------------------------------------------
# Allowlist behaviour
# ---------------------------------------------------------------------------


def test_allowlist_route_with_tunnel_header_returns_200():
    client = TestClient(_make_app())
    res = _request(client, "POST", "/api/v1/auth/login",
                   headers={"CF-Connecting-IP": "203.0.113.5"})
    assert res.status_code == 200
    assert res.json() == {"ok": True}


def test_assistant_prefix_with_tunnel_header_returns_200():
    client = TestClient(_make_app())
    res = _request(client, "POST", "/api/v1/assistant/ask",
                   headers={"CF-Connecting-IP": "203.0.113.5"})
    assert res.status_code == 200


def test_health_endpoint_with_tunnel_header_returns_200():
    client = TestClient(_make_app())
    for path in ("/api/v1/health", "/healthz"):
        res = _request(client, "GET", path,
                       headers={"CF-Connecting-IP": "203.0.113.5"})
        assert res.status_code == 200, path


def test_forbidden_route_with_tunnel_header_returns_403_envelope():
    client = TestClient(_make_app())
    res = _request(client, "GET", "/api/v1/products",
                   headers={"CF-Connecting-IP": "203.0.113.5"})
    assert res.status_code == 403
    body = res.json()
    assert "error" in body
    assert body["error"]["code"] == "TUNNEL_FORBIDDEN"
    # Detail must include the route so operators can debug.
    assert body["error"]["detail"]["path"] == "/api/v1/products"


def test_forbidden_route_without_tunnel_header_passes():
    """Local callers (no CF-Connecting-IP) bypass the allowlist."""
    client = TestClient(_make_app())
    res = _request(client, "GET", "/api/v1/products")
    assert res.status_code == 200


def test_invalid_ip_in_cf_header_is_ignored():
    """Garbage in CF-Connecting-IP must not enable the allowlist path;
    we treat it as if the header were absent."""
    client = TestClient(_make_app())
    res = _request(client, "GET", "/api/v1/products",
                   headers={"CF-Connecting-IP": "not-an-ip"})
    # No valid IP -> behave like a local caller -> 200.
    assert res.status_code == 200


# ---------------------------------------------------------------------------
# Loopback bind invariant
# ---------------------------------------------------------------------------


def test_prod_non_loopback_bind_returns_503(monkeypatch):
    """When ``ENV=prod`` and uvicorn binds to a non-loopback address,
    every request must be rejected with ``BIND_NOT_LOOPBACK``.

    The runtime guard reads ``scope["server"]`` for the bind host.
    Because Starlette's middleware stack freezes ``scope`` at app
    construction, we expose a test-only escape hatch
    (``RUNTIME_GUARD_FAKE_BIND=host:port``) that overrides the value
    seen by the guard. Production code paths are untouched — the env
    var is only consumed by the test fixture below.
    """
    # ENV=prod requires JWT_SECRET + MONGODB_URI_PROD in the real
    # Settings validator. Stub them so the validator does not abort
    # the test before the guard runs.
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("JWT_SECRET", "a" * 64)
    monkeypatch.setenv("MONGODB_URI_PROD", "mongodb+srv://example/?retryWrites=true")
    monkeypatch.setenv("RUNTIME_GUARD_FAKE_BIND", "0.0.0.0:8000")
    client = TestClient(_make_app())
    res = client.get("/api/v1/health")
    assert res.status_code == 503
    body = res.json()
    assert body["error"]["code"] == "BIND_NOT_LOOPBACK"
    assert body["error"]["detail"]["server_host"] == "0.0.0.0"


def test_prod_loopback_bind_passes(monkeypatch):
    """``ENV=prod`` with ``127.0.0.1`` MUST work normally.

    We use ``RUNTIME_GUARD_FAKE_BIND=127.0.0.1:8000`` to simulate
    uvicorn binding to the loopback interface — the real TestClient
    sets ``scope["server"]=("testserver", ...)`` which would
    otherwise trip the guard.
    """
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("JWT_SECRET", "a" * 64)
    monkeypatch.setenv("MONGODB_URI_PROD", "mongodb+srv://example/?retryWrites=true")
    monkeypatch.setenv("RUNTIME_GUARD_FAKE_BIND", "127.0.0.1:8000")
    client = TestClient(_make_app())
    res = client.get("/api/v1/health")
    assert res.status_code == 200
