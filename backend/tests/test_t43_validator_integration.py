"""T4.3 — INTEGRATION test for BR-09 spec validator on real DB shape.

Contract being locked in
------------------------
1. ``build_context`` against ``tech_hardware_test`` (populated by
   conftest's ``_seed_catalog``) surfaces the iPhone 18 Pro's
   ``specs[]`` and ``variants[].storage`` into the per-product norm
   map keyed by Mongo ``str(_id)``.

2. ``_detect_hallucinated_specs`` with the segment's REAL
   ``source_id`` returns 0 findings on a fixed article that quotes
   only real specs (256GB, A19 Pro, 6.3 inch, 45W).

3. ``_detect_hallucinated_specs`` with the SKU ``"APPLE-IP18P"``
   also returns 0 findings — the new defensive layer (T4.3 fix,
   2026-09-22) refuses to emit false positives when the
   caller-supplied target does not match any segment.

4. ``_detect_hallucinated_specs`` with a non-existent target
   (``"BOGUS-SKU"``) returns 0 findings — the article is
   unverifiable, not fabricated.

5. Unit-double fix: the collector renders ``screen='6.3 inch'``
   instead of ``screen='6.3 inch inch'``. The structured-attribute
   normaliser strips the trailing unit before calling
   ``_normalize_spec_value`` so it does not append the unit twice.

6. HTTP edge: POST ``/api/v1/content/consult`` with a marketing
   type and a missing SKU → 422 ``product_not_found``.

This test does NOT call the LLM. It runs against the real
``tech_hardware_test`` DB and the real ``build_context``.
"""
from __future__ import annotations

import os
import sys
from pprint import pformat

BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

import httpx  # noqa: E402
import pytest  # noqa: E402
from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

from core.config import settings  # noqa: E402
from services.answer_validator import (  # noqa: E402
    _candidate_specs_for_products,
    _detect_hallucinated_specs,
)
from services.context_assembly import (  # noqa: E402
    ContextBuildOptions,
    build_context,
)
from services.knowledge_builder import knowledge_builder  # noqa: E402

# The article is fixed (TRANG_THAI.md §3 / T4.3 §5: unit tests use
# fixed articles, not LLM output). Every quoted spec IS in the
# iPhone 18 Pro's real specs[] / variants[].
FIXED_ARTICLE = (
    "iPhone 18 Pro 256GB, chip A19 Pro, màn hình 6,3 inch, sạc 45W."
)

# Vietnamese accessory titles that share the product's model name.
# Filtering on these keeps ``product_segs`` honest when the query
# "iPhone 18 Pro" pulls in cases / screen protectors along with the
# phone itself.
_ACCESSORY_PREFIXES = (
    "ốp", "Ốp",
    "dán", "Dán",
    "cáp", "Cáp",
    "sạc", "Sạc",
    "tai nghe", "Tai nghe",
    "cường lực", "Cường lực",
    "adapter", "Adapter",
    "chuột", "Chuột",
    "bàn phím", "Bàn phím",
)


def _is_accessory(title: str) -> bool:
    t = (title or "").strip()
    return any(t.startswith(p) for p in _ACCESSORY_PREFIXES)


async def _connect():
    """Open the global MongoDB connection (shared with knowledge_builder)."""
    from core.database import connect_to_mongo, close_mongo_connection
    try:
        await close_mongo_connection()
    except Exception:
        pass
    await connect_to_mongo()


async def _disconnect():
    from core.database import close_mongo_connection
    try:
        await close_mongo_connection()
    except Exception:
        pass


@pytest.fixture(autouse=True)
async def _db_isolation():
    """Ensure the global Motor client is bound to the test event loop."""
    await _connect()
    # Rebuild snapshot so build_context has something to load.
    await knowledge_builder.rebuild()
    yield
    await _disconnect()


