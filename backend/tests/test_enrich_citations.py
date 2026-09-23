"""T4.1 A2 — pytest-asyncio test cho _enrich_citations covering all source_types.

BR-10: policy citations are now resolved from ``context_builds.policy_snapshots``,
not from ``discount_policies``. The fixture creates a synthetic
``context_builds`` row so tests can exercise the snapshot path.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from bson import ObjectId

from api.v1.assistant import _enrich_citations
from core.database import close_mongo_connection, connect_to_mongo, db_instance
from schemas import AssistantCitation


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
async def db():
    await connect_to_mongo()
    yield db_instance.db
    await close_mongo_connection()


@pytest.fixture
async def seeded_sample(db):
    """Seed one document + version + (product/policy already seeded by
    conftest's _seed_catalog) so the test has data of every source_type.

    Creates a synthetic ``context_builds`` row with policy_snapshots so
    the BR-10 code path is exercised. Returns
    (doc, product, policy, context_build_id).
    """
    # Products seeded by conftest's _seed_catalog fixture.
    product = await db["products"].find_one({})
    policy = await db["discount_policies"].find_one({"_id": "POL-SI-BAC"})

    # One document + one Approved version.
    doc_id = ObjectId()
    now = datetime(2026, 9, 20, 10, 0, 0, tzinfo=timezone.utc)
    await db["documents"].insert_one({
        "_id": doc_id,
        "title": "Sample Spec Doc",
        "file_type": "md",
        "group_id": "g-test",
        "latest_status": "Approved",
        "latest_version_no": 1,
        "created_at": now,
    })
    await db["document_versions"].insert_one({
        "_id": ObjectId(),
        "document_id": str(doc_id),
        "version_no": 1,
        "status": "Approved",
        "approved_at": now,
        "approved_by": "tester",
        "content_text": "# Sample\n\nThis is the doc body used for testing citation enrichment.",
    })

    # BR-10 fix: create a synthetic context_builds row with policy_snapshots
    # so _enrich_citations can resolve POL-SI-BAC from the snapshot path.
    build_id = ObjectId()
    await db["context_builds"].insert_one({
        "_id": build_id,
        "snapshot_version": 1,
        "mode": "FULL_CONTEXT",
        "token_budget": 13884,
        "tokens_used": 200,
        "segments": [],
        "build_latency_ms": 50,
        "query": "test query",
        "C": "[test context]",
        "F_size": 0,
        "R_size": 0,
        "P_size": 50,
        "D_size": 150,
        "policy_snapshots": [{
            "policy_id": "POL-SI-BAC",
            "version_no": 1,
            "title": policy["title"],
            "tiers": policy["tiers"],
            "approved_at": policy["approved_at"],
        }],
        "created_at": now,
    })

    doc = await db["documents"].find_one({"_id": doc_id})
    assert doc is not None
    assert product is not None
    assert policy is not None

    yield doc, product, policy, str(build_id)

    # Cleanup
    await db["documents"].delete_one({"_id": doc_id})
    await db["document_versions"].delete_many({"document_id": str(doc_id)})
    await db["context_builds"].delete_one({"_id": build_id})


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_policy_citation_uses_snapshot_tiers(seeded_sample):
    """BR-10: policy enrichment reads from policy_snapshots, not discount_policies."""
    _, _, policy, build_id = seeded_sample
    assert policy["_id"] == "POL-SI-BAC"

    citations = [AssistantCitation(
        source_type="policy",
        source_id="POL-SI-BAC",
        version_no=1,
    )]
    enriched = await _enrich_citations(citations, context_build_id=build_id)
    assert len(enriched) == 1
    c = enriched[0]
    assert c.title, "policy title MUST be non-null"
    assert "POL-SI-BAC" not in c.title, \
        f"policy title should not be just the id: {c.title!r}"
    assert c.approved_at is not None, "policy approved_at MUST be non-null"
    assert isinstance(c.approved_at, str), \
        f"approved_at must be str, got {type(c.approved_at).__name__}"
    assert "T" in c.approved_at, f"approved_at must be ISO format: {c.approved_at!r}"
    # BR-10: excerpt reflects the snapshot tiers, not the live policy.
    assert c.excerpt, "policy excerpt MUST be non-null"
    assert "bậc 20" in c.excerpt, f"tier 20-49 excerpt missing: {c.excerpt!r}"


@pytest.mark.asyncio
async def test_document_citation_has_title_approved_at_excerpt(seeded_sample):
    """Document citations: title + approved_at + excerpt all resolved."""
    doc, _, _, build_id = seeded_sample
    assert doc is not None

    citations = [AssistantCitation(
        source_type="document",
        source_id=str(doc["_id"]),
        version_no=1,
    )]
    enriched = await _enrich_citations(citations, context_build_id=build_id)
    assert len(enriched) == 1
    c = enriched[0]
    assert c.title == "Sample Spec Doc"
    assert c.approved_at is not None
    assert "This is the doc body" in c.excerpt


@pytest.mark.asyncio
async def test_product_citation_has_title_and_excerpt(seeded_sample):
    """Product citations: title + excerpt resolved, approved_at stays null."""
    _, product, _, build_id = seeded_sample
    assert product is not None

    citations = [AssistantCitation(
        source_type="product",
        source_id=str(product["_id"]),
        version_no=1,
    )]
    enriched = await _enrich_citations(citations, context_build_id=build_id)
    assert len(enriched) == 1
    c = enriched[0]
    assert c.title, f"product title MUST be non-null, got {c.title!r}"
    assert c.excerpt is not None, "product excerpt MUST be non-null"
    # Product has no approval workflow — approved_at legitimately null.
    assert c.approved_at is None, \
        "product approved_at must be None (no approval workflow for products)"


@pytest.mark.asyncio
async def test_mixed_citations_all_have_required_fields(seeded_sample):
    """Mixed list — every citation is enriched according to its source_type."""
    doc, product, _, build_id = seeded_sample
    citations = [
        AssistantCitation(source_type="document", source_id=str(doc["_id"]),
                          version_no=1),
        AssistantCitation(source_type="product", source_id=str(product["_id"]),
                          version_no=1),
        AssistantCitation(source_type="policy", source_id="POL-SI-BAC",
                          version_no=1),
    ]
    enriched = await _enrich_citations(citations, context_build_id=build_id)
    assert len(enriched) == 3
    by_type = {c.source_type: c for c in enriched}
    for c in enriched:
        assert c.title, f"{c.source_type} title missing"
        assert c.excerpt, f"{c.source_type} excerpt missing"
    assert by_type["document"].approved_at
    assert by_type["policy"].approved_at
    assert by_type["product"].approved_at is None


@pytest.mark.asyncio
async def test_unknown_policy_id_without_snapshot_shows_missing_notice(seeded_sample):
    """A bogus policy id with no context_build_id shows the missing-snapshot
    notice rather than crashing or returning stale live data."""
    _, _, _, build_id = seeded_sample
    citations = [AssistantCitation(
        source_type="policy",
        source_id="POL-NOT-EXIST-XYZ",
        version_no=1,
    )]
    # No build id — snapshot lookup impossible.
    enriched = await _enrich_citations(citations)
    assert len(enriched) == 1
    c = enriched[0]
    assert c.title is None
    assert "Ảnh chụp chính sách" in c.excerpt


@pytest.mark.asyncio
async def test_known_policy_without_snapshot_shows_missing_notice(seeded_sample):
    """When build_id is absent (old record or NO_DATA path), policy citation
    renders the missing-snapshot notice even for a known policy id."""
    _, _, policy, _ = seeded_sample
    citations = [AssistantCitation(
        source_type="policy",
        source_id="POL-SI-BAC",
        version_no=1,
    )]
    # No build id — snapshot path impossible.
    enriched = await _enrich_citations(citations)
    assert len(enriched) == 1
    c = enriched[0]
    assert "Ảnh chụp chính sách" in c.excerpt
