"""T4.1 BR-10 evidence collector.

Runs the BR-10 scenario end-to-end through the FastAPI ASGI app and
prints the HTTP response bodies required by the acceptance check.
Does NOT call the LLM.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import httpx
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.main import app
from core.config import settings
from core.database import close_mongo_connection, connect_to_mongo


async def main():
    await connect_to_mongo()
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]

    # --- Cleanup previous test data ---
    await db["messages"].delete_many({"_test_marker": True})
    await db["context_builds"].delete_many({"query": {"$regex": "^T41_BR10_DEMO"}})
    await db["discount_policies"].delete_many({"_test_marker": True})

    # --- Step 1: Build a context_build row with snapshot = 9% ---
    build_id = ObjectId()
    original_tiers = [
        {"min_qty": 1,   "max_qty": 9,    "percent": 0.0},
        {"min_qty": 10,  "max_qty": 19,   "percent": 5.0},
        {"min_qty": 20,  "max_qty": 49,   "percent": 9.0},
        {"min_qty": 50,  "max_qty": None, "percent": 13.0},
    ]
    await db["context_builds"].insert_one({
        "_id": build_id,
        "snapshot_version": 1,
        "mode": "FULL_CONTEXT",
        "token_budget": 13884,
        "tokens_used": 500,
        "segments": [],
        "build_latency_ms": 50,
        "query": "T41_BR10_DEMO",
        "C": "[test context]",
        "F_size": 0, "R_size": 0, "P_size": 50, "D_size": 450,
        "policy_snapshots": [{
            "policy_id": "POL-SI-BAC",
            "version_no": 1,
            "title": "Chiết khấu sỉ theo số lượng (T2.1b)",
            "tiers": original_tiers,
            "approved_at": datetime(2026, 1, 1, 0, 0, 0),
        }],
        "created_at": datetime.utcnow(),
    })

    # --- Step 2: Insert message referencing the build ---
    msg_id = ObjectId()
    await db["messages"].insert_one({
        "_id": msg_id,
        "_test_marker": True,
        "user_id": "test-br10",
        "username": "sales",
        "user_role": "SALES",
        "role": "assistant",
        "content": "Chiết khấu sỉ 20-49 cái là 9%.",
        "citations": [{
            "source_type": "policy",
            "source_id": "POL-SI-BAC",
            "version_no": 1,
            "snippet_ref": None,
            "excerpt": None,
        }],
        "context_build_id": str(build_id),
        "outcome": "OK",
        "mode": "FULL_CONTEXT",
        "snapshot_version": 1,
        "latency_ms": 100,
        "feedback": None,
        "created_at": datetime.utcnow(),
    })
    print(f"seeded: msg_id={msg_id}, build_id={build_id}")

    # --- Step 3: HTTP GET /citations (snapshot is 9%) ---
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as http:
        login = await http.post("/api/v1/auth/login",
                                json={"username": "sales", "password": "Sales@2026"})
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        print("\n=== STEP 1: GET /citations BEFORE policy update ===")
        res = await http.get(
            f"/api/v1/assistant/messages/{msg_id}/citations", headers=headers
        )
        print(f"HTTP {res.status_code}")
        print(res.json())

    # --- Step 4: Change live policy to 10% (simulating Sales Manager
    # approving a new tier after the message was created) ---
    updated = await db["discount_policies"].update_one(
        {"_id": "POL-SI-BAC"},
        {"$set": {
            "_test_marker": True,
            "tiers": [
                {"min_qty": 1,   "max_qty": 9,    "percent": 0.0},
                {"min_qty": 10,  "max_qty": 19,   "percent": 5.0},
                {"min_qty": 20,  "max_qty": 49,   "percent": 10.0},   # ← 10% LIVE
                {"min_qty": 50,  "max_qty": None, "percent": 13.0},
            ],
        }},
    )
    assert updated.modified_count == 1
    print("\n=== STEP 2: Live policy now 10%. Re-fetch citations. ===")
    print("discount_policies.POL-SI-BAC.tiers[2] now 10.0%")

    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as http:
        login = await http.post("/api/v1/auth/login",
                                json={"username": "sales", "password": "Sales@2026"})
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        print("\n=== STEP 3: GET /citations AFTER policy update ===")
        res = await http.get(
            f"/api/v1/assistant/messages/{msg_id}/citations", headers=headers
        )
        print(f"HTTP {res.status_code}")
        print(res.json())

    # --- Cleanup ---
    await db["messages"].delete_many({"_test_marker": True})
    await db["context_builds"].delete_many({"query": {"$regex": "^T41_BR10_DEMO"}})
    await db["discount_policies"].delete_many({"_test_marker": True})

    await close_mongo_connection()


if __name__ == "__main__":
    asyncio.run(main())
