"""T5.4 — client_ip helper.

We exercise the helper through ``TestClient`` so the header parsing
reflects how Starlette actually surfaces ``CF-Connecting-IP`` to the
request object. The IPv6 case is asserted explicitly: the validator
must accept the canonical form Cloudflare uses.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from core.client_ip import real_client_ip


@pytest.fixture
def app() -> FastAPI:
    a = FastAPI()

    @a.get("/who")
    async def _who(request: Request):
        return {"ip": real_client_ip(request)}

    return a


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


def test_cf_connecting_ip_ipv4_wins(client):
    res = client.get("/who", headers={"CF-Connecting-IP": "203.0.113.5"})
    assert res.json() == {"ip": "203.0.113.5"}


def test_cf_connecting_ip_ipv6_wins(client):
    """IPv6 must be accepted by the parser."""
    res = client.get("/who", headers={"CF-Connecting-IP": "2001:db8::1"})
    assert res.json() == {"ip": "2001:db8::1"}


def test_cf_connecting_ip_with_surrounding_whitespace(client):
    """Cloudflare never sends whitespace, but be defensive."""
    res = client.get("/who", headers={"CF-Connecting-IP": "  203.0.113.5  "})
    assert res.json() == {"ip": "203.0.113.5"}


def test_cf_connecting_ip_invalid_falls_back_to_client_host(client):
    """Garbage header must not poison the helper — fall back to
    whatever ``request.client.host`` reports. (Inside TestClient the
    host string is the literal ``"testclient"``; in production it is
    always ``"127.0.0.1"`` because we bind to loopback — the
    middleware enforces that invariant, see
    ``tests/test_t54_tunnel_allowlist.py::test_prod_loopback_bind_passes``.)
    """
    res = client.get("/who", headers={"CF-Connecting-IP": "not-an-ip"})
    assert res.json()["ip"] == "testclient"


def test_cf_connecting_ip_empty_falls_back(client):
    res = client.get("/who", headers={"CF-Connecting-IP": ""})
    assert res.json()["ip"] == "testclient"


def test_xff_used_when_cf_header_absent(client):
    """``X-Forwarded-For`` first hop is used when no CF header."""
    res = client.get("/who", headers={"X-Forwarded-For": "198.51.100.7, 10.0.0.1"})
    assert res.json() == {"ip": "198.51.100.7"}


def test_cf_header_beats_xff(client):
    """CF-Connecting-IP always wins — it is set by Cloudflare at the
    edge so spoofing from inside the tunnel is impossible."""
    res = client.get(
        "/who",
        headers={
            "CF-Connecting-IP": "203.0.113.5",
            "X-Forwarded-For": "198.51.100.7",
        },
    )
    assert res.json() == {"ip": "203.0.113.5"}


def test_local_only_returns_testclient_loopback(client):
    res = client.get("/who")
    # TestClient uses ``"testclient"`` as the synthetic client host.
    assert res.json() == {"ip": "testclient"}
