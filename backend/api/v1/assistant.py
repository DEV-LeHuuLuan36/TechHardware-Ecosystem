"""T3.2 — HTTP entry point for the Sales assistant.

``POST /api/v1/assistant/ask`` wires the T3.1 Context Assembly Algorithm
together with the T3.2 LLM Gateway. The endpoint is intentionally thin:

    1. Build context via ``services.context_assembly.build_context``
       (returns a ``ContextBuild`` carrying mode, tokens, segments, etc.).
    2. If mode is ``NO_DATA`` (BR-08) we do NOT call the LLM. We return
       an empty ``answer`` with ``outcome="NO_DATA"`` and the snapshot
       version the build ran against.
    3. Otherwise we hand the composed prompt ``C`` to ``llm_gateway.ask``.
       On ``ok=True`` we return ``outcome="OK"``; on ``ok=False`` we
       render the deterministic Rule-Engine fallback response and
       return ``outcome="FALLBACK"``.

The endpoint never raises out of ``ask()`` (the gateway swallows all
transport errors) and never invokes the LLM when BR-08 fires — those
two properties together cover NFR-10 and BR-08.
"""
from __future__ import annotations

import re
import time
from datetime import datetime
from typing import Any

from core.security import get_current_user
from fastapi import APIRouter, Depends, HTTPException, status
from repositories.documents import audit_log_repo
from schemas import (
    AssistantAskRequest,
    AssistantAskResponse,
    AssistantCitation,
)
from services.answer_validator import (
    ValidationFinding,
    validate_answer,
)
from services.llm_gateway import LLMRequest, llm_gateway

