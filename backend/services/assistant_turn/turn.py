"""prepare_turn / answer_turn orchestrator.

The :mod:`api.v1.assistant` route layer used to inline the entire
business pipeline (smalltalk short-circuit, overview, follow-up
resolution, pre-pricing clarification, LLM dispatch, validation,
state update, message persistence). This file pulls that logic
out of the route into a single service surface the route layer
calls without re-implementing the rules.

Two entry points:

* :func:`prepare_turn` — read-only first half. Takes the parsed
  :class:`AssistantAskRequest` and the current user, returns a
  :class:`PreparedTurn` describing what the LLM would have to
  answer. The route layer uses the ``status`` field to decide
  whether to short-circuit, ask for clarification, or hand the
  prepared prompt to the LLM.

* :func:`answer_turn` — second half. Takes the LLM's raw answer
  text and the prepared turn, runs the fact-grounding guard,
  persists the message, updates the conversation state, and
  returns the final :class:`AnswerEnvelope` the route layer
  serialises into either the JSON response or the SSE ``final``
  frame.

The orchestrator NEVER calls the LLM itself. That is a route-
layer concern (the assistant queue owns the Ollama call). The
service's job is to provide a deterministic, well-tested surface
the route layer can call.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

from bson import ObjectId

from core.database import get_database

from services.conversation_state import (
    ClarificationNeed,
    ConversationState,
    ensure_owned,
    new_conversation_id,
    resolve_followup,
    update_state_from_turn,
)

from services.context_assembly import ContextBuildOptions, build_context
from services.context_assembly.layout import split_system_and_prompt
from services.context_assembly.orchestrator import (
    ContextBudgetExceeded,
    SnapshotNotBuilt,
)
from services.context_assembly.extractor import IntentKind, extract as extract_entities

from .clarification import ClarificationDecision
from .clarification import decide as decide_clarification
from .context_budget import ContextBudgetExceeded as ServiceBudgetExceeded
from .context_budget import expected_budget, assert_within_budget
from .intents import IntentSet, TurnIntent, classify
from .overview import CatalogueSummary, render_summary_text, summary
from .pricing import PricingOutcome, QuoteRequest, compute_outcome
from .smalltalk import (
    SmalltalkDecision,
    cross_check_with_classifier,
    evaluate as evaluate_smalltalk,
    greeting_response,
    gratitude_response,
)
from .guard import GuardVerdict, evaluate as evaluate_guard

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes — the public contract the route layer consumes
# ---------------------------------------------------------------------------


@dataclass
class PreparedTurn:
    """Everything the route layer needs to decide what to do
    with a turn, produced by :func:`prepare_turn`."""

    status: str  # "ok" | "no_data" | "greeting" | "overview" | "clarification" | "snapshot_missing" | "budget_exceeded"
    conversation_id: str
    state: ConversationState
    intent_set: IntentSet
    smalltalk: SmalltalkDecision
    primary_product: Optional[Dict[str, Any]] = None
    followup_resolution: Dict[str, Any] = field(default_factory=dict)
    clarification: Optional[ClarificationDecision] = None
    build: Any = None
    f_block_text: str = ""
    prompt_text: str = ""
    system_text: str = ""
    entities: Any = None
    snapshot_version: int = 0
    latency_ms: int = 0
    error_message: str = ""
    pricing_outcome: Optional[PricingOutcome] = None
    overview_summary: Optional[CatalogueSummary] = None
    overview_text: str = ""
    followup_synthetic_query: str = ""
    primary_intent: str = TurnIntent.UNKNOWN


@dataclass
class AnswerEnvelope:
    """Final, FE-ready result of a turn. The route layer maps this
    onto either ``AssistantAskResponse`` (JSON) or the SSE
    ``final`` frame."""

    outcome: str  # "OK" | "CORRECTED" | "FALLBACK" | "NEEDS_CLARIFICATION" | "NO_DATA" | "REFUSE"
    mode: str     # "FULL_CONTEXT" | "DOS_RAG" | "FALLBACK" | "NO_DATA"
    answer: str
    citations: List[Dict[str, Any]] = field(default_factory=list)
    context_build_id: str = "unknown"
    snapshot_version: int = 1
    latency_ms: int = 0
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    ttft_ms: Optional[int] = None
    model_used: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    corrected_fields: List[Dict[str, Any]] = field(default_factory=list)
    conversation_id: Optional[str] = None
    needs_clarification: Optional[Dict[str, Any]] = None
    request_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Stage 0 — load / create the per-conversation state
# ---------------------------------------------------------------------------


async def _load_or_create_state(
    *,
    conversation_id: Optional[str],
    user: Dict[str, Any],
) -> ConversationState:
    state: Optional[ConversationState] = None
    if conversation_id:
        state = await ensure_owned(conversation_id, user)
    if state is None and conversation_id:
        state = ConversationState()
        state.conversation_id = conversation_id
    elif state is None:
        state = ConversationState()
        state.conversation_id = new_conversation_id()
    state.user_id = str(user.get("id") or user.get("_id") or "")
    state.username = user.get("username", "")
    return state


# ---------------------------------------------------------------------------
# Public entry: prepare_turn
# ---------------------------------------------------------------------------


async def prepare_turn(
    *,
    query: str,
    qty: int,
    conversation_id: Optional[str],
    user: Dict[str, Any],
    product_keywords: Optional[List[str]] = None,
) -> PreparedTurn:
    """Read-only first half of the pipeline.

    Returns a :class:`PreparedTurn` the route layer uses to decide
    whether to short-circuit (greeting/overview/clarification) or
    dispatch the LLM.
    """
    t0 = time.perf_counter()
    state = await _load_or_create_state(
        conversation_id=conversation_id, user=user,
    )

    # Stage 1 — intent classification
    intent_set = classify(query or "")
    smalltalk = cross_check_with_classifier(query or "", intent_set)

    # Stage 2 — follow-up resolution
    followup_resolution = await resolve_followup(
        state=state, raw_query=query or "",
    )

    # Stage 3 — smalltalk short-circuit (only when there is NO
    # other intent besides greeting / gratitude).
    if smalltalk.is_pure and intent_set.is_pure_smalltalk:
        # Preserve the active product state — the user may have
        # just said "thanks" mid-quote.
        latency_ms = int((time.perf_counter() - t0) * 1000)
        await _safe_update_state(
            state=state,
            raw_query=query or "",
            active_product=None,
            confirmed_storage=state.confirmed_storage,
            confirmed_color=state.confirmed_color,
            pending_clarification=state.pending_clarification,
            last_turn_kind="smalltalk",
            snapshot_version=1,
        )
        opener = (
            gratitude_response() if smalltalk.kind == "gratitude"
            else greeting_response()
        )
        return PreparedTurn(
            status="greeting",
            conversation_id=state.conversation_id,
            state=state,
            intent_set=intent_set,
            smalltalk=smalltalk,
            primary_intent=intent_set.primary,
            overview_text=opener,
            latency_ms=latency_ms,
        )

    # Stage 4 — overview short-circuit
    if intent_set.has(TurnIntent.COUNT_OVERVIEW) and not intent_set.has_product_signal:
        ov = await summary()
        ov_text = render_summary_text(ov)
        latency_ms = int((time.perf_counter() - t0) * 1000)
        await _safe_update_state(
            state=state,
            raw_query=query or "",
            active_product=None,
            confirmed_storage=state.confirmed_storage,
            confirmed_color=state.confirmed_color,
            pending_clarification=state.pending_clarification,
            last_turn_kind="overview",
            snapshot_version=1,
        )
        return PreparedTurn(
            status="overview",
            conversation_id=state.conversation_id,
            state=state,
            intent_set=intent_set,
            smalltalk=smalltalk,
            primary_intent=intent_set.primary,
            overview_summary=ov,
            overview_text=ov_text,
            latency_ms=latency_ms,
        )

    # Stage 5 — assemble the effective query (inject resolved
    # storage + active product name when the follow-up resolver
    # was successful).
    effective_query = query or ""
    if followup_resolution.get("resolved"):
        if followup_resolution.get("storage_override"):
            tok = followup_resolution["storage_override"]
            if tok and tok.lower() not in effective_query.lower():
                effective_query = f"{effective_query} {tok}"
        active_name = (
            followup_resolution.get("active_product_name")
            or state.active_product_name
        )
        if active_name:
            for tok in active_name.split():
                t = tok.strip(" ,.;:")
                if (
                    t
                    and len(t) >= 3
                    and t.lower() not in effective_query.lower()
                ):
                    effective_query = f"{effective_query} {t}"

    # Stage 6 — build the context.
    product_keywords_override = list(product_keywords or [])
    if followup_resolution.get("resolved") and followup_resolution.get("active_product_id"):
        pid = followup_resolution["active_product_id"]
        if pid not in product_keywords_override:
            product_keywords_override.append(pid)

    try:
        build = await build_context(
            ContextBuildOptions(
                query=effective_query,
                qty=int(qty or 1),
                product_keywords=(
                    product_keywords_override
                    if product_keywords_override
                    else product_keywords
                ),
            )
        )
    except SnapshotNotBuilt as exc:
        return PreparedTurn(
            status="snapshot_missing",
            conversation_id=state.conversation_id,
            state=state,
            intent_set=intent_set,
            smalltalk=smalltalk,
            primary_intent=intent_set.primary,
            error_message=str(exc),
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )
    except ContextBudgetExceeded as exc:
        return PreparedTurn(
            status="budget_exceeded",
            conversation_id=state.conversation_id,
            state=state,
            intent_set=intent_set,
            smalltalk=smalltalk,
            primary_intent=intent_set.primary,
            error_message=f"context budget exceeded: {exc}",
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    if build.mode == "NO_DATA":
        await _safe_update_state(
            state=state,
            raw_query=query or "",
            active_product=None,
            confirmed_storage=(
                followup_resolution.get("storage_override")
                if followup_resolution.get("resolved")
                else state.confirmed_storage
            ),
            confirmed_color=state.confirmed_color,
            pending_clarification=None,
            last_turn_kind="followup_no_data",
            snapshot_version=int(build.snapshot_version or 0),
        )
        return PreparedTurn(
            status="no_data",
            conversation_id=state.conversation_id,
            state=state,
            intent_set=intent_set,
            smalltalk=smalltalk,
            build=build,
            primary_intent=intent_set.primary,
            followup_resolution=followup_resolution,
            snapshot_version=int(build.snapshot_version or 0),
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    # Stage 6.5 — code-based budget lock.
    # The user named a price range and the collector's R-block came
    # back empty because no keyword-matched product had a variant
    # inside that range. The LLM is NEVER called here: we render a
    # deterministic answer that names the user's brand/category
    # constraint and tells them no product exists in that budget.
    # This prevents the failure mode where the LLM reads the
    # full-context C-block, sees an out-of-budget product, and
    # suggests it anyway. (Master context §5.)
    if bool(getattr(build, "budget_no_match", False)):
        # Build a short answer that ONLY mentions the brand /
        # category / price range the user named. No specific
        # product, no price, no spec. State the gap; let the user
        # widen the budget or pick another brand.
        ents = extract_entities(effective_query)
        brand = ""
        if primary_product is None:
            for seg in build.segments:
                if getattr(seg, "source_type", None) != "product":
                    continue
                seg_title = getattr(seg, "title", None) or ""
                seg_brand = getattr(seg, "title", None) or ""
                # The R-block was empty so this branch is unlikely
                # to fire, but keep a sane fallback.
                brand = seg_brand or seg_title
                break
        budget_text = ""
        if ents.has_budget:
            lo = ents.budget_min
            hi = ents.budget_max
            if lo and hi:
                budget_text = f"từ {lo:,} đến {hi:,} VND".replace(",", ".")
            elif hi:
                budget_text = f"dưới {hi:,} VND".replace(",", ".")
            elif lo:
                budget_text = f"trên {lo:,} VND".replace(",", ".")
        if not budget_text:
            budget_text = "ngân sách đã nêu"
        brand_text = brand if brand else "sản phẩm bạn tìm"
        answer = (
            f"Hiện không có {brand_text} nào trong khoảng {budget_text}. "
            "Anh/chị có thể mở rộng ngân sách hoặc chọn hãng/danh mục "
            "khác để mình hỗ trợ thêm."
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        await _safe_update_state(
            state=state,
            raw_query=query or "",
            active_product=None,
            confirmed_storage=state.confirmed_storage,
            confirmed_color=state.confirmed_color,
            pending_clarification=None,
            last_turn_kind="budget_no_match",
            snapshot_version=int(build.snapshot_version or 0),
        )
        return PreparedTurn(
            status="budget_no_match",
            conversation_id=state.conversation_id,
            state=state,
            intent_set=intent_set,
            smalltalk=smalltalk,
            build=build,
            primary_intent=intent_set.primary,
            followup_resolution=followup_resolution,
            overview_text=answer,
            snapshot_version=int(build.snapshot_version or 0),
            latency_ms=latency_ms,
        )

    # Stage 7 — clarification check.
    entities = extract_entities(effective_query)
    intent_pricing = IntentKind.PRICING in entities.intents
    primary_product: Optional[Dict[str, Any]] = None
    for seg in build.segments:
        if getattr(seg, "source_type", None) != "product":
            continue
        pid = getattr(seg, "source_id", None)
        if not pid:
            continue
        seg_variants = getattr(seg, "variants", None) or []
        primary_product = {
            "id": pid,
            "_id": pid,
            "name": getattr(seg, "title", None) or "",
            "variants": seg_variants,
        }
        break

    clarification: ClarificationDecision = decide_clarification(
        product=primary_product,
        storage=list(entities.storage or []),
        color=list(entities.colors or []),
        intent_pricing=intent_pricing,
        confirmed_storage=state.confirmed_storage,
        confirmed_color=state.confirmed_color,
    )

    # When the user is doing a follow-up price question on the same
    # already-active product, skip the storage-clarification short-circuit
    # so the LLM can answer directly with the price (e.g. "giá 8tr à?").
    # IMPORTANT: only skip when the user actually CONFIRMED a variant in
    # a prior turn (``confirmed_storage`` is set). If the bot only
    # PROPOSED a variant and the user said "giá 8tr à?", the question is
    # a confirmation/clarification, not an agreement. Without this guard
    # the pipeline would skip the variant check on a fresh product, and
    # the LLM would quote a price for whichever variant happens to be
    # first in the catalogue.
    skip_clarification = (
        clarification.needs_clarification
        and intent_pricing
        and state.active_product_id
        and state.confirmed_storage is not None
        and primary_product is not None
        and str(primary_product.get("id") or primary_product.get("_id") or "")
        == state.active_product_id
    )

    if clarification.needs_clarification and intent_pricing and not skip_clarification:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        await _safe_update_state(
            state=state,
            raw_query=query or "",
            active_product=primary_product,
            confirmed_storage=(
                entities.storage[0] if entities.storage else state.confirmed_storage
            ),
            confirmed_color=(
                entities.colors[0] if entities.colors else state.confirmed_color
            ),
            pending_clarification=clarification.field,
            last_turn_kind="pricing",
            snapshot_version=int(build.snapshot_version or 0),
        )
        return PreparedTurn(
            status="clarification",
            conversation_id=state.conversation_id,
            state=state,
            intent_set=intent_set,
            smalltalk=smalltalk,
            primary_product=primary_product,
            followup_resolution=followup_resolution,
            clarification=clarification,
            build=build,
            entities=entities,
            primary_intent=intent_set.primary,
            snapshot_version=int(build.snapshot_version or 0),
            latency_ms=latency_ms,
        )

    # Stage 8 — split prompt into system + user halves.
    system_rules, user_content = split_system_and_prompt(build.C)
    f_block_text = _extract_f_block(build.C)

    return PreparedTurn(
        status="ok",
        conversation_id=state.conversation_id,
        state=state,
        intent_set=intent_set,
        smalltalk=smalltalk,
        primary_product=primary_product,
        followup_resolution=followup_resolution,
        clarification=None,
        build=build,
        f_block_text=f_block_text,
        prompt_text=user_content,
        system_text=system_rules or "",
        entities=entities,
        snapshot_version=int(build.snapshot_version or 0),
        latency_ms=int((time.perf_counter() - t0) * 1000),
        primary_intent=intent_set.primary,
        followup_synthetic_query=effective_query,
    )


# ---------------------------------------------------------------------------
# Public entry: answer_turn
# ---------------------------------------------------------------------------


async def answer_turn(
    *,
    prepared: PreparedTurn,
    llm_answer: str,
    llm_ok: bool,
    llm_prompt_tokens: Optional[int] = None,
    llm_completion_tokens: Optional[int] = None,
    llm_ttft_ms: Optional[int] = None,
    llm_model_used: Optional[str] = None,
    llm_error_class: Optional[str] = None,
    user: Dict[str, Any],
    query: str,
    qty: int,
    request_id: Optional[str] = None,
) -> AnswerEnvelope:
    """Run the second half of the pipeline on the LLM's draft.

    Steps:

    1. Cross-check the draft against the snapshot via the
       fact-grounding guard.
    2. If the LLM was unavailable, fall back to the canonical
       rule-engine message.
    3. Update the conversation state.
    4. Return the :class:`AnswerEnvelope` the route layer
       serialises.
    """
    fallback_body = (
        "Hệ thống tạm thời chưa soạn được câu trả lời. "
        "Dữ liệu đã tra cứu được hiển thị bên dưới."
    )

    # Code-based budget lock — the orchestrator already rendered a
    # deterministic answer. We surface it as NO_DATA so the FE
    # shows a banner instead of treating the missing-budget as a
    # bot failure. The LLM is NEVER called on this branch.
    if prepared.status == "budget_no_match":
        envelope = AnswerEnvelope(
            outcome="NO_DATA",
            mode=getattr(prepared.build, "mode", "FALLBACK") or "FALLBACK",
            answer=prepared.overview_text or fallback_body,
            citations=[],
            context_build_id=str(getattr(prepared.build, "id", None) or "budget_no_match"),
            snapshot_version=prepared.snapshot_version or 1,
            warnings=["budget_no_match"],
            conversation_id=prepared.conversation_id,
            request_id=request_id,
        )
        await _safe_update_state(
            state=prepared.state,
            raw_query=query or "",
            active_product=None,
            confirmed_storage=prepared.state.confirmed_storage,
            confirmed_color=prepared.state.confirmed_color,
            pending_clarification=None,
            last_turn_kind="budget_no_match",
            snapshot_version=prepared.snapshot_version or 1,
        )
        return envelope

    if not llm_ok:
        envelope = AnswerEnvelope(
            outcome="FALLBACK",
            mode=getattr(prepared.build, "mode", "FALLBACK") or "FALLBACK",
            answer=fallback_body,
            citations=[],
            context_build_id=str(getattr(prepared.build, "id", None) or "unknown"),
            snapshot_version=prepared.snapshot_version or 1,
            warnings=[f"llm_unavailable:{llm_error_class or 'unknown'}"],
            conversation_id=prepared.conversation_id,
            request_id=request_id,
        )
        await _safe_update_state(
            state=prepared.state,
            raw_query=query or "",
            active_product=prepared.primary_product,
            confirmed_storage=(
                (prepared.entities.storage[0] if prepared.entities and prepared.entities.storage
                 else prepared.state.confirmed_storage)
            ),
            confirmed_color=(
                (prepared.entities.colors[0] if prepared.entities and prepared.entities.colors
                 else prepared.state.confirmed_color)
            ),
            pending_clarification=None,
            last_turn_kind=_intent_to_kind(prepared.primary_intent),
            snapshot_version=prepared.snapshot_version or 1,
        )
        return envelope

    guard: GuardVerdict = evaluate_guard(
        llm_answer=llm_answer or "",
        build=prepared.build,
        pricing_outcome=prepared.pricing_outcome,
        f_block_text=prepared.f_block_text,
        user_query=query or "",
    )

    if guard.refused:
        return AnswerEnvelope(
            outcome="REFUSE",
            mode=getattr(prepared.build, "mode", "FALLBACK") or "FALLBACK",
            answer=guard.body,
            citations=[],
            context_build_id=str(getattr(prepared.build, "id", None) or "refuse"),
            snapshot_version=prepared.snapshot_version or 1,
            warnings=list(guard.warnings),
            conversation_id=prepared.conversation_id,
            request_id=request_id,
        )

    body = guard.body or (llm_answer or "")
    if guard.corrected:
        outcome = "CORRECTED"
    elif guard.fallback:
        outcome = "FALLBACK"
        body = fallback_body
    else:
        outcome = "OK"

    citations = _build_citations(prepared)

    # Update state.
    await _safe_update_state(
        state=prepared.state,
        raw_query=query or "",
        active_product=prepared.primary_product,
        confirmed_storage=(
            (prepared.entities.storage[0]
             if prepared.entities and prepared.entities.storage
             else prepared.state.confirmed_storage)
        ),
        confirmed_color=(
            (prepared.entities.colors[0]
             if prepared.entities and prepared.entities.colors
             else prepared.state.confirmed_color)
        ),
        pending_clarification=None,
        last_turn_kind=_intent_to_kind(prepared.primary_intent),
        snapshot_version=prepared.snapshot_version or 1,
    )

    return AnswerEnvelope(
        outcome=outcome,
        mode=getattr(prepared.build, "mode", "FULL_CONTEXT") or "FULL_CONTEXT",
        answer=body,
        citations=citations,
        context_build_id=str(getattr(prepared.build, "id", None) or "unknown"),
        snapshot_version=prepared.snapshot_version or 1,
        prompt_tokens=llm_prompt_tokens,
        completion_tokens=llm_completion_tokens,
        ttft_ms=llm_ttft_ms,
        model_used=llm_model_used,
        warnings=list(guard.warnings),
        conversation_id=prepared.conversation_id,
        request_id=request_id,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _safe_update_state(**kwargs) -> None:
    try:
        await update_state_from_turn(**kwargs)
    except Exception as exc:  # noqa: BLE001
        logger.warning("assistant_turn.update_state_from_turn failed: %s", exc)


def _intent_to_kind(label: str) -> str:
    """Map the business-level ``TurnIntent`` onto the legacy
    ``last_turn_kind`` strings the rest of the system already
    understands.
    """
    mapping = {
        TurnIntent.PRICING: "pricing",
        TurnIntent.PROMO: "pricing",
        TurnIntent.STOCK: "stock",
        TurnIntent.POLICY_WARRANTY: "warranty",
        TurnIntent.ACCESSORY_COMPAT: "compatibility",
        TurnIntent.COMBO: "compatibility",
        TurnIntent.QUANTITY_DISCOUNT: "pricing",
    }
    return mapping.get(label, "qa")


def _build_citations(prepared: PreparedTurn) -> List[Dict[str, Any]]:
    """Build a list of plain-dict citations for the FE."""
    if not prepared.build:
        return []
    out: List[Dict[str, Any]] = []
    for seg in prepared.build.segments:
        st = getattr(seg, "source_type", None)
        if st not in ("doc", "product", "policy"):
            continue
        version_no = getattr(seg, "version_no", None)
        if version_no is None:
            if st == "product":
                version_no = 1
            else:
                continue
        text = getattr(seg, "text", None)
        excerpt: Optional[str] = None
        if text:
            cleaned = text.strip().replace("\n", " ")
            if len(cleaned) > 200:
                cleaned = cleaned[:200] + "..."
            excerpt = cleaned
        out.append({
            "source_type": {"doc": "document"}.get(st, st),
            "source_id": getattr(seg, "source_id", ""),
            "version_no": int(version_no),
            "excerpt": excerpt,
        })
    return out


_F_HEADER_RE = re.compile(
    r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]",
)
_F_SECTION_END_RE = re.compile(r"=== |\[RÀNG BUỘC")


def _extract_f_block(prompt_text: str) -> str:
    """Return the F-block (canonical facts) from a prompt.

    The F-block is bounded by the literal header marker
    ``[SỰ KIỆN ĐÃ XÁC MINH — nguồn:...]`` and the next section
    heading or the RÀNG BUỘC marker. We tolerate em-dash, en-dash
    and hyphen so the regex is robust against renderer changes.
    """
    if not prompt_text:
        return ""
    m = _F_HEADER_RE.search(prompt_text)
    if not m:
        return ""
    end_match = _F_SECTION_END_RE.search(prompt_text[m.end():])
    end = (m.end() + end_match.start()) if end_match else len(prompt_text)
    return prompt_text[m.start():end].strip()


__all__ = [
    "PreparedTurn",
    "AnswerEnvelope",
    "prepare_turn",
    "answer_turn",
]
