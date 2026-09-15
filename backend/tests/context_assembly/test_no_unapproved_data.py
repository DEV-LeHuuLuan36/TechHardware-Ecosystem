"""T3.1 — verify NFR-08: no Draft/PendingApproval document ever
lands in a built context.
"""
from __future__ import annotations

import pytest

from services.context_assembly.orchestrator import (
    ContextBuildOptions,
    build_context,
)


pytestmark = pytest.mark.asyncio


async def test_only_approved_versions_in_D():
    from repositories.documents import document_version_repo

    approved = await document_version_repo.create({
        "document_id": "doc_t31_brand_a",
        "version_no": 1,
        "status": "Approved",
        "content_text": "Approved content " * 100,
        "title": "Approved",
    })
    draft = await document_version_repo.create({
        "document_id": "doc_t31_brand_d",
        "version_no": 1,
        "status": "Draft",
        "content_text": "Draft content " * 100,
        "title": "Draft",
    })
    pending = await document_version_repo.create({
        "document_id": "doc_t31_brand_p",
        "version_no": 1,
        "status": "PendingApproval",
        "content_text": "Pending content " * 100,
        "title": "Pending",
    })
    snapshot = {
        "snapshot_version": 99,
        "included_doc_versions": [
            {
                "doc_id": "doc_t31_brand_a",
                "version_id": str(approved["id"]),
                "version_no": 1,
                "title": "Approved",
                "token_count": 100,
            },
            {
                "doc_id": "doc_t31_brand_d",
                "version_id": str(draft["id"]),
                "version_no": 1,
                "title": "Draft",
                "token_count": 100,
            },
            {
                "doc_id": "doc_t31_brand_p",
                "version_id": str(pending["id"]),
                "version_no": 1,
                "title": "Pending",
                "token_count": 100,
            },
        ],
        "included_policy_versions": [],
        "product_data_hash": "h",
        "total_tokens": 300,
    }
    from unittest.mock import patch
    try:
        async def fake_load_snapshot():
            return snapshot
        with patch(
            "services.context_assembly.orchestrator._load_snapshot",
            side_effect=fake_load_snapshot,
        ):
            build = await build_context(
                ContextBuildOptions(
                    query="iPhone bảo hành",
                    B_eff_override=20_000,
                    persist=False,
                )
            )
        doc_segs = [s for s in build.segments if s.source_type == "doc"]
        # Only the Approved version is in the build.
        assert any(s.source_id == "doc_t31_brand_a" for s in doc_segs)
        assert not any(s.source_id == "doc_t31_brand_d" for s in doc_segs)
        assert not any(s.source_id == "doc_t31_brand_p" for s in doc_segs)
    finally:
        await document_version_repo.collection.delete_many({
            "_id": {"$in": [approved["_id"], draft["_id"], pending["_id"]]}
        })
