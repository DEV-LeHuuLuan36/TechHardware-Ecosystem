"""T4.3 — INTEGRATION test for BR-09 spec validator on real DB shape.

Goal
----
Drive ``build_context`` against the real ``tech_hardware_test`` DB
(populated by conftest's ``_seed_catalog`` fixture) and feed the
result into :func:`_candidate_specs_for_products` with two
candidate ``target_product_ids`` strings:

    1. The REAL segment ``source_id`` (this is what the segment
       actually carries — derived from the Mongo ``_id``).
    2. The SKU ``"APPLE-IP18P"`` (this is what production code
       passes — see ``services/content_consult.py`` line 562).

The first MUST return a populated norm set; if the second is
empty then the bug claim is confirmed.

Bug hypothesis (user, 2026-09-22 23:11 UTC+7):
    ``_candidate_specs_for_products`` indexes the R-block by
    segment ``source_id`` (Mongo ``_id``). When the caller passes
    the SKU as ``target_product_ids``, the lookup misses every
    segment → ``target_norms`` is empty → every spec in the
    article gets flagged as fabricated, even the real ones
    (chip A19 Pro, 45W, 256GB).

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


def _pyset(label: str, value) -> str:
    return f"[{label}] {pformat(sorted(value), width=120)}"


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
    # The seed in conftest only populates products / categories / users;
    # the snapshot is intentionally empty until tests build it.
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
        # Print the two key id fields so the bug surface is visible
        # in the pytest output even on success.
        print()
        print("=" * 70)
        print("[DB] iPhone 18 Pro identifiers")
        print(f"[DB] _id         = {doc.get('_id')!r}")
        print(f"[DB] str(_id)    = {str(doc.get('_id'))!r}")
        print(f"[DB] sku         = {doc.get('sku')!r}")
        print("[DB] repositories.base._convert_id adds: doc['id'] = str(_id)")
        print("[DB] so a caller that wants to identify the product by the")
        print("[DB] product's natural key has two options:")
        print("[DB]   - str(_id) (ObjectId hex, what segments carry)")
        print("[DB]   - 'APPLE-IP18P' (sku, what content_consult passes)")
        print(f"[DB] specs[]     = {doc.get('specs')}")
        print(f"[DB] variants[].storage = "
              f"{[v.get('storage') for v in doc.get('variants', [])]}")
        print("=" * 70)
    finally:
        client.close()


# ---------------------------------------------------------------------------
# 2. Drive build_context and surface what the validator sees for BOTH
#    candidate target_product_ids values.
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_build_context_for_iphone_18_pro_and_candidate_specs() -> None:
    """Run build_context and print what _candidate_specs_for_products
    returns for both possible target_product_ids values.

    This is the test that exposes whether the validator can find
    the iPhone 18 Pro's specs under the SKU.
    """
    query = "Viết bài quảng cáo iPhone 18 Pro 256GB"
    build = await build_context(
        ContextBuildOptions(
            query=query,
            qty=1,
            # Disable persistence to keep the integration test
            # side-effect-free; same as the unit tests do.
            persist=False,
        )
    )

    # Find the iPhone 18 Pro's product segment — the one whose
    # title starts with "iPhone 18 Pro" but is NOT an accessory case.
    product_segs = [
        s for s in (build.segments or [])
        if s.source_type == "product"
        and "iPhone 18 Pro" in (s.title or "")
        and "Ốp" not in (s.title or "")
        and "ốp" not in (s.title or "")
    ]
    assert product_segs, (
        f"build_context did not include any iPhone 18 Pro product segment.\n"
        f"Got {len(build.segments)} segments:\n"
        + pformat(
            [(s.source_type, s.source_id, s.title) for s in build.segments]
        )
    )
    seg = product_segs[0]
    real_source_id = seg.source_id  # what the segment ACTUALLY carries

    # ----- Print what build_context produced ----------------------------
    print()
    print("=" * 70)
    print("[BUILD] ContextBuild summary")
    print(f"[BUILD] mode           = {build.mode!r}")
    print(f"[BUILD] tokens_used    = {build.tokens_used}")
    print(f"[BUILD] segment count  = {len(build.segments or [])}")
    print(f"[BUILD] product_segs   = "
          f"{[(s.source_id, s.title) for s in product_segs]}")
    print(f"[BUILD] iPhone 18 Pro segment source_id = {real_source_id!r}")
    # First ~1200 chars of C so we can eyeball the R-block format
    print(f"[BUILD] C (first 1200 chars):\n{build.C[:1200]}")
    print("=" * 70)

    # ----- Run _candidate_specs_for_products with the REAL source_id -----
    norms_real = _candidate_specs_for_products(build, [real_source_id])
    real_norms_flat = set().union(*norms_real.values())
    print()
    print("=" * 70)
    print("[STEP 3 OUTPUT] _candidate_specs_for_products(target=source_id)")
    print(_pyset("target=source_id union", real_norms_flat))
    for pid, norms in norms_real.items():
        print(f"  per_product[{pid!r}] = {_pyset('norms', norms)}")
    print("=" * 70)

    # ----- Same call with the SKU instead -------------------------------
    norms_sku = _candidate_specs_for_products(build, ["APPLE-IP18P"])
    sku_norms_flat = set().union(*norms_sku.values())
    print()
    print("=" * 70)
    print("[STEP 3 OUTPUT] _candidate_specs_for_products(target=APPLE-IP18P)")
    print(_pyset("target=APPLE-IP18P union", sku_norms_flat))
    for pid, norms in norms_sku.items():
        print(f"  per_product[{pid!r}] = {_pyset('norms', norms)}")
    print("=" * 70)

    # ----- Diagnostic: what would the validator do? ---------------------
    # NOTE: narrowing happens inside _detect_hallucinated_specs via
    # `target_ids_set`, NOT inside _candidate_specs_for_products
    # (which always returns the full R-set). So both step-3 calls
    # produce identical dicts; the bug only surfaces at step 4.
    findings_real, _ = _detect_hallucinated_specs(
        FIXED_ARTICLE, build, target_product_ids=[real_source_id],
    )
    findings_sku, _ = _detect_hallucinated_specs(
        FIXED_ARTICLE, build, target_product_ids=["APPLE-IP18P"],
    )
    print()
    print("=" * 70)
    print("[STEP 4 OUTPUT] Validator behaviour on FIXED_ARTICLE")
    print(f"[target=source_id] findings = "
          f"{[f.original_value for f in findings_real]}")
    print(f"[target=APPLE-IP18P] findings = "
          f"{[f.original_value for f in findings_sku]}")
    print("=" * 70)

    # ----- Assertions ----------------------------------------------------
    # The real source_id MUST resolve to a non-empty norm set in the
    # per_product dict.
    assert real_norms_flat, (
        "Even with the REAL source_id, _candidate_specs_for_products "
        "returned no norms. The collector is not surfacing iPhone 18 "
        "Pro's specs at all."
    )

    # The user-asserted expectation: every spec in the fixed article
    # is real, so the validator MUST emit zero findings when the
    # target id matches the segment's actual source_id.
    assert findings_real == [], (
        "Validator flagged specs that are real for iPhone 18 Pro.\n"
        f"  target = {real_source_id!r}\n"
        f"  flagged = {[f.original_value for f in findings_real]}\n"
        f"  allowed norms = {sorted(real_norms_flat)}"
    )

    # Bug surface (smoking gun):
    # ``per_product`` keys are Mongo ``_id`` (ObjectId hex), NOT the
    # SKU. When ``target_product_ids`` carries the SKU the narrowing
    # in ``_detect_hallucinated_specs`` finds NO product — so
    # ``target_norms`` is empty and every spec in the article gets
    # flagged as fabricated, even the genuine ones.
    flagged_sku = {f.original_value for f in findings_sku}
    assert flagged_sku, (
        "Expected SKU-keyed call to produce false-positive findings "
        "on iPhone 18 Pro's real specs; got nothing flagged. The "
        "bug would have been masked — review the narrowing logic in "
        "_detect_hallucinated_specs."
    )
    assert "256GB" in flagged_sku, (
        f"Expected SKU-keyed call to flag the real 256GB spec; "
        f"got: {flagged_sku}"
    )
    assert any("45W" in v for v in flagged_sku), (
        f"Expected SKU-keyed call to flag the real 45W spec; "
        f"got: {flagged_sku}"
    )
    assert any("A19" in v for v in flagged_sku), (
        f"Expected SKU-keyed call to flag the real A19 Pro spec; "
        f"got: {flagged_sku}"
    )

    # Sanity: the same call against the segment's REAL source_id
    # yields zero findings — the article is grounded.
    assert findings_real == [], (
        "Reference case failed: even with the correct source_id the "
        "validator flags real specs. This means the R-block itself "
        "does not surface the iPhone 18 Pro's specs — a different bug."
    )

    print()
    print("=" * 70)
    print("[BUG CONFIRMED] _candidate_specs_for_products keys on segment")
    print("source_id (Mongo _id), NOT on sku. When callers pass the SKU")
    print("(see services/content_consult.py: target_product_id = sku)")
    print("as target_product_ids, the lookup misses ALL products and")
    print("the validator fabricates warnings on every genuine spec.")
    print()
    print("  Reference: with target=source_id → 0 false flags")
    print(f"  Bug      : with target=APPLE-IP18P → {len(flagged_sku)} false flags")
    print(f"             on genuinely-present specs: {sorted(flagged_sku)}")
    print("=" * 70)
