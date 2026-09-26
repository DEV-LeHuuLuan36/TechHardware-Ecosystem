"""T4.1 — HTTP tests for ``GET /api/v1/assistant/messages/{id}/citations``.

Validates the CitationPanel backend contract:

    * 401 / 403 when no Bearer token is provided.
    * 404 when ``message_id`` does not exist.
    * 200 returns ``message_id`` + ``citations[]`` enriched with
      ``title``, ``approved_at`` and ``source_label``.

The ``snapshot_ready`` fixture is reused from the existing assistant
test suite — but since the endpoint only reads from ``messages`` we
do NOT require a snapshot; we just need a valid sales user.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest  # noqa: E402
import httpx  # noqa: E402

from app.main import app  # noqa: E402
from core.config import settings  # noqa: E402
from core.database import (  # noqa: E402
    connect_to_mongo,
    close_mongo_connection,
)
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from repositories.messages import messages_repo  # noqa: E402


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest.fixture
async def clean_messages():
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    await db["messages"].delete_many({})
    yield
    await db["messages"].delete_many({})
    client.close()


async def _login(client: httpx.AsyncClient, username: str, password: str) -> str:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_get_citations_requires_auth(clean_messages):
    """No bearer → 401/403."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        res = await client.get("/api/v1/assistant/messages/abc/citations")
    assert res.status_code in (401, 403), res.text


@pytest.mark.asyncio
async def test_get_citations_404_when_missing(clean_messages):
    """Valid auth + unknown message_id → 404."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales", "Sales@2026")
        res = await client.get(
            "/api/v1/assistant/messages/507f1f77bcf86cd799439011/citations",
            headers=_auth_headers(token),
        )
    assert res.status_code == 404, res.text
    assert res.json()["error"]["message"] == "message_not_found"


@pytest.mark.asyncio
async def test_get_citations_returns_enriched_rows(clean_messages):
    """Happy path — message with citations returns enriched list."""
    created = await messages_repo.create({
        "user_id": "u-1",
        "role": "assistant",
        "content": "Trả lời.",
        "citations": [
            {"source_type": "product", "source_id": "507f1f77bcf86cd799439099",
             "version_no": 1},
            {"source_type": "document", "source_id": "507f1f77bcf86cd799439098",
             "version_no": 3},
        ],
        "context_build_id": "ctx-1",
        "outcome": "OK",
        "mode": "FULL_CONTEXT",
        "snapshot_version": 3,
        "latency_ms": 100,
        "feedback": None,
        "created_at": datetime.utcnow(),
    })
    msg_id = created["id"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales", "Sales@2026")
        res = await client.get(
            f"/api/v1/assistant/messages/{msg_id}/citations",
            headers=_auth_headers(token),
        )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["message_id"] == msg_id
    assert isinstance(body["citations"], list)
    assert len(body["citations"]) == 2

    by_type = {c["source_type"]: c for c in body["citations"]}
    assert "product" in by_type
    assert "document" in by_type
    # Each row carries the contract-friendly fields
    for c in body["citations"]:
        assert "source_id" in c
        assert "version_no" in c
        assert "title" in c
        assert "source_label" in c
        # source_label format: "<title or id> · v<n>"
        assert f" · v{c['version_no']}" in c["source_label"]


@pytest.mark.asyncio
async def test_get_citations_handles_invalid_message_id(clean_messages):
    """A non-ObjectId message_id yields 404 (no crash)."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales", "Sales@2026")
        res = await client.get(
            "/api/v1/assistant/messages/not-an-objectid/citations",
            headers=_auth_headers(token),
        )
    # Either 404 (preferred) or 400 — but never 500.
    assert res.status_code in (400, 404), res.text
