"""T4.1 — Tests for the ``messages`` repository.

Round-trips through MongoDB: insert one row, fetch by id, attach
feedback, ensure the update is durable. We deliberately exercise the
``MessagesRepository`` directly rather than going through HTTP because
the repository's contract (append-only except for ``feedback``) is the
riskier surface to break — the HTTP layer is covered by
``test_assistant_citations_endpoint`` and
``test_assistant_feedback_endpoint``.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest  # noqa: E402

from core.config import settings  # noqa: E402
from core.database import (  # noqa: E402
    connect_to_mongo,
    close_mongo_connection,
    get_database,
)
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402
from repositories.messages import MessagesRepository, messages_repo  # noqa: E402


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


@pytest.mark.asyncio
async def test_messages_repo_create_and_get(clean_messages):
    """Insert one assistant message; round-trip via get_by_id."""
    repo = MessagesRepository()
    created = await repo.create({
        "user_id": "u-1",
        "role": "assistant",
        "content": "Trả lời có căn cứ.",
        "citations": [
            {"source_type": "document", "source_id": "abc",
             "version_no": 3},
        ],
        "context_build_id": "ctx-xyz",
        "outcome": "OK",
        "mode": "FULL_CONTEXT",
        "snapshot_version": 3,
        "latency_ms": 1234,
        "feedback": None,
        "created_at": datetime.utcnow(),
    })
    assert created.get("id"), "create() must populate the id"

    fetched = await repo.get_by_id(created["id"])
    assert fetched is not None
    assert fetched["user_id"] == "u-1"
    assert fetched["role"] == "assistant"
    assert fetched["content"] == "Trả lời có căn cứ."
    assert fetched["citations"][0]["source_type"] == "document"
    assert fetched["outcome"] == "OK"
    assert fetched["feedback"] is None


@pytest.mark.asyncio
async def test_messages_repo_set_feedback_overwrites(clean_messages):
    """Feedback can be set; a second set_feedback overwrites the first."""
    created = await messages_repo.create({
        "user_id": "u-1",
        "role": "assistant",
        "content": "ok",
        "feedback": None,
    })
    msg_id = created["id"]

    await messages_repo.set_feedback(msg_id, rating="up", comment="hay")
    fetched = await messages_repo.get_by_id(msg_id)
    assert fetched["feedback"]["rating"] == "up"
    assert fetched["feedback"]["comment"] == "hay"
    assert fetched["feedback"]["at"] is not None

    # Toggle to down — previous entry must be overwritten, not stacked.
    await messages_repo.set_feedback(msg_id, rating="down", comment=None)
    fetched2 = await messages_repo.get_by_id(msg_id)
    assert fetched2["feedback"]["rating"] == "down"
    assert fetched2["feedback"]["comment"] is None


@pytest.mark.asyncio
async def test_messages_repo_invalid_id_returns_none(clean_messages):
    """set_feedback with a non-ObjectId string returns None, not raises."""
    out = await messages_repo.set_feedback("not-a-valid-id", rating="up", comment=None)
    assert out is None


@pytest.mark.asyncio
async def test_messages_repo_get_by_id_missing_returns_none(clean_messages):
    """get_by_id for a non-existent ObjectId returns None."""
    out = await messages_repo.get_by_id("507f1f77bcf86cd799439011")
    assert out is None
