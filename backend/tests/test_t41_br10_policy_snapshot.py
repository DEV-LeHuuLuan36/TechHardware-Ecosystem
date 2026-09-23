"""T4.1 BR-10 fix — acceptance tests for policy citation history integrity.

BR-10: Every answer must retain the policy snapshot at build time.
After a policy's tiers change in ``discount_policies``, old citations
MUST still reflect the old tiers — not the new ones.

These tests are end-to-end via the HTTP endpoints so they exercise the
real wiring (repo → service → route → response). No LLM is called.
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


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest.fixture
async def _cleanup():
    """Wipe test collections after each test."""
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    yield db
    await db["messages"].delete_many({"_test_marker": {"$exists": True}})
    await db["context_builds"].delete_many({"query": {"$regex": "^T41_BR10_TEST"}})
    await db["discount_policies"].delete_many({"_test_marker": {"$exists": True}})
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
# BR-10: policy citation shows 9% (snapshot), not 10% (live)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_br10_policy_citation_preserves_snapshot_tiers(_cleanup):
    """After policy tiers are updated in discount_policies, old message
    citations still show the original tiers from the build-time snapshot.

    Steps:
    1. Create a context_builds row with POL-SI-BAC snapshot = 9% tier.
    2. Create a messages row referencing that context_build.
    3. GET /citations — excerpt shows "bậc 20–49: 9.0%".
    4. Update discount_policies row to "bậc 20–49: 10.0%".
    5. GET /citations again — excerpt STILL shows "9.0%", not "10.0%".
    """
    db = _cleanup
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db_conn = client[settings.MONGODB_DATABASE]

    # --- Step 1: inject context_build with snapshot tiers = 9% (original) ---
    build_id = ObjectId()
    original_tiers = [
        {"min_qty": 1,   "max_qty": 9,   "percent": 0.0},
        {"min_qty": 10,  "max_qty": 19,  "percent": 5.0},
        {"min_qty": 20,  "max_qty": 49,  "percent": 9.0},   # ← 9% snapshot
        {"min_qty": 50,  "max_qty": None, "percent": 13.0},
    ]
    await db_conn["context_builds"].insert_one({
        "_id": build_id,
        "snapshot_version": 1,
        "mode": "FULL_CONTEXT",
        "token_budget": 13884,
        "tokens_used": 500,
        "segments": [],
        "build_latency_ms": 50,
        "query": "T41_BR10_TEST_policy_snapshot",
        "C": "[test context]",
        "F_size": 0,
        "R_size": 0,
        "P_size": 50,
        "D_size": 450,
        "policy_snapshots": [{
            "policy_id": "POL-SI-BAC",
            "version_no": 1,
            "title": "Chiết khấu sỉ theo số lượng (T2.1b)",
            "tiers": original_tiers,
            "approved_at": datetime(2026, 1, 1, 0, 0, 0),
        }],
        "created_at": datetime.utcnow(),
    })

    # --- Step 2: create assistant message referencing that build ---
    msg_id = ObjectId()
    now = datetime.utcnow()
    await db_conn["messages"].insert_one({
        "_id": msg_id,
        "_test_marker": True,
        "user_id": "test-br10",
        "username": "sales",
        "user_role": "SALES",
        "role": "assistant",
        "content": "Chiết khấu sỉ 20-49 cái là 9%.",
        "citations": [
            {
                "source_type": "policy",
                "source_id": "POL-SI-BAC",
                "version_no": 1,
                "snippet_ref": None,
                "excerpt": None,
            }
        ],
        "context_build_id": str(build_id),
        "outcome": "OK",
        "mode": "FULL_CONTEXT",
        "snapshot_version": 1,
        "latency_ms": 100,
        "prompt_tokens": 500,
        "completion_tokens": 30,
        "ttft_ms": None,
        "model_used": None,
        "warnings": [],
        "corrected_fields": [],
        "feedback": None,
        "created_at": now,
    })
    client.close()

    # --- Step 3: HTTP GET /citations — expect 9.0% ---
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as http:
        token = await _login(http, "sales", "Sales@2026")
        res = await http.get(
            f"/api/v1/assistant/messages/{str(msg_id)}/citations",
            headers=_auth_headers(token),
        )
    assert res.status_code == 200, f"unexpected status: {res.status_code} {res.text}"
    body = res.json()
    assert body["message_id"] == str(msg_id)
    assert len(body["citations"]) == 1
    pol_cit = body["citations"][0]
    assert pol_cit["source_type"] == "policy"
    assert pol_cit["source_id"] == "POL-SI-BAC"
    assert pol_cit["title"], "title must be resolved"
    assert "bậc 20" in pol_cit["excerpt"], \
        f"excerpt must contain tier 20-49: {pol_cit['excerpt']!r}"
    assert "9.0%" in pol_cit["excerpt"], \
        f"tier 20-49 must be 9.0% (snapshot), got: {pol_cit['excerpt']!r}"
    assert "10.0%" not in pol_cit["excerpt"], \
        f"tier 20-49 must NOT be 10.0% (live value): {pol_cit['excerpt']!r}"

    # --- Step 4: change live policy to 10% in discount_policies ---
    client2 = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db2 = client2[settings.MONGODB_DATABASE]
    updated = await db2["discount_policies"].update_one(
        {"_id": "POL-SI-BAC"},
        {
            "$set": {
                "_test_marker": True,
                "tiers": [
                    {"min_qty": 1,   "max_qty": 9,   "percent": 0.0},
                    {"min_qty": 10,  "max_qty": 19,  "percent": 5.0},
                    {"min_qty": 20,  "max_qty": 49,  "percent": 10.0},  # ← 10% LIVE
                    {"min_qty": 50,  "max_qty": None, "percent": 13.0},
                ],
            }
        },
    )
    assert updated.modified_count == 1, "POL-SI-BAC should be updated"
    client2.close()

    # --- Step 5: HTTP GET /citations again — expect STILL 9.0% (snapshot) ---
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=20) as http:
        token = await _login(http, "sales", "Sales@2026")
        res2 = await http.get(
            f"/api/v1/assistant/messages/{str(msg_id)}/citations",
            headers=_auth_headers(token),
        )
    assert res2.status_code == 200, f"unexpected status: {res2.status_code} {res2.text}"
    body2 = res2.json()
    pol_cit2 = body2["citations"][0]
    # BR-10 contract: excerpt must still show 9.0% from the snapshot,
    # NOT 10.0% from the live discount_policies row.
    assert "9.0%" in pol_cit2["excerpt"], \
        f"BR-10 VIOLATION: excerpt shows live 10.0% instead of snapshot 9.0% — got: {pol_cit2['excerpt']!r}"
    assert "10.0%" not in pol_cit2["excerpt"], \
        f"BR-10 VIOLATION: excerpt shows live 10.0% — got: {pol_cit2['excerpt']!r}"


@pytest.mark.asyncio
async def test_br10_orchestrator_captures_policy_snapshots(_cleanup):
    """Verify that a real build_context call (without LLM) stores
    the policy tiers in context_builds.policy_snapshots."""
    _ = _cleanup  # ensure cleanup runs
    from services.context_assembly.orchestrator import (
        build_context,
        ContextBuildOptions,
    )
    from services.knowledge_builder import KnowledgeBuilder
    from repositories.context_builds import context_build_repo

    # Ensure a knowledge snapshot exists (build_context requires it).
    builder = KnowledgeBuilder()
    snapshot = await builder.get_latest()
    if snapshot is None:
        snapshot = await builder.rebuild()
    assert snapshot is not None, "need at least one knowledge snapshot"

    # Build context for a query that will trigger a pricing lookup.
    # Use a quantity in the 20-49 range so the 9% tier is the active one.
    options = ContextBuildOptions(
        query="báo giá sỉ iPhone 18 Pro 256GB cho 30 cái",
        qty=30,
        persist=True,
    )
    build = await build_context(options)
    assert build.id is not None, "build must be persisted"

    # Retrieve the persisted row.
    row = await context_build_repo.get_by_build_id(build.id)
    assert row is not None

    # Verify policy_snapshots is non-empty.
    snapshots = row.get("policy_snapshots") or []
    assert len(snapshots) > 0, \
        f"policy_snapshots must be non-empty for a pricing query; got: {snapshots}"

    # Verify structure of each snapshot entry.
    for ps in snapshots:
        assert "policy_id" in ps, f"snapshot missing policy_id: {ps}"
        assert "version_no" in ps, f"snapshot missing version_no: {ps}"
        assert "title" in ps, f"snapshot missing title: {ps}"
        assert "tiers" in ps, f"snapshot missing tiers: {ps}"
        assert isinstance(ps["tiers"], list), f"tiers must be list, got: {type(ps['tiers'])}"

    # Verify the 9% tier (20-49) is captured.
    all_tiers = [t for ps in snapshots for t in ps.get("tiers") or []]
    tier_20_49 = next(
        (t for t in all_tiers
         if t.get("min_qty") == 20 and t.get("max_qty") == 49),
        None,
    )
    assert tier_20_49 is not None, \
        f"tier 20-49 not found in policy_snapshots: {snapshots}"
    assert tier_20_49["percent"] == 9.0, \
        f"tier 20-49 percent must be 9.0, got {tier_20_49['percent']}"
