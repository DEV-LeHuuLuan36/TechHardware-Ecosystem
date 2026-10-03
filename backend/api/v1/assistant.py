

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from core.security import get_current_user
from middleware.rate_limit import rate_limit_assistant_dep
from repositories.context_builds import context_build_repo
from repositories.documents import audit_log_repo
from repositories.messages import messages_repo
from schemas import (
    AssistantAskRequest,
    AssistantAskResponse,
    AssistantCitation,
    AssistantCitationDetail,
    AssistantCitationsResponse,
    FeedbackRequest,
    FeedbackResponse,
)
from services.answer_validator import (
    ValidationFinding,
    validate_answer,
)
from services.assistant_queue import AssistantQueue
from services.llm_gateway import LLMRequest, llm_gateway

# single global queue instance. Imported lazily by the
# streaming endpoint so unit tests that exercise ``AssistantQueue``
# in isolation do not pay for the FastAPI wiring.
_queue: AssistantQueue | None = None


def get_assistant_queue() -> AssistantQueue:
    """Return the singleton :class:`AssistantQueue`.

    Module-level singletons in Python are easy to make a mistake
    with (multiple ``AssistantQueue()`` per test file if a fixture
    reloads the module). Centralising the construction here keeps
    the contract obvious to readers.
    """
    global _queue
    if _queue is None:
        _queue = AssistantQueue()
    return _queue


router = APIRouter(prefix="/assistant", tags=["assistant"])