router = APIRouter(prefix="/assistant", tags=["assistant"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

#: Deterministic, language-stable Rule-Engine fallback message. Returned
#: verbatim when the LLM is unavailable. Kept short on purpose — the
#: assistant UI surfaces this as a banner, not a long reply.
_RULE_ENGINE_FALLBACK_BODY = (
    "Hiện tại hệ thống AI chưa thể trả lời câu hỏi này (Ollama offline "
    "hoặc quá timeout). Sales vui lòng tra cứu trực tiếp trong kho "
    "tri thức hoặc dùng Rule Engine đã được chứng nhận để hỗ trợ khách. "
    "Mọi số liệu vẫn khớp với Rule Engine và bảo hành theo hợp đồng."
)


#: T3.3 - extract the F-block text from the full context prompt. The
#: F-block is bounded by the literal header
#: ``[SỰ KIỆN ĐÃ XÁC MINH — nguồn: ...]`` and the next ``=== ... ===``
#: marker (or end-of-string). We don't extend T3.1's ``ContextBuild``
#: to carry a separate ``F_text`` field (out of T3.3 scope), so the
#: validator pulls it out of ``build.C`` here.
_F_HEADER_RE = re.compile(
    r"\[SỰ KIỆN ĐÃ XÁC MINH — nguồn:([^\]]+)\]",
)
_F_SECTION_END_RE = re.compile(r"=== |\[RÀNG BUỘC")


def _extract_f_block(prompt_text: str) -> str:
    """Pull out the verbatim F-block from ``prompt_text``.

    Returns ``""`` if the F-block is missing (e.g. NO_DATA mode) so
    callers can pass it straight to the validator without branching.
    """
    if not prompt_text:
        return ""
    m = _F_HEADER_RE.search(prompt_text)
    if not m:
        return ""
    start = m.start()
    end_match = _F_SECTION_END_RE.search(prompt_text, m.end())
    end = end_match.start() if end_match else len(prompt_text)
    return prompt_text[start:end].strip()


def _corrections_to_contract_fields(
    findings: list[ValidationFinding],
) -> list[dict[str, Any]]:
    """Translate internal ValidationFinding rows to ``corrected_fields[]``.

    The contract requires ``{field, original_value, replaced_with}``
    per item; ``reason`` is included if present. We emit one row per
    finding that actually replaced a value (textual intervention).
    Pure warnings (no replaced_with) are NOT included - they ride in
    ``warnings[]`` instead.
    """
    out: list[dict[str, Any]] = []
    for f in findings:
        if f.replaced_with is None:
            continue
        item: dict[str, Any] = {
            "field": f.field or "unknown",
            "original_value": f.original_value,
            "replaced_with": f.replaced_with,
        }
        if f.reason:
            item["reason"] = f.reason
        out.append(item)
    return out


async def _audit_validation(
    *,
    context_build_id: str,
    user: dict[str, Any],
    findings: list[ValidationFinding],
) -> None:
    """Persist the validator's decisions into ``audit_logs``.

    We re-use the existing ``audit_logs`` collection (read by
    ``/api/v1/audit-logs``) with ``target_type='assistant_message'``.
    """
    if not findings:
        return
    details: dict[str, Any] = {
        "changes": [
            {
                "rule": f.rule,
                "field": f.field,
                "original_value": f.original_value,
                "replaced_with": f.replaced_with,
                "reason": f.reason,
            }
            for f in findings
        ]
    }
    entry = {
        "actor_username": user.get("username", ""),
        "actor_role": user.get("role", ""),
        "action": "post_validator_can_thiep",
        "target_type": "assistant_message",
        "target_id": str(context_build_id),
        "details": details,
        "created_at": datetime.utcnow(),
    }
    try:
        await audit_log_repo.create(entry)
    except Exception:
        # We never want a logging failure to bubble up into the
        # response - the validator's outcome is already baked in.
        pass


def _build_citations(segments: list[Any]) -> list[AssistantCitation]:
    """Map CAA segments to the contract's citation objects.

    Segments come from ``ContextBuild.segments`` and have ``source_type``
    in {'doc', 'product', 'policy', 'fact'}. The contract schema only
    allows 'document' | 'product' | 'policy', so 'fact' segments are
    dropped from citations (they belong to the F block, which is inlined
    in the prompt but not cited as a document).
    """
    out: list[AssistantCitation] = []
    for seg in segments:
        st = getattr(seg, "source_type", None)
        if st not in ("doc", "product", "policy"):
            continue
        version_no = getattr(seg, "version_no", None)
        # The contract requires ``version_no >= 1``. For 'product' the
        # T3.1 collector may emit version_no=None; we skip those rather
        # than fabricate a value.
        if version_no is None:
            continue
        out.append(AssistantCitation(
            source_type={"doc": "document"}.get(st, st),
            source_id=getattr(seg, "source_id", ""),
            version_no=int(version_no),
            snippet_ref=None,
            excerpt=None,
        ))
    return out


def _recommended_products_from_query(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Best-effort product chip suggestions keyed off the user query.

    NOTE: kept as a stub so the module surface is stable. The real async
    implementation is :func:`_async_recommended_products`.
    """
    return []


async def _async_recommended_products(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Async sibling of ``_recommended_products_from_query``.

    Mirrors the keyword-routing the legacy ``AIService.chat`` does so
    the assistant answer always has a product chip strip to render.
    """
    try:
        from core.database import get_database
    except Exception:  # noqa: BLE001
        return []

    db = get_database()
    if db is None:
        return []

    q = (query or "").lower()
    keywords: list[str] = []
    if "iphone" in q:
        keywords.append("iphone")
    if "ipad" in q:
        keywords.append("ipad")
    if "macbook" in q:
        keywords.append("macbook")
    if "galaxy" in q:
        keywords.append("galaxy")
    if "xiaomi" in q:
        keywords.append("xiaomi")
    if "oppo" in q:
        keywords.append("oppo")
    if "watch" in q or "đồng hồ" in q:
        keywords.append("watch")
    if "tai nghe" in q or "airpods" in q or "buds" in q:
        keywords.append("buds")
    if "ốp" in q or "case" in q:
        keywords.append("case")
    if "cáp" in q or "cable" in q:
        keywords.append("cable")
    if "sạc" in q or "charger" in q:
        keywords.append("charger")
    if "dán" in q:
        keywords.append("dán")

    if not keywords:
        return []

    try:
        # Build a regex that matches any of the keywords (case-insensitive)
        import re
        pattern = re.compile("|".join(re.escape(k) for k in keywords), re.IGNORECASE)
        cur = db["products"].find(
            {"name": {"$regex": pattern}},
            {"name": 1, "brand": 1, "slug": 1, "thumbnail": 1,
             "variants.price": 1, "model_family": 1},
        ).limit(limit)
        items = await cur.to_list(length=limit)
    except Exception:  # noqa: BLE001
        return []

    out: list[dict[str, Any]] = []
    for it in items:
        if "_id" in it:
            it["id"] = str(it.pop("_id"))
        out.append(it)
    return out


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post("/ask", response_model=AssistantAskResponse)
async def assistant_ask(
    payload: AssistantAskRequest,
    user: dict = Depends(get_current_user),
) -> AssistantAskResponse:
    """Run one end-to-end assistant ask: build context -> call LLM -> answer.

    Outcomes returned by this endpoint:
        * ``NO_DATA`` — extractor found no entities (BR-08). LLM was
          NOT called. ``answer`` is empty.
        * ``OK``      — LLM responded and the answer was returned as-is.
          (Post-Validator, T3.3, will later upgrade this to ``CORRECTED``
          when needed; T3.2 ships plain OK.)
        * ``FALLBACK`` — LLM was unreachable or timed out. We render the
          deterministic Rule-Engine message and report it as FALLBACK so
          the FE can show the appropriate banner.

    The endpoint always returns HTTP 200 with one of those outcomes;
    transport-level failures inside the gateway are caught and
    translated to FALLBACK. ``SnapshotNotBuilt`` is the one exception
    and yields HTTP 503 (the caller — T4.1 — can rebuild and retry).
    """
    t_start = time.perf_counter()

    # ----- 1. Build context (T3.1) -----------------------------------------
    from services.context_assembly import ContextBuildOptions, build_context
    from services.context_assembly.orchestrator import (
        ContextBudgetExceeded,
        SnapshotNotBuilt,
    )

    try:
        build = await build_context(
            ContextBuildOptions(
                query=payload.query,
                qty=payload.qty,
                product_keywords=payload.product_keywords,
            )
        )
    except SnapshotNotBuilt as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    except ContextBudgetExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"context budget exceeded: {exc}",
        )

    # ----- 2. NO_DATA path (BR-08) -----------------------------------------
    if build.mode == "NO_DATA":
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        return AssistantAskResponse(
            answer="",
            citations=[],
            context_build_id=str(build.id or "no_data"),
            outcome="NO_DATA",
            mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["no_entities_extracted"],
        )

    # ----- 3. Call LLM gateway (T3.2) --------------------------------------
    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=build.C,
        model=None,            # let gateway use its default
        num_predict=600,
        stream=False,
    ))

    latency_ms = int((time.perf_counter() - t_start) * 1000)
    citations = _build_citations(build.segments)
    recommended_products = await _async_recommended_products(payload.query)

    if llm_result.ok:
        # ----- T3.3 Post-Validator (BR-07 + anti-hallucination) -------
        f_block_text = _extract_f_block(build.C)
        validation = validate_answer(
            answer=llm_result.answer or "",
            build=build,
            f_block_text=f_block_text,
            citations=citations,
            llm_outcome="OK",
        )
        corrected_fields = _corrections_to_contract_fields(validation.findings)
        # Persist audit log when any textual intervention happened.
        # Pure warnings (no replaced_with) do NOT write to audit_logs.
        if corrected_fields:
            await _audit_validation(
                context_build_id=str(build.id or "unknown"),
                user=user,
                findings=validation.findings,
            )
        response_warnings: list[str] = list(validation.warnings)
        response_outcome: str = "CORRECTED" if corrected_fields else "OK"
        return AssistantAskResponse(
            answer=validation.corrected_answer or "",
            citations=citations,
            context_build_id=str(build.id or "unknown"),
            outcome=response_outcome,
            mode=build.mode,                       # FULL_CONTEXT | DOS_RAG
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            prompt_tokens=llm_result.prompt_tokens,
            completion_tokens=llm_result.completion_tokens,
            ttft_ms=llm_result.ttft_ms,
            model_used=llm_result.model_used,
            warnings=response_warnings,
            recommended_products=recommended_products,
            corrected_fields=corrected_fields,
        )

    # ----- 4. FALLBACK path (LLM unavailable / timeout / error) -----------
    return AssistantAskResponse(
        answer=_RULE_ENGINE_FALLBACK_BODY,
        citations=citations,
        context_build_id=str(build.id or "unknown"),
        outcome="FALLBACK",
        mode="FALLBACK",
        snapshot_version=int(build.snapshot_version or 0) or 1,
        latency_ms=latency_ms,
        prompt_tokens=llm_result.prompt_tokens,
        completion_tokens=llm_result.completion_tokens,
        ttft_ms=None,
        model_used=llm_result.model_used,
        warnings=[f"llm_unavailable:{llm_result.error_class or 'unknown'}"],
        recommended_products=recommended_products,
    )
