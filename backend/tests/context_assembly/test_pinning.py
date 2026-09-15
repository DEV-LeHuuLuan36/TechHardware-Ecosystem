"""T3.1 — tests for :mod:`services.context_assembly.pinning`.

Verifies:

  - Every included segment carries ``version_no`` (NFR-06) when
    source_type is doc/policy (fact/product may have null).
  - ``snapshot_version`` is recorded.
  - The persisted row round-trips through the repo.
"""
from __future__ import annotations

import pytest

from services.context_assembly.pinning import (
    ContextBuild,
    build_metadata,
    persist,
)


pytestmark = pytest.mark.asyncio


def _seg(source_type: str, version_no, token_count=10, oi=1, source_id="x") -> dict:
    return {
        "source_type": source_type,
        "source_id": source_id,
        "version_no": version_no,
        "original_order_index": oi,
        "token_count": token_count,
    }


def _build() -> ContextBuild:
    metas = [
        _seg("doc", 1, source_id="doc1"),
        _seg("product", None, source_id="prod1"),
        _seg("policy", 2, source_id="pol1"),
        _seg("fact", None, source_id="f1"),
    ]
    from services.context_assembly.layout import SegmentMeta
    metas_objs = [SegmentMeta(**m) for m in metas]
    return build_metadata(
        snapshot_version=7,
        mode="FULL_CONTEXT",
        B_eff=13884,
        C="hello prompt",
        C_tokens=10,
        segments=metas_objs,
        query="q",
        F_size=10,
        R_size=10,
        P_size=10,
        D_size=10,
        build_latency_ms=42,
    )


def test_build_metadata_carries_snapshot_version():
    b = _build()
    assert b.snapshot_version == 7
    assert b.mode == "FULL_CONTEXT"
    assert b.build_latency_ms == 42


def test_doc_and_policy_segments_have_version_no():
    b = _build()
    for m in b.segments:
        if m.source_type in ("doc", "policy"):
            assert m.version_no is not None


@pytest.mark.usefixtures("clean_db")
async def test_persist_roundtrip():
    b = _build()
    saved = await persist(b)
    assert saved.id
    # Read back from repo.
    from repositories.context_builds import context_build_repo
    rows = await context_build_repo.list_for_snapshot(7)
    assert any(r["id"] == saved.id for r in rows)
