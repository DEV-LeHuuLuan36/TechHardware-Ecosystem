"""T3.1 — full-pipeline end-to-end tests via :func:`build_context`.

Covers:

  - NO_DATA path (BR-08).
  - FULL_CONTEXT with synthetic plan.
  - DOS_RAG with synthetic plan.
  - "nhồi 200 tài liệu" (nghiemthu checkpoint).
  - tokens(C) <= B_eff (BR-11) under randomised inputs.
"""
from __future__ import annotations

import asyncio
import random
import uuid

import pytest

from services.context_assembly.orchestrator import (
    ContextBuildOptions,
    SnapshotNotBuilt,
    build_context,
)


# ----------------------------------------------------------------------
# Synthetic helpers — bypass the DB layer by monkey-patching the
# collector and the snapshot loader.
# ----------------------------------------------------------------------

class _FakeCollectionPlan:
    def __init__(self, D, F="F", R=None, P=None, F_tokens=10, R_tokens=10,
                 P_tokens=10, snapshot_version=1):
        self.D = D
        self.F = F
        self.R = R or []
        self.P = P or []
        self.F_token_count = F_tokens
        self.R_token_count = R_tokens
        self.P_token_count = P_tokens
        self.D_token_count = sum(d.token_count for d in D)
        self.snapshot_version = snapshot_version
        self.entities = None

    @property
    def has_signal(self):
        return bool(self.D) or self.F


class _FakeDoc:
    def __init__(self, oi, n_tokens, doc_id=None, version_no=1):
        self.doc_id = doc_id or f"d{oi}"
        self.version_id = f"v{oi}"
        self.version_no = version_no
        self.title = f"D{oi}"
        self.text = "lorem " * n_tokens
        self.original_order_index = oi
        self.token_count = n_tokens


def _patch_caa(monkeypatch, *, snapshot, plan_in):
    """Patch the orchestrator so we don't need MongoDB."""
    async def fake_load_snapshot():
        return snapshot
    monkeypatch.setattr(
        "services.context_assembly.orchestrator._load_snapshot",
        fake_load_snapshot,
    )

    async def fake_collect(*args, **kwargs):
        return plan_in
    monkeypatch.setattr(
        "services.context_assembly.orchestrator.collect",
        fake_collect,
    )


def _make_snapshot(n_docs: int = 0, version: int = 1) -> dict:
    return {
        "snapshot_version": version,
        "included_doc_versions": [
            {
                "doc_id": f"d{i}",
                "version_id": f"v{i}",
                "version_no": 1,
                "title": f"T{i}",
                "token_count": 10,
            }
            for i in range(n_docs)
        ],
        "included_policy_versions": [],
        "product_data_hash": "x",
        "total_tokens": 10 * n_docs,
    }


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------

pytestmark = pytest.mark.asyncio


async def test_no_data_returns_no_data_mode():
    # Query that doesn't trigger any extractor signal.
    opts = ContextBuildOptions(query="asdf qwer zxcv", persist=False)
    build = await build_context(opts)
    assert build.mode == "NO_DATA"
    # BR-08: tokens_used is non-zero only because of the marker text;
    # the orchestrator MUST NOT have called into the snapshot/collector.
    assert build.snapshot_version == 0


