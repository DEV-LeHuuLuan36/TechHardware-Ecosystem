"""T5.1 — HTTP tests for conversation history (UC-L01) and trace (UC-L02).

Tests cover:
  - UC-L01 list: SALES sees own messages only, SM/SA sees all
  - UC-L01 detail: SALES → 404 for others' messages (IDOR), SM/SA → 200
  - UC-L02 trace: SALES → 403, SM/SA → 200
  - IDOR: sales_a cannot list or view sales_b's messages
  - Auth: 401 when no token
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import httpx
import pytest
from bson import ObjectId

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
async def _cleanup():
    """Wipe test messages after each test."""
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    await db["messages"].delete_many({"_test_marker": {"$exists": True}})
    yield
    await db["messages"].delete_many({"_test_marker": {"$exists": True}})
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


# ---------------------------------------------------------------------------
# Auth: no token → 401/403
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_list_requires_auth(_cleanup):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        res = await client.get("/api/v1/conversations")
    assert res.status_code in (401, 403), res.text


@pytest.mark.asyncio
async def test_trace_requires_auth(_cleanup):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        res = await client.get("/api/v1/messages/507f1f77bcf86cd799439011/trace")
    assert res.status_code in (401, 403), res.text


# ---------------------------------------------------------------------------
# Seed data: two sales users' messages
# ---------------------------------------------------------------------------

@pytest.fixture
async def _seeded_messages(_cleanup):
    """Create assistant messages for two different sales users."""
    db = _cleanup
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db_conn = client[settings.MONGODB_DATABASE]

    # Resolve actual user _id strings from users collection so the
    # test filter ``user_id == user._id`` matches what the API will
    # compare against. This is the IDOR setup: sales_a and sales_b
    # have different ids.
    user_a = await db_conn["users"].find_one({"username": "sales_a"})
    user_b = await db_conn["users"].find_one({"username": "sales_b"})
    assert user_a is not None and user_b is not None, \
        "sales_a and sales_b users must be seeded by _seed_demo_users"
    uid_a = str(user_a["_id"])
    uid_b = str(user_b["_id"])

    now = datetime.utcnow()
    msg_a = ObjectId()   # sales_a's message
    msg_b = ObjectId()   # sales_b's message

    build_id_a = ObjectId()
    build_id_b = ObjectId()

    # Build rows
    await db_conn["context_builds"].insert_many([
        {
            "_id": build_id_a, "snapshot_version": 1, "mode": "FULL_CONTEXT",
            "token_budget": 13884, "tokens_used": 200,
            "segments": [], "build_latency_ms": 10,
            "query": "T51_TEST_A", "C": "[test]",
            "F_size": 0, "R_size": 0, "P_size": 50, "D_size": 150,
            "policy_snapshots": [],
            "created_at": now,
        },
        {
            "_id": build_id_b, "snapshot_version": 1, "mode": "FULL_CONTEXT",
            "token_budget": 13884, "tokens_used": 200,
            "segments": [], "build_latency_ms": 10,
            "query": "T51_TEST_B", "C": "[test]",
            "F_size": 0, "R_size": 0, "P_size": 50, "D_size": 150,
            "policy_snapshots": [],
            "created_at": now,
        },
    ])

    await db_conn["messages"].insert_many([
        {
            "_id": msg_a, "_test_marker": True,
            "user_id": uid_a, "username": "sales_a",
            "user_role": "SALES", "role": "assistant",
            "query": "Bao gia iPhone 18 Pro cho 30 cai",
            "content": "Chiết khấu sỉ 20-49 cái là 9%.",
            "citations": [],
            "context_build_id": str(build_id_a),
            "outcome": "OK", "mode": "FULL_CONTEXT",
            "snapshot_version": 1, "latency_ms": 200,
            "prompt_tokens": 500, "completion_tokens": 30,
            "feedback": None, "created_at": now,
        },
        {
            "_id": msg_b, "_test_marker": True,
            "user_id": uid_b, "username": "sales_b",
            "user_role": "SALES", "role": "assistant",
            "query": "Bao gia MacBook Air M3 cho 10 cai",
            "content": "MacBook Air M3 không có chiết khấu sỉ.",
            "citations": [],
            "context_build_id": str(build_id_b),
            "outcome": "OK", "mode": "FULL_CONTEXT",
            "snapshot_version": 1, "latency_ms": 150,
            "prompt_tokens": 400, "completion_tokens": 25,
            "feedback": None, "created_at": now,
        },
    ])

    client.close()
    return uid_a, uid_b, str(msg_a), str(msg_b)


# ---------------------------------------------------------------------------
# list — sales sees own, SM sees all
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sales_a_sees_own_messages_only(_seeded_messages):
    """sales_a sees only their own messages in the list, not sales_b."""
    _, _, msg_a, msg_b = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_a", "SalesA@2026")
        res = await client.get("/api/v1/conversations", headers=_auth_headers(token))

    assert res.status_code == 200, res.text
    body = res.json()
    item_ids = [item["message_id"] for item in body["items"]]
    assert msg_a in item_ids, f"sales_a must see own message {msg_a}"
    assert msg_b not in item_ids, \
        f"sales_a must NOT see sales_b's message {msg_b} (IDOR)"


@pytest.mark.asyncio
async def test_sales_b_sees_own_messages_only(_seeded_messages):
    """sales_b sees only their own messages, not sales_a."""
    _, _, msg_a, msg_b = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_b", "SalesB@2026")
        res = await client.get("/api/v1/conversations", headers=_auth_headers(token))

    assert res.status_code == 200, res.text
    body = res.json()
    item_ids = [item["message_id"] for item in body["items"]]
    assert msg_b in item_ids, f"sales_b must see own message {msg_b}"
    assert msg_a not in item_ids, \
        f"sales_b must NOT see sales_a's message {msg_a} (IDOR)"


@pytest.mark.asyncio
async def test_sales_manager_sees_all_messages(_seeded_messages):
    """SALES_MANAGER sees messages from all users."""
    _, _, msg_a, msg_b = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_manager", "SalesMgr@2026")
        res = await client.get("/api/v1/conversations", headers=_auth_headers(token))

    assert res.status_code == 200, res.text
    body = res.json()
    item_ids = [item["message_id"] for item in body["items"]]
    assert msg_a in item_ids, f"SM must see sales_a message {msg_a}"
    assert msg_b in item_ids, f"SM must see sales_b message {msg_b}"


# ---------------------------------------------------------------------------
# detail — IDOR protection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sales_a_cannot_view_sales_b_message(_seeded_messages):
    """sales_a → 404 when accessing sales_b's message (IDOR protection)."""
    _, _, _, msg_b = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_a", "SalesA@2026")
        res = await client.get(f"/api/v1/history/{msg_b}", headers=_auth_headers(token))

    assert res.status_code == 404, \
        f"sales_a accessing sales_b's message must be 404, got {res.status_code}"