# ---------------------------------------------------------------------------
# /suggestions — deterministic in-context question prompts (mục 3)
#
# The Sales Portal Assistant page used to ship a hard-coded list of
# sample questions. The FE now calls this endpoint to render prompts
# that match the operator's current catalogue, drawn from 4 stable
# templates:
#
#   1. wholesale quote for a phone with a discount tier
#   2. one phone + one accessory of the same brand
#   3. warranty for a non-phone, non-accessory product
#   4. active combo rule
#
# The LLM is NOT called on this path. Output is stable per
# ``snapshot_version`` so the FE doesn't shuffle suggestions on every
# refresh. The endpoint is intentionally NOT added to the tunnel
# allowlist — only signed-in users (via get_current_user) can read it.
# ---------------------------------------------------------------------------
@router.get(
    "/suggestions",
    summary="Ranked, mode-specific in-context question prompts.",
)
async def get_assistant_suggestions(
    mode: str = Query("qa", description="qa | customer_reply | sales_script | marketing"),
    limit: int = Query(3, ge=1, le=5),
    user_id: Optional[str] = Query(None, description="Caller id; used to vary the returned set"),
    _user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    from services.assistant_suggestions import build_suggestions
    from repositories.knowledge_snapshots import knowledge_snapshot_repo

    snap = await knowledge_snapshot_repo.get_latest()
    snapshot_version = int((snap or {}).get("snapshot_version") or 0)
    return await build_suggestions(
        snapshot_version=snapshot_version,
        mode=mode,
        limit=limit,
        user_id=user_id or str(_user.get("id") or _user.get("_id") or ""),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

#: Deterministic, language-stable Rule-Engine fallback message. Returned
#: verbatim when the LLM is unavailable. Kept short on purpose — the
#: assistant UI surfaces this as a banner, not a long reply.
                                                                   
#: no compatibility rules). The numeric facts the user actually
#: cares about (price, discount, stock) are surfaced separately by
#: the Rule-Engine F-block attached to this response.
_RULE_ENGINE_FALLBACK_BODY = (
    "Hệ thống tạm thời chưa soạn được câu trả lời. "
    "Dữ liệu đã tra cứu được hiển thị bên dưới."
)


                                                                  
#: when a policy citation cannot be resolved from
#: ``context_builds.policy_snapshots`` (the build was either pinned
#: before this fix shipped, or the row was written through the NO_DATA
                                                                     
#: so the FE has a single UX for "we cannot rewind history".
_POLICY_SNAPSHOT_MISSING_EXCERPT = (
    "Ảnh chụp chính sách chưa được lưu cho câu trả lời này "
    "(bản ghi được tạo trước khi tính năng này được bật)."
)


def _format_policy_tiers_excerpt(tiers: list[dict[str, Any]]) -> str:


    parts: list[str] = []
    for t in tiers or []:
        mn = t.get("min_qty")
        mx = t.get("max_qty")
        pct = t.get("percent")
        if mn is None or pct is None:
            continue
        try:
            mn_int = int(mn)
            pct_f = float(pct)
        except (TypeError, ValueError):
            continue
        if mx is None:
            bounds = f"{mn_int}+"
        else:
            try:
                mx_int = int(mx)
            except (TypeError, ValueError):
                continue
            bounds = f"{mn_int}–{mx_int}"
        parts.append(f"bậc {bounds}: {pct_f:.1f}%")
    return "; ".join(parts) or "Chiết khấu sỉ theo số lượng"


                                                                    
#: F-block is bounded by the literal header
                                                                      
#: marker (or end-of-string). We match BOTH em-dash (— U+2014)
#: and en-dash (– U+2013) so the regex is robust against render_facts
#: changing its dash character at any point.
_F_HEADER_RE = re.compile(
    r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]",
)
_F_SECTION_END_RE = re.compile(r"=== |\[RÀNG BUỘC")


def _extract_f_block(prompt_text: str) -> str:


    if not prompt_text:
        return ""
    # Match whitespace and any of the three common dashes.
    m = re.search(r"\[SỰ KIỆN ĐÃ XÁC MINH\s*[-–—]\s*nguồn:([^\]]+)\]",
                  prompt_text)
    if not m:
        return ""
    start = m.start()
    end_match = re.search(r"=== |\[RÀNG BUỘC", prompt_text[m.end():])
    end = (m.end() + end_match.start()) if end_match else len(prompt_text)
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


def _build_citations(segments: list[Any]) -> list[tuple[AssistantCitation, float]]:


    out: list[tuple[AssistantCitation, float]] = []
    for seg in segments:
        st = getattr(seg, "source_type", None)
        if st not in ("doc", "product", "policy"):
            continue
        version_no = getattr(seg, "version_no", None)
        # The contract requires ``version_no >= 1``. For 'product' the
        # collector may emit version_no=None; we skip those rather
        # than fabricate a value.
        if version_no is None:
            continue
        title = getattr(seg, "title", None)
        text = getattr(seg, "text", None)
        # excerpt = first 200 chars of the segment text, trimmed on a
        # word boundary when possible. The FE panel renders this when
        # the user clicks a citation; long enough to be meaningful,
        # short enough to keep the response payload small.
        excerpt: str | None = None
        if text:
            excerpt = text.strip().replace("\n", " ")
            if len(excerpt) > 200:
                truncated = excerpt[:200]
                last_space = truncated.rfind(" ")
                excerpt = (truncated[:last_space] if last_space > 80 else truncated) + "..."
        bm25 = float(getattr(seg, "bm25_score", 0.0) or 0.0)
        out.append((
            AssistantCitation(
                source_type={"doc": "document"}.get(st, st),
                source_id=getattr(seg, "source_id", ""),
                version_no=int(version_no),
                snippet_ref=None,
                excerpt=excerpt,
            ),
            bm25,
        ))
    return out


def _dedupe_citations_by_source(
    items: list[tuple[AssistantCitation, float]],
) -> list[AssistantCitation]:


    if not items:
        return []

    out: list[AssistantCitation] = []
    seen: dict[tuple[str, str, int], int] = {}  # key -> output index
    for c, bm25 in items:
        key = (c.source_type, c.source_id, int(c.version_no))
        idx = seen.get(key)
        if idx is None:
            # First occurrence — copy citation (with default segment_count=1)
            # and remember its index.
            merged = c.model_copy()
            merged.segment_count = 1
            out.append(merged)
            seen[key] = len(out) - 1
            # Stash bm25 on the output for tie-breaking on later merges.
            out[-1].__dict__["_best_bm25"] = bm25
            continue
        # Subsequent occurrence — increment count, swap excerpt if this
        # segment scored higher than the current best.
        existing = out[idx]
        existing.segment_count = (existing.segment_count or 1) + 1
        prev_best = existing.__dict__.pop("_best_bm25", -1.0)
        if bm25 > prev_best:
            existing.excerpt = c.excerpt
            existing.__dict__["_best_bm25"] = bm25
        else:
            # Keep the previous best's score (already in dict).
            existing.__dict__["_best_bm25"] = prev_best

    # Strip the temporary sentinel so model_dump output is clean.
    for c in out:
        c.__dict__.pop("_best_bm25", None)
    return out


async def _enrich_citations(
    citations: list[AssistantCitation],
    *,
    context_build_id: str | None = None,
) -> list[AssistantCitationDetail]:


    if not citations:
        return []

    from bson import ObjectId

    from core.database import get_database

    db = get_database()

    # Build the policy snapshot lookup FIRST so the rest of the
    # function can stay identical for document/product citations.
    # Map (policy_id, version_no) -> snapshot dict. A missing build
    # id means no snapshot at all.
    policy_snapshot_by_key: dict[tuple[str, int], Dict[str, Any]] = {}
    snapshot_missing = context_build_id is None
    if context_build_id and db is not None:
        try:
            build_row = await context_build_repo.get_by_build_id(context_build_id)
        except Exception:
            build_row = None
        if build_row:
            for ps in build_row.get("policy_snapshots") or []:
                pid = str(ps.get("policy_id") or "")
                try:
                    vno = int(ps.get("version_no") or 0)
                except (TypeError, ValueError):
                    continue
                if not pid:
                    continue
                policy_snapshot_by_key[(pid, vno)] = ps

    if db is None:
        # No DB available — degrade to plain citations without metadata.
        # Policy citations cannot be enriched in this mode; FE gets the
        # missing-snapshot notice via title=None + the explanatory excerpt.
        out: list[AssistantCitationDetail] = []
        for c in citations:
            detail = AssistantCitationDetail(**c.model_dump())  # type: ignore[arg-type]
            if c.source_type == "policy":
                detail.excerpt = _POLICY_SNAPSHOT_MISSING_EXCERPT
            out.append(detail)
        return out

    # Bucketize by source_type to minimize the number of round-trips.
    # NOTE: ``source_id`` for "policy" is a plain STRING (e.g. "POL-SI-BAC")
    # and can NOT be parsed as ObjectId — bucket separately.
    doc_ids: list[ObjectId] = []
    product_ids: list[ObjectId] = []
    policy_ids_str: list[str] = []          # <-- string, not ObjectId
    for c in citations:
        if c.source_type == "policy":
            policy_ids_str.append(c.source_id)
        else:
            try:
                oid = ObjectId(c.source_id)
            except Exception:
                continue
            if c.source_type == "document":
                doc_ids.append(oid)
            elif c.source_type == "product":
                product_ids.append(oid)

    # --- documents: ``source_id`` here is the document parent id
    # (``documents._id``), NOT a document_version id. The segment
    # carries the version_no separately. We resolve the title from
    # ``documents`` directly, and find the matching Approved version
    # (matching version_no when available) to surface approved_at.
    title_by_doc: dict[str, str] = {}
    approved_at_by_doc_ver: dict[tuple[str, int], Any] = {}
    excerpt_by_doc_ver: dict[tuple[str, int], str] = {}
    if doc_ids:
        try:
            cursor = db["documents"].find(
                {"_id": {"$in": doc_ids}},
                {"title": 1},
            )
            async for row in cursor:
                title_by_doc[str(row["_id"])] = row.get("title") or "Tài liệu"
        except Exception:
            pass
        # approved_at + excerpt come from the matching document_versions
        # row (status=Approved at the cited version_no). The seed stores
        # ``document_id`` as a STRING (not ObjectId) so we match on the
        # string form here too.
        try:
            string_doc_ids = [str(oid) for oid in doc_ids]
            cursor = db["document_versions"].find(
                {
                    "document_id": {"$in": string_doc_ids},
                    # fix: query all non-rejected statuses, not just
                    # Approved. The cited version_no may refer to a
                    # Superseded version (e.g. v3 cited before v4 was
                    # approved); querying only Approved would return no
                    # excerpt for Superseded versions, silently losing
                    # the provenance excerpt.
                    "status": {"$in": ["Approved", "Superseded"]},
                },
                {"document_id": 1, "version_no": 1, "approved_at": 1,
                 "content_text": 1},
            )
            async for row in cursor:
                key = (str(row.get("document_id")), int(row.get("version_no") or 0))
                approved_at_by_doc_ver[key] = row.get("approved_at")
                body = (row.get("content_text") or "").strip()
                # Take first 200 chars, collapse whitespace for a clean excerpt.
                if body:
                    snippet = re.sub(r"\s+", " ", body)[:200]
                    excerpt_by_doc_ver[key] = snippet
        except Exception:
            pass

    # --- products: title is the product ``name`` (or model_family).
    title_by_product: dict[str, str] = {}
    excerpt_by_product: dict[str, str] = {}
    if product_ids:
        try:
            cursor = db["products"].find(
                {"_id": {"$in": product_ids}},
                {"name": 1, "model_family": 1, "sku": 1,
                 "short_desc": 1, "description": 1},
            )
            async for row in cursor:
                pid = str(row["_id"])
                title_by_product[pid] = (
                    row.get("name") or row.get("model_family") or row.get("sku") or "Sản phẩm"
                )
                desc = row.get("description") or row.get("short_desc") or ""
                if desc:
                    excerpt_by_product[pid] = re.sub(r"\s+", " ", desc)[:200]
        except Exception:
            pass

                                                                          
    # never from ``discount_policies``. Snapshot is keyed on
    # (policy_id, version_no); missing entries fall through to the
    # missing-snapshot notice.
    out: list[AssistantCitationDetail] = []
    for c in citations:
        enriched = AssistantCitationDetail(**c.model_dump())  # type: ignore[arg-type]
        title = None
        approved_at = None
        if c.source_type == "document":
            title = title_by_doc.get(c.source_id)
            approved_at = approved_at_by_doc_ver.get((c.source_id, int(c.version_no)))
        elif c.source_type == "product":
            title = title_by_product.get(c.source_id)
        elif c.source_type == "policy":
            snap = policy_snapshot_by_key.get((c.source_id, int(c.version_no or 0)))
            if snap:
                title = snap.get("title") or None
                approved_at = snap.get("approved_at")
                tiers = snap.get("tiers") or []
                enriched.excerpt = _format_policy_tiers_excerpt(tiers)
            else:
                # Snapshot is missing (old row, or NO_DATA path, or
                # build id wasn't supplied). Render the missing-snapshot
                # notice so the FE panel can show a clear explanation
                # instead of silently falling back to the live policy.
                if snapshot_missing:
                    enriched.excerpt = _POLICY_SNAPSHOT_MISSING_EXCERPT
                else:
                    enriched.excerpt = _POLICY_SNAPSHOT_MISSING_EXCERPT

        enriched.title = title
        if c.source_type == "policy":
            enriched.approved_at = (
                approved_at.isoformat(timespec="seconds") if approved_at else None
            )
        elif c.source_type == "document":
            enriched.approved_at = (
                approved_at.isoformat(timespec="seconds") if approved_at else None
            )
            enriched.excerpt = excerpt_by_doc_ver.get(
                (c.source_id, int(c.version_no))
            )
        elif c.source_type == "product":
            # Products do NOT have an approved_at field — they are
            # sourced directly from the catalog. Leave null.
            enriched.approved_at = None
            enriched.excerpt = excerpt_by_product.get(c.source_id)
        # Human-friendly display label = `<title> · v<n>`. Falls back to
        # the source id when the title cannot be resolved.
        display = title or c.source_id
        enriched.source_label = f"{display} · v{c.version_no}"
        out.append(enriched)
    return out


async def _persist_message(
    *,
    user: dict[str, Any],
    payload: AssistantAskRequest,
    response: AssistantAskResponse,
    conversation_id: str | None,
) -> str | None:
    """Persist one assistant response to ``messages``. Returns new id.

    Failures here MUST NOT bubble up to the user — the LLM has already
    produced a usable answer, so logging the message is a best-effort
    operation that we silently swallow.
    """
    try:
        # ``response.citations`` is a list of plain dicts (we dump from
        # AssistantCitationDetail in ``assistant`` before constructing
        # the response). Persist as-is so the FE GET /citations and
        # any future feedback payload see the same shape.
        citations_for_storage: list[dict[str, Any]] = []
        for c in (response.citations or []):
            if isinstance(c, dict):
                citations_for_storage.append(c)
            elif hasattr(c, "model_dump"):
                citations_for_storage.append(c.model_dump(exclude_none=True))
            else:
                citations_for_storage.append(dict(c))
        doc = {
            "conversation_id": conversation_id,
            "user_id": str(user.get("id") or user.get("_id") or ""),
            "username": user.get("username", ""),
            "user_role": user.get("role", ""),
            "role": "assistant",
            "query": payload.query,
            "qty": int(payload.qty),
            "content": response.answer,
            "citations": citations_for_storage,
            "context_build_id": response.context_build_id,
            "outcome": response.outcome,
            "mode": response.mode,
            "snapshot_version": int(response.snapshot_version or 0),
            "latency_ms": int(response.latency_ms or 0),
            "prompt_tokens": response.prompt_tokens,
            "completion_tokens": response.completion_tokens,
            "ttft_ms": response.ttft_ms,
            "model_used": response.model_used,
            "warnings": list(response.warnings or []),
            "corrected_fields": response.corrected_fields or [],
            "feedback": None,
        }
        created = await messages_repo.create(doc)
        return created.get("id") or (str(created["_id"]) if created.get("_id") else None)
    except Exception:
        return None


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
        # Discontinued products must never appear in
        # recommendations. Treat missing/legacy `status` field as Active
                                                                
        cur = db["products"].find(
            {
                "name": {"$regex": pattern},
                "$or": [
                    {"status": {"$exists": False}},
                    {"status": "Active"},
                ],
            },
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

async def _run_ask_pipeline(
    *,
    payload: AssistantAskRequest,
    user: dict,
) -> AsyncIterator[dict[str, Any]]:


    t_start = time.perf_counter()

                                                                             
    from services.context_assembly import ContextBuildOptions, build_context
    from services.context_assembly.layout import split_system_and_prompt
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
        yield {
            "type": "error",
            "code": "SNAPSHOT_NOT_BUILT",
            "message": str(exc),
        }
        return
    except ContextBudgetExceeded as exc:
        yield {
            "type": "error",
            "code": "CONTEXT_BUDGET_EXCEEDED",
            "message": f"context budget exceeded: {exc}",
        }
        return

    yield {
        "type": "status",
        "stage": "context",
        "mode": build.mode,
        "snapshot_version": int(build.snapshot_version or 0) or 1,
    }

                                                                             
    if build.mode == "NO_DATA":
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        no_data_resp = AssistantAskResponse(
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
        message_id = await _persist_message(
            user=user, payload=payload, response=no_data_resp,
            conversation_id=None,
        )
        if message_id:
            no_data_resp.message_id = message_id
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": no_data_resp}
        return

                                                                             
    # the rules half of the prompt is delivered as a *system*
    # message. The same text inside the user turn was read as quoted
    # material: the model answered with the banned openers verbatim and
    # echoed the question back. The retrieved data (D/R/P/F + the
    # question) stays in the user turn so block F keeps the strongest
    # retrieval position, right next to the query.
    system_rules, user_content = split_system_and_prompt(build.C)
    llm_result = await llm_gateway.ask(LLMRequest(
        prompt=user_content,
        system=system_rules or None,
        model=None,
        num_predict=600,
        stream=False,
    ))

    latency_ms = int((time.perf_counter() - t_start) * 1000)
    raw_citations = _build_citations(build.segments)
    deduped = _dedupe_citations_by_source(raw_citations)
    enriched = await _enrich_citations(deduped, context_build_id=build.id)
    citations: list[dict[str, Any]] = [c.model_dump(exclude_none=True) for c in enriched]
    recommended_products = await _async_recommended_products(payload.query)
    yield {"type": "citations", "items": citations}

    if llm_result.ok:
        f_block_text = _extract_f_block(build.C)
        # fix — pass the structured PricingResult list from the
        # build so the validator can do VND/% matching against the
        # canonical Rule-Engine numbers. The F-block text is still
        # passed for backward compatibility (and for legacy builds
                                                                  
        pricing_results = list(
            getattr(build, "F_pricing_results", []) or []
        )
        validation = validate_answer(
            answer=llm_result.answer or "",
            build=build,
            f_block_text=f_block_text,
            citations=citations,
            llm_outcome="OK",
            pricing_results=pricing_results,
        )
        corrected_fields = _corrections_to_contract_fields(validation.findings)
        if corrected_fields or validation.outcome == "FALLBACK":
            await _audit_validation(
                context_build_id=str(build.id or "unknown"),
                user=user,
                findings=validation.findings,
            )
        _validator_to_contract = {
            "PASSTHROUGH": "OK",
            "CORRECTED": "CORRECTED",
            "FALLBACK": "FALLBACK",
        }
        response_outcome: str = _validator_to_contract.get(
            validation.outcome, validation.outcome
        )
        ok_resp = AssistantAskResponse(
            answer=validation.corrected_answer or "",
            citations=citations,
            context_build_id=str(build.id or "unknown"),
            outcome=response_outcome,
            mode=build.mode,
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            prompt_tokens=llm_result.prompt_tokens,
            completion_tokens=llm_result.completion_tokens,
            ttft_ms=llm_result.ttft_ms,
            model_used=llm_result.model_used,
            warnings=list(validation.warnings),
            recommended_products=recommended_products,
            corrected_fields=corrected_fields,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=ok_resp,
            conversation_id=None,
        )
        if message_id:
            ok_resp.message_id = message_id
        yield {"type": "final", "response": ok_resp}
        return

    # ----- 4. FALLBACK path ------------------------------------------------
    fallback_resp = AssistantAskResponse(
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
    fallback_message_id = await _persist_message(
        user=user, payload=payload, response=fallback_resp,
        conversation_id=None,
    )
    if fallback_message_id:
        fallback_resp.message_id = fallback_message_id
    yield {"type": "final", "response": fallback_resp}


@router.post(
    "/ask",
    response_model=AssistantAskResponse,
    dependencies=[Depends(rate_limit_assistant_dep)],
)
async def assistant_ask(
    payload: AssistantAskRequest,
    user: dict = Depends(get_current_user),
) -> AssistantAskResponse:
    """Handle POST /assistant/ask and return the assistant answer."""

    queue = get_assistant_queue()
    user_id = str(user.get("id") or user.get("_id") or user.get("username") or "")
    final_response: AssistantAskResponse | None = None
    error_code: str | None = None
    error_message: str | None = None

    async def _upstream():
        nonlocal final_response, error_code, error_message
        async for ev in _run_ask_pipeline(payload=payload, user=user):
            if ev.get("type") == "final":
                final_response = ev["response"]
            elif ev.get("type") == "error":
                error_code = ev.get("code") or "INTERNAL_ERROR"
                error_message = ev.get("message") or "Assistant pipeline failed."
            # Stream every event so the upstream iterator matches
            # the queue contract (one event per upstream yield).
            yield ev

    async def _noop_receive():
        # The JSON endpoint never sees a client disconnect; the
        # watcher task inside the queue will sleep forever and be
        # cancelled when the request completes.
        await asyncio.sleep(3600)

    async for ev in queue.stream(
        user_id=user_id,
        upstream=_upstream,
        receive=_noop_receive,
    ):
        ev_type = ev.get("type")
        if ev_type == "error":
            code = ev.get("code") or ""
            if code == "ALREADY_RUNNING":
                # Another request from this user is already active.
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=ev,
                )
            # Other errors are forwarded into the closure for
            # transport-to-HTTP mapping below.
            error_code = code or "INTERNAL_ERROR"
            error_message = ev.get("message") or "Assistant pipeline failed."
            continue
        # Heartbeats / queue bookkeeping — discard for JSON.
        if ev_type in {"queued", "generating", "heartbeat", "done"}:
            continue
        # Upstream pipeline events flow through the closure above.
        if ev_type == "final":
            pass  # already captured by closure
        # ``status`` / ``citations`` events are dropped for the JSON
        # caller — the FE will fetch citations separately if needed.

    if error_code == "SNAPSHOT_NOT_BUILT":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=error_message,
        )
    if error_code == "CONTEXT_BUDGET_EXCEEDED":
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=error_message,
        )

    if final_response is None:
        # Defensive: the queue should always emit a ``final`` event
        # for an active caller. If we somehow get here, surface a
        # FALLBACK rather than a 200 with no body.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="assistant pipeline returned no final response",
        )
    return final_response


