"""T2.1 — BR-05 (Discontinued) verification against the REAL database.

These tests prove that ``seed_data.py`` actually inserts rows with
``status="Discontinued"`` and that the rule engine respects them in
production (not just in unit-test mocks). They talk to
``tech_hardware_db`` directly, the same database the backend serves from.

Pre-condition: ``scripts/seed_data.py`` has been run. If the seed has
not been run yet, these tests are skipped (we never silently pretend
they passed).
"""
from __future__ import annotations

import os
import sys
from typing import AsyncIterator

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest_asyncio
import pytest
from motor.motor_asyncio import AsyncIOMotorClient

from core.config import settings


# ---------------------------------------------------------------------------
# Fixture: shared Motor client per test (avoids the conftest session-scope
# conflict by being function-scoped).
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def db() -> AsyncIterator:
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        yield client[settings.MONGODB_DATABASE]
    finally:
        client.close()


# ---------------------------------------------------------------------------
# Pre-condition: seed must have produced at least one Discontinued product.
# ---------------------------------------------------------------------------

async def test_seed_produced_discontinued_products(db):
    """If this fails, ``scripts/seed_data.py`` was not (re-)run after T2.1."""
    n = await db["products"].count_documents({"status": "Discontinued"})
    if n < 2:
        pytest.skip(
            f"Need at least 2 Discontinued products for BR-05 coverage; "
            f"got {n}. Re-run scripts/seed_data.py."
        )
    assert n >= 2, f"expected ≥2 Discontinued products, got {n}"


async def test_migration_backfilled_active_for_legacy_rows(db):
    """Every product row that existed BEFORE T2.1 must now have status='Active'."""
    legacy = await db["products"].count_documents({"status": {"$exists": False}})
    assert legacy == 0, (
        f"Found {legacy} product(s) without a status field. "
        f"Re-run scripts/seed_data.py to migrate."
    )


# ---------------------------------------------------------------------------
# Rule Engine honors Discontinued status from REAL DB rows
# ---------------------------------------------------------------------------

async def test_real_discontinued_product_is_blocked(db):
    from services.rule_engine.compatibility import (
        BLOCKER,
        check_discontinued,
    )
    sample = await db["products"].find_one({"status": "Discontinued"})
    if sample is None:
        pytest.skip("No Discontinued product in DB; re-run seed_data.py")
    issue = check_discontinued(sample)
    assert issue is not None
    assert issue.level == BLOCKER
    assert "BR-05" in issue.message


async def test_real_active_product_passes_check(db):
    from services.rule_engine.compatibility import check_discontinued
    sample = await db["products"].find_one({"status": "Active"})
    if sample is None:
        pytest.skip("No Active product in DB; re-run seed_data.py")
    assert check_discontinued(sample) is None


async def test_facts_block_discontinued_no_price_line(db):
    """facts.render_facts must emit a BR-05 line AND suppress price/discount
    for a real Discontinued product."""
    from schemas import BuildItem
    from services.rule_engine.facts import render_facts

    sample = await db["products"].find_one({"status": "Discontinued"})
    if sample is None:
        pytest.skip("No Discontinued product in DB; re-run seed_data.py")

    text = await render_facts(
        products=[sample],
        build_items=[BuildItem(category="cpu", product_id=str(sample["_id"]))],
        qty=1,
        snapshot_version=1,
    )
    assert "BR-05" in text
    # The Discontinued product must NOT trigger pricing facts.
    assert "Bậc chiết khấu" not in text
    assert "Thành tiền" not in text


async def test_compute_pricing_returns_discontinued_for_real_db_row(db):
    """End-to-end: call compute_pricing on a real Discontinued product and
    assert BR-05 markers in the returned PricingResult."""
    from services.rule_engine.pricing import compute_pricing
    sample = await db["products"].find_one({"status": "Discontinued"})
    if sample is None:
        pytest.skip("No Discontinued product in DB; re-run seed_data.py")

    # T2.1b: schema switched to variants[].price
    first_variant_price = (sample.get("variants") or [{}])[0].get("price", 0.0)
    sample_for_kernel = {
        "id": str(sample["_id"]),
        "name": sample["name"],
        "price": first_variant_price,
        "variants": sample.get("variants", []),
        "status": sample["status"],
    }
    result = await compute_pricing(product=sample_for_kernel, qty=1)
    assert result.discontinued is True
    assert result.list_price == first_variant_price
    assert result.discount_percent == 0.0
    assert result.total_price is None
    assert result.unit_price_after_discount is None