@pytest.mark.asyncio
async def test_sales_a_can_view_own_message(_seeded_messages):
    """sales_a → 200 when accessing their own message."""
    _, _, msg_a, _ = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_a", "SalesA@2026")
        res = await client.get(f"/api/v1/history/{msg_a}", headers=_auth_headers(token))
    assert res.status_code == 200, \
        f"sales_a accessing own message must be 200, got {res.status_code}"


@pytest.mark.asyncio
async def test_sales_manager_can_view_any_message(_seeded_messages):
    """SALES_MANAGER → 200 for any user's message."""
    _, _, msg_a, msg_b = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_manager", "SalesMgr@2026")
        for mid in [msg_a, msg_b]:
            res = await client.get(f"/api/v1/history/{mid}", headers=_auth_headers(token))
            assert res.status_code == 200, \
                f"SM must be able to view any message {mid}: {res.status_code}"


# ---------------------------------------------------------------------------
# trace — only SM/SA, not SALES
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sales_cannot_call_trace(_seeded_messages):
    """SALES → 403 on GET /messages/{id}/trace (UC-L02 requires SM/SA)."""
    _, _, msg_a, _ = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_a", "SalesA@2026")
        res = await client.get(f"/api/v1/messages/{msg_a}/trace", headers=_auth_headers(token))

    assert res.status_code == 403, \
        f"SALES calling trace must be 403, got {res.status_code}"
    # Assert on the machine-readable code + structured detail, NOT on the
    # localized ``error.message`` (Vietnamese text — checked separately
    # by ``test_t53_error_format::test_403_forbidden_envelope``). This
    # test guards the routing/role-check layer; the message wording is
    # not its contract.
    err = res.json().get("error", {})
    assert err.get("code") == "INSUFFICIENT_ROLE", (
        f"403 must carry code=INSUFFICIENT_ROLE, got {res.json()}"
    )
    detail = err.get("detail") or {}
    assert "SALES_MANAGER" in detail.get("required_roles", []), (
        f"detail.required_roles must include SALES_MANAGER, got {detail}"
    )
    assert detail.get("current_role") == "SALES", (
        f"detail.current_role must be SALES, got {detail}"
    )


@pytest.mark.asyncio
async def test_sales_manager_can_call_trace(_seeded_messages):
    """SALES_MANAGER → 200 on GET /messages/{id}/trace."""
    _, _, msg_a, _ = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_manager", "SalesMgr@2026")
        res = await client.get(f"/api/v1/messages/{msg_a}/trace", headers=_auth_headers(token))

    assert res.status_code == 200, f"SM must be able to trace: {res.status_code} {res.text}"
    body = res.json()
    assert body["message_id"] == msg_a
    assert "snapshot_version" in body
    assert "context_build_id" in body


@pytest.mark.asyncio
async def test_system_admin_can_call_trace(_seeded_messages):
    """SYSTEM_ADMIN → 200 on GET /messages/{id}/trace."""
    _, _, _, msg_b = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sysadmin", "SysAdm@2026")
        res = await client.get(f"/api/v1/messages/{msg_b}/trace", headers=_auth_headers(token))

    assert res.status_code == 200, f"SA must be able to trace: {res.status_code} {res.text}"
    body = res.json()
    assert body["message_id"] == msg_b


@pytest.mark.asyncio
async def test_trace_returns_policy_snapshots(_seeded_messages):
    """Trace response includes policy_snapshots (BR-10 contract)."""
    _, _, msg_a, _ = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_manager", "SalesMgr@2026")
        res = await client.get(f"/api/v1/messages/{msg_a}/trace", headers=_auth_headers(token))

    assert res.status_code == 200, res.text
    body = res.json()
    assert "included_policy_versions" in body, "trace must include policy snapshots"
    assert isinstance(body["included_policy_versions"], list), \
        "included_policy_versions must be a list"


@pytest.mark.asyncio
async def test_trace_404_for_unknown_message(_seeded_messages):
    """Unknown message_id → 404 on trace."""
    _ = _seeded_messages
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as client:
        token = await _login(client, "sales_manager", "SalesMgr@2026")
        res = await client.get(
            "/api/v1/messages/507f1f77bcf86cd799439011/trace",
            headers=_auth_headers(token),
        )
    assert res.status_code == 404, res.text
