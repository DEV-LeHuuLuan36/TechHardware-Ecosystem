"""T3.1 — GIAI ĐOẠN 1–6 orchestrator.

Wires the five stages together and persists the result:

  extract → collect → budgeter → dos_rag → layout → pinning

This module is the ONLY public entry point. Sub-modules are private
implementation detail.

Failure modes
-------------
- BR-08: extractor returns no entities → ``NO_DATA``, ``tokens_used=0``,
  segments empty, ``C`` is a single explanatory line. The LLM MUST NOT
  be invoked; the caller decides the next step.

- BR-11: budgeter raises :class:`ContextBudgetExceeded`. The orchestrator
  re-raises it so the HTTP layer returns 500 with a clear message —
  this is a configuration error, not a runtime fallback.

- Snapshot missing: returns :class:`SnapshotNotBuilt`. HTTP layer
  returns 503 — the caller (T4.1) can rebuild and retry.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from core.local_tokenizer import LocalLlamaTokenizer

from services.context_assembly.budgeter import (
    BuildPlan,
    ContextBudgetExceeded,
    choose as budgeter_choose,
)
from services.context_assembly.collector import CollectionPlan, collect
from services.context_assembly.extractor import Entities, extract
from services.context_assembly.layout import SegmentMeta, compose
from services.context_assembly.pinning import (
    ContextBuild,
    build_metadata as pinning_build,
    persist,
)

from services.knowledge_builder import knowledge_builder

#: Sentinel mode returned by :func:`build_context` when the extractor
#: finds no signal (BR-08).
NO_DATA = "NO_DATA"


class SnapshotNotBuilt(RuntimeError):
    """Raised when no KnowledgeSnapshot exists yet (HTTP 503)."""


@dataclass
class ContextBuildOptions:
    query: str
    qty: int = 1
    product_keywords: Optional[List[str]] = None
    B_eff_override: Optional[int] = None          # only for tests
    force_mode: Optional[str] = None              # only for tests
    persist: bool = True                          # skip DB write in unit tests


async def _load_snapshot() -> Dict[str, Any]:
    snapshot = await knowledge_builder.get_latest()
    if not snapshot:
        raise SnapshotNotBuilt(
            "no knowledge snapshot exists yet; POST /knowledge/rebuild first"
        )
    return snapshot


def _pricing_result_to_dict(p: Any) -> Dict[str, Any]:
    """Serialise a :class:`PricingResult` for storage on the
    ContextBuild row (MongoDB) and for the post-validator.

    T5.9-fix — the post-validator needs the canonical numbers
    (``list_price``, ``discount_percent``, ``total_price``,
    ``unit_price_after_discount``) along with the variant scope
    so it can answer "what numbers belong to THIS question". We
    keep only the fields the validator actually reads, plus the
    traceability triple (BR-10).
    """
    if p is None:
        return {}
    if isinstance(p, dict):
        return p
    # PricingResult is a dataclass; ``asdict`` would recurse into
    # ``all_variants`` which can be large — keep just the keys the
    # validator needs.
    out: Dict[str, Any] = {
        "product_id": str(getattr(p, "product_id", "") or ""),
        "qty": int(getattr(p, "qty", 0) or 0),
        "list_price": float(getattr(p, "list_price", 0.0) or 0.0),
        "discount_percent": float(getattr(p, "discount_percent", 0.0) or 0.0),
        "data_error": bool(getattr(p, "data_error", False)),
        "discontinued": bool(getattr(p, "discontinued", False)),
    }
    unit_after = getattr(p, "unit_price_after_discount", None)
    if unit_after is not None:
        out["unit_price_after_discount"] = float(unit_after)
    total = getattr(p, "total_price", None)
    if total is not None:
        out["total_price"] = float(total)
    sv = getattr(p, "selected_variant", None)
    if isinstance(sv, dict):
        out["selected_variant"] = {
            "variant_sku": str(sv.get("variant_sku", "") or ""),
            "storage": str(sv.get("storage", "") or ""),
            "color": str(sv.get("color", "") or ""),
            "price": float(sv.get("price", 0.0) or 0.0),
        }
    # Traceability (BR-10)
    out["price_list_id"] = getattr(p, "price_list_id", None)
    out["price_list_version_no"] = getattr(p, "price_list_version_no", None)
    out["discount_policy_id"] = getattr(p, "discount_policy_id", None)
    out["discount_policy_version_no"] = getattr(p, "discount_policy_version_no", None)
    out["tier_min_qty"] = getattr(p, "tier_min_qty", None)
    out["tier_max_qty"] = getattr(p, "tier_max_qty", None)
    return out


def _safe_count_tokens(text: str) -> int:
    """Count tokens for ``text`` using the real Llama-3.1 BPE tokenizer.

    Used only by :func:`_NO_DATA_build` to label the BR-08 stub
    segment with a ``token_count`` that matches the units
    :class:`LocalLlamaTokenizer` uses everywhere else (so the
    pinned ``tokens_used`` for a NO_DATA build is comparable to
    other builds — same units, same calibration).

    The previous implementation used ``len(text) // 4`` (a heuristic
    that drifted 10-40% from the real count on Vietnamese prose).
    It is gone.
    """
    if not text:
        return 0
    return LocalLlamaTokenizer.count(text)


def _NO_DATA_build(query: str) -> ContextBuild:
    """Build the BR-08 stub when no entities can be extracted."""
    body = (
        "Không trích xuất được thực thể nào từ câu hỏi.\n"
        "Hệ thống không gọi trợ lý trong trường hợp này. "
        "Vui lòng diễn đạt rõ hơn tên sản phẩm, mã SKU, "
        "hoặc ý định (tương thích / giá / bảo hành / tồn kho)."
    )
    seg = SegmentMeta(
        source_type="fact",
        source_id="no_data_marker",
        version_no=None,
        original_order_index=1,
        token_count=_safe_count_tokens(body),
        title="NO_DATA marker",
    )
    return ContextBuild(
        snapshot_version=0,
        mode=NO_DATA,
        token_budget=0,
        tokens_used=seg.token_count,
        segments=[seg],
        build_latency_ms=0,
        query=query,
        C=body,
        F_size=0,
        R_size=0,
        P_size=0,
        D_size=0,
    )


async def build_context(options: ContextBuildOptions) -> ContextBuild:
    """Top-level orchestrator.

    Steps (PHAN_TICH_THIET_KE_v2.md §7.3):

        1. extract(query) → Entities
        2. if no signal → return NO_DATA build
        3. collect(snapshot, entities) → CollectionPlan (F + R + P + D candidates)
        4. budgeter.choose(plan) → BuildPlan (FULL_CONTEXT or DOS_RAG)
        5. layout.compose(build, query) → (C, segments)
        6. pinning.build_metadata + persist → ContextBuild (DB row)
    """
    t0 = time.perf_counter()

    # ---- Stage 1: extract
    entities: Entities = extract(options.query)
    if not entities.has_signal:
        build = _NO_DATA_build(options.query)
        build.build_latency_ms = int((time.perf_counter() - t0) * 1000)
        if options.persist and build.id is None:
            # We don't persist NO_DATA to keep the audit trail small —
            # it's a user-input issue, not a system decision.
            pass
        return build

    # ---- Stage 1.5: snapshot
    snapshot = await _load_snapshot()

    # ---- Stage 3: collect
    plan_in: CollectionPlan = await collect(
        snapshot=snapshot,
        entities=entities,
        # Use the SAME real BPE counter as :func:`build_metadata` so
        # F/R/P/D ``token_count`` values are in the same units as the
        # final ``tokens_used``. Heuristic len/4 was good enough for
        # NAS metric consistency (T0.1a) but loses the
        # ``tokens(C) <= B_eff`` invariant once ``C`` is counted
        # with a real BPE downstream.
        count_tokens=LocalLlamaTokenizer.count,
        product_keywords_hint=options.product_keywords,
    )

    if not plan_in.has_signal and not plan_in.F:
        # No data anywhere — same NO_DATA path.
        build = _NO_DATA_build(options.query)
        build.build_latency_ms = int((time.perf_counter() - t0) * 1000)
        return build

    # ---- Stage 4: budget
    B_eff = options.B_eff_override or 0
    if not B_eff:
        from config.llm import B_EFF
        B_eff = B_EFF
    try:
        build_plan: BuildPlan = budgeter_choose(
            plan_in,
            B_eff=B_eff,
            # Match the counter used for ``F_size/R_size/P_size/D_size``
            # above so the budgeter's reserve uses the same units as
            # the collector. ``choose`` itself only uses this for
            # segment-level cost; the section-level reserve uses
            # ``LocalLlamaTokenizer`` directly.
            count_tokens=LocalLlamaTokenizer.count,
            query=options.query,
        )
    except ContextBudgetExceeded:
        # Bubble up — caller decides what to do.
        raise

    # ---- Stage 5: layout
    C, segments = compose(build_plan, query=options.query)

    # ---- Stage 6: pinning
    # ``build_metadata`` re-tokenises ``C`` once with the real BPE so
    # ``tokens_used`` is grounded in the final prompt string. We do
    # NOT pass a precomputed value — the orchestrator's job is to
    # produce ``C``; pinning owns the truthful accounting.
    C_tokens_for_plan = LocalLlamaTokenizer.count(C)
    D_size = sum(s.token_count for s in build_plan.D_segments)
    # T4.1 BR-10 fix — capture an immutable policy snapshot from
    # the BuildPlan's P-list (which was sourced from CollectionPlan.P
    # in the collector) and persist it into ``context_builds``. The
    # trace endpoint and the citation panel read this snapshot
    # instead of the live ``discount_policies`` collection.
    policy_snapshots: List[Dict[str, Any]] = []
    for p in build_plan.P or []:
        approved_at = p.approved_at
        snapshot_entry: Dict[str, Any] = {
            "policy_id": str(p.policy_id),
            "version_no": int(p.version_no),
            "title": str(p.title),
            "tiers": list(p.tiers or []),
        }
        if approved_at is not None:
            snapshot_entry["approved_at"] = approved_at
        policy_snapshots.append(snapshot_entry)
    build = pinning_build(
        snapshot_version=build_plan.snapshot_version,
        mode=build_plan.mode,
        B_eff=build_plan.B_eff,
        C=C,
        C_tokens=C_tokens_for_plan,
        segments=segments,
        query=options.query,
        F_size=build_plan.F_tokens,
        R_size=build_plan.R_tokens,
        P_size=build_plan.P_tokens,
        D_size=D_size,
        build_latency_ms=int((time.perf_counter() - t0) * 1000),
        policy_snapshots=policy_snapshots,
        # T5.9-fix — the structured pricing data the post-validator
        # needs for VND/% matching. Serialised as plain dicts here
        # so the row survives MongoDB round-trips (PricingResult is
        # not BSON-friendly).
        F_pricing_results=[
            _pricing_result_to_dict(p) for p in (build_plan.F_pricing_results or [])
        ],
    )
    if options.persist:
        await persist(build)
    return build


__all__ = [
    "build_context",
    "ContextBuild",
    "ContextBuildOptions",
    "NO_DATA",
    "SnapshotNotBuilt",
    "ContextBudgetExceeded",
]
