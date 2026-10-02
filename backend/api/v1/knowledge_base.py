"""Knowledge base screen APIs (mục 8 of the master doc).

GET    /api/v1/knowledge-base/overview
        Current session, snapshot version, included documents, product counts
        by category, exclusions and reasons.

GET    /api/v1/knowledge-base/capacity
        Total tokens vs the configured Llama 3.1 context window
        (OLLAMA_NUM_CTX) and the model's hard ceiling. Predicts the
        context-builder mode (FULL_CONTEXT or DOS_RAG) the next call
        will pick.

POST   /api/v1/knowledge-base/rebuild
        Force-rebuild the snapshot (PRODUCT_ADMIN / SYSTEM_ADMIN only).

POST   /api/v1/knowledge-base/preview-context
        Build a context for a query WITHOUT calling the LLM. Returns
        mode, segment list, token counts and snapshot version so the FE
        can show "what the AI would see".
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from config.llm import B_EFF, OLLAMA_NUM_CTX, R_RESERVE, describe_budget
from core.config import settings
from core.database import get_database
from core.rbac import Role, require_role
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from services.context_assembly import ContextBuildOptions, build_context
from services.knowledge_builder import knowledge_builder
from services.docx_versions import docx_session_service

router = APIRouter(prefix="/knowledge-base", tags=["knowledge-base"])


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------
@router.get("/overview")
async def kb_overview(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Top-level snapshot of the knowledge base state."""
    db = get_database()
    snapshot = await knowledge_snapshot_repo.get_latest()
    current = await docx_session_service.get_current()
    pending = await docx_session_service.get_pending()

    included_docs = snapshot.get("included_doc_versions", []) if snapshot else []
    included_policies = snapshot.get("included_policy_versions", []) if snapshot else []

    # Doc classification by scope/kind field on document_versions.
    doc_breakdown: Dict[str, int] = {"guide": 0, "policy": 0, "other": 0}
    if included_docs:
        ids = [d.get("version_id") for d in included_docs if d.get("version_id")]
        if ids:
            from bson import ObjectId
            oids = []
            for v in ids:
                try:
                    oids.append(ObjectId(str(v)))
                except Exception:
                    continue
            async for row in db["document_versions"].find({"_id": {"$in": oids}},
                                                          projection={"kind": 1}):
                kind = (row.get("kind") or "other").lower()
                doc_breakdown[kind] = doc_breakdown.get(kind, 0) + 1

    # Product counts grouped by category_id.
    product_pipeline = [
        {"$match": {}},
        {"$group": {"_id": "$category_id", "count": {"$sum": 1}}},
    ]
    products_by_category: Dict[str, int] = {}
    in_session = await db["products"].count_documents({"current_session_id": {"$ne": None}})
    out_of_session = await db["products"].count_documents({
        "$or": [
            {"current_session_id": None},
            {"current_session_id": {"$exists": False}},
        ]
    })
    async for row in db["products"].aggregate(product_pipeline):
        products_by_category[str(row.get("_id") or "unknown")] = int(row.get("count") or 0)

    # Resolve category slugs to display names so the FE can render
    # "Điện thoại" instead of "phone". Categories live in a separate
    # collection; the slug is the same value ``products.category_id``
    # stores, so a single lookup per distinct id is enough.
    category_names: Dict[str, str] = {}
    if products_by_category:
        async for cat in db["categories"].find(
            {"slug": {"$in": list(products_by_category.keys())}},
            projection={"slug": 1, "name": 1},
        ):
            slug = str(cat.get("slug") or "")
            if slug:
                category_names[slug] = cat.get("name") or slug
    products_by_category_labeled: Dict[str, Any] = {}
    for slug, count in products_by_category.items():
        products_by_category_labeled[slug] = {
            "name": category_names.get(slug, slug),
            "count": count,
        }

    # Exclusions: superseded / rejected docs + drafts.
    excluded_docs: List[Dict[str, Any]] = []
    async for v in db["document_versions"].find(
        {"status": {"$in": ["Superseded", "Rejected", "Draft", "PendingApproval"]}},
        projection={
            "title": 1,
            "status": 1,
            "docx_session_id": 1,
            "kind": 1,
            "scope": 1,
            "version_no": 1,
            "created_at": 1,
            "approved_at": 1,
            "superseded_at": 1,
            "rejection_note": 1,
        },
    ).limit(200):
        excluded_docs.append({
            "version_id": str(v.get("_id")),
            "title": v.get("title") or "",
            "status": v.get("status") or "",
            "session_id": str(v.get("docx_session_id") or ""),
            "kind": v.get("kind") or "other",
            "scope": v.get("scope") or "",
            "version_no": int(v.get("version_no") or 0),
            "reason": _exclusion_reason(v),
        })

    return {
        "current_session": _session_to_overview(current) if current else None,
        "pending_session": _session_to_overview(pending) if pending else None,
        "snapshot_version": int(snapshot.get("snapshot_version") or 0) if snapshot else 0,
        "snapshot_built_at": (
            snapshot.get("built_at").isoformat()
            if snapshot and isinstance(snapshot.get("built_at"), datetime)
            else None
        ),
        "total_tokens": int(snapshot.get("total_tokens") or 0) if snapshot else 0,
        "included_documents": [
            {
                "version_id": d.get("version_id"),
                "doc_id": d.get("doc_id"),
                "version_no": d.get("version_no"),
                "title": d.get("title"),
                "token_count": int(d.get("token_count") or 0),
            }
            for d in included_docs
        ],
        "documents_by_kind": doc_breakdown,
        "included_policy_count": len(included_policies),
        "products_by_category": products_by_category_labeled,
        "products_in_current_session": in_session,
        "products_out_of_current_session": out_of_session,
        "excluded_documents": excluded_docs,
        "counts": (current.get("counts") if current else (snapshot.get("counts") if snapshot else {})),
    }


