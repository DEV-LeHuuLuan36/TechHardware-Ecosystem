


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

                           
NO_DATA = "NO_DATA"

class SnapshotNotBuilt(RuntimeError):
    """Raised when no KnowledgeSnapshot exists yet (HTTP 503)."""

@dataclass
class ContextBuildOptions:
    query: str
    qty: int = 1
    product_keywords: Optional[List[str]] = None
    pinned_product_ids: Optional[List[str]] = None
    B_eff_override: Optional[int] = None
    force_mode: Optional[str] = None
    persist: bool = True
    is_followup_budget: bool = False
    budget_min_override: Optional[int] = None
    budget_max_override: Optional[int] = None

async def _load_snapshot() -> Dict[str, Any]:
    snapshot = await knowledge_builder.get_latest()
    if not snapshot:
        raise SnapshotNotBuilt(
            "no knowledge snapshot exists yet; POST /knowledge/rebuild first"
        )
    return snapshot

def _pricing_result_to_dict(p: Any) -> Dict[str, Any]:


    if p is None:
        return {}
    if isinstance(p, dict):
        return p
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
                          
    out["price_list_id"] = getattr(p, "price_list_id", None)
    out["price_list_version_no"] = getattr(p, "price_list_version_no", None)
    out["discount_policy_id"] = getattr(p, "discount_policy_id", None)
    out["discount_policy_version_no"] = getattr(p, "discount_policy_version_no", None)
    out["tier_min_qty"] = getattr(p, "tier_min_qty", None)
    out["tier_max_qty"] = getattr(p, "tier_max_qty", None)
    return out

def _safe_count_tokens(text: str) -> int:


    if not text:
        return 0
    return LocalLlamaTokenizer.count(text)

def _NO_DATA_build(query: str) -> ContextBuild:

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

    Steps:

        1. extract(query) → Entities
        2. if no signal → return NO_DATA build
        3. collect(snapshot, entities) → CollectionPlan (F + R + P + D candidates)
        4. budgeter.choose(plan) → BuildPlan (FULL_CONTEXT or DOS_RAG)
        5. layout.compose(build, query) → (C, segments)
        6. pinning.build_metadata + persist → ContextBuild (DB row)
    """
    t0 = time.perf_counter()

    entities: Entities = extract(options.query)
    if options.is_followup_budget:
        entities.is_followup_budget = True
    # A caller that already knows the quantity (a bulk-quote tool, a
    # revision turn) states it outside the query text, so the extracted
    # value would silently fall back to 1 and the Rule Engine would
    # price a single unit.
    if options.qty and options.qty >= 1 and not entities.qty_explicit:
        entities.qty = int(options.qty)
        entities.qty_explicit = True
    if options.budget_min_override is not None and entities.budget_min is None:
        entities.budget_min = options.budget_min_override
    if options.budget_max_override is not None and entities.budget_max is None:
        entities.budget_max = options.budget_max_override
    _delta = getattr(entities, "budget_delta", None)
    if _delta:
        if entities.budget_min is None and entities.budget_max is None:
            if options.budget_min_override is not None:
                entities.budget_min = max(options.budget_min_override + _delta, 0)
            if options.budget_max_override is not None:
                entities.budget_max = max(options.budget_max_override + _delta, 0)
        else:
            if entities.budget_min is not None:
                entities.budget_min = max(entities.budget_min + _delta, 0)
            if entities.budget_max is not None:
                entities.budget_max = max(entities.budget_max + _delta, 0)
    if not entities.has_signal:
        if not _delta:
            build = _NO_DATA_build(options.query)
            build.build_latency_ms = int((time.perf_counter() - t0) * 1000)
            if options.persist and build.id is None:
                pass
            return build

    snapshot = await _load_snapshot()

    from core.database import get_database
    current_docx_session: Optional[Dict[str, Any]] = None
    try:
        current_docx_session = await get_database()["docx_sessions"].find_one(
            {"status": "Current"}
        )
    except Exception:
        current_docx_session = None
    if not current_docx_session:
        raise SnapshotNotBuilt(
            "no DOCX session with status='Current' exists; rebuild the "
            "knowledge snapshot after approving a session before "
            "calling /api/v1/assistant/ask"
        )
    effective_session_id: str = str(current_docx_session.get("_id") or "")
    plan_in: CollectionPlan = await collect(
        snapshot=snapshot,
        entities=entities,
        count_tokens=LocalLlamaTokenizer.count,
        product_keywords_hint=options.product_keywords,
        current_session_id=effective_session_id,
        pinned_product_ids=options.pinned_product_ids,
    )

    if not plan_in.has_signal and not plan_in.F:
        build = _NO_DATA_build(options.query)
        build.build_latency_ms = int((time.perf_counter() - t0) * 1000)
        return build

    B_eff = options.B_eff_override or 0
    if not B_eff:
        from config.llm import B_EFF
        B_eff = B_EFF
    try:
        build_plan: BuildPlan = budgeter_choose(
            plan_in,
            B_eff=B_eff,
            count_tokens=LocalLlamaTokenizer.count,
            query=options.query,
        )
    except ContextBudgetExceeded:
        raise

    C, segments = compose(build_plan, query=options.query)

    C_tokens_for_plan = LocalLlamaTokenizer.count(C)
    D_size = sum(s.token_count for s in build_plan.D_segments)
                                                                   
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
        F_pricing_results=[
            _pricing_result_to_dict(p) for p in (build_plan.F_pricing_results or [])
        ],
        budget_no_match=bool(getattr(build_plan, "budget_no_match", False)),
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