# ---------------------------------------------------------------------------
# 1. Locate the iPhone 18 Pro in the real test DB and report its ids.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_iphone_18_pro_exists_in_test_db() -> None:
    """Sanity: the seed runs and APPLE-IP18P is in tech_hardware_test."""
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    try:
        db = client[settings.MONGODB_DATABASE]
        doc = await db["products"].find_one({"sku": "APPLE-IP18P"})
        assert doc is not None, (
            "iPhone 18 Pro (APPLE-IP18P) is missing from the test DB. "
            "conftest._seed_catalog must have failed silently."
        )
        print()
        print("[DB] iPhone 18 Pro identifiers")
        print(f"[DB] _id      = {doc.get('_id')!r}")
        print(f"[DB] str(_id) = {str(doc.get('_id'))!r}")
        print(f"[DB] sku      = {doc.get('sku')!r}")
        print(f"[DB] specs[]  = {doc.get('specs')}")
        print(f"[DB] variants[].storage = "
              f"{[v.get('storage') for v in doc.get('variants', [])]}")
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 2. build_context + validator: source_id, SKU, and missing SKU
#    all return 0 false-positive findings (the new contract).
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_build_context_and_validator_three_target_shapes() -> None:
    """Verify all three target_product_ids shapes return 0 false flags
    on a fixed article that quotes real iPhone 18 Pro specs.
    """
    query = "Viết bài quảng cáo iPhone 18 Pro 256GB"
    build = await build_context(
        ContextBuildOptions(query=query, qty=1, persist=False)
    )

    # Find iPhone 18 Pro segment — exclude any accessory whose title
    # starts with a Vietnamese accessory noun ("ốp", "dán", "cáp", ...).
    product_segs = [
        s for s in (build.segments or [])
        if s.source_type == "product"
        and "iPhone 18 Pro" in (s.title or "")
        and not _is_accessory(s.title)
    ]
    assert product_segs, (
        "build_context did not include any iPhone 18 Pro phone segment.\n"
        f"Got {len(build.segments)} segments:\n"
        + pformat([(s.source_type, s.source_id, s.title) for s in build.segments])
    )
    real_source_id = product_segs[0].source_id

    print()
    print("[BUILD] summary")
    print(f"[BUILD] mode         = {build.mode!r}")
    print(f"[BUILD] segment count= {len(build.segments or [])}")
    print(f"[BUILD] iphone 18 pro segment source_id = {real_source_id!r}")

    # Confirm the unit-double fix at the R-text level.
    assert "'6.3 inch inch'" not in (build.C or ""), (
        "Unit-double regression: 'screen=6.3 inch inch' still in C.\n"
        + (build.C or "")[:1000]
    )
    assert "'6.3 inch'" in (build.C or ""), (
        "Expected 'screen=6.3 inch' (no unit double) in C."
    )
    print("[BUILD] unit-double fix verified: 'screen=6.3 inch' (not '6.3 inch inch')")

    # --- Case A: target = segment's REAL source_id ---
    norms_real = _candidate_specs_for_products(build, [real_source_id])
    real_norms_flat = set().union(*norms_real.values())
    findings_real, _ = _detect_hallucinated_specs(
        FIXED_ARTICLE, build, target_product_ids=[real_source_id],
    )

    # --- Case B: target = SKU "APPLE-IP18P" (the bug case from 2026-09-22) ---
    findings_sku, _ = _detect_hallucinated_specs(
        FIXED_ARTICLE, build, target_product_ids=["APPLE-IP18P"],
    )

    # --- Case C: target = non-existent SKU ---
    findings_bogus, _ = _detect_hallucinated_specs(
        FIXED_ARTICLE, build, target_product_ids=["BOGUS-SKU-XYZ"],
    )

    print()
    print("[VALIDATOR] behaviour on FIXED_ARTICLE")
    print(f"[A target=source_id]   flagged = {[f.original_value for f in findings_real]}")
    print(f"                        norms   = {sorted(real_norms_flat)}")
    print(f"[B target=APPLE-IP18P] flagged = {[f.original_value for f in findings_sku]}")
    print(f"[C target=BOGUS-SKU]   flagged = {[f.original_value for f in findings_bogus]}")

    # ---- Assertions -------------------------------------------------------
    assert real_norms_flat, "R-set is empty even for the real source_id."
    assert findings_real == [], (
        f"source_id-keyed call flagged real specs: "
        f"{[f.original_value for f in findings_real]}"
    )
    assert findings_sku == [], (
        f"SKU-keyed call flagged real specs (defensive layer regressed): "
        f"{[f.original_value for f in findings_sku]}"
    )
    assert findings_bogus == [], (
        f"Bogus-SKU call flagged specs (defensive layer regressed): "
        f"{[f.original_value for f in findings_bogus]}"
    )


# ---------------------------------------------------------------------------
# 3. HTTP edge: SKU → str(_id) resolution at the entry point.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_http_layer_resolves_sku_to_id_and_422s_missing_product() -> None:
    """The HTTP edge (api/v1/content.py) MUST:
       * accept either ``str(_id)`` OR ``sku`` as target_product_id,
       * return 422 ``product_not_found`` for an unknown product.
    """
    from app.main import app  # noqa: E402

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", timeout=20,
    ) as client:
        # Login as sales.
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "sales", "password": "Sales@2026"},
        )
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
        auth = {"Authorization": f"Bearer {token}"}

        # 3a. Missing SKU → 422 product_not_found.
        res = await client.post(
            "/api/v1/content/consult",
            headers=auth,
            json={
                "content_type": "marketing_description",
                "source_query": "Quảng cáo iPhone 18 Pro 256GB",
                "target_product_id": "BOGUS-SKU-XYZ",
            },
        )
        assert res.status_code == 422, (
            f"Expected 422 for unknown SKU; got {res.status_code} {res.text}"
        )
        assert "product_not_found" in res.text, (
            f"Expected 'product_not_found' detail; got {res.text}"
        )

        # 3b. Existing SKU passes the resolver — we only assert it
        # does NOT 422 with product_not_found. The actual LLM call
        # is out of scope for this integration test (it requires a
        # live Ollama).
        res = await client.post(
            "/api/v1/content/consult",
            headers=auth,
            json={
                "content_type": "marketing_description",
                "source_query": "Quảng cáo iPhone 18 Pro 256GB",
                "target_product_id": "APPLE-IP18P",
            },
        )
        if res.status_code == 422:
            assert "product_not_found" not in res.text, (
                f"Resolver should have accepted APPLE-IP18P but 422'd: {res.text}"
            )
