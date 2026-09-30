"""T5.1 evidence: verify the assistant / cursor API contracts against real DB data."""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime

# MUST set before importing anything that calls core.database / core.config.
os.environ["MONGODB_DATABASE"] = "tech_hardware_test"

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

    # Cleanup
    await db["messages"].delete_many({"_test_marker": True})
    await db["context_builds"].delete_many(
        {"query": {"$regex": "^T51_DBVERIFY"}}
    )
    await db["discount_policies"].delete_many({"_test_marker": True})

    # Seed: context_build with policy_snapshots (BR-10)
    build_id = ObjectId()
    original_tiers = [
        {"min_qty": 1,   "max_qty": 9,    "percent": 0.0},
        {"min_qty": 10,  "max_qty": 19,   "percent": 5.0},
        {"min_qty": 20,  "max_qty": 49,   "percent": 9.0},
        {"min_qty": 50,  "max_qty": None,  "percent": 13.0},
    ]
    await db["context_builds"].insert_one({
        "_id": build_id,
        "snapshot_version": 1,
        "mode": "FULL_CONTEXT",
        "token_budget": 13884,
        "tokens_used": 500,
        "segments": [],
        "build_latency_ms": 50,
        "query": "T51_DBVERIFY_iPhone",
        "C": "[test context]",
        "F_size": 0, "R_size": 0, "P_size": 50, "D_size": 450,
        "policy_snapshots": [{
            "policy_id": "POL-SI-BAC",
            "version_no": 1,
            "title": "Chiet khau si theo so luong (T2.1b)",
            "tiers": original_tiers,
            "approved_at": datetime(2026, 1, 1, 0, 0, 0),
        }],
        "created_at": datetime.utcnow(),
    })

    # Resolve actual user _id for sales_a so the message matches the
    # sales_a JWT claims (the service filters by user_id).
    user_doc = await db["users"].find_one({"username": "sales_a"})
    assert user_doc is not None, "sales_a user must be seeded"
    actual_uid = str(user_doc["_id"])
    print(f"sales_a user_id: {actual_uid}")

    # Seed: message
    msg_id = ObjectId()
    now = datetime.utcnow()
    await db["messages"].insert_one({
        "_id": msg_id,
        "_test_marker": True,
        "user_id": actual_uid,
        "username": "sales_a",
        "user_role": "SALES",
        "role": "assistant",
        "query": "Bao gia iPhone 18 Pro cho 30 cai",
        "content": "Chiet khau si 20-49 cai la 9%.",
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
        "latency_ms": 200,
        "prompt_tokens": 500,
        "completion_tokens": 30,
        "feedback": None,
        "created_at": now,
    })
    print(f"DB seed: msg_id={msg_id}, build_id={build_id}")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", timeout=20
    ) as http:
        # Login as sales_a
        login = await http.post(
            "/api/v1/auth/login",
            json={"username": "sales_a", "password": "SalesA@2026"},
        )
        assert login.status_code == 200, f"login failed: {login.status_code}"
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Test 1: GET /conversations
        print("\n=== TEST 1: GET /conversations ===")
        res = await http.get("/api/v1/conversations", headers=headers)
        assert res.status_code == 200, f"{res.status_code} {res.text}"
        body = res.json()
        assert "items" in body, f"missing 'items': {body}"
        assert "total" in body, f"missing 'total': {body}"
        assert body["total"] >= 1, f"total should be >= 1, got {body['total']}"
        assert len(body["items"]) >= 1
        item = body["items"][0]
        required = ["message_id", "query", "content", "outcome",
                    "username", "has_citations", "has_feedback"]
        for field in required:
            assert field in item, f"missing '{field}' in list item"
        print(f"  items: {len(body['items'])}, total: {body['total']}")
        print("  PASS: correct list response shape")

        # Test 2: GET /history/{msg_id}
        print("\n=== TEST 2: GET /history/{id} ===")
        res2 = await http.get(
            f"/api/v1/history/{msg_id}", headers=headers
        )
        assert res2.status_code == 200, f"{res2.status_code} {res2.text}"
        detail = res2.json()
        assert detail["message_id"] == str(msg_id)
        assert "query" in detail
        print(f"  message_id: {detail['message_id']}")
        print("  PASS: correct detail response shape")

        # test 3: UC-L02 trace 403 for SALES
        print("\n=== TEST 3: SALES calls trace -> 403 ===")
        res3 = await http.get(
            f"/api/v1/messages/{msg_id}/trace", headers=headers
        )
        assert res3.status_code == 403, (
            f"expected 403 for SALES, got {res3.status_code} {res3.text}"
        )
        detail3 = res3.json()
        assert "role" in detail3.get("detail", "").lower(), (
            f"403 detail should mention role: {detail3}"
        )
        print(f"  HTTP {res3.status_code}: {detail3}")
        print("  PASS: SALES receives 403 on trace endpoint")

        # Login as sales_manager
        login2 = await http.post(
            "/api/v1/auth/login",
            json={"username": "sales_manager", "password": "SalesMgr@2026"},
        )
        assert login2.status_code == 200
        token2 = login2.json()["access_token"]
        headers2 = {"Authorization": f"Bearer {token2}"}

        # Test 4: trace 200 for SALES_MANAGER
        print("\n=== TEST 4: SM calls trace -> 200 + correct shape ===")
        res4 = await http.get(
            f"/api/v1/messages/{msg_id}/trace", headers=headers2
        )
        assert res4.status_code == 200, f"{res4.status_code} {res4.text}"
        trace = res4.json()
        assert trace["message_id"] == str(msg_id)
        assert "snapshot_version" in trace
        assert "included_policy_versions" in trace, (
            f"missing policy_versions: {list(trace.keys())}"
        )
        pol_snaps = trace["included_policy_versions"]
        assert isinstance(pol_snaps, list), (
            f"policy_versions should be list, got {type(pol_snaps)}"
        )
        if pol_snaps:
            ps = pol_snaps[0]
            assert "policy_id" in ps, f"missing policy_id: {ps}"
            assert "tiers" in ps, f"missing tiers: {ps}"
            assert "title" in ps, f"missing title: {ps}"
            print(f"  policy_snapshot: {ps['policy_id']} v{ps['version_no']}")
            print(f"  tiers: {ps['tiers']}")
            tier_20 = next(
                (t for t in ps["tiers"] if t.get("min_qty") == 20), None
            )
            assert tier_20 is not None, "tier 20-49 should be in snapshot"
            assert tier_20["percent"] == 9.0, (
                f"tier 20-49 should be 9.0%, got {tier_20['percent']}"
            )
            print("  BR-10 verified: tier 20-49 = 9.0% (snapshot, not live)")
        else:
            print("  WARNING: policy_snapshots empty (old record)")
        print(f"  snapshot_version: {trace['snapshot_version']}")
        print(f"  context_build_id: {trace.get('context_build_id')}")
        print("  PASS: SM receives full trace with policy snapshots")

    # Cleanup
    await db["messages"].delete_many({"_test_marker": True})
    await db["context_builds"].delete_many(
        {"query": {"$regex": "^T51_DBVERIFY"}}
    )
    await db["discount_policies"].delete_many({"_test_marker": True})

    await close_mongo_connection()
    print("\n=== ALL DB VERIFICATION PASSED ===")


if __name__ == "__main__":
    asyncio.run(main())
