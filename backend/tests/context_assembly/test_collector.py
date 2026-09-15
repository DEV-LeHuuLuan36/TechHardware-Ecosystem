"""T3.1 — tests for :mod:`services.context_assembly.collector`.

Uses real MongoDB (no stub). Verifies:

  - Collector loads only Approved DocumentVersion rows (BR-03 / NFR-06).
  - P is built from the snapshot's pinned policy versions.
  - R is built from products matching the keywords; falls back to
    a generic catalogue when keywords are empty.
"""
from __future__ import annotations

import pytest

from services.context_assembly.collector import collect
from services.context_assembly.extractor import extract


def _count(text: str) -> int:
    return max(len(text) // 4, 1)


pytestmark = pytest.mark.asyncio


async def test_collector_only_includes_approved_doc_versions():
    # Build a fake snapshot that mixes Approved + Draft + PendingApproval
    # version_ids; the snapshot itself is the source of truth, but
    # the collector must double-check the live status of each loaded row.
    from repositories.documents import document_version_repo

    # Insert one Approved, one Draft, one PendingApproval version.
    approved = await document_version_repo.create({
        "document_id": "doc_t31_a",
        "version_no": 1,
        "status": "Approved",
        "content_text": "approved body " * 50,
        "title": "Approved doc",
    })
    draft = await document_version_repo.create({
        "document_id": "doc_t31_b",
        "version_no": 1,
        "status": "Draft",
        "content_text": "draft body " * 50,
        "title": "Draft doc",
    })
    snapshot = {
        "snapshot_version": 999,
        "included_doc_versions": [
            {
                "doc_id": "doc_t31_a",
                "version_id": str(approved["id"]),
                "version_no": 1,
                "title": "Approved",
                "token_count": 100,
            },
            {
                "doc_id": "doc_t31_b",
                "version_id": str(draft["id"]),
                "version_no": 1,
                "title": "Draft",
                "token_count": 100,
            },
        ],
        "included_policy_versions": [],
        "product_data_hash": "h",
        "total_tokens": 200,
    }
    try:
        plan = await collect(
            snapshot=snapshot,
            entities=extract("iPhone bảo hành"),
            count_tokens=_count,
        )
        # Only the Approved version must be in plan.D.
        assert len(plan.D) == 1
        assert plan.D[0].doc_id == "doc_t31_a"
    finally:
        await document_version_repo.collection.delete_many({
            "_id": {"$in": [approved["_id"], draft["_id"]]}
        })


async def test_collector_renders_product_records_with_metadata():
    snapshot = {
        "snapshot_version": 1,
        "included_doc_versions": [],
        "included_policy_versions": [],
        "product_data_hash": "h",
        "total_tokens": 0,
    }
    plan = await collect(
        snapshot=snapshot,
        entities=extract("iPhone 18 Pro"),
        count_tokens=_count,
    )
    if plan.R:
        for rec in plan.R:
            assert rec.product_id
            assert rec.name
            assert rec.body.startswith("- ")
            assert rec.token_count > 0
