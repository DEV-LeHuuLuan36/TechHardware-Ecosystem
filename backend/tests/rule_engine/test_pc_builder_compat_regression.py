"""T2.1 — Regression: the PC Builder endpoint ``/api/v1/compatibility/check``
must keep working after we moved the logic into the rule_engine package.

These tests hit the running backend with HTTP — they do NOT trust the
pytest call to ``check_build_compatibility`` directly. (Per
``.cursor/rules/verification.mdc``: pytest is not enough for endpoint
contract tests.)

We do not need authentication for ``/compatibility/check`` (it is an
internal compatibility evaluation endpoint).
"""
from __future__ import annotations

import os
import sys
import time

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import httpx
import pytest

from app.main import app
from core.database import connect_to_mongo, close_mongo_connection


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


async def _get_product_ids(client: httpx.AsyncClient, count: int) -> list[str]:
    res = await client.get("/api/v1/products/", params={"limit": count})
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert len(items) >= count
    return [it["id"] for it in items[:count]]


@pytest.mark.asyncio
async def test_compatibility_check_endpoint_returns_200():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        ids = await _get_product_ids(client, 2)
        res = await client.post(
            "/api/v1/compatibility/check",
            json={"items": [
                {"category": "cpu", "product_id": ids[0]},
                {"category": "motherboard", "product_id": ids[1]},
            ]},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        # Public contract that the frontend relies on:
        for key in ("is_compatible", "total_wattage",
                    "recommended_psu_wattage", "issues", "total_price"):
            assert key in body, f"missing {key} in response"


@pytest.mark.asyncio
async def test_compatibility_check_discontinued_marks_incompatible():
    """A build that contains a Discontinued product MUST report
    ``is_compatible=False`` even if the rest of the build is sound."""
    from core.config import settings
    from motor.motor_asyncio import AsyncIOMotorClient
    client_motor = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        disc = await client_motor[settings.MONGODB_DATABASE]["products"].find_one(
            {"status": "Discontinued"}
        )
    finally:
        client_motor.close()

    if disc is None:
        pytest.skip(
            "No Discontinued product in DB. Re-run scripts/seed_data.py."
        )

    # Pair the Discontinued product with an Active one.
    from core.config import settings as _s
    client_motor2 = AsyncIOMotorClient(_s.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        active = await client_motor2[_s.MONGODB_DATABASE]["products"].find_one(
            {"status": {"$ne": "Discontinued"}, "category_id": disc["category_id"]}
        )
    finally:
        client_motor2.close()

    if active is None:
        # Same category, just grab any Active product.
        client_motor3 = AsyncIOMotorClient(_s.MONGODB_URI, serverSelectionTimeoutMS=5000)
        try:
            active = await client_motor3[_s.MONGODB_DATABASE]["products"].find_one(
                {"status": "Active"}
            )
        finally:
            client_motor3.close()
    if active is None:
        pytest.skip("No Active product to pair with Discontinued")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/compatibility/check",
            json={"items": [
                {"category": disc.get("category_id", "cpu"),
                 "product_id": str(disc["_id"])},
                {"category": active.get("category_id", "cpu"),
                 "product_id": str(active["_id"])},
            ]},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["is_compatible"] is False, (
            "Discontinued product must make the build incompatible"
        )
        # At least one issue must be a blocker.
        blockers = [i for i in body["issues"] if i.get("level") == "blocker"]
        assert len(blockers) >= 1
        assert any("BR-05" in i["message"] for i in blockers)
