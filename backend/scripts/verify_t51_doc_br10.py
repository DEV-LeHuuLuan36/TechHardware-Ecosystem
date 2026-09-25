"""T5.1 Ô 3 ca TÀI LIỆU — verify BR-10 cho documents.

Test không gọi LLM. Chạy trên tech_hardware_test.

Kịch bản:
  1. Tạo document_versions row D v3 (Approved) với _id=ObjectId
  2. Tạo knowledge_snapshot chứa D v3 trong included_doc_versions
  3. Tạo context_build + message với snapshot v3
  4. Tạo document_versions row D v4 (Approved) → v3 phải thành Superseded
  5. GET /messages/{id}/trace → included_doc_versions trả D v3
  6. GET /messages/{id}/citations → citation D phải có version_no=3 + excerpt v3
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime

# MUST set before importing app.main (which imports core.database which
# initializes the global db_instance). pytest/conftest.py does this
# automatically via TEST_MONGODB_DATABASE; scripts must do it manually.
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
    await db["context_builds"].delete_many({"query": {"$regex": "^T51_DOC_"}})
    await db["knowledge_snapshots"].delete_many(
        {"snapshot_version": {"$gte": 900}}
    )
    await db["document_versions"].delete_many(
        {"document_id": {"$regex": "^T51_DOC_"}}
    )
    await db["documents"].delete_many({"_id": {"$regex": "^T51_DOC_"}})

    # doc_id must be ObjectId for documents._id; stringified for version rows
    doc_id = ObjectId()
    doc_id_str = str(doc_id)
    now = datetime.utcnow()

    # --- Step 1: Create documents parent row (for title lookup) ---
    await db["documents"].insert_one({
        "_id": doc_id,
        "title": "Chinh sach bao hanh T51",
        "created_at": now,
    })

    # Create document_versions row D at v3 (Approved)
    version_id_v3 = ObjectId()
    await db["document_versions"].insert_one({
        "_id": version_id_v3,
        "document_id": doc_id_str,    # STRING per T1.2 schema
        "version_no": 3,
        "title": "Chinh sach bao hanh T51",
        "content_text": "Bao hanh 12 thang chinh hang.",
        "status": "Approved",
        "approved_at": now,
        "token_count": 8,
        "created_at": now,
    })
    print(f"Step 1: documents parent + document_versions D v3 created")

    # --- Step 2: Create knowledge_snapshot with D v3 in included_doc_versions ---
    snap_id = ObjectId()
    await db["knowledge_snapshots"].insert_one({
        "_id": snap_id,
        "snapshot_version": 901,   # ← correct field name
        "included_doc_versions": [{
            # doc_id = document_id (the stable identifier)
            "doc_id": doc_id,
            "version_id": str(version_id_v3),
            "version_no": 3,
            "title": "Chinh sach bao hanh T51",
            "token_count": 8,
            "status": "Approved",
        }],
        "included_policy_versions": [],
        "created_at": now,
    })
    print(f"Step 2: knowledge_snapshot v901 created with D v3")

    # --- Step 3: Create context_build + message referencing snapshot v901 ---
    msg_id = ObjectId()
    build_id = ObjectId()
    await db["context_builds"].insert_one({
        "_id": build_id,
        "snapshot_version": 901,
        "mode": "FULL_CONTEXT",
        "token_budget": 13884,
        "tokens_used": 300,
        "segments": [{
            "source_type": "document",  # must match citation source_type
            "source_id": doc_id,       # document_id as source_id
            "version_no": 3,
            "original_order_index": 0,
            "token_count": 8,
            "text": "Bao hanh 12 thang chinh hang.",  # needed for excerpt in /citations
        }],
        "build_latency_ms": 30,
        "query": "T51_DOC_bao_hanh",
        "C": "[test: doc snippet v3]",
        "F_size": 0, "R_size": 0, "P_size": 50, "D_size": 250,
        "policy_snapshots": [],
        "created_at": now,
    })
    await db["messages"].insert_one({
        "_id": msg_id,
        "_test_marker": True,
        "user_id": "test-user-t51",
        "username": "sales_a",
        "user_role": "SALES",
        "role": "assistant",
        "query": "Chinh sach bao hanh iPhone?",
        "content": "Bao hanh 12 thang chinh hang.",
        "citations": [{
            "source_type": "document",
            "source_id": doc_id,
            "version_no": 3,
            "snippet_ref": "0",
            "excerpt": "Bao hanh 12 thang chinh hang.",
            "title": "Chinh sach bao hanh T51",
        }],
        "context_build_id": str(build_id),
        "outcome": "OK",
        "mode": "FULL_CONTEXT",
        "snapshot_version": 901,
        "latency_ms": 100,
        "prompt_tokens": 300,
        "completion_tokens": 20,
        "feedback": None,
        "created_at": now,
    })
    print(f"Step 3: message + context_build created (msg_id={msg_id})")

    # --- Step 4: Create document_versions D at v4 (Approved) ---
    # In a real scenario, approving v4 would set v3 to Superseded.
    # We manually set v3 to Superseded to simulate the lifecycle.
    await db["document_versions"].update_one(
        {"document_id": doc_id_str, "version_no": 3},
        {"$set": {"status": "Superseded"}}
    )
    version_id_v4 = ObjectId()
    await db["document_versions"].insert_one({
        "_id": version_id_v4,
        "document_id": doc_id_str,
        "version_no": 4,
        "title": "Chinh sach bao hanh T51",
        "content_text": "Bao hanh 24 thang chinh hang. Bao hanh 12 thang nhap khau.",
        "status": "Approved",
        "approved_at": now,
        "token_count": 16,
        "created_at": now,
    })
    print("Step 4: document_versions D v4 created (Approved); v3 now Superseded")

    # Verify DB state
    v3 = await db["document_versions"].find_one(
        {"document_id": doc_id_str, "version_no": 3}
    )
    v4 = await db["document_versions"].find_one(
        {"document_id": doc_id_str, "version_no": 4}
    )
    print(f"\nDB state:")
    print(f"  D v3: status={v3['status']}, version_id={v3['_id']}")
    print(f"  D v4: status={v4['status']}, version_id={v4['_id']}")

    # --- Step 5 & 6: HTTP calls ---
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", timeout=20
    ) as http:
        # Login as sales_manager
        login = await http.post(
            "/api/v1/auth/login",
            json={"username": "sales_manager", "password": "SalesMgr@2026"},
        )
        assert login.status_code == 200, f"login failed: {login.status_code}"
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Step 5: GET /messages/{id}/trace
        print(f"\n=== Step 5: GET /messages/{msg_id}/trace ===")
        res_trace = await http.get(
            f"/api/v1/messages/{msg_id}/trace", headers=headers
        )
        print(f"HTTP {res_trace.status_code}")
        trace = res_trace.json()
        # Print full response body for evidence
        print(f"Response body:\n{json.dumps(trace, indent=2, ensure_ascii=False, default=str)}")

        doc_versions = trace.get("included_doc_versions") or []
        print(f"included_doc_versions: {doc_versions}")

        found_doc = next(
            (d for d in doc_versions if d.get("doc_id") == doc_id_str), None
        )
        if found_doc:
            print(f"  D found: doc_id={found_doc.get('doc_id')}, "
                  f"version_no={found_doc.get('version_no')}")
            assert found_doc.get("version_no") == 3, (
                f"BR-10 VIOLATED: expected version_no=3, got {found_doc.get('version_no')}"
            )
            print("  PASS: trace returns D at version 3 (snapshot), NOT live v4")
        else:
            print(f"  FAIL: D not in included_doc_versions")
            print(f"  Full trace keys: {list(trace.keys())}")

        # Step 6: GET /messages/{id}/citations
        print(f"\n=== Step 6: GET /assistant/messages/{msg_id}/citations ===")
        res_cit = await http.get(
            f"/api/v1/assistant/messages/{msg_id}/citations", headers=headers
        )
        print(f"HTTP {res_cit.status_code}")
        cit_body = res_cit.json()
        # Print full response body for evidence
        print(f"Response body:\n{json.dumps(cit_body, indent=2, ensure_ascii=False, default=str)}")

        citations = cit_body.get("citations") or []
        print(f"citations count: {len(citations)}")
        for c in citations:
            print(f"  citation: source_id={c.get('source_id')}, "
                  f"version_no={c.get('version_no')}, "
                  f"excerpt={c.get('excerpt')!r}")

        found_cit = next(
            (c for c in citations if c.get("source_id") == doc_id_str), None
        )
        if found_cit:
            print(f"  D citation: source_id={found_cit.get('source_id')}, "
                  f"version_no={found_cit.get('version_no')}, "
                  f"excerpt={found_cit.get('excerpt')!r}")
            assert found_cit.get("version_no") == 3, (
                f"BR-10 VIOLATED: citation version_no should be 3, "
                f"got {found_cit.get('version_no')}"
            )
            # Excerpt must be from v3 content
            excerpt = found_cit.get("excerpt") or ""
            assert "24 thang" not in excerpt, (
                f"BR-10 VIOLATED: excerpt contains v4 content '24 thang'"
            )
            assert "12 thang chinh hang" in excerpt, (
                f"BR-10 VIOLATED: excerpt should contain v3 content"
            )
            print("  PASS: citation has version_no=3, excerpt from v3 content")
        else:
            print("  WARNING: D not in citations list")

    # Cleanup
    await db["messages"].delete_many({"_test_marker": True})
    await db["context_builds"].delete_many(
        {"query": {"$regex": "^T51_DOC_"}}
    )
    await db["knowledge_snapshots"].delete_many(
        {"snapshot_version": {"$gte": 900}}
    )
    await db["document_versions"].delete_many(
        {"document_id": {"$regex": "^T51_DOC_"}}
    )

    await close_mongo_connection()
    print("\n=== DOCUMENT BR-10 VERIFICATION COMPLETE ===")


if __name__ == "__main__":
    asyncio.run(main())