async def test_full_context_when_plan_fits(monkeypatch):
    monkeypatch.setattr(
        "services.context_assembly.orchestrator._safe_count_tokens",
        lambda text: max(len(text) // 4, 1) if text else 0,
    )
    plan = _FakeCollectionPlan(
        D=[_FakeDoc(1, 100), _FakeDoc(2, 100)],
        F_tokens=10, R_tokens=10, P_tokens=10,
        snapshot_version=1,
    )
    _patch_caa(monkeypatch, snapshot=_make_snapshot(2, version=1), plan_in=plan)
    opts = ContextBuildOptions(
        query="iPhone 18 Pro giá bao nhiêu?",
        B_eff_override=10_000,
        persist=False,
    )
    build = await build_context(opts)
    assert build.mode == "FULL_CONTEXT"
    assert build.tokens_used <= 10_000


async def test_dos_rag_when_plan_overflows(monkeypatch):
    monkeypatch.setattr(
        "services.context_assembly.orchestrator._safe_count_tokens",
        lambda text: max(len(text) // 4, 1) if text else 0,
    )
    plan = _FakeCollectionPlan(
        D=[_FakeDoc(i, 500) for i in range(1, 21)],   # 20 docs × 500 tokens
        F_tokens=10, R_tokens=10, P_tokens=10,
    )
    _patch_caa(monkeypatch, snapshot=_make_snapshot(20), plan_in=plan)
    opts = ContextBuildOptions(
        query="iPhone 18 Pro",
        B_eff_override=2000,
        persist=False,
    )
    build = await build_context(opts)
    assert build.mode == "DOS_RAG"
    assert build.tokens_used <= 2000
    # All selected segments must have version_no != None.
    doc_segments = [s for s in build.segments if s.source_type == "doc"]
    assert doc_segments
    for s in doc_segments:
        assert s.version_no is not None


async def test_200_docs_triggers_dos_rag(monkeypatch):
    """Nghiemthu checkpoint — nhồi 200 tài liệu → DOS_RAG.

    Stub the token counter so the test runs without going through Ollama.
    """
    monkeypatch.setattr(
        "services.context_assembly.orchestrator._safe_count_tokens",
        lambda text: max(len(text) // 4, 1) if text else 0,
    )
    plan = _FakeCollectionPlan(
        D=[_FakeDoc(i, 200) for i in range(1, 201)],
        F_tokens=10, R_tokens=10, P_tokens=10,
    )
    _patch_caa(monkeypatch, snapshot=_make_snapshot(200), plan_in=plan)
    opts = ContextBuildOptions(
        query="iPhone",
        B_eff_override=13884,   # real B_eff from the design doc
        persist=False,
    )
    build = await build_context(opts)
    assert build.mode == "DOS_RAG"
    # Every doc segment has a version_no.
    doc_segments = [s for s in build.segments if s.source_type == "doc"]
    for s in doc_segments:
        assert s.version_no is not None


async def test_tokens_used_always_within_b_eff(monkeypatch):
    """Property-style: randomise D sizes and verify BR-11.

    Stubs the token counter so the test runs fast and never reaches
    Ollama — the budgeter enforces the constraint deterministically.
    """
    monkeypatch.setattr(
        "services.context_assembly.orchestrator._safe_count_tokens",
        lambda text: max(len(text) // 4, 1) if text else 0,
    )
    rng = random.Random(42)
    for _ in range(5):
        n_docs = rng.randint(1, 50)
        per_doc = rng.randint(10, 300)
        plan = _FakeCollectionPlan(
            D=[_FakeDoc(i, per_doc) for i in range(1, n_docs + 1)],
            F_tokens=rng.randint(5, 50),
            R_tokens=rng.randint(5, 50),
            P_tokens=rng.randint(5, 50),
        )
        _patch_caa(monkeypatch, snapshot=_make_snapshot(n_docs), plan_in=plan)
        opts = ContextBuildOptions(
            query=f"query {uuid.uuid4().hex[:8]}",
            B_eff_override=13884,
            persist=False,
        )
        build = await build_context(opts)
        assert build.tokens_used <= 13884, \
            f"BR-11 violated: tokens_used={build.tokens_used}"


async def test_snapshot_not_built_propagates(monkeypatch):
    async def fake_load_snapshot():
        raise SnapshotNotBuilt("no snapshot")
    monkeypatch.setattr(
        "services.context_assembly.orchestrator._load_snapshot",
        fake_load_snapshot,
    )
    opts = ContextBuildOptions(
        query="iPhone 18 Pro",
        persist=False,
    )
    with pytest.raises(SnapshotNotBuilt):
        await build_context(opts)


async def test_build_latency_ms_recorded(monkeypatch):
    plan = _FakeCollectionPlan(
        D=[_FakeDoc(1, 100)],
        F_tokens=10, R_tokens=10, P_tokens=10,
    )
    _patch_caa(monkeypatch, snapshot=_make_snapshot(1), plan_in=plan)
    opts = ContextBuildOptions(
        query="iPhone", B_eff_override=5000, persist=False,
    )
    build = await build_context(opts)
    assert build.build_latency_ms >= 0
