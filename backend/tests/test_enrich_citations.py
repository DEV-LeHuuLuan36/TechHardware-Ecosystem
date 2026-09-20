"""T4.1 A2 — pytest-asyncio test cho _enrich_citations covering all source_types."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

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

    Returns (doc, product, policy) using the seeded/lookup ids.
    """
    # Products are seeded by conftest's _seed_catalog fixture; pick first.
    product = await db["products"].find_one({})
    policy = await db["discount_policies"].find_one({"_id": "POL-SI-BAC"})

    # Insert one document + one Approved version for it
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

    doc = await db["documents"].find_one({"_id": doc_id})
    assert doc is not None
    assert product is not None
    assert policy is not None

    yield doc, product, policy

    # Cleanup
    await db["documents"].delete_one({"_id": doc_id})
    await db["document_versions"].delete_many({"document_id": str(doc_id)})


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_policy_citation_has_full_metadata(seeded_sample):
    """Policy POL-SI-BAC: must have title, approved_at, excerpt."""
    _, _, policy = seeded_sample
    assert policy["_id"] == "POL-SI-BAC"

    citations = [AssistantCitation(
        source_type="policy",
        source_id="POL-SI-BAC",
        version_no=1,
    )]
    enriched = await _enrich_citations(citations)
    assert len(enriched) == 1
    c = enriched[0]
    assert c.title, "policy title MUST be non-null"
    assert "POL-SI-BAC" not in c.title, \
        f"policy title should not be just the id: {c.title!r}"
    assert c.approved_at is not None, "policy approved_at MUST be non-null"
    assert isinstance(c.approved_at, str), \
        f"approved_at must be str, got {type(c.approved_at).__name__}"
    assert "T" in c.approved_at, f"approved_at must be ISO format: {c.approved_at!r}"
    assert c.excerpt is not None, "policy excerpt MUST be non-null"
    assert "%" in c.excerpt, f"policy excerpt must contain percentages: {c.excerpt!r}"
    assert "bậc" in c.excerpt, f"policy excerpt must contain 'bậc': {c.excerpt!r}"


@pytest.mark.asyncio
async def test_document_citation_has_title_approved_at_excerpt(seeded_sample):
    """Document: title, approved_at, excerpt (from content_text) all set."""
    doc, _, _ = seeded_sample
    citations = [AssistantCitation(
        source_type="document",
        source_id=str(doc["_id"]),
        version_no=int(doc.get("latest_version_no") or 1),
    )]
    enriched = await _enrich_citations(citations)
    assert len(enriched) == 1
    c = enriched[0]
    assert c.title, f"document title MUST be non-null, got {c.title!r}"
    assert c.approved_at is not None, "document approved_at MUST be non-null"
    assert isinstance(c.approved_at, str)
    assert c.excerpt is not None, "document excerpt MUST be non-null"
    assert len(c.excerpt) > 0


@pytest.mark.asyncio
async def test_product_citation_has_title_and_excerpt(seeded_sample):
    """Product: title + excerpt set; approved_at is None (no workflow)."""
    _, product, _ = seeded_sample
    citations = [AssistantCitation(
        source_type="product",
        source_id=str(product["_id"]),
        version_no=1,
    )]
    enriched = await _enrich_citations(citations)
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
    doc, product, _ = seeded_sample
    citations = [
        AssistantCitation(source_type="document", source_id=str(doc["_id"]),
                          version_no=1),
        AssistantCitation(source_type="product", source_id=str(product["_id"]),
                          version_no=1),
        AssistantCitation(source_type="policy", source_id="POL-SI-BAC",
                          version_no=1),
    ]
    enriched = await _enrich_citations(citations)
    assert len(enriched) == 3
    by_type = {c.source_type: c for c in enriched}
    for c in enriched:
        assert c.title, f"{c.source_type} title missing"
        assert c.excerpt, f"{c.source_type} excerpt missing"
    assert by_type["document"].approved_at
    assert by_type["policy"].approved_at
    assert by_type["product"].approved_at is None


@pytest.mark.asyncio
async def test_unknown_policy_id_falls_back_gracefully():
    """A bogus policy id should NOT crash, and should return the citation
    with whatever metadata we could resolve (None fields are OK)."""
    citations = [AssistantCitation(
        source_type="policy",
        source_id="POL-NOT-EXIST-XYZ",
        version_no=1,
    )]
    enriched = await _enrich_citations(citations)
    assert len(enriched) == 1
    c = enriched[0]
    assert c.title is None
    assert c.excerpt is None
    assert c.approved_at is None
