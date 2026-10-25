

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from core.security import get_current_user
from middleware.rate_limit import rate_limit_assistant_dep
from repositories.context_builds import context_build_repo
from repositories.documents import audit_log_repo
from repositories.messages import messages_repo
from repositories.products import product_repo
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

logger = logging.getLogger("ipksa.assistant")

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
# The FE calls this endpoint to render prompts that match the
# operator's current catalogue, drawn from 4 stable templates:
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


#: Function-ish words that must never be used as the "không có sản
#: phẩm cho …" hint — they are not a product name.
_BUDGET_NOUN_STOPWORDS = frozenset({
    "các", "cho", "có", "dưới", "giá", "mua", "máy", "nào", "này",
    "tầm", "tối", "đa", "đến", "điện", "thoại", "trong", "từ", "tìm",
    "tất", "cả", "với", "không", "trên", "vậy", "rồi", "để", "là",
    "một", "những", "cần", "giúp", "tôi", "bạn", "nếu", "sản", "phẩm",
    "loại", "dòng", "pin", "ưu", "tiên", "chọn", "con", "thế", "sao",
    "bao", "nhiêu", "đây", "kia", "gì", "máy", "trong", "đồ", "anh",
})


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
    """Build citations from build.segments.

    Products do NOT carry a ``version_no`` (the catalog row is a single
    document of record; versioning applies to documents / policies).
    The contract however requires ``version_no >= 1`` on every
    citation row. We emit ``version_no=1`` for product citations
    so the FE panel can render a stable label ("<name> · v1") and
    the validator can match prices against the live R-block.
    """
    out: list[tuple[AssistantCitation, float]] = []
    for seg in segments:
        st = getattr(seg, "source_type", None)
        if st not in ("doc", "product", "policy"):
            continue
        version_no = getattr(seg, "version_no", None)
        if version_no is None:
            if st == "product":
                # Catalog row — treat as v1 so the contract is met.
                version_no = 1
            else:
                # doc / policy MUST carry version_no; skip when missing
                # rather than fabricate.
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
            # Idempotency key. Persisted so a retry with the same
            # (user_id, conversation_id, request_id) can short-circuit
            # BEFORE the pipeline runs again.
            "request_id": (getattr(payload, "request_id", None) or None),
        }
        created = await messages_repo.create(doc)
        return created.get("id") or (str(created["_id"]) if created.get("_id") else None)
    except Exception:
        return None