@router.post("/ask/stream")
async def assistant_ask_stream(
    payload: AssistantAskRequest,
    request: Request,
    user: dict = Depends(get_current_user),
    _rl: None = Depends(rate_limit_assistant_dep),
):
    """Stream the /assistant/ask response as Server-Sent Events."""

    queue = get_assistant_queue()
    user_id = str(user.get("id") or user.get("_id") or user.get("username") or "")

    async def _event_source() -> AsyncIterator[bytes]:
        async def _upstream():
            async for ev in _run_ask_pipeline(payload=payload, user=user):
                yield ev

        async for ev in queue.stream(
            user_id=user_id,
            upstream=_upstream,
            receive=request.receive,
        ):
            ev_type = ev.get("type") or "message"

            def _default(o: Any) -> Any:
                # Pydantic models must be dumped via model_dump so
                # we send a JSON object, not a ``str(model)`` repr.
                if hasattr(o, "model_dump"):
                    return o.model_dump(exclude_none=True)
                if hasattr(o, "dict"):
                    return o.dict(exclude_none=True)
                raise TypeError(
                    f"Object of type {type(o).__name__} is not JSON serializable"
                )

            data = json.dumps(ev, ensure_ascii=False, default=_default)
            yield f"event: {ev_type}\ndata: {data}\n\n".encode("utf-8")

    return StreamingResponse(
        _event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",  # disable nginx buffering if present
        },
    )


