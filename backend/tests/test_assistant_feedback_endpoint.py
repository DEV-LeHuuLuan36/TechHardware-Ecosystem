"""T4.1 — HTTP tests for ``POST /api/v1/assistant/messages/{id}/feedback``.

Validates UC-I06:

    * 401 / 403 when no Bearer token is provided.
    * 404 when ``message_id`` does not exist.
    * 200 with ``{ok: true, message_id: ...}`` on success.
    * Persisted feedback is retrievable from MongoDB.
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
async def test_feedback_requires_auth(clean_messages):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        res = await client.post(
            "/api/v1/assistant/messages/abc/feedback",
            json={"rating": "up"},
        )
    assert res.status_code in (401, 403), res.text


@pytest.mark.asyncio
async def test_feedback_404_when_missing(clean_messages):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales", "Sales@2026")
        res = await client.post(
            "/api/v1/assistant/messages/507f1f77bcf86cd799439011/feedback",
            headers=_auth_headers(token),
            json={"rating": "up"},
        )
    assert res.status_code == 404, res.text


@pytest.mark.asyncio
async def test_feedback_persists_up(clean_messages):
    """Thumbs-up: persisted in messages.feedback and queryable."""
    created = await messages_repo.create({
        "user_id": "u-1",
        "role": "assistant",
        "content": "ok",
        "feedback": None,
    })
    msg_id = created["id"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales", "Sales@2026")
        res = await client.post(
            f"/api/v1/assistant/messages/{msg_id}/feedback",
            headers=_auth_headers(token),
            json={"rating": "up", "comment": "rất hữu ích"},
        )

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["message_id"] == msg_id

    fetched = await messages_repo.get_by_id(msg_id)
    assert fetched["feedback"] is not None
    assert fetched["feedback"]["rating"] == "up"
    assert fetched["feedback"]["comment"] == "rất hữu ích"
    assert fetched["feedback"]["at"] is not None


@pytest.mark.asyncio
async def test_feedback_persists_down(clean_messages):
    """Thumbs-down: also accepted."""
    created = await messages_repo.create({
        "user_id": "u-1",
        "role": "assistant",
        "content": "ok",
        "feedback": None,
    })
    msg_id = created["id"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales", "Sales@2026")
        res = await client.post(
            f"/api/v1/assistant/messages/{msg_id}/feedback",
            headers=_auth_headers(token),
            json={"rating": "down"},
        )
    assert res.status_code == 200, res.text

    fetched = await messages_repo.get_by_id(msg_id)
    assert fetched["feedback"]["rating"] == "down"


@pytest.mark.asyncio
async def test_feedback_invalid_rating_rejected(clean_messages):
    """A non-up/down rating is rejected by Pydantic with 422."""
    created = await messages_repo.create({
        "user_id": "u-1",
        "role": "assistant",
        "content": "ok",
        "feedback": None,
    })
    msg_id = created["id"]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales", "Sales@2026")
        res = await client.post(
            f"/api/v1/assistant/messages/{msg_id}/feedback",
            headers=_auth_headers(token),
            json={"rating": "maybe"},
        )
    assert res.status_code == 422, res.text