def _recommended_products_from_query(query: str, limit: int = 3) -> list[dict[str, Any]]:
    """Best-effort product chip suggestions keyed off the user query.

    Kept as a stub so the module surface is stable. The real async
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
# SSE envelope helpers
# ---------------------------------------------------------------------------
#
# Contract for the FE:
#
# * Every event MUST be a single SSE frame:
#       event: <type>\n
#       data: <json>\n
#       \n
# * Heartbeats ride as SSE comment lines (": ping\n\n") so the FE
#   keeps the connection open WITHOUT injecting text into the chat
#   bubble. The AssistantQueue already emits ``{"type":"heartbeat"}``
#   events; we just translate them to comments here, never into
#   ``event: heartbeat`` data frames.
# * ``meta`` MUST be the FIRST event of a turn and carries
#   ``request_id`` + ``conversation_id`` so the FE can match later
#   events (delta / final / error) back to the originating send.
# * Exactly one ``final`` is sent per turn, and ONLY on the success
#   path (``OK`` / ``NO_DATA`` / ``NEEDS_CLARIFICATION``).
# * ``error`` is sent for infrastructure failures (LLM unreachable,
#   context budget exceeded, queue timeout, etc.) and is the LAST
#   event of the turn — no ``final`` follows it.
# * Reusing the same ``request_id`` for a retry MUST NOT produce a
#   new message or a new Ollama call. The previous assistant row is
#   returned through the same SSE envelope (meta + final) so the FE
#   bubble can render idempotently.
# ---------------------------------------------------------------------------

_SSE_COMMENT_LINE = b": ping\n\n"


def _sse_frame(event_type: str, payload: dict[str, Any]) -> bytes:
    """Serialise one event into a UTF-8 SSE frame."""
    data = json.dumps(payload, ensure_ascii=False, default=_sse_default)
    return f"event: {event_type}\ndata: {data}\n\n".encode("utf-8")


def _sse_default(o: Any) -> Any:
    """Best-effort JSON serialiser for pydantic / ObjectId values."""
    if hasattr(o, "model_dump"):
        return o.model_dump(exclude_none=True)
    if hasattr(o, "dict"):
        return o.dict(exclude_none=True)
    raise TypeError(
        f"Object of type {type(o).__name__} is not JSON serializable"
    )


def _response_to_envelope_dict(response: Any) -> dict[str, Any]:
    """Dump an AssistantAskResponse to the FE-facing envelope.

    Kept separate from ``_sse_default`` so the FE contract stays
    in one place even when the response model is enriched later.
    We strip server-only fields (``context_build_id``) from the
    top-level — the FE already fetches citations via
    ``/messages/{id}/citations`` and does not need the build id.
    Also maps the internal ``outcome`` field to the FE-facing
    ``status`` field (OK / NEEDS_CLARIFICATION / NO_DATA).
    """
    if hasattr(response, "model_dump"):
        dumped = response.model_dump(exclude_none=True)
    elif isinstance(response, dict):
        dumped = dict(response)
    else:
        dumped = dict(response)
    # Hide internals the FE never reads (build id, etc.).
    dumped.pop("context_build_id", None)
    # Map internal outcome -> FE-facing status. The contract uses
    # ``status`` (NOT ``outcome``); the FE bubble branches on
    # status to render OK vs. NEEDS_CLARIFICATION vs NO_DATA.
    outcome = dumped.pop("outcome", None)
    dumped["status"] = _status_from_outcome(outcome or "OK")
    return dumped


async def _find_idempotent_message(
    *, user_id: str, conversation_id: str | None, request_id: str,
) -> dict[str, Any] | None:
    """Return a previously persisted assistant message for this
    (user_id, conversation_id, request_id) triple, or ``None``.

    Reads the ``messages`` collection directly (the dedicated
    messages_repo is the public surface; this idempotency lookup
    only needs a one-column read, so we avoid touching the
    repository contract here). Tries the conversation-scoped
    query first and falls back to the user-scoped query so a
    client that retries without sending the conversation_id
    still hits the cache.
    """
    from bson import ObjectId

    from core.database import get_database

    db = get_database()
    if db is None:
        return None
    query_base: dict[str, Any] = {
        "user_id": str(user_id),
        "request_id": str(request_id),
        "role": "assistant",
    }
    if conversation_id:
        doc = await db["messages"].find_one(
            {**query_base, "conversation_id": str(conversation_id)},
            sort=[("created_at", -1)],
        )
        if doc is not None:
            return doc
    return await db["messages"].find_one(
        query_base, sort=[("created_at", -1)],
    )


async def _ensure_request_id(payload: Any) -> str:
    """Return the request_id to use for this turn, generating one when missing.

    The id is ALSO stamped onto the payload so every downstream
    call (idempotency re-read, persistence, audit) sees the same
    value. We support three payload shapes the handlers can hand
    us:

    * ``BaseModel``  — Pydantic v2 model (AssistantAskRequest).
      Default-construct models are NOT frozen, so we set the
      attribute in place.
    * ``dict`` — used by tests + the legacy ``_run_ask_pipeline``
      callers that wrap payloads in a plain dict. We mutate the
      dict in place.
    * Anything else — bare object; we cannot mutate, but the SSE
      envelope still carries the rid on every event so the FE
      can match the conversation.

    A previous revision called ``payload.model_copy`` and silently
    discarded the result, which meant the caller's payload never
    saw the generated id — the persisted message ended up with
    ``request_id=None`` and the idempotency replay never fired.
    The fix is plain attribute assignment for mutable models.
    """
    raw_rid = getattr(payload, "request_id", None)
    rid = (str(raw_rid) if raw_rid is not None else "").strip()
    if not rid:
        rid = uuid.uuid4().hex
    if raw_rid == rid:
        # Caller already supplied a matching value — nothing to do.
        return rid
    # Stamp the rid onto the payload so the persistence step
    # (``_persist_message``) reads the same id back. Pydantic v2
    # default models store fields in ``__dict__``; direct assignment
    # is the supported mutation path. Fall back to dict-style
    # access for plain dict payloads; swallow any error so a missing
    # stamp is at worst a missed idempotency hit (the SSE envelope
    # still carries the rid on every frame).
    try:
        setattr(payload, "request_id", rid)
    except Exception:
        try:
            payload["request_id"] = rid  # type: ignore[index]
        except Exception:
            pass
    return rid


async def _send_meta(
    *,
    request_id: str,
    conversation_id: str | None,
) -> bytes:
    """Build the ``meta`` event for the start of a turn."""
    return _sse_frame("meta", {
        "request_id": request_id,
        "conversation_id": conversation_id,
    })


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

_GREETING_TOKENS = (
    "chào", "chao", "xin chào", "xin chao", "hello", "hi", "hé lô", "he lo",
    "chào bạn", "chào anh", "chào chị", "chào em",
)
_GREETING_GRATITUDE = (
    "cảm ơn", "cam on", "thanks", "thank you", "cám ơn", "tuyệt vời",
)
_OVERVIEW_TOKENS = (
    "có bao nhiêu sản phẩm", "bao nhiêu sp", "bao nhiêu mặt hàng",
    "tổng cộng bao nhiêu", "tổng số sản phẩm", "catalogue có bao nhiêu",
    "catalog có bao nhiêu", "có mấy sản phẩm", "có bao nhiêu sku",
)

#: Tokens that describe a product ATTRIBUTE (storage, RAM) rather than
#: its identity. They are skipped when the active product's name is
#: injected into a follow-up query: a product named "iPhone 18 Pro
#: 256GB" would otherwise contribute a phantom "256GB" storage token
#: that outranks the confirmed storage in the variant resolver.
_ATTRIBUTE_TOKEN_RE = re.compile(
    r"\d{1,4}\s*(?:gb|tb|mb|ram)\b", re.IGNORECASE
)


def _format_vnd(amount: Optional[int]) -> str:
    """Render a VND amount in the short user-facing form.

    The assistant bubbles use ``12.500.000 đ`` / ``8 triệu`` style
    numbers; this helper picks the most readable one based on
    magnitude. Pass ``None`` to get the literal "—" placeholder.
    """
    if amount is None:
        return "—"
    try:
        v = int(amount)
    except (TypeError, ValueError):
        return str(amount)
    if v >= 1_000_000_000:
        return f"{v / 1_000_000_000:.1f} tỷ"
    if v >= 1_000_000:
        # 12,500,000 -> "12.5 triệu"
        return f"{v / 1_000_000:.1f} triệu"
    if v >= 1_000:
        return f"{v / 1_000:.0f} nghìn"
    return f"{v} đ"


def _norm_lower(text: str) -> str:
    """Lowercase + collapse whitespace + strip leading punctuation."""
    if not text:
        return ""
    return " ".join(text.lower().split())


#: Storage / RAM suffix a catalogue name carries but a spoken phrase
#: rarely repeats ("Xiaomi 17 256GB" vs "Xiaomi 17"). Stripped before
#: comparing the saved product with the one the user just named.
_NAME_SUFFIX_RE = re.compile(
    r"\b\d+\s*(?:gb|tb|mb)\b", re.IGNORECASE,
)


def _product_line_key(name: Optional[str]) -> str:
    """Normalise a product name for "is this the same product?" checks."""
    if not name:
        return ""
    from services.context_assembly.product_resolver import canonical_brand

    text = _NAME_SUFFIX_RE.sub(" ", str(name).lower())
    text = _norm_lower(text)
    # "Apple 18 pro max" and "iPhone 18 Pro Max" are the same line: the
    # resolver writes the canonical brand into the phrase, so compare
    # on the alias too.
    return _norm_lower(canonical_brand(text) or text)


def _is_topic_switch(
    *,
    new_brand: Optional[str],
    new_product: Optional[str],
    saved_brand: Optional[str],
    saved_product: Optional[str],
) -> bool:
    """True when the turn names a product other than the saved one.

    A different brand is conclusive. Within one brand the model line
    decides — "Samsung Galaxy S26 Ultra" after "Samsung Galaxy S25
    Ultra" is a new product, while "Xiaomi 17" after "Xiaomi 17
    256GB" is the same product asked again (the confirmed storage and
    colour must survive that).
    """
    saved_key = _product_line_key(saved_product)
    new_key = _product_line_key(new_product)
    if not new_key:
        return False
    if not saved_key:
        # Older state rows carry no brand at all. A named product still
        # counts as a switch, otherwise the stale product silently
        # answers a question about another one.
        return True
    if new_key != saved_key:
        return True
    new_brand_key = _norm_lower(str(new_brand or ""))
    saved_brand_key = _norm_lower(str(saved_brand or ""))
    return bool(new_brand_key and saved_brand_key and new_brand_key != saved_brand_key)


#: Returned by ``_load_pinned_product`` when the conversation pins a
#: product that no longer belongs to the current session. The turn must
#: then ask which product is meant instead of answering about another
#: one that happens to be in the catalogue.
_PINNED_UNAVAILABLE = object()


async def _load_pinned_product(
    *,
    product_repo: Any,
    state: Any,
    resolution: Any,
) -> Any:
    """Return the catalogue product the conversation is pinned to.

    A turn that names no product of its own ("Con này bao nhiêu GB?",
    "Bảo hành bao lâu?") refers to the product the assistant already
    quoted, so that row is the one the answer must come from. The
    product is re-read from the catalogue and checked against the
    current session; a row that left the session makes the turn
    unanswerable (``_PINNED_UNAVAILABLE``) rather than letting an
    unrelated product answer for it.

    Returns ``None`` when the turn names a product of its own or asks
    for a list, so a topic switch still wins.
    """
    active_pid = getattr(state, "active_product_id", None)
    if not active_pid:
        return None
    # A turn that names a product of its own is a topic switch; the
    # state was cleared earlier in that case, so a state that still
    # holds a product means the query did not name one.
    if getattr(resolution, "product", None):
        return None
    if getattr(resolution, "is_listing", False):
        return None
    if getattr(resolution, "is_brand_question", False):
        return None

    try:
        doc = await product_repo.get_by_id(active_pid)
    except Exception:
        doc = None
    if not doc:
        return _PINNED_UNAVAILABLE

    session_id = await _current_docx_session_id()
    doc_session = doc.get("current_session_id")
    if session_id and doc_session != session_id:
        # The pinned product is not part of the version now in force.
        # A row with no session (or an older one) was superseded by a
        # later DOCX, so it must not answer a follow-up.
        return _PINNED_UNAVAILABLE

    return {
        "id": str(active_pid),
        "_id": str(active_pid),
        "name": doc.get("name") or "",
        "brand": doc.get("brand"),
        "model_family": doc.get("model_family"),
        "variants": doc.get("variants") or [],
    }


async def _current_docx_session_id() -> Optional[str]:
    """Return the id of the DOCX session whose status is Current."""
    try:
        from core.database import get_database
        db = get_database()
        if db is None:
            return None
        row = await db["docx_sessions"].find_one({"status": "Current"})
        if row and row.get("_id"):
            return str(row["_id"])
    except Exception:
        return None
    return None


def _decide_is_followup_budget(
    *,
    raw_query: str,
    state: Any,
    followup_resolution: dict[str, Any],
    active_product: Optional[dict[str, Any]],
) -> bool:
    """Decide whether a query carrying a budget pattern is a
    follow-up PRICE CONFIRMATION of the active product rather than a
    NEW SEARCH by budget.

    The decision is intentionally strict: returning True means "skip
    the budget filter in the collector, keep the active product in
    R-block". A false positive would resurrect an out-of-session
    product (e.g. OPPO Find X8 Pro in Phiên #7) and let the LLM
    answer with stale data. So we only return True when ALL of the
    following hold:

      1. The query carries a price pattern (bare "X triệu/tr").
      2. The user has an active product in conversation state
         (state.active_product_id set).
      3. The primary_product is still in the CURRENT session
         (i.e. its current_session_id matches the snapshot
         session) — out-of-session products must never bypass the
         filter.
      4. The query is a SHORT confirmative question: ends with
         "à", "à?", "hả", "hả?", "thế?", "thôi", or just
         "?"; AND the text is short (≤ 8 words) AND contains
         "giá" (or "bao nhiêu"). Phrases that start with
         "tìm", "có", "có ... nào", "dưới", "còn", "vậy",
         "máy khác" are EXCLUDED — they are new searches.
      5. The follow-up resolver did NOT return ``resolved=True``
         with a new active product. (When the resolver swaps the
         active product — e.g. user typed a new product name —
         this is a new product conversation, not a price
         confirmation.)

    Examples:
      * "Giá 8tr à?" + state has Find X8 Pro (in-session) → True
      * "giá 8tr đúng không" + state has Find X8 Pro (in-session) → True
      * "Giá 8tr à?" + state has Find X8 Pro (out-of-session) → False
      * "Có iPhone nào dưới 8tr?" (any state) → False (new search)
      * "iPhone giá 8tr" (Turn 1, no state) → False
      * "Vậy tìm máy khác dưới 8tr" (any state) → False
    """
    q = _norm_lower(raw_query)
    if not q:
        return False
    # Confirmation pattern: query ends with "?" OR a confirmative
    # tail ("không", "à", "hả", "thế", "thôi", "nhỉ", "vậy").
    # A bare statement "giá 8tr" without a question mark or
    # confirmative tail is ambiguous — keep the budget filter on.
    has_qmark = "?" in q
    has_confirm_tail = bool(
        re.search(
            r"(\?|kh[oô]ng|[àa]\s*\?|h[ảa]\s*\?|th[ếe]\s*\?|"
            r"th[ôo]i\s*\?|nh[ỉi]\s*\?|v[ậa]y\s*\?|\.\.\.|\u2026)$",
            q.strip(),
        )
    )
    if not (has_qmark or has_confirm_tail):
        return False
    # Price pattern: bare "X triệu" / "Xtr" / "X củ".
    has_price_pat = bool(
        re.search(r"\b\d+(?:[.,]\d+)?\s*(?:triệu|tr|củ)\b", q)
    )
    if not has_price_pat:
        return False
    # Excluded openers — these are new searches, never confirmations.
    # Note: a bare "cho" at the start is allowed when the query
    # ALSO contains "giá" and a confirmative tail (handled below by
    # the word_count + giá check). We only exclude compound openers
    # that signal a new search like "cho tôi", "tìm máy", "vậy tìm",
    # "vậy còn".
    if re.search(
        r"^(c[óo]\s+n[àa]o|c[óo]\s+\w+\s+n[àa]o|"
        r"t[ìi]m\s|m[áa]y\s+kh[áa]c|"
        r"v[ậa]y\s+t[ìi]m|v[ậa]y\s+c[óo]n|"
        r"v[ậa]y\s+th[ôo]r?i|"
        r"d[ưu][ớo]i|kh[oô]ng\s+qu[áa]|"
        r"t[ốo]i\s+đ[aa])",
        q,
    ):
        return False
    # Active product must exist and be loaded.
    active_pid = (state.active_product_id if state else None) or ""
    if not active_pid:
        return False
    if active_product is None:
        return False
    prod_pid = str(active_product.get("id") or active_product.get("_id") or "")
    if prod_pid != active_pid:
        return False
    # Out-of-session active product → do NOT bypass budget filter.
    # The orchestrator already enforces session filter on R-block, so
    # an out-of-session primary_product would only reach here if the
    # search_and_filter fall-back has been relaxed. Defensive: refuse
    # to bypass the budget filter in that case so the collector
    # still drops the product.
    prod_session = active_product.get("current_session_id")
    if prod_session is None:
        return False
    # Follow-up resolver must NOT have re-targeted the active product.
    new_pid = (followup_resolution or {}).get("active_product_id") or ""
    if new_pid and new_pid != active_pid:
        return False
    # The query must be short and contain "giá" or "bao nhiêu" — i.e.
    # explicitly a price question rather than a search refinement.
    if not re.search(r"\b(gi[áa]|bao\s*nhi[êe]u)\b", q):
        return False
    word_count = len(q.split())
    if word_count > 8:
        return False
    return True


def _is_pure_greeting(query: str) -> bool:
    """Return True when ``query`` is a bare greeting or gratitude, with
    no product / pricing / stock / accessory / compatibility signal.

    The check is intentionally conservative: if the message also
    contains a numeric storage token, a product name, or any of the
    regular intent keywords, we treat it as a regular turn instead.
    This way ``chào, cho mình hỏi Xiaomi 17 giá bao nhiêu`` still
    goes through the regular pipeline.
    """
    norm = _norm_lower(query)
    if not norm:
        return False
    # Strip punctuation for greeting detection.
    bare = "".join(ch for ch in norm if ch.isalnum() or ch.isspace()).strip()
    if not bare:
        return False
    if bare in _GREETING_TOKENS or bare in _GREETING_GRATITUDE:
        return True
    # Multi-word greetings: "xin chào bạn", "hello anh", ...
    for tok in _GREETING_TOKENS:
        if bare == tok or bare.startswith(tok + " "):
            tail = bare[len(tok):].strip()
            # Allow the rest of the message to be a friendly opener
            # ("chào bạn", "hello anh ơi") but NOT a real product
            # question.
            if tail and any(kw in tail for kw in (
                "giá", "bao nhiêu", "còn hàng", "bảo hành", "tương thích",
                "mua", "có", "?", "sku", "sp", "dung lượng", "gb",
                "tb", "ram", "màu", "color", "size",
            )):
                return False
            if len(tail) <= 12:
                return True
    return False


def _is_overview_query(query: str) -> bool:
    """Return True when the user is asking for a catalog overview."""
    norm = _norm_lower(query)
    if not norm:
        return False
    return any(tok in norm for tok in _OVERVIEW_TOKENS)


async def _catalog_overview_payload() -> dict[str, Any]:
    """Compute the product + SKU + category counts straight from the DB.

    We deliberately query the live ``products`` and ``categories``
    collections instead of trying to derive numbers from the
    orchestrator's R-block. The R-block only carries products that
    match the current query — counting those would give a
    per-query subset, not the catalogue size.
    """
    from core.database import get_database
    db = get_database()
    if db is None:
        # Defensive: without a DB we cannot give a trustworthy count.
        return {
            "product_count": 0,
            "sku_count": 0,
            "categories": [],
        }
    # Distinct product_code (root sku) = product groups; one row per
    # catalogue entry, regardless of how many variants it carries.
    product_pipeline = [
        {"$group": {"_id": "$sku"}},
        {"$count": "n"},
    ]
    product_groups: list[dict[str, Any]] = []
    async for row in db["products"].aggregate(product_pipeline):
        product_groups.append(row)
    product_count = int(product_groups[0]["n"]) if product_groups else 0
    # SKU count = sum of variants across every product.
    sku_pipeline = [
        {"$project": {
            "n": {
                "$size": {"$ifNull": ["$variants", []]},
            },
        }},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ]
    sku_total = 0
    async for row in db["products"].aggregate(sku_pipeline):
        sku_total = int(row.get("total") or 0)
        break
    # Categories = labels resolved by name. We surface the display
    # name in Vietnamese (the slug is internal).
    category_names: list[str] = []
    cursor = db["categories"].find({}, {"name": 1, "slug": 1}).sort("name", 1)
    seen_norm: set[str] = set()
    async for cat in cursor:
        label = (cat.get("name") or cat.get("slug") or "").strip()
        if not label:
            continue
        norm = " ".join(label.lower().split())
        if norm in seen_norm:
            continue
        seen_norm.add(norm)
        category_names.append(label)
    return {
        "product_count": product_count,
        "sku_count": sku_total,
        "categories": category_names,
    }


async def _maybe_handle_smalltalk_or_overview(
    *,
    payload: AssistantAskRequest,
    state: Any,
    user: dict,
    t_start: float,
) -> Optional[AsyncIterator[dict[str, Any]]]:
    """Return an async iterator that yields the short-circuit response
    for bare greetings and catalog-overview queries, or ``None`` when
    the regular pipeline should run.

    A bare greeting never clears the active product state — the
    user may be in the middle of a multi-turn quote and just
    said thanks. The state is preserved across the short-circuit.
    """
    query = (payload.query or "").strip()
    if not query:
        return None
    if _is_pure_greeting(query):
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        answer = (
            "Xin chào bạn! Mình là trợ lý bán hàng. "
            "Bạn đang cần hỗ trợ về sản phẩm, giá, bảo hành hay phụ kiện?"
        )
        greeting_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id="greeting",
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["smalltalk_greeting"],
            conversation_id=state.conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=greeting_resp,
            conversation_id=state.conversation_id,
        )
        if message_id:
            greeting_resp.message_id = message_id
        # Persist the greeting into the conversation state without
        # wiping the active product. The user may say thanks in the
        # middle of a quote; we keep the active SKU/colour around.
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=state.pending_clarification,
                last_turn_kind="smalltalk",
                snapshot_version=1,
            )
        except Exception:
            pass

        async def _gen():
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": greeting_resp}
        return _gen()
    if _is_overview_query(query):
        overview = await _catalog_overview_payload()
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        cats = overview["categories"]
        if cats:
            cats_text = ", ".join(cats)
        else:
            cats_text = "(chưa có dữ liệu danh mục)"
        answer = (
            f"Hiện có {overview['product_count']} mã sản phẩm, "
            f"{overview['sku_count']} SKU/Cấu hình, "
            f"thuộc {len(cats)} danh mục: {cats_text}. "
            "Bạn muốn xem nhóm nào?"
        )
        overview_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id="catalog_overview",
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["catalog_overview"],
            conversation_id=state.conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=overview_resp,
            conversation_id=state.conversation_id,
        )
        if message_id:
            overview_resp.message_id = message_id
        # The overview question is a meta-question; do NOT touch the
        # active product or the storage clarification. The user may
        # have asked the question right in the middle of a quote.
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                active_product=None,
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=state.pending_clarification,
                last_turn_kind="overview",
                snapshot_version=1,
            )
        except Exception:
            pass

        async def _gen():
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": overview_resp}
        return _gen()
    return None


async def _lookup_product_by_name(
    product_repo,
    keywords: list[str] | None,
    raw_query: str,
) -> dict[str, Any] | None:
    """Find the catalogue product a question names, for the spec branches.

    The R-block can be empty for a bare spec question ("Samsung Galaxy
    S25 Ultra dung lượng bao nhiêu?"), and without a product the spec
    branch has nothing to answer from. The abbreviation-aware search finds
    the real row the Sales named; nothing is invented here.
    """
    from services.product_search import search_products

    candidates = [k for k in (keywords or []) if k]
    queries: list[str] = []
    if candidates:
        queries.append(" ".join(candidates))
    if raw_query:
        queries.append(raw_query)
    for query in queries:
        try:
            result = await search_products(product_repo, query, limit=3)
        except Exception:
            continue
        for hit in getattr(result, "items", None) or []:
            doc = getattr(hit, "doc", None)
            if isinstance(doc, dict) and doc.get("variants"):
                return doc
    return None


async def _maybe_handle_deterministic_intent(
    *,
    normalized: Any,
    resolution: Any,
    state: Any,
) -> Optional[tuple[Any, str]]:
    """Return a deterministic answer for intents the LLM must not handle.

    The three intents handled here are pure catalogue facts:

    * ``ranking_max`` / ``ranking_min`` — "con nào đắt nhất" must be
      answered by ranking the session catalogue, not by the model.
    * ``brand_listing`` — "có những hãng điện thoại nào" must list only
      the brands that own phone products in the current session.
    * ``best_model`` / ``consult`` — "OPPO dòng nào ok nhất" carries no
      criterion, so we ask for one instead of picking a model.

    Returns ``(answer, turn_kind)`` or ``None`` when the intent is not
    one of these.
    """
    from services.context_assembly.deterministic import (
        consult_clarifying_question,
        phone_brand_listing,
        rank_price_extremes,
    )

    intents = list(getattr(normalized, "intents", None) or [])
    if not intents:
        return None
    primary = intents[0]

    if primary in ("ranking_max", "ranking_min"):
        direction = "desc" if primary == "ranking_max" else "asc"
        limit = int(getattr(normalized, "rank_limit", None) or 1)
        category = getattr(normalized, "category_name", None)
        if category == "phone":
            category = "điện thoại"
        det = await rank_price_extremes(
            direction=direction,
            brand=getattr(normalized, "brand", None),
            category_name=category,
            limit=limit,
        )
        return det, "deterministic_rank"

    if primary == "brand_listing":
        det = await phone_brand_listing()
        return det, "deterministic_brand_listing"

    if primary == "best_model":
        brand = (
            getattr(resolution, "brand", None)
            or getattr(normalized, "brand", None)
            or getattr(state, "pending_brand", None)
        )
        det = await consult_clarifying_question(brand=brand)
        return det, "deterministic_clarify_need"

    return None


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
    from services.conversation_state import (
        ConversationState,
        ensure_owned,
        new_conversation_id,
        resolve_followup,
        update_state_from_turn,
    )
    from services.assistant_turn.variant_resolution import resolve_variant
    from services.context_assembly.extractor import (
        IntentKind,
        extract as extract_entities,
    )

    # ---- Stage 0: conversation state ---------------------------------
    # Load (or create) the per-conversation state. The FE supplies a
    # stable ``conversation_id`` so retry / network-blip does NOT
    # create a new conversation.
    conversation_id = payload.conversation_id or new_conversation_id()
    state: Optional[ConversationState] = await ensure_owned(conversation_id, user)
    if state is None and payload.conversation_id:
        # FE sent an id we do not own (or never created). Treat as a
        # fresh conversation: re-use the same id so the FE keeps
        # ownership of the session key, but seed a blank state.
        state = ConversationState()
        state.conversation_id = conversation_id
        state.user_id = str(user.get("id") or user.get("_id") or "")
        state.username = user.get("username", "")
    elif state is None:
        state = ConversationState()
        state.conversation_id = conversation_id
        state.user_id = str(user.get("id") or user.get("_id") or "")
        state.username = user.get("username", "")

    # ---- Stage 0.25: small-talk / catalog overview handlers -----------
    # These two intents short-circuit BEFORE the snapshot build so
    # the LLM is never called for a turn that does not need
    # retrieval. A greeting never wipes the active product state,
    # and a catalog overview answers strictly from the live
    # ``products`` + ``categories`` collections, not from random
    # R-block rows that happen to be in context.
    short_circuit = await _maybe_handle_smalltalk_or_overview(
        payload=payload, state=state, user=user, t_start=t_start,
    )
    if short_circuit is not None:
        async for ev in short_circuit:
            yield ev
        return

    # ---- Stage 0.4: validate state against current session ----------
    # The active product carried in the conversation state may have
    # been imported in a previous DOCX session that has since been
    # superseded (e.g. OPPO Find X8 Pro was created in Phiên #1 and
    # is now absent from Phiên #7's catalogue). When that happens
    # we MUST drop the stale state pointer BEFORE the follow-up
    # resolver runs, otherwise ``resolve_followup`` would inject the
    # out-of-session product name into the effective query and the
    # LLM would answer with stale prices. We keep the conversation
    # row (so the FE history is preserved) but null the pointers.
    if state.active_product_id:
        try:
            stale_check = await product_repo.get_by_id(state.active_product_id)
        except Exception:
            stale_check = None
        if (
            stale_check is not None
            and stale_check.get("current_session_id") is None
        ):
            state.active_product_id = None
            state.active_product_name = None
            state.active_brand = None
            state.active_model_family = None
            state.confirmed_storage = None
            state.confirmed_color = None
            state.pending_clarification = None
            try:
                from services.conversation_state import upsert_state
                await upsert_state(state)
            except Exception:
                pass

    # ---- Stage 0.4b: detect topic switch ----------------------------
    # When the user names a NEW product in the current turn, the
    # previous turn's active product is no longer the subject.
    # Examples that must clear state:
    #   * "Có phụ kiện nào cho iPhone mới mua không?" then
    #     "Có OPPO nào tầm 5 triệu không?" — the second turn
    #     abandons the accessory question and switches to OPPO
    #     phones; the old "iPhone" active_product must NOT
    #     carry over.
    #   * "OPPO Find X8 Pro giá nhiêu" (Phiên #1) then
    #     "HONOR 600 giá nhiêu" (Phiên #7) — the Find X8 Pro
    #     state was already cleared in Stage 0.4, but the same
    #     principle applies to any product change.
    # The resolver sees a product phrase + brand from the raw
    # query; when both differ from the saved state we drop the
    # state. The deterministic Stage 4 path will re-set the
    # active product on the new turn.
    from services.context_assembly.product_resolver import resolve_query
    _topic_resolution = resolve_query(payload.query)
    if (
        _topic_resolution.brand
        and _topic_resolution.product
        and state.active_product_id
        and _is_topic_switch(
            new_brand=_topic_resolution.brand,
            new_product=_topic_resolution.product,
            saved_brand=state.active_brand,
            saved_product=state.active_product_name,
        )
    ):
        # User has explicitly moved on. Drop the old pointers.
        state.active_product_id = None
        state.active_product_name = None
        state.active_brand = None
        state.active_model_family = None
        state.confirmed_storage = None
        state.confirmed_color = None
        state.pending_clarification = None
        try:
            from services.conversation_state import upsert_state
            await upsert_state(state)
        except Exception:
            pass
    del _topic_resolution

    # ---- Stage 0.5: pre-resolve follow-up ---------------------------
    # The user's raw text may be a follow-up ("bao nhiêu GB?", "256",
    # "còn hàng không?") that needs the active product from the
    # previous turn. ``resolve_followup`` mutates the request only
    # when it is unambiguous; otherwise it returns resolved=False and
    # the regular extract path handles the query.
    followup_resolution = await resolve_followup(
        state=state, raw_query=payload.query,
    )
    effective_query = payload.query
    if followup_resolution.get("resolved"):
        # Inject the resolved storage token into the query so the
        # extractor's _detect_storage picks it up.
        if followup_resolution.get("storage_override"):
            tok = followup_resolution["storage_override"]
            if tok and tok.lower() not in effective_query.lower():
                effective_query = f"{effective_query} {tok}"
        # fix — also inject the active product NAME so the extractor's
        # ``_GENERIC_NOUNS`` regex (matched in ``extractor.extract``)
        # can recognise the product keyword. Without this, a follow-up
        # like "bao nhiêu GB?" has zero signal and the orchestrator
        # short-circuits to NO_DATA, even though we KNOW which
        # product the user is asking about: the bot's previous turn
        # names a candidate and the user's follow-up
        # only adds the missing attribute — both must land in the
        # extractor together.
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
                    and not _ATTRIBUTE_TOKEN_RE.fullmatch(t)
                ):
                    effective_query = f"{effective_query} {t}"

    product_keywords_override = list(payload.product_keywords or [])
    if followup_resolution.get("resolved") and followup_resolution.get("active_product_id"):
        pid = followup_resolution["active_product_id"]
        if pid not in product_keywords_override:
            product_keywords_override.append(pid)

    # ---- Stage 0.6: carry an unanswered brand into the follow-up -----
    # "OPPO dòng nào ok nhất" makes the bot ask for the missing
    # criteria; the user's reply ("chụp ảnh, tầm 10 triệu") names no
    # brand at all. Without this the R-block is unfiltered, the budget
    # filter runs catalogue-wide and the answer names a policy instead
    # of an OPPO phone.
    pending_brand = getattr(state, "pending_brand", None)
    if (
        pending_brand
        and state.pending_clarification == "need"
        and not resolve_query(payload.query).brand
    ):
        effective_query = f"{effective_query} {pending_brand}"
        if pending_brand.lower() not in (
            kw.lower() for kw in product_keywords_override
        ):
            product_keywords_override.append(pending_brand)
    # fix — when the user named a specific product in the raw query
    # (e.g. "HONOR 600 giá nhiêu"), inject the resolver's
    # canonical product phrase as a product keyword. The R-block
    # collector uses ``product_keywords`` to narrow the products
    # it loads, so without this injection the LLM sees a wide
    # catalog and picks whichever HONOR it wants (often the
    # wrong variant or an out-of-session sibling).
    from services.context_assembly.product_resolver import resolve_query
    resolution = resolve_query(payload.query)
    if resolution and resolution.product:
        for tok in re.split(r"\s+", resolution.product):
            tok = tok.strip(" ,.;:")
            if tok and tok.lower() not in (
                kw.lower() for kw in product_keywords_override
            ):
                product_keywords_override.append(tok)
    if resolution and resolution.brand:
        b = resolution.brand
        if b.lower() not in (kw.lower() for kw in product_keywords_override):
            product_keywords_override.append(b)

    # fix — carry the brand agreed on an earlier listing turn into THIS
    # turn's query BEFORE ``build_context``. "Vậy tăng lên tối đa 8
    # triệu." names no brand, so the collector saw a brandless,
    # category-less budget query and answered with whatever fitted the
    # price (an unrelated Samsung charger, Xiaomi phones). Mutating
    # ``resolution`` alone is too late — it happens after the build.
    if state.active_brand and not resolution.brand and not resolution.product:
        resolution.brand = state.active_brand
        if state.active_brand.lower() not in (
            kw.lower() for kw in product_keywords_override
        ):
            product_keywords_override.append(state.active_brand)

    # is_followup_budget decision: bypass the budget filter ONLY
    # when the active product is still in the current session AND
    # the query is a short confirmative price question. See
    # ``_decide_is_followup_budget`` for the full rule set.
    # The state has already been validated against the current
    # session at Stage 0.4; out-of-session products have already
    # been nulled out of ``state``. We still pass the
    # active_product doc when available so the helper's defense-
    # in-depth session check has something to validate.
    active_product_doc: Optional[Dict[str, Any]] = None
    if state.active_product_id:
        try:
            active_product_doc = await product_repo.get_by_id(
                state.active_product_id
            )
        except Exception:
            active_product_doc = None
    is_followup_budget = _decide_is_followup_budget(
        raw_query=payload.query,
        state=state,
        followup_resolution=followup_resolution,
        active_product=active_product_doc,
    )

    try:
        build = await build_context(
            ContextBuildOptions(
                query=effective_query,
                qty=payload.qty,
                product_keywords=(
                    product_keywords_override
                    if product_keywords_override
                    else payload.product_keywords
                ),
                is_followup_budget=is_followup_budget,
                # Budget agreed earlier ("tăng lên tối đa 8 triệu"
                # then "trong mức đó…"). Filled in only where this
                # query states nothing, so a range typed now wins.
                budget_min_override=state.budget_min,
                budget_max_override=state.budget_max,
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

    # Pre-Stage-4 routing: skip the NO_DATA short-circuit when
    # the resolver already has a deterministic answer path. The
    # collector's NO_DATA comes from "no entities extracted" —
    # but the product_resolver is the more recent and more
    # accurate entity layer, and it classifies a lot of
    # brand/listing queries (e.g. "sam sung có những loại máy
    # nào", "ap ple là hãng máy nào") correctly even when the
    # old generic-noun regex misses the brand. We let the
    # deterministic Stage 4 below handle those cases.
    # ``entities`` is extracted here because the rest of the
    # pipeline (budget filter, deterministic Stage 4, and the
    # answer branch) all need access to its intents / budget /
    # storage / color fields.
    entities = extract_entities(effective_query)

    # ``resolution.brand`` was already back-filled from ``state`` before
    # ``build_context`` so the collector could filter on it. Only the
    # listing-path upgrade is left: a budget-only follow-up refines the
    # previous listing instead of starting a new one, so it stays on the
    # deterministic listing path rather than a catalogue-wide LLM call.
    if (
        state.active_brand
        and resolution.brand == state.active_brand
        and not resolution.product
    ):
        if not resolution.is_listing and (
            entities.budget_min is not None or entities.budget_max is not None
        ):
            resolution.is_listing = True
    # Keep the agreed budget when this turn names none ("trong mức đó,
    # tôi ưu tiên pin…"). A budget stated here still wins.
    if resolution.brand or resolution.product:
        if entities.budget_min is None:
            entities.budget_min = state.budget_min
        if entities.budget_max is None:
            entities.budget_max = state.budget_max

    # ---- Stage 3.5: deterministic catalogue intents ------------------
    # "con nào đắt nhất", "có những hãng điện thoại nào" and
    # "OPPO dòng nào ok nhất" are pure catalogue questions. They are
    # answered from the DB so the ranking, the brand list and the
    # missing criteria never depend on the model.
    try:
        from services.query_normalizer import normalize as normalize_query
        normalized = normalize_query(
            payload.query,
            active_state=state.to_doc() if state else None,
        )
    except Exception:
        normalized = None
    if normalized is not None:
        det_result = await _maybe_handle_deterministic_intent(
            normalized=normalized,
            resolution=resolution,
            state=state,
        )
        if det_result is not None:
            det, turn_kind = det_result
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            det_resp = AssistantAskResponse(
                answer=det.answer,
                citations=[],
                context_build_id=str(build.id or "deterministic"),
                outcome="OK",
                mode="FALLBACK",
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                model_used=None,
                warnings=["deterministic_answer"],
                conversation_id=conversation_id,
            )
            message_id = await _persist_message(
                user=user, payload=payload, response=det_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                det_resp.message_id = message_id
            try:
                # A single-item ranking answer ("con nào đắt nhất") names
                # one concrete SKU, so the follow-up must resolve to that
                # row: "con này bao nhiêu GB?" has to answer about the
                # product just quoted. A multi-item answer (top-3) must
                # NOT bind to its first element — the list is not a
                # choice the user made.
                rank_product: Optional[Dict[str, Any]] = None
                rank_storage: Optional[str] = None
                rank_color: Optional[str] = None
                if det.product_id:
                    picked = det.picked_variant or {}
                    rank_product = {
                        "id": det.product_id,
                        "_id": det.product_id,
                        "name": det.product_name,
                        "brand": det.brand
                        or (det.matched_products[0].get("brand")
                            if det.matched_products else None),
                    }
                    rank_storage = (
                        str(picked.get("storage") or "") or None
                    )
                    rank_color = str(picked.get("color") or "") or None
                rank_sku = (
                    str((det.picked_variant or {}).get("variant_sku") or "")
                    or None
                ) if det.product_id else None
                await update_state_from_turn(
                    state=state,
                    raw_query=payload.query,
                    active_product=rank_product,
                    confirmed_storage=(
                        rank_storage or state.confirmed_storage
                    ),
                    confirmed_color=(
                        rank_color or state.confirmed_color
                    ),
                    pending_clarification=(
                        "need" if turn_kind == "deterministic_clarify_need"
                        else state.pending_clarification
                    ),
                    last_turn_kind=turn_kind,
                    snapshot_version=int(build.snapshot_version or 0),
                    pending_brand=(
                        det.brand if turn_kind == "deterministic_clarify_need"
                        else state.pending_brand
                    ),
                    confirmed_variant_sku=rank_sku,
                )
            except Exception:
                pass
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": det_resp}
            return

    if build.mode == "NO_DATA" and not (
        resolution.is_brand_question
        or resolution.is_listing
        or (resolution.brand and resolution.product)
    ):
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        # Build a user-friendly "no data" answer. When the user named
        # a product (e.g. "Find X8 Pro mua 18 cái 256GB") and we
        # cannot find it, the answer should explicitly say we don't
        # have that product data — NOT silently answer about a
        # different product, and NOT invent specs. The generic
        # empty-answer behaviour is preserved for completely
        # un-parseable queries ("...", bare punctuation, ...)
        # so existing tests that depend on it keep passing.
        named_keywords = (
            list(payload.product_keywords or [])
            if payload.product_keywords
            else []
        )
        if not named_keywords and effective_query:
            # Pick the first long token from the ORIGINAL query as a
            # candidate product name. We deliberately use the
            # ORIGINAL query here, not the resolved one, so a bare
            # follow-up ("256") does NOT get a "we don't carry 256"
            # message. A bare "..." or whitespace-only query has no
            # tokens; we keep the empty answer in that case.
            import re as _re
            tokens = _re.findall(r"[A-Za-zÀ-ỹ][\wÀ-ỹ-]+", effective_query)
            named_keywords = [
                t for t in tokens
                if len(t) >= 3
                and t.lower() not in {
                    "co", "khong", "mua", "gia", "may", "cái", "chiếc",
                    "bo", "san", "pham", "bao", "nhieu", "thu",
                }
            ][:3]
        if named_keywords:
            named_text = ", ".join(named_keywords)
            answer = (
                f"Hiện chưa có dữ liệu cho sản phẩm '{named_text}' "
                "trong cơ sở tri thức. Anh/chị vui lòng kiểm tra lại "
                "tên sản phẩm, mã SKU, hoặc liên hệ nhân viên để được "
                "hỗ trợ thêm."
            )
        else:
            # No extractable product name — keep the empty-answer
            # contract that the FE tests depend on.
            answer = ""
        no_data_resp = AssistantAskResponse(
            answer=answer,
            citations=[],
            context_build_id=str(build.id or "no_data"),
            outcome="NO_DATA",
            mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["no_entities_extracted"],
            conversation_id=conversation_id,
        )
        # fix — even when the orchestrator short-circuits to NO_DATA
        # (the user typed a bare follow-up like "512" / "đổi sang 256"
        # with no fresh product keyword), the conversation state must
        # still record the (resolved) active product so the NEXT
        # follow-up can keep building on it. Without this the state
        # is wiped every time a turn misses extraction, and a chain
        # of bare follow-ups always returns NO_DATA. The state
        # must outlive the per-turn signal check.
        try:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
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
                active_brand=resolution.brand,
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        except Exception:
            pass
        message_id = await _persist_message(
            user=user, payload=payload, response=no_data_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            no_data_resp.message_id = message_id
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": no_data_resp}
        return

                                                                             
    # ---- Stage 4.5b: budget filter lockdown -------------------------
    # When the user named a price range AND the collector's budget
    # filter found no matching product in the R-block, do NOT let
    # the LLM hallucinate. The R-block is empty by design; the
    # F-block may still contain policy / segment context, but the
    # LLM has been observed to invent product names + prices from
    # the document citations. The fix: short-circuit here with a
    # deterministic answer that names the brand / category the
    # user asked about and the empty price range, then return.
    # This must happen in CODE, not in
    # the prompt, so the LLM never sees an out-of-budget context
    # it could turn into a fake quote.
    # EXCEPTION: only when a DETERMINISTIC branch will actually answer
    # this turn — a brand question, or a brand listing. Those read the
    # catalogue directly and report "không có mẫu nào trong khoảng giá"
    # when the budget filter emptied the set. Every other shape (e.g.
    # "tìm Xiaomi dưới 8 triệu", where ``resolution.product`` is just
    # the brand word) falls through to the LLM, and an empty R-block
    # there means the model would invent a product — so the lockdown
    # must fire.
    _skip_budget_lockdown = bool(
        resolution.is_brand_question
        or (resolution.is_listing and resolution.brand)
    )
    if not _skip_budget_lockdown:
        if bool(getattr(build, "budget_no_match", False)):
            logger.info(
                "[assistant] budget_no_match short-circuit fired "
                "(query=%r, budget_min=%s, budget_max=%s).",
                effective_query,
                getattr(entities, "budget_min", None),
                getattr(entities, "budget_max", None),
            )
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            budget_parts: List[str] = []
            if entities.budget_min is not None:
                budget_parts.append(f"từ {_format_vnd(entities.budget_min)}")
            if entities.budget_max is not None:
                budget_parts.append(f"đến {_format_vnd(entities.budget_max)}")
            budget_text = (
                " ".join(budget_parts).strip()
                or "trong khoảng giá yêu cầu"
            )
            # Find a brand / category hint so the "không có" message
            # is meaningful. Priority:
            #   1. the resolver's brand / product phrase — it is what
            #      the user actually asked for, and it stays correct
            #      when the R-block is empty
            #   2. product_keywords (the user named the product family
            #      explicitly: "iPhone 18 Pro Max", "OPPO Find X8")
            #   3. document segments whose title contains one of the
            #      product keywords (skip generic "Chung" / overview
            #      pages and skip policy segments)
            brand_hint = ""
            for cand in (resolution.product, resolution.brand):
                if cand and str(cand).strip():
                    brand_hint = str(cand).strip()
                    break
            # product_keywords often contains brand AND model fragments
            # ("iphone", "18", "pro", "max"). The brand fragments alone
            # are not useful as a "không có sản phẩm" hint. We only want
            # a hint that names the product family / line.
            if not brand_hint:
                for kw in (entities.product_keywords or []):
                    if not kw or len(kw) < 4:
                        continue
                    if kw.lower() in {
                        # brand names — too generic
                        "iphone", "ipad", "galaxy", "xiaomi", "oppo",
                        "vivo", "honor", "huawei", "pixel", "apple",
                        "samsung", "redmi", "poco", "realme", "find",
                        "reno", "surface", "macbook",
                        # model suffix fragments — too generic
                        "pro", "max", "plus", "ultra", "mini", "lite",
                        "edge", "note", "fe", "neo", "active", "titan",
                    }:
                        continue
                    brand_hint = kw
                    break
            if not brand_hint:
                # Last resort: the noun the user typed themselves. The
                # retrieved segment titles are NOT safe here — they
                # describe whatever the retriever happened to match
                # ("Galaxy S30 dưới 1 triệu" picked up an "iPhone 18"
                # page), naming a product the customer never asked about.
                for m in re.finditer(
                    r"\b[A-Za-zÀ-ỹ][\wÀ-ỹ-]*"
                    r"(?:\s+(?:Pro|Max|Plus|Ultra|Mini|Lite))?\b",
                    payload.query,
                ):
                    cand = m.group(0).strip()
                    if len(cand) < 4 or cand.lower() in _BUDGET_NOUN_STOPWORDS:
                        continue
                    brand_hint = cand
                    break
            hint_text = f" cho {brand_hint}" if brand_hint else ""
            answer = (
                f"Hiện chưa có sản phẩm{hint_text} nào trong khoảng giá "
                f"{budget_text}. Anh/chị có thể nới rộng ngân sách hoặc "
                f"chọn hãng / danh mục khác để em hỗ trợ thêm."
            )
            budget_resp = AssistantAskResponse(
                answer=answer,
                citations=[],
                context_build_id=str(build.id or "budget_no_match"),
                outcome="NO_DATA",
                mode="FALLBACK",
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                model_used=None,
                warnings=["budget_no_match"],
                conversation_id=conversation_id,
            )
            try:
                await update_state_from_turn(
                    state=state,
                    raw_query=payload.query,
                    active_product=None,
                    confirmed_storage=state.confirmed_storage,
                    confirmed_color=state.confirmed_color,
                    pending_clarification=None,
                    last_turn_kind="budget_no_match",
                    snapshot_version=int(build.snapshot_version or 0),
                    active_brand=resolution.brand,
                    budget_min=entities.budget_min,
                    budget_max=entities.budget_max,
                )
            except Exception:
                pass
            message_id = await _persist_message(
                user=user, payload=payload, response=budget_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                budget_resp.message_id = message_id
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": budget_resp}
            return

    # ---- Stage 4: deterministic answer path ----------------------------
    # When the user is asking a pure-data question (brand list,
    # model list, exact-product warranty, exact-product price,
    # exact-model accessory), we answer from the catalog directly
    # and skip the LLM entirely. The LLM is the wrong tool for
    # these queries: it has no factual ground for "Apple là hãng
    # máy nào" or "bảo hành HONOR 600 bao lâu" except by
    # hallucinating from its priors. Routing through the
    # deterministic module guarantees the answer names only
    # products that exist in the current DOCX session and uses
    # the verbatim copy from the catalog.
    from services.context_assembly.product_resolver import resolve_query
    from services.context_assembly.deterministic import (
        brand_question as det_brand_question,
        list_models_of_brand as det_list_models_of_brand,
        list_models_for_accessory_query as det_list_accessory,
        product_price as det_product_price,
        product_warranty as det_product_warranty,
        specific_accessory_for_model as det_specific_accessory,
    )
    # ``resolution`` was already computed earlier in the pipeline
    # (see product_keyword_override block) — reuse it.
    if resolution.is_brand_question and resolution.brand:
        # "Apple là hãng máy nào" — answer with the brand's lines.
        det = await det_brand_question(resolution.brand)
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        det_resp = AssistantAskResponse(
            answer=det.answer,
            citations=[],
            context_build_id=str(build.id or "deterministic"),
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["deterministic_answer"],
            conversation_id=conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=det_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            det_resp.message_id = message_id
        await update_state_from_turn(
            state=state, raw_query=payload.query,
            active_product=None,
            confirmed_storage=state.confirmed_storage,
            confirmed_color=state.confirmed_color,
            pending_clarification=None,
            last_turn_kind="brand_question",
            snapshot_version=int(build.snapshot_version or 0),
            active_brand=resolution.brand,
        )
        yield {"type": "final", "response": det_resp}
        return

    is_accessory_intent = bool(re.search(
        r"\b(ốp|op|d[áa]n|c[áa]p|s[ạa]c|tai\s*nghe|"
        r"airpods|buds|bao\s*da|ph[ụu]\s*ki[ệe]n|"
        r"adapter|c[ủu]\s*s[ạa]c|đ[ồo]ng\s*h[ồo])\b",
        payload.query.lower(),
    ))
    # Enter the deterministic path for an accessory query when
    # EITHER (a) the user is listing and named a brand, OR
    # (b) the user named a specific model + brand + accessory type.
    # The second case ("Ốp iPhone 18 Pro dưới 2 triệu") does not
    # trigger is_listing because the user did not say "nào", but
    # it is still a deterministic lookup.
    accessory_specific_brand = (
        is_accessory_intent and resolution.brand
    )
    if (resolution.is_listing and resolution.brand) or (
        # explicit-model accessory: "Ốp iPhone 18 Pro dưới 2 triệu"
        is_accessory_intent and resolution.brand and (
            resolution.model or any(
                tok in payload.query.lower()
                for tok in ("iphone 17", "iphone 18", "iphone 16",
                           "iphone 15", "iphone air", "galaxy s",
                           "xiaomi", "honor", "oppo", "vivo", "huawei")
            )
        )
    ):
        # "Có OPPO nào tầm 5 triệu?" / "Samsung có những mẫu nào"
        # / "Có phụ kiện nào cho iPhone mới mua" / "Ốp iPhone 18 Pro
        # dưới 2 triệu". Decide between phone-listing,
        # accessory-listing, and exact-model-accessory based on
        # the resolution + intents.
        is_accessory_intent = bool(re.search(
            r"\b(ốp|op|d[áa]n|c[áa]p|s[ạa]c|tai\s*nghe|"
            r"airpods|buds|bao\s*da|ph[ụu]\s*ki[ệe]n|"
            r"adapter|c[ủu]\s*s[ạa]c|đ[ồo]ng\s*h[ồo])\b",
            payload.query.lower(),
        ))
        # Exact-model accessory (ốp iPhone 18 Pro) takes
        # precedence over generic accessory listing.
        if is_accessory_intent and resolution.model:
            # Pull the actual accessory keyword from the raw
            # query (ốp / dán / sạc / cáp / tai nghe / airpods
            # / ...). The resolver's ``model`` field is the
            # phone model ("iphone 18 pro"), not the accessory
            # type, so we extract the type from the query.
            type_m = re.search(
                r"\b(ốp|d[áa]n|c[áa]p|s[ạa]c|"
                r"tai\s*nghe|airpods|buds|bao\s*da|"
                r"adapter|c[ủu]\s*s[ạa]c|đ[ồo]ng\s*h[ồo])\b",
                payload.query.lower(),
            )
            det = await det_specific_accessory(
                accessory_type=type_m.group(0) if type_m else "",
                model=resolution.model,
                brand=resolution.brand,
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        elif is_accessory_intent:
            det = await det_list_accessory(
                brand=resolution.brand, raw_query=payload.query,
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        else:
            det = await det_list_models_of_brand(
                brand=resolution.brand, category_hint="phone",
                budget_min=entities.budget_min,
                budget_max=entities.budget_max,
            )
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        det_resp = AssistantAskResponse(
            answer=det.answer,
            citations=[],
            context_build_id=str(build.id or "deterministic"),
            outcome="OK",
            mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["deterministic_answer"],
            conversation_id=conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=det_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            det_resp.message_id = message_id
        await update_state_from_turn(
            state=state, raw_query=payload.query,
            active_product=None,
            confirmed_storage=state.confirmed_storage,
            confirmed_color=state.confirmed_color,
            pending_clarification=None,
            last_turn_kind="brand_listing",
            snapshot_version=int(build.snapshot_version or 0),
            active_brand=resolution.brand,
            budget_min=entities.budget_min,
            budget_max=entities.budget_max,
        )
        yield {"type": "final", "response": det_resp}
        return

    # ---- Stage 4.5: pre-pricing variant clarification ----------------
    # If the user asked for a price and the R-block has more than one
    # variant with no storage narrowing, short-circuit and return the
    # variant list to the FE. The LLM is NEVER called for an
    # under-specified price quote — the decision must happen
    # before the answer branch.
    # ``entities`` is already extracted above for the budget lock.
    #
    # Two triggers for variant clarification:
    # (a) explicit pricing intent ("giá", "bao nhiêu", "mua") — caught by
    #     ``IntentKind.PRICING``;
    # (b) a follow-up "256GB" / "màu đen" / "Đen" inside an active
    #     pricing session where the user already has a pending
    #     clarification open. The ``pending_clarification`` state tracks
    #     which attribute the user still needs to confirm.
    # We use ``needs_variant_facts`` in the resolve_variant call so the
    # resolver knows whether to apply the "multiple candidates with
    # different prices" rule even when no explicit pricing keyword is
    # present in the raw query.
    intent_pricing = IntentKind.PRICING in entities.intents
    # Trigger (b): active pricing session where the user is still
    # confirming attributes (storage or color pending).
    in_pending_pricing_session = (
        state.active_product_id is not None
        and state.last_turn_kind == "pricing"
        and state.pending_clarification is not None
    )
    needs_variant_facts = intent_pricing or in_pending_pricing_session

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

    # A follow-up turn that names no product is about the product the
    # conversation already pinned. The R-block is ordered by search
    # score, so its first segment is NOT the product in play — it may
    # be an unrelated sibling line. Reading it here made "Con này bao
    # nhiêu GB?" answer about a different model than the one quoted.
    # The pinned product is loaded from the catalogue and validated
    # against the current session; an out-of-session product is
    # refused instead of being silently swapped for another one.
    pinned_product = await _load_pinned_product(
        product_repo=product_repo,
        state=state,
        resolution=resolution,
    )
    if pinned_product is _PINNED_UNAVAILABLE:
        # The pinned product left the current session, so this turn
        # cannot be answered from it. Ask which product is meant
        # rather than answering about an unrelated one.
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        stale_resp = AssistantAskResponse(
            answer=(
                "Sản phẩm em đang tra không còn trong dữ liệu hiện tại. "
                "Anh/chị cho em biết sản phẩm cần hỏi để em tra đúng nhé."
            ),
            citations=[],
            context_build_id=str(build.id or "deterministic"),
            outcome="NEEDS_CLARIFICATION",
            mode="FALLBACK",
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["pinned_product_unavailable"],
            conversation_id=conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=stale_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            stale_resp.message_id = message_id
        yield {"type": "final", "response": stale_resp}
        return
    if pinned_product is not None:
        primary_product = pinned_product

    # A follow-up price confirmation ("Giá 8 triệu à?") is about the
    # product the user is already looking at, NOT about whatever the
    # R-block happened to rank first. The budget filter is skipped for
    # such a turn, so the block is broad and its first segment can be an
    # unrelated accessory. Pin the active product so the variant
    # resolver reasons about the product actually in play.
    if (
        is_followup_budget
        and state.active_product_id
        and primary_product is not None
        and str(primary_product.get("id") or "") != str(state.active_product_id)
    ):
        try:
            active_doc = await product_repo.get_by_id(state.active_product_id)
        except Exception:
            active_doc = None
        if active_doc is not None:
            primary_product = {
                "id": str(state.active_product_id),
                "_id": str(state.active_product_id),
                "name": active_doc.get("name") or "",
                "variants": active_doc.get("variants") or [],
            }

    # Fallback: if no product landed in the R-block (e.g. a bare
    # follow-up like "256GB" on an active session) but the conversation
    # already has an active product, load it directly so the variant
    # resolver can still reason about confirmed attributes. Without
    # this, ``primary_product=None`` short-circuits the clarification
    # check and the LLM fires with an empty R-block, hallucinating.
    if primary_product is None and state.active_product_id is not None:
        try:
            prod_doc = await product_repo.get_by_id(state.active_product_id)
        except Exception:
            prod_doc = None
        if prod_doc:
            pid = str(prod_doc.get("_id") or "")
            # Only use the doc if it is not stale (still in a current
            # session) or if we have no other way to get a product.
            cs = prod_doc.get("current_session_id")
            if cs is not None:  # still approved / in-session
                variants = prod_doc.get("variants") or []
                primary_product = {
                    "id": pid,
                    "_id": pid,
                    "name": prod_doc.get("name") or "",
                    "variants": variants,
                }

    # One resolver for both call paths: it only pins a variant when the
    # attributes the user gave identify exactly one catalogue row, and
    # it never guesses on is_primary / list order / cheapest price.
    variant_resolution = resolve_variant(
        product=primary_product,
        storage_tokens=list(entities.storage or []),
        color_tokens=list(entities.colors or []),
        confirmed_storage=state.confirmed_storage,
        confirmed_color=state.confirmed_color,
        needs_variant_facts=needs_variant_facts,
    )
    # ----- 4.5c2 capacity (storage/RAM) answer ------------------------
    # "dung lượng bao nhiêu?" / "bao nhiêu GB?" is a spec question, not a
    # money one, and must never be answered with the warranty table. It
    # runs BEFORE the warranty branch (which wins on any product lookup)
    # and before the price branches, using the already-resolved product
    # and variant so the answer is grounded in the catalogue row.
    #
    # A question that asks for capacity AND price ("dung lượng và giá
    # bao nhiêu?") keeps both intents; the capacity branch answers the
    # spec and appends the money line from the same catalogue row. A
    # question that only carries a storage token ("512GB giá bao nhiêu?")
    # is a pure pricing question — the capacity regex does not fire, so
    # it never reaches this branch.
    if (
        IntentKind.CAPACITY in entities.intents
        and IntentKind.WARRANTY not in entities.intents
    ):
        from services.assistant_turn.variant_resolution import (
            color_matches,
            storage_matches,
        )
        from services.context_assembly.deterministic import (
            DeterministicAnswer,
            variant_capacity as det_variant_capacity,
            variant_capacity_and_price as det_variant_capacity_and_price,
        )

        det = None
        cap_product: Optional[Dict[str, Any]] = None
        cap_variant: Optional[Dict[str, Any]] = None
        # Prefer the conversation's product; fall back to the one the user
        # just named, so the very first capacity question is answered too.
        if primary_product is not None:
            cap_product = primary_product
        elif state.active_product_id:
            try:
                prod_doc = await product_repo.get_by_id(state.active_product_id)
            except Exception:
                prod_doc = None
            if prod_doc:
                cap_product = prod_doc
        if cap_product is None:
            # No product in the conversation and none in the R-block:
            # look the name up in the live catalogue so "Samsung Galaxy
            # S25 Ultra dung lượng bao nhiêu?" is answered from the
            # row instead of falling through to the warranty table.
            cap_product = await _lookup_product_by_name(
                product_repo,
                entities.product_keywords,
                payload.query,
            )
        if cap_product is not None:
            # Prefer the row the conversation already pinned (colour
            # included), then the attributes the user just typed, and
            # only then any row carrying the storage label. Choosing on
            # storage alone could answer about a different colour than
            # the one in play.
            want_storage = (
                state.confirmed_storage
                or (entities.storage[0] if entities.storage else None)
            )
            want_color = state.confirmed_color or (
                entities.colors[0] if entities.colors else None
            )
            # The SKU the assistant already quoted wins over any
            # attribute match, so a follow-up answers about exactly the
            # row that was quoted.
            confirmed_sku = getattr(state, "confirmed_variant_sku", None)
            if confirmed_sku:
                for v in (cap_product.get("variants") or []):
                    if str(v.get("variant_sku") or "") == confirmed_sku:
                        cap_variant = v
                        break
            if cap_variant is None and want_storage:
                exact: Optional[Dict[str, Any]] = None
                loose: Optional[Dict[str, Any]] = None
                for v in (cap_product.get("variants") or []):
                    if not storage_matches(str(v.get("storage") or ""), want_storage):
                        continue
                    if want_color and color_matches(
                        str(v.get("color") or ""), want_color
                    ):
                        exact = v
                        break
                    if loose is None:
                        loose = v
                cap_variant = exact or loose
            asks_color = IntentKind.COLOR in entities.intents
            if IntentKind.PRICING in entities.intents:
                det = await det_variant_capacity_and_price(
                    cap_product,
                    variant=cap_variant,
                    asks_memory=entities.asks_memory,
                    asks_color=asks_color,
                )
            else:
                det = await det_variant_capacity(
                    cap_product,
                    variant=cap_variant,
                    asks_memory=entities.asks_memory,
                    asks_color=asks_color,
                )
        elif cap_product is None and not state.active_product_id:
            # A capacity question with no product to read the spec from.
            # The turn must NOT fall through to the warranty table or a
            # generic answer — the data is missing, so we say so and ask
            # which product the Sales means.
            det = DeterministicAnswer(
                answer=(
                    "Anh/chị cho em biết sản phẩm cần hỏi dung lượng "
                    "và RAM để em tra đúng thông số trong hệ thống nhé."
                ),
                product_name="",
            )
        if det is not None:
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            cap_resp = AssistantAskResponse(
                answer=det.answer,
                citations=[],
                context_build_id=str(build.id or "deterministic"),
                outcome="OK",
                mode="FALLBACK",
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                model_used=None,
                warnings=["deterministic_answer"],
                conversation_id=conversation_id,
            )
            if det.needs_clarification:
                cap_resp.outcome = "NEEDS_CLARIFICATION"
                cap_resp.needs_clarification = det.needs_clarification
            message_id = await _persist_message(
                user=user, payload=payload, response=cap_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                cap_resp.message_id = message_id
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                active_product=(
                    {
                        "id": str(cap_product.get("id") or cap_product.get("_id") or ""),
                        "_id": str(cap_product.get("_id") or ""),
                        "name": cap_product.get("name"),
                        "brand": cap_product.get("brand"),
                        "model_family": cap_product.get("model_family"),
                    }
                    if cap_product is not None else None
                ),
                confirmed_storage=(
                    entities.storage[0] if entities.storage
                    else state.confirmed_storage
                ),
                confirmed_color=(
                    entities.colors[0] if entities.colors else state.confirmed_color
                ),
                pending_clarification=(
                    det.needs_clarification.get("field")
                    if det.needs_clarification else None
                ),
                last_turn_kind="capacity",
                snapshot_version=int(build.snapshot_version or 0),
                confirmed_variant_sku=(
                    str(cap_variant.get("variant_sku") or "")
                    if cap_variant is not None else None
                ),
            )
            yield {"type": "final", "response": cap_resp}
            return

    # ----- 4.5c3 colour answer ---------------------------------------
    # "Con này bao nhiêu GB, màu gì?" carries both intents and is
    # answered above, so this branch handles a colour-only question.
    # The colour comes from the same pinned row as the rest of the
    # facts; a row without a recorded colour says so instead of
    # guessing one.
    if (
        IntentKind.COLOR in entities.intents
        and IntentKind.CAPACITY not in entities.intents
        and IntentKind.WARRANTY not in entities.intents
        and IntentKind.PRICING not in entities.intents
        and IntentKind.STOCK not in entities.intents
    ):
        from services.context_assembly.deterministic import (
            variant_color as det_variant_color,
        )

        col_product = primary_product
        col_variant = None
        confirmed_sku = getattr(state, "confirmed_variant_sku", None)
        if col_product is not None and confirmed_sku:
            for v in (col_product.get("variants") or []):
                if str(v.get("variant_sku") or "") == confirmed_sku:
                    col_variant = v
                    break
        if col_product is not None:
            det = await det_variant_color(col_product, variant=col_variant)
            if det is not None:
                latency_ms = int((time.perf_counter() - t_start) * 1000)
                col_resp = AssistantAskResponse(
                    answer=det.answer,
                    citations=[],
                    context_build_id=str(build.id or "deterministic"),
                    outcome="OK",
                    mode="FALLBACK",
                    snapshot_version=int(build.snapshot_version or 0) or 1,
                    latency_ms=latency_ms,
                    model_used=None,
                    warnings=["deterministic_answer"],
                    conversation_id=conversation_id,
                )
                message_id = await _persist_message(
                    user=user, payload=payload, response=col_resp,
                    conversation_id=conversation_id,
                )
                if message_id:
                    col_resp.message_id = message_id
                await update_state_from_turn(
                    state=state,
                    raw_query=payload.query,
                    active_product=(
                        {
                            "id": str(col_product.get("id") or ""),
                            "_id": str(col_product.get("_id") or ""),
                            "name": col_product.get("name"),
                            "brand": col_product.get("brand"),
                            "model_family": col_product.get("model_family"),
                        }
                        if col_product is not None else None
                    ),
                    confirmed_storage=state.confirmed_storage,
                    confirmed_color=state.confirmed_color,
                    pending_clarification=None,
                    last_turn_kind="color",
                    snapshot_version=int(build.snapshot_version or 0),
                    confirmed_variant_sku=(
                        str(col_variant.get("variant_sku") or "")
                        if col_variant is not None else None
                    ),
                )
                yield {"type": "final", "response": col_resp}
                return

    # A follow-up price question on the SAME already-confirmed variant
    # must not re-ask. Confirmation requires both attributes to be
    # settled; the bot proposing a variant is not the user confirming it.
    skip_clarification = (
        variant_resolution.needs_clarification
        and (intent_pricing or in_pending_pricing_session)
        and state.active_product_id is not None
        and primary_product is not None
        and str(primary_product.get("id") or primary_product.get("_id") or "")
        == state.active_product_id
        and state.confirmed_storage is not None
        and state.confirmed_color is not None
    )
    if variant_resolution.needs_clarification and (intent_pricing or in_pending_pricing_session) and not skip_clarification:
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        clr_resp = AssistantAskResponse(
            answer=variant_resolution.reason,
            citations=[],
            context_build_id=str(build.id or "clarification"),
            outcome="NEEDS_CLARIFICATION",
            mode=_response_mode(build.mode),
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["variant_clarification_needed"],
            needs_clarification=variant_resolution.to_payload(),
            conversation_id=conversation_id,
        )
        await update_state_from_turn(
            state=state,
            raw_query=payload.query,
            active_product=primary_product,
            confirmed_storage=(
                entities.storage[0] if entities.storage else state.confirmed_storage
            ),
            confirmed_color=(
                entities.colors[0] if entities.colors else state.confirmed_color
            ),
            pending_clarification=variant_resolution.field_name,
            last_turn_kind="pricing",
            snapshot_version=int(build.snapshot_version or 0),
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=clr_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            clr_resp.message_id = message_id
        yield {"type": "citations", "items": []}
        yield {"type": "final", "response": clr_resp}
        return

    # ----- 4.5c variant-pinned quote --------------------------------
    # The variant is now fully confirmed (storage + colour narrow the
    # catalogue to exactly one row) and the turn belongs to a pricing
    # session. Quote from the catalogue row — never from the model, so
    # the SKU, price and stock the Sales reads are the verified facts.
    if variant_resolution.resolved and (intent_pricing or in_pending_pricing_session):
        from services.context_assembly.deterministic import variant_price
        active_doc = None
        if variant_resolution.product_id:
            try:
                active_doc = await product_repo.get_by_id(
                    variant_resolution.product_id
                )
            except Exception:
                active_doc = None
        det_v = await variant_price(
            active_doc or {"name": variant_resolution.product_name},
            variant_resolution.variant or {},
        )
        if det_v is not None:
            await update_state_from_turn(
                state=state,
                raw_query=payload.query,
                # The brand / family must ride along with the id: Stage
                # 0.4b only drops the saved product when it can compare
                # brands. Without them every variant-quote turn wrote a
                # state that no later "Xiaomi 17 giá bao nhiêu?" could
                # treat as a topic switch, so the old product answered
                # the new question.
                active_product={
                    "id": variant_resolution.product_id,
                    "_id": variant_resolution.product_id,
                    "name": variant_resolution.product_name,
                    "brand": (active_doc or {}).get("brand"),
                    "model_family": (active_doc or {}).get("model_family"),
                },
                confirmed_storage=(
                    str((variant_resolution.variant or {}).get("storage") or "")
                    or state.confirmed_storage
                ),
                confirmed_color=(
                    str((variant_resolution.variant or {}).get("color") or "")
                    or state.confirmed_color
                ),
                pending_clarification=None,
                last_turn_kind="pricing",
                snapshot_version=int(build.snapshot_version or 0),
            )
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            quote_resp = AssistantAskResponse(
                answer=det_v.answer,
                citations=[],
                context_build_id=str(build.id or "deterministic"),
                outcome="OK",
                mode="FALLBACK",
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                model_used=None,
                warnings=["deterministic_variant_quote"],
                conversation_id=conversation_id,
            )
            message_id = await _persist_message(
                user=user, payload=payload, response=quote_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                quote_resp.message_id = message_id
            yield {"type": "citations", "items": []}
            yield {"type": "final", "response": quote_resp}
            return

    # ----- Existing answer branch ------------------------------------
    # ----- Deterministic product-specific price/warranty path --------
    # When the user asked about a SINGLE product (extracted from
    # text) AND the intent is PRICING or WARRANTY, we answer from
    # the catalog directly. The LLM path below stays for any
    # case the deterministic path cannot serve (e.g. product
    # not in catalog, multiple variants the user has not picked).
    if resolution.product and resolution.brand and not resolution.is_listing:
        from core.database import get_database
        from bson import ObjectId
        from bson.errors import InvalidId
        from services.context_assembly.product_resolver import (
            canonical_brand,
        )
        # Locate the product row by name. We use a fuzzy contains
        # match against the in-session catalog so the user does
        # not have to type the exact "iPhone 18 Pro Max 256GB"
        # suffix — "iPhone 18 Pro" still resolves.
        db = get_database()
        cs = await db["docx_sessions"].find_one({"status": "Current"})
        cs_id = str(cs.get("_id")) if cs else None
        target = resolution.product
        prod = None
        # Try exact name first; fall back to case-insensitive
        # contains.
        async for p in db["products"].find(
            {"name": {"$regex": f"^{re.escape(target)}$", "$options": "i"},
             "current_session_id": cs_id} if cs_id else
            {"name": {"$regex": f"^{re.escape(target)}$", "$options": "i"}}
        ).limit(1):
            prod = p
            break
        if prod is None:
            async for p in db["products"].find(
                {"name": {"$regex": re.escape(target), "$options": "i"},
                 "current_session_id": cs_id} if cs_id else
                {"name": {"$regex": re.escape(target), "$options": "i"}}
            ).limit(1):
                prod = p
                break
        if prod is not None:
            pid = str(prod.get("_id") or "")
            intent_warranty = IntentKind.WARRANTY in entities.intents
            if intent_warranty:
                det = await det_product_warranty(pid)
            elif intent_pricing:
                det = await det_product_price(prod)
            else:
                det = None
            if det is not None:
                latency_ms = int((time.perf_counter() - t_start) * 1000)
                det_resp = AssistantAskResponse(
                    answer=det.answer,
                    citations=[],
                    context_build_id=str(build.id or "deterministic"),
                    outcome="OK",
                    mode="FALLBACK",
                    snapshot_version=int(build.snapshot_version or 0) or 1,
                    latency_ms=latency_ms,
                    model_used=None,
                    warnings=["deterministic_answer"],
                    conversation_id=conversation_id,
                )
                message_id = await _persist_message(
                    user=user, payload=payload, response=det_resp,
                    conversation_id=conversation_id,
                )
                if message_id:
                    det_resp.message_id = message_id
                await update_state_from_turn(
                    state=state, raw_query=payload.query,
                    active_product={
                        "id": pid, "_id": pid,
                        "name": prod.get("name"),
                        "brand": prod.get("brand"),
                        "model_family": prod.get("model_family"),
                    },
                    confirmed_storage=(
                        entities.storage[0] if entities.storage
                        else state.confirmed_storage
                    ),
                    confirmed_color=(
                        entities.colors[0] if entities.colors
                        else state.confirmed_color
                    ),
                    pending_clarification=None,
                    last_turn_kind=(
                        "warranty" if intent_warranty else "pricing"
                    ),
                    snapshot_version=int(build.snapshot_version or 0),
                )
                yield {"type": "final", "response": det_resp}
                return

# ----- 4.5b follow-up warranty / stock answer ---------------------
    # A bare "bảo hành bao lâu" or "còn hàng không" with no
    # explicit product but a still-valid active_product_id MUST
    # answer for that product. The deterministic path runs BEFORE
    # the LLM so the bot does not pull a generic FAQ from
    # another product.
    if IntentKind.WARRANTY in entities.intents and state.active_product_id and not resolution.product:
        det = await det_product_warranty(state.active_product_id)
        if det is not None and det.product_id:
            latency_ms = int((time.perf_counter() - t_start) * 1000)
            det_resp = AssistantAskResponse(
                answer=det.answer,
                citations=[],
                context_build_id=str(build.id or "deterministic"),
                outcome="OK",
                mode="FALLBACK",
                snapshot_version=int(build.snapshot_version or 0) or 1,
                latency_ms=latency_ms,
                model_used=None,
                warnings=["deterministic_answer"],
                conversation_id=conversation_id,
            )
            message_id = await _persist_message(
                user=user, payload=payload, response=det_resp,
                conversation_id=conversation_id,
            )
            if message_id:
                det_resp.message_id = message_id
            await update_state_from_turn(
                state=state, raw_query=payload.query,
                # The warranty answer was derived FROM the active
                # product, so that product must stay active. Clearing
                # it here broke the next follow-up ("Giá 8 triệu à?")
                # into a fresh budget search that answered about an
                # unrelated accessory.
                active_product={
                    "id": det.product_id,
                    "_id": det.product_id,
                    "name": det.product_name,
                    "brand": det.brand,
                },
                confirmed_storage=state.confirmed_storage,
                confirmed_color=state.confirmed_color,
                pending_clarification=None,
                last_turn_kind="warranty",
                snapshot_version=int(build.snapshot_version or 0),
            )
            yield {"type": "final", "response": det_resp}
            return

    # the rules half of the prompt is delivered as a *system*
    # message. The same text inside the user turn was read as quoted
    # material: the model answered with the banned openers verbatim and
    # echoed the question back. The retrieved data (D/R/P/F + the
    # question) stays in the user turn so block F keeps the strongest
    # retrieval position, right next to the query.
    system_rules, user_content = split_system_and_prompt(build.C)
    # fix — prefer the chat-style ``messages`` list over the
    # single-string ``prompt`` field. When ``prompt`` is sent,
    # Ollama auto-applies the model's chat template internally
    # and the assistant's chat-template tokens can leak into the
    # answer. Sending ``messages`` with explicit roles is the
    # contract Ollama's ``/api/chat`` endpoint expects, and the
    # gateway will pass them through verbatim.
    messages_list: list = []
    if system_rules and system_rules.strip():
        messages_list.append({"role": "system", "content": system_rules.strip()})
    if user_content and user_content.strip():
        messages_list.append({"role": "user", "content": user_content.strip()})
    llm_result = await llm_gateway.ask(LLMRequest(
        messages=messages_list,
        model=None,
        num_predict=600,
        stream=False,
        # Llama 3.1 chat template marker tokens — must never bleed
        # into the answer text. ``<|eot_id|>`` is the canonical end
        # of turn; ``<|end_of_text|>`` is the safety net for prompts
        # that hit the model-length cap. ``assistant:`` guards legacy
        # Mistral / Vicuna templates that re-emit the role label.
        stop=[
            "<|start_header_id|>",
            "<|eot_id|>",
            "<|end_of_text|>",
            "assistant:",
        ],
    ))

    latency_ms = int((time.perf_counter() - t_start) * 1000)
    raw_citations = _build_citations(build.segments)
    deduped = _dedupe_citations_by_source(raw_citations)
    enriched = await _enrich_citations(deduped, context_build_id=build.id)
    citations: list[dict[str, Any]] = [c.model_dump(exclude_none=True) for c in enriched]
    recommended_products = await _async_recommended_products(payload.query)
    yield {"type": "citations", "items": citations}

    if llm_result.ok:
        # HARD GUARD: refuse to emit an answer that still contains
        # chat-template markers or the literal ``assistant`` role
        # label repeated across multiple lines (the symptom of an
        # LLM that did not stop on ``<|eot_id|>``). Such output is
        # NEVER a usable answer — flip the result to ok=False so the
        # FALLBACK path renders the F-block instead of polluting
        # the chat bubble with template noise.
        if _is_template_leak(llm_result.answer or ""):
            logger.warning(
                "[assistant] LLM answer contains chat-template "
                "artifacts (leaked <|...|> or repeated 'assistant' "
                "label). Downgrading to FALLBACK."
            )
            llm_result = type(llm_result)(
                ok=False,
                answer=None,
                prompt_tokens=llm_result.prompt_tokens,
                completion_tokens=llm_result.completion_tokens,
                total_tokens=llm_result.total_tokens,
                ttft_ms=llm_result.ttft_ms,
                total_latency_ms=llm_result.total_latency_ms,
                truncated=llm_result.truncated,
                model_used=llm_result.model_used,
                error_class="template_leak",
            )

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
            mode=_response_mode(build.mode),
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            prompt_tokens=llm_result.prompt_tokens,
            completion_tokens=llm_result.completion_tokens,
            ttft_ms=llm_result.ttft_ms,
            model_used=llm_result.model_used,
            warnings=list(validation.warnings),
            recommended_products=recommended_products,
            corrected_fields=corrected_fields,
            conversation_id=conversation_id,
        )
        message_id = await _persist_message(
            user=user, payload=payload, response=ok_resp,
            conversation_id=conversation_id,
        )
        if message_id:
            ok_resp.message_id = message_id
        await update_state_from_turn(
            state=state,
            raw_query=payload.query,
            active_product=primary_product,
            confirmed_storage=(
                entities.storage[0] if entities.storage else state.confirmed_storage
            ),
            confirmed_color=(
                entities.colors[0] if entities.colors else state.confirmed_color
            ),
            pending_clarification=None,
            last_turn_kind=(
                "pricing" if intent_pricing
                else "stock" if IntentKind.STOCK in entities.intents
                else "warranty" if IntentKind.WARRANTY in entities.intents
                else "compatibility" if IntentKind.COMPATIBILITY in entities.intents
                else "qa"
            ),
            snapshot_version=int(build.snapshot_version or 0),
            active_brand=resolution.brand,
            budget_min=entities.budget_min,
            budget_max=entities.budget_max,
        )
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
        conversation_id=conversation_id,
    )
    fallback_message_id = await _persist_message(
        user=user, payload=payload, response=fallback_resp,
        conversation_id=conversation_id,
    )
    if fallback_message_id:
        fallback_resp.message_id = fallback_message_id
    await update_state_from_turn(
        state=state,
        raw_query=payload.query,
        active_product=primary_product,
        confirmed_storage=(
            entities.storage[0] if entities.storage else state.confirmed_storage
        ),
        confirmed_color=(
            entities.colors[0] if entities.colors else state.confirmed_color
        ),
        pending_clarification=None,
        last_turn_kind=(
            "pricing" if intent_pricing
            else "stock" if IntentKind.STOCK in entities.intents
            else "qa"
        ),
        snapshot_version=int(build.snapshot_version or 0),
        active_brand=resolution.brand,
        budget_min=entities.budget_min,
        budget_max=entities.budget_max,
    )
    yield {"type": "final", "response": fallback_resp}


@router.post(
    "/ask",
    response_model=AssistantAskResponse,
    dependencies=[Depends(rate_limit_assistant_dep)],
)
async def assistant_ask(
    payload: AssistantAskRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> AssistantAskResponse:
    """Handle POST /assistant/ask and return the assistant answer.

    The JSON endpoint shares the same queue + pipeline as the SSE
    endpoint but collects the events into a single response object.
    Idempotency is honoured here too: if a previous
    ``(user_id, conversation_id, request_id)`` already has an
    assistant message, that row is returned verbatim and a new
    Ollama call is NOT issued.
    """

    queue = get_assistant_queue()
    user_id = str(user.get("id") or user.get("_id") or user.get("username") or "")
    request_id = await _ensure_request_id(payload)
    conversation_id = payload.conversation_id

    # Idempotency replay — same envelope semantics as /ask/stream
    # but condensed into a single JSON response.
    existing = await _find_idempotent_message(
        user_id=user_id,
        conversation_id=conversation_id,
        request_id=request_id,
    )
    if existing is not None:
        # Resolve message_id with identity check (the previous
        # ``str(existing.get("id")) or ...`` pattern returned the
        # literal string "None" when ``id`` was absent because
        # ``str(None)`` is truthy). The raw collection read here
        # does NOT go through ``BaseRepository._convert_id``, so
        # ``id`` may be missing — fall back to ``_id``.
        raw_msg_id = existing.get("id")
        if raw_msg_id is None:
            raw_oid = existing.get("_id")
            raw_msg_id = str(raw_oid) if raw_oid is not None else None
        replayed = AssistantAskResponse(
            answer=existing.get("content") or "",
            citations=existing.get("citations") or [],
            context_build_id=str(existing.get("context_build_id") or "replayed"),
            message_id=raw_msg_id,
            outcome=(existing.get("outcome") or "OK"),
            mode=(existing.get("mode") or "FALLBACK"),
            snapshot_version=int(existing.get("snapshot_version") or 0) or 1,
            latency_ms=int(existing.get("latency_ms") or 0),
            prompt_tokens=existing.get("prompt_tokens"),
            completion_tokens=existing.get("completion_tokens"),
            ttft_ms=existing.get("ttft_ms"),
            model_used=existing.get("model_used"),
            warnings=list(existing.get("warnings") or []),
            corrected_fields=existing.get("corrected_fields") or None,
            conversation_id=(
                existing.get("conversation_id") or conversation_id or ""
            ) or None,
        )
        return replayed

    final_response: AssistantAskResponse | None = None
    error_code: str | None = None
    error_message: str | None = None
    client_cancelled = False
    t_start = time.perf_counter()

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

    async for ev in queue.stream(
        user_id=user_id,
        upstream=_upstream,
        receive=request.receive,
    ):
        ev_type = ev.get("type")
        if ev_type == "cancelled":
            # The client hung up (Stop button / network drop). The turn
            # was cancelled on purpose, so it is not an error.
            client_cancelled = True
            break
        if ev_type == "error":
            code = ev.get("code") or ""
            if code == "ALREADY_RUNNING":
                # Another request from this user is already active.
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=ev,
                    headers={"Retry-After": "2"},
                )
            # Other errors are forwarded into the closure for
            # transport-to-HTTP mapping below.
            error_code = code or "INTERNAL_ERROR"
            error_message = ev.get("message") or "Assistant pipeline failed."
            continue
        # Heartbeats / queue bookkeeping — discard for JSON.
        if ev_type in {"queued", "generating", "heartbeat", "done", "meta"}:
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
        if client_cancelled:
            # The client aborted the turn. Return a neutral envelope so
            # the caller sees a well-formed answer instead of a 500.
            return AssistantAskResponse(
                answer="",
                citations=[],
                context_build_id="cancelled",
                outcome="FALLBACK",
                mode="FALLBACK",
                snapshot_version=1,
                latency_ms=int((time.perf_counter() - t_start) * 1000),
                warnings=["client_cancelled"],
                conversation_id=conversation_id,
            )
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
    """Stream the /assistant/ask response as Server-Sent Events.

    Contract:

    * Frame 1 is always ``event: meta`` with ``request_id`` +
      ``conversation_id``.
    * Heartbeats ride as SSE comment lines (``: ping\\n\\n``) — they
      keep the connection open without polluting the chat bubble.
    * Exactly one ``final`` on the success path, with the full
      response envelope (``answer``/``status``/``conversation_id``/
      ``message_id``/``request_id``).
    * Infrastructure failures emit ``event: error`` with
      ``request_id``/``code``/``message``/``retryable``; no
      ``final`` follows.
    * Reusing the same ``request_id`` is a no-op: the previously
      persisted assistant message is replayed as ``meta`` + ``final``.
    """
    queue = get_assistant_queue()
    user_id = str(user.get("id") or user.get("_id") or user.get("username") or "")

    # Stamp / generate the request_id BEFORE we touch the queue so
    # the SSE envelope, the idempotency check, and the persistence
    # all see the same value.
    request_id = await _ensure_request_id(payload)
    conversation_id = payload.conversation_id

    async def _event_source() -> AsyncIterator[bytes]:
        # ---- 1. Idempotency replay ----------------------------------
        # Same (user, conversation, request_id) must NOT produce a
        # second Ollama call or a second persisted message. We
        # return the previously persisted assistant row, wrapped
        # in the standard envelope, so the FE renders identically.
        existing = await _find_idempotent_message(
            user_id=user_id,
            conversation_id=conversation_id,
            request_id=request_id,
        )
        if existing is not None:
            yield await _send_meta(
                request_id=request_id,
                conversation_id=existing.get("conversation_id") or conversation_id,
            )
            # Replay the original assistant response through the
            # FE-facing envelope. ``existing`` is a raw Mongo
            # document — only carry the fields the FE uses.
            #
            # Resolve the message_id: ``existing.get("id")`` is the
            # string mirror written by ``BaseRepository._convert_id``
            # when the row went through ``messages_repo``. The
            # idempotency lookup uses the raw collection here, so the
            # string mirror may be missing — fall back to ``_id``.
            # ``str(existing.get("id"))`` returns ``"None"`` (truthy)
            # when ``id`` is absent, so check identity before coercing.
            raw_msg_id = existing.get("id")
            if raw_msg_id is None:
                raw_oid = existing.get("_id")
                raw_msg_id = str(raw_oid) if raw_oid is not None else None
            replayed: dict[str, Any] = {
                "answer": existing.get("content") or "",
                "status": _status_from_outcome(existing.get("outcome") or "OK"),
                "conversation_id": existing.get("conversation_id"),
                "message_id": raw_msg_id,
                "request_id": request_id,
            }
            # Surface a couple of optional fields only when the
            # caller might read them, so legacy FE code does not
            # break on a missing key.
            for opt in ("outcome", "mode", "warnings", "snapshot_version"):
                if opt in existing and existing[opt] is not None:
                    replayed[opt] = existing[opt]
            yield _sse_frame("final", {
                "request_id": request_id,
                "response": replayed,
            })
            return

        # ---- 2. Live pipeline ---------------------------------------
        meta_sent = False

        async def _upstream():
            nonlocal meta_sent
            async for ev in _run_ask_pipeline(payload=payload, user=user):
                # Inject request_id onto every internal event so the
                # serialiser can stamp it onto the SSE frame.
                if isinstance(ev, dict) and "request_id" not in ev:
                    ev["request_id"] = request_id
                if not meta_sent:
                    yield {
                        "type": "meta",
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                    }
                    meta_sent = True
                yield ev

        try:
            async for ev in queue.stream(
                user_id=user_id,
                upstream=_upstream,
                receive=request.receive,
            ):
                ev_type = ev.get("type") or "message"

                # The client hung up mid-turn (Stop button / network
                # drop). The turn was cancelled on purpose, so it is
                # not an error — just close the stream.
                if ev_type == "cancelled":
                    return

                # Heartbeats: convert to SSE comment lines so the FE
                # keeps the connection open WITHOUT rendering extra
                # bubbles. We still send the first heartbeat as a
                # frame so the FE can show a typing indicator if it
                # wants to — but the comment form is the default.
                if ev_type == "heartbeat":
                    yield _SSE_COMMENT_LINE
                    continue

                # Bookkeeping from the queue that the FE does not
                # need on the wire (queued / generating / done).
                if ev_type in {"queued", "generating", "done"}:
                    # ``generating`` doubles as a typing indicator
                    # signal — keep it as a tiny frame so the FE
                    # can drive its own animation.
                    if ev_type == "generating":
                        yield _sse_frame("status", {
                            "request_id": request_id,
                            "phase": "generating",
                        })
                    continue

                # ``meta`` from the upstream is forwarded verbatim
                # so we do NOT double-send it.
                if ev_type == "meta":
                    if not meta_sent:
                        yield _sse_frame("meta", {
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                        })
                        meta_sent = True
                    continue

                # Citations: carry the request_id but otherwise keep
                # the existing shape — the FE already consumes it.
                if ev_type == "citations":
                    yield _sse_frame("citations", {
                        "request_id": request_id,
                        "items": ev.get("items") or [],
                    })
                    continue

                # Final: wrap the AssistantAskResponse in the FE
                # envelope. Do NOT emit a second meta after this.
                if ev_type == "final":
                    response = ev.get("response")
                    if response is None:
                        # Empty final — surface as a heartbeat so the
                        # connection does not close silently.
                        yield _SSE_COMMENT_LINE
                        continue
                    envelope = _response_to_envelope_dict(response)
                    # Echo request_id and status per the contract.
                    envelope.setdefault("request_id", request_id)
                    envelope.setdefault("status", "OK")
                    # ``message_id`` round-trip from the persistence
                    # step (set by _persist_message on the response).
                    if hasattr(response, "message_id"):
                        envelope.setdefault("message_id", response.message_id)
                    if hasattr(response, "conversation_id"):
                        envelope.setdefault(
                            "conversation_id", response.conversation_id,
                        )
                    yield _sse_frame("final", {
                        "request_id": request_id,
                        "response": envelope,
                    })
                    return

                # Error: terminal. Wrap with retryable flag and the
                # request_id so the FE can match it to its send.
                if ev_type == "error":
                    code = ev.get("code") or "INTERNAL_ERROR"
                    yield _sse_frame("error", {
                        "request_id": request_id,
                        "code": code,
                        "message": _safe_error_message(
                            code, ev.get("message") or "",
                        ),
                        "retryable": _is_retryable(code),
                    })
                    return

                # Anything else (status, internal markers) is
                # surfaced as an untyped SSE event for forward
                # compatibility, but with the request_id stamped.
                yield _sse_frame(ev_type, {**ev, "request_id": request_id})
        except asyncio.CancelledError:
            # Client closed the connection — do NOT try to send more
            # frames; the generator will be GC'd and the disconnect
            # watcher inside AssistantQueue will cancel the upstream.
            return
        except Exception as exc:  # noqa: BLE001
            # Defensive: if the queue itself raises after headers
            # were sent, ship a single ``error`` event before
            # closing. We only do this when the request is still
            # alive (the client may have already disconnected).
            if not await _client_disconnected(request):
                yield _sse_frame("error", {
                    "request_id": request_id,
                    "code": "INTERNAL_ERROR",
                    "message": "Assistant stream failed unexpectedly.",
                    "retryable": True,
                })

    return StreamingResponse(
        _event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            # Disable nginx / Cloudflare response buffering so the
            # FE gets the meta frame immediately and heartbeats
            # actually reach the client.
            "X-Accel-Buffering": "no",
            # Prevent any intermediate proxy from holding onto
            # bytes until the response body is complete. The
            # ``Content-Length`` is omitted on purpose; the
            # ``no-store`` directive tells caches not to retain
            # anything; ``Content-Encoding: identity`` skips gzip
            # buffering; ``Trailer``-style tricks are not available
            # in plain HTTP/1.1 SSE so we rely on
            # ``X-Accel-Buffering`` + a periodic 8-byte heartbeat
            # (``: ping\n\n``) that most proxies will flush.
            "Pragma": "no-cache",
            "Content-Encoding": "identity",
        },
    )


#: Tokens that mark chat-template / role-label leakage. When the
#: model failed to stop on ``<|eot_id|>`` it sometimes emits the
#: next header or the role label as plain text. A single
#: appearance is suspicious; two or more appearances (across
#: distinct lines) is a hard reject — the answer is template
#: noise and must not reach the FE.
_TEMPLATE_LEAK_TOKENS: tuple = (
    "<|start_header_id|>",
    "<|eot_id|>",
    "<|end_of_text|>",
    "<|begin_of_text|>",
    "<<SYS>>",
    "<</SYS>>",
    "[INST]",
    "[/INST]",
)


def _is_template_leak(answer: str) -> bool:
    """True when the LLM answer contains chat-template artifacts.

    Triggers on:
    * any of the template marker tokens above, anywhere in the text
    * the literal "assistant" / "user" role label followed by ":"
      appearing on TWO OR MORE distinct lines (the symptom of the
      model continuing to alternate role turns instead of stopping)
    * the response STARTS with the role label (the model re-emitted
      its own role header at the top of the answer instead of
      just answering the question). This is a real failure mode
      of Llama 3.1 when the prompt template is auto-applied to
      a single-string ``prompt`` field; we now use the
      ``messages`` form so this is mostly defensive.
    * the response STARTS with "assistant" — even on a single line
      — because that means the model re-emitted its role label
      as the first word of its reply.
    """
    if not answer:
        return False
    # Direct token leak — never acceptable in a customer-facing
    # bubble. The text may LEGITIMATELY mention one of these strings
    # inside a quoted spec, so we only flag when the token is on
    # its own line (preceded by a line break) or surrounded by
    # spaces — the chat template always emits it in that form.
    for tok in _TEMPLATE_LEAK_TOKENS:
        # word-boundary only applies to alpha tokens; angle-bracket
        # tokens use a literal substring check that requires
        # whitespace on either side.
        if tok.startswith("<"):
            if re.search(r"(?:^|[\s\n])" + re.escape(tok), answer):
                return True
        else:
            if re.search(r"(?:^|[\s\n])" + re.escape(tok) + r"(?:[\s\n]|$)", answer):
                return True
    # Repeated role label — "assistant:" on 2+ lines means the
    # model produced a multi-turn dialogue instead of an answer.
    label_lines = sum(
        1
        for line in answer.splitlines()
        if re.match(r"^\s*(assistant|user)\s*:\s*", line, re.IGNORECASE)
    )
    if label_lines >= 2:
        return True
    # Mid-text "assistant:" appearing at the start of any line
    # (not just the very first line) is also a leak symptom —
    # the model re-emitted its role label as a transition
    # marker, which never belongs in a customer answer.
    if label_lines >= 1 and "\n" in answer:
        # If the "assistant:" line is on the FIRST line, the
        # single-line-prefix check above already caught it.
        # Otherwise it's mid-text and we must fire.
        first_line = answer.splitlines()[0]
        first_is_role = bool(
            re.match(r"^\s*(assistant|user)\s*:\s*", first_line, re.IGNORECASE)
        )
        if not first_is_role:
            return True
    # Single-line role prefix at the start of the answer. The
    # LLM is supposed to answer the user — the role label is
    # part of the template, not the answer. Strip it would be
    # a silent fix; the model is hallucinating the chat
    # structure, so we MUST treat it as a leak and trigger the
    # FALLBACK path. The Sales-facing answer will be the F-block
    # facts, which are always correct.
    stripped_lead = answer.lstrip()
    # Match ``assistant`` / ``user`` either followed by ``:`` /
    # ``：`` (canonical) OR followed by a newline / end-of-string /
    # whitespace alone (the model re-emitted the bare role label
    # as a turn header without the colon, which is also a chat-
    # template leak — Llama 3.1 sometimes does this when its
    # stop token list does not include the bare label).
    if re.match(
        r"(?i)^(assistant|user)\s*([:：]|\n|$)",
        stripped_lead,
    ):
        return True
    # Mid-text "assistant:" on a non-first line is also a leak
    # symptom. The model re-emitted its role label as a turn
    # transition marker after producing some content; that
    # never belongs in a customer answer.
    lines = answer.splitlines()
    for idx, line in enumerate(lines[1:], start=1):
        if re.match(r"^\s*(assistant|user)\s*[:：]\s*", line, re.IGNORECASE):
            return True
    return False


def _response_mode(build_mode: str) -> str:
    """Map ``ContextBuild.mode`` onto the assistant-ask contract enum.

    ``ContextBuild`` can be ``NO_DATA`` (nothing could be assembled),
    but that value is not part of the response contract — it would
    fail validation and surface as a 500. No context to serve means
    the answer came from the Rule Engine path, which the contract
    names ``FALLBACK``.
    """
    if build_mode == "NO_DATA":
        return "FALLBACK"
    return build_mode if build_mode in ("FULL_CONTEXT", "DOS_RAG", "FALLBACK") else "FALLBACK"


def _status_from_outcome(outcome: str) -> str:
    """Map a stored ``outcome`` to the FE-facing ``status`` field.

    The FE contract uses ``OK`` for both successful and
    FALLBACK/CORRECTED answers (the FE shows them in green/orange
    but does not block the bubble on a non-OK outcome). Only
    ``NO_DATA`` and ``NEEDS_CLARIFICATION`` deserve a non-OK
    status, so the FE can render them as a separate banner.
    """
    if outcome in ("OK", "CORRECTED", "FALLBACK"):
        return "OK"
    if outcome in ("NEEDS_CLARIFICATION", "NO_DATA"):
        return outcome
    return "OK"


# Codes the FE should retry. ``ALREADY_RUNNING`` and queue-side
# errors are intentionally excluded — the FE has to back off and
# re-send, not retry the same turn.
_RETRYABLE_CODES = frozenset({
    "INTERNAL_ERROR",
    "QUEUE_TIMEOUT",
    "CONTEXT_BUDGET_EXCEEDED",
    "LLM_UNAVAILABLE",
})


def _is_retryable(code: str) -> bool:
    return code in _RETRYABLE_CODES


#: Codes the FE MUST NOT show to the user. We keep the messages
#: short and operator-friendly so a leaked detail does not break
#: the chat UI.
_SAFE_ERROR_MESSAGES = {
    "SNAPSHOT_NOT_BUILT": (
        "Knowledge snapshot chưa sẵn sàng. Vui lòng thử lại sau ít phút."
    ),
    "CONTEXT_BUDGET_EXCEEDED": (
        "Câu hỏi vượt quá ngân sách ngữ cảnh cho phép. "
        "Vui lòng rút gọn hoặc đặt câu hỏi cụ thể hơn."
    ),
    "QUEUE_TIMEOUT": "Hàng đợi trợ lý quá tải, vui lòng thử lại.",
    "LLM_UNAVAILABLE": (
        "Mô hình AI tạm thời không khả dụng. Vui lòng thử lại."
    ),
    "INTERNAL_ERROR": "Đã xảy ra lỗi khi xử lý câu hỏi.",
}


def _safe_error_message(code: str, fallback: str) -> str:
    """Return a user-safe message for the given error code."""
    return _SAFE_ERROR_MESSAGES.get(code, fallback or "Đã xảy ra lỗi.")


async def _client_disconnected(request: Request) -> bool:
    """Best-effort check whether the client has closed the stream."""
    try:
        msg = await asyncio.wait_for(request.receive(), timeout=0.0)
    except asyncio.TimeoutError:
        return False
    except Exception:
        return True
    return bool(msg and msg.get("type") == "http.disconnect")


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

    Idempotent: a second submission overwrites the first. Pass
    ``rating: null`` (or omit it) to clear the existing feedback —
    used by the FE when the user un-clicks a thumbs button.
    The endpoint always belongs to the message's owner; cross-user
    writes are not supported (we re-use the message-lookup gate from
    the history list, so SALES can only rate their own messages and
    SALES_MANAGER / SYSTEM_ADMIN can rate any).
    """
    existing = await messages_repo.get_by_id(message_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="message_not_found",
        )
    # SALES can only rate their own messages. SM / SA can rate any.
    if user.get("role") == "SALES":
        owner_id = str(existing.get("user_id") or "")
        caller_id = str(user.get("id") or user.get("_id") or "")
        if owner_id and caller_id and owner_id != caller_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="not_owner",
            )
    await messages_repo.set_feedback(
        message_id,
        rating=payload.rating,
        comment=payload.comment,
    )
    return FeedbackResponse(ok=True, message_id=str(message_id))
