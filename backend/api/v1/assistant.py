

from __future__ import annotations

import asyncio
import json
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
            # Agent 4 — idempotency key. Persisted so a retry with
            # the same (user_id, conversation_id, request_id) can
            # short-circuit BEFORE the pipeline runs again.
            "request_id": (getattr(payload, "request_id", None) or None),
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
# SSE envelope helpers (T4.4-S0 §2 — Agent 4 owns this surface)
# ---------------------------------------------------------------------------
#
# The contract for the FE (see Agent 2 / Agent 4 chat agreement):
#
# * Every event MUST be a single SSE frame:
#       event: <type>\n
#       data: <json>\n
#       \n
# * Heartbeats ride as SSE comment lines (": ping\n\n") so the FE
#   keeps the connection open WITHOUT injecting text into the chat
#   bubble. The Agent 3 AssistantQueue already emits
#   ``{"type":"heartbeat"}`` events; we just translate them to
#   comments here, never into ``event: heartbeat`` data frames.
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
#   returned through the same SSE envelope (meta + final) so the
#   FE bubble can render idempotently.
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

    Kept separate from ``_sse_default`` so the FE contract is owned
    by Agent 4 even when the response model is enriched later. We
    strip server-only fields (``context_build_id``) from the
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

    Reads the ``messages`` collection directly (the FE-owned
    messages_repo is Agent 3's surface; Agent 4 only needs a
    one-column read for idempotency, so we avoid touching the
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


def _norm_lower(text: str) -> str:
    """Lowercase + collapse whitespace + strip leading punctuation."""
    if not text:
        return ""
    return " ".join(text.lower().split())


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
        ClarificationNeed,
        ConversationState,
        ensure_owned,
        new_conversation_id,
        needs_pricing_clarification,
        resolve_followup,
        update_state_from_turn,
    )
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
        # product the user is asking about. Master context §4: the
        # bot's previous turn names a candidate, the user's follow-up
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
                ):
                    effective_query = f"{effective_query} {t}"

    product_keywords_override = list(payload.product_keywords or [])
    if followup_resolution.get("resolved") and followup_resolution.get("active_product_id"):
        pid = followup_resolution["active_product_id"]
        if pid not in product_keywords_override:
            product_keywords_override.append(pid)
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
            conversation_id=conversation_id,
        )
        # fix — even when the orchestrator short-circuits to NO_DATA
        # (the user typed a bare follow-up like "512" / "đổi sang 256"
        # with no fresh product keyword), the conversation state must
        # still record the (resolved) active product so the NEXT
        # follow-up can keep building on it. Without this the state
        # is wiped every time a turn misses extraction, and a chain
        # of bare follow-ups always returns NO_DATA. Master context §4
        # requires the state to outlive the per-turn signal check.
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

                                                                             
    # ---- Stage 4.5: pre-pricing variant clarification ----------------
    # If the user asked for a price and the R-block has more than one
    # variant with no storage narrowing, short-circuit and return the
    # variant list to the FE. The LLM is NEVER called for an
    # under-specified price quote — the master context §5 requires
    # the decision to happen before the answer branch.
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
    clarification: ClarificationNeed = needs_pricing_clarification(
        product=primary_product,
        storage=entities.storage,
        color=entities.colors,
        intent_pricing=intent_pricing,
    )
    if clarification.needs_clarification and intent_pricing:
        latency_ms = int((time.perf_counter() - t_start) * 1000)
        clr_resp = AssistantAskResponse(
            answer=clarification.reason,
            citations=[],
            context_build_id=str(build.id or "clarification"),
            outcome="NEEDS_CLARIFICATION",
            mode=build.mode,
            snapshot_version=int(build.snapshot_version or 0) or 1,
            latency_ms=latency_ms,
            model_used=None,
            warnings=["variant_clarification_needed"],
            needs_clarification={
                "field": clarification.field,
                "reason": clarification.reason,
                "product_id": clarification.product_id,
                "product_name": clarification.product_name,
                "candidates": [
                    {
                        "variant_sku": str(c.get("variant_sku") or ""),
                        "storage": str(c.get("storage") or ""),
                        "color": str(c.get("color") or ""),
                        "price": c.get("price"),
                        "stock_qty": c.get("stock_qty"),
                    }
                    for c in clarification.candidates
                ],
            },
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
            pending_clarification=clarification.field,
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

    # ----- Existing answer branch ------------------------------------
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
    )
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
                    status_code=status.HTTP_429_TOO_REQUESTS,
                    detail=ev,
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

    Contract (Agent 4 owns this surface):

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
            # NOTE: the previous revision did
            #   ``str(existing.get("id")) or str(existing["_id"])``
            # which evaluates to ``"None"`` (truthy) when ``id`` is
            # absent, so the fallback never fired and the FE saw a
            # literal string ``"None"``. Fix by checking identity
            # before coercing.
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
        },
    )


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