# ---------------------------------------------------------------------------
                              
# ---------------------------------------------------------------------------

@router.get(
    "/messages/{message_id}/citations",
    response_model=AssistantCitationsResponse,
)
async def get_message_citations(
    message_id: str,
    user: dict = Depends(get_current_user),
) -> AssistantCitationsResponse:
    """Return the citations attached to a single assistant message.

    Used by the FE CitationPanel so Sales can verify what document /
    product / policy the assistant anchored its answer to. The endpoint
    is read-only and resolves titles + approved_at via lookup so the
    UI does not have to.
    """
    row = await messages_repo.get_by_id(message_id)
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="message_not_found",
        )

    raw_citations = row.get("citations") or []
    citations: list[AssistantCitation] = []
    for c in raw_citations:
        try:
            citations.append(AssistantCitation(
                source_type=c.get("source_type"),  # type: ignore[arg-type]
                source_id=str(c.get("source_id") or ""),
                version_no=int(c.get("version_no") or 0),
                snippet_ref=c.get("snippet_ref"),
                excerpt=c.get("excerpt"),
            ))
        except Exception:
            continue

    enriched = await _enrich_citations(
        citations,
        context_build_id=row.get("context_build_id"),
    )
    return AssistantCitationsResponse(
        message_id=str(row.get("id") or message_id),
        citations=enriched,
    )


# ---------------------------------------------------------------------------
                   
# ---------------------------------------------------------------------------

@router.post(
    "/messages/{message_id}/feedback",
    response_model=FeedbackResponse,
)
async def submit_message_feedback(
    message_id: str,
    payload: FeedbackRequest,
    user: dict = Depends(get_current_user),
) -> FeedbackResponse:
    """Persist Sales' thumbs-up/down on a single assistant answer.

    The endpoint is idempotent: a second submission overwrites the
    first. The FE UX (toggle thumbs-up clears a previous thumbs-down)
    intentionally keeps only the latest rating per message.
    """
    existing = await messages_repo.get_by_id(message_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="message_not_found",
        )
    await messages_repo.set_feedback(
        message_id,
        rating=payload.rating,
        comment=payload.comment,
    )
    return FeedbackResponse(ok=True, message_id=str(message_id))