def _session_to_overview(session: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(session.get("id") or session.get("_id") or ""),
        "session_no": int(session.get("session_no") or 0),
        "session_name": session.get("session_name") or "",
        "status": session.get("status") or "",
        "filename": session.get("filename") or "",
        "uploaded_by": session.get("uploaded_by") or "",
        "uploaded_by_role": session.get("uploaded_by_role") or "",
        "uploaded_at": _iso(session.get("uploaded_at")),
        "approved_by": session.get("approved_by") or "",
        "approved_by_role": session.get("approved_by_role") or "",
        "approved_at": _iso(session.get("approved_at")),
        "rejected_by": session.get("rejected_by") or "",
        "rejection_reason": session.get("rejection_reason") or "",
        "snapshot_version": int(session.get("snapshot_version") or 0),
        "counts": session.get("counts") or {},
    }


def _iso(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _exclusion_reason(doc: Dict[str, Any]) -> str:
    """Human-readable reason an excluded doc was dropped from the snapshot.

    The status field is the source of truth (``Superseded`` /
    ``Rejected`` / ``Draft`` / ``PendingApproval``); the rest of the
    string is one short Vietnamese phrase the FE can render verbatim.
    Kept short so it fits in a single 10px-font row alongside the
    title and the status badge.
    """
    status = (doc.get("status") or "").strip()
    if status == "Superseded":
        return "Phiên cũ — phiên mới đã duyệt"
    if status == "Rejected":
        note = doc.get("rejection_note") or ""
        if note:
            return f"Bị từ chối: {str(note)[:60]}"
        return "Bị từ chối"
    if status == "PendingApproval":
        return "Đang chờ duyệt"
    if status == "Draft":
        return "Bản nháp chưa gửi duyệt"
    return status or "Không xác định"


# ---------------------------------------------------------------------------
# Capacity
# ---------------------------------------------------------------------------
@router.get("/capacity")
async def kb_capacity(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Token usage and the predicted context-builder mode."""
    snapshot = await knowledge_snapshot_repo.get_latest()
    total_tokens = int(snapshot.get("total_tokens") or 0) if snapshot else 0

    # The model's hard ceiling for Llama 3.1 8B is 128K tokens. The
    # real per-call ceiling is the configured ``OLLAMA_NUM_CTX`` (16K
    # by default). Surface both so the FE can draw a meaningful bar.
    model_max = 131072
    configured = OLLAMA_NUM_CTX
    usage_pct = round(100.0 * total_tokens / max(configured, 1), 1)
    warning = usage_pct >= 90.0

    # Predict the next build mode by re-running the budgeter on a
    # lightweight probe. We don't actually need to re-tokenise the
    # corpus — a deterministic projection from total_tokens is
    # sufficient and matches what the orchestrator picks in practice.
    if total_tokens <= B_EFF:
        predicted_mode = "FULL_CONTEXT"
    else:
        predicted_mode = "DOS_RAG"

    return {
        "total_tokens": total_tokens,
        "configured_context_limit": configured,
        "model_max_tokens": model_max,
        "b_eff": B_EFF,
        "r_reserve": R_RESERVE,
        "ollama_model": settings.OLLAMA_MODEL,
        "usage_percent": usage_pct,
        "warning": warning,
        "predicted_mode": predicted_mode,
        "budget": describe_budget(),
    }


# ---------------------------------------------------------------------------
# Rebuild
# ---------------------------------------------------------------------------
@router.post("/rebuild")
async def kb_rebuild(
    _actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
) -> Dict[str, Any]:
    snapshot = await knowledge_builder.rebuild()
    return {
        "snapshot_version": int(snapshot.get("snapshot_version") or 0),
        "total_tokens": int(snapshot.get("total_tokens") or 0),
        "built_at": (
            snapshot.get("built_at").isoformat()
            if isinstance(snapshot.get("built_at"), datetime)
            else None
        ),
    }


# ---------------------------------------------------------------------------
# Preview context (no LLM)
# ---------------------------------------------------------------------------
class PreviewContextBody(BaseModel):
    query: str
    qty: Optional[int] = 1
    product_keywords: Optional[List[str]] = None


@router.post("/preview-context")
async def kb_preview_context(
    payload: PreviewContextBody,
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Build a context for the query WITHOUT calling the LLM.

    Returns the segments, the mode and the snapshot version so the
    FE can show "what the AI would see" for this question.
    """
    try:
        build = await build_context(ContextBuildOptions(
            query=payload.query,
            qty=int(payload.qty or 1),
            product_keywords=payload.product_keywords or None,
            persist=False,
        ))
    except Exception as exc:
        raise HTTPException(500, {
            "error": {
                "code": "PREVIEW_FAILED",
                "message": f"Không dựng được ngữ cảnh / Failed to build context: {exc}",
            }
        })

    return {
        "snapshot_version": int(getattr(build, "snapshot_version", 0) or 0),
        "mode": getattr(build, "mode", "NO_DATA"),
        "token_budget": int(getattr(build, "token_budget", 0) or 0),
        "tokens_used": int(getattr(build, "tokens_used", 0) or 0),
        "segments": [
            {
                "source_type": s.source_type,
                "source_id": s.source_id,
                "version_no": s.version_no,
                "original_order_index": int(s.original_order_index or 0),
                "token_count": int(s.token_count or 0),
                "title": s.title,
            }
            for s in (build.segments or [])
        ],
        "f_size": int(getattr(build, "F_size", 0) or 0),
        "r_size": int(getattr(build, "R_size", 0) or 0),
        "p_size": int(getattr(build, "P_size", 0) or 0),
        "d_size": int(getattr(build, "D_size", 0) or 0),
        "build_latency_ms": int(getattr(build, "build_latency_ms", 0) or 0),
    }