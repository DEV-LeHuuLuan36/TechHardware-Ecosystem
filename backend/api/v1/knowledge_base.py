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

from fastapi import APIRouter, Depends, HTTPException, Query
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

    doc_breakdown: Dict[str, int] = {"guide": 0, "policy": 0, "other": 0}
    kind_by_version: Dict[str, str] = {}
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
                kind_by_version[str(row.get("_id"))] = kind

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

    # Per-scope breakdown so FE can keep Current/all consistent
    # between cards, charts and filters.
    in_session_by_raw: Dict[str, int] = {}
    try:
        async for row in db["products"].aggregate([
            {"$match": {"current_session_id": {"$ne": None}}},
            {"$group": {"_id": "$category_id", "count": {"$sum": 1}}},
        ]):
            in_session_by_raw[str(row.get("_id") or "unknown")] = int(row.get("count") or 0)
    except Exception:
        in_session_by_raw = {}

    category_names: Dict[str, str] = {}
    category_canonical: Dict[str, str] = {}
    if products_by_category:
        cats = await db["categories"].find(
            {},
            projection={"slug": 1, "name": 1},
        ).to_list(length=500)
        by_key: Dict[str, str] = {}
        canonical_by_key: Dict[str, str] = {}
        for cat in cats:
            label = cat.get("name") or cat.get("slug") or ""
            canonical = str(cat.get("slug") or cat.get("_id") or cat.get("id") or label)
            for key in (str(cat.get("_id") or ""), str(cat.get("id") or ""),
                        str(cat.get("slug") or ""), str(cat.get("name") or "")):
                if key and key not in by_key:
                    by_key[key] = label
                    canonical_by_key[key] = canonical
        for key in list(products_by_category.keys()):
            if key in by_key:
                category_names[key] = by_key[key]
                category_canonical[key] = canonical_by_key.get(key, by_key[key])
            else:
                category_canonical[key] = key
    # Merge raw ObjectId/slug duplicates by resolved name/canonical id
    # so one real category renders exactly one bar.
    products_by_category_labeled: Dict[str, Any] = {}
    in_session_merged: Dict[str, int] = {}
    for raw, count in products_by_category.items():
        resolved = category_names.get(raw)
        canonical = category_canonical.get(raw, raw)
        label = resolved or ""
        merge_key = canonical if label else f"unknown:{raw}"
        entry = products_by_category_labeled.get(merge_key)
        if entry is None:
            products_by_category_labeled[merge_key] = {
                "name": label,
                "count": count,
                "in_session": 0,
            }
        else:
            entry["count"] = int(entry.get("count") or 0) + count
            if label and not entry.get("name"):
                entry["name"] = label
    for raw, count in in_session_by_raw.items():
        canonical = category_canonical.get(raw, raw)
        resolved = category_names.get(raw)
        merge_key = canonical if resolved else (canonical if canonical in products_by_category_labeled else f"unknown:{raw}")
        if merge_key in products_by_category_labeled:
            products_by_category_labeled[merge_key]["in_session"] = (
                int(products_by_category_labeled[merge_key].get("in_session") or 0) + count
            )
        elif resolved:
            products_by_category_labeled[merge_key] = {"name": resolved, "count": 0, "in_session": count}
    for entry in products_by_category_labeled.values():
        entry["out_of_session"] = max(int(entry.get("count") or 0) - int(entry.get("in_session") or 0), 0)
    variants_total = 0
    try:
        async for row in db["products"].aggregate([
            {"$project": {"n": {"$size": {"$ifNull": ["$variants", []]}}}},
            {"$group": {"_id": None, "total": {"$sum": "$n"}}},
        ]):
            variants_total = int(row.get("total") or 0)
    except Exception:
        variants_total = 0
    products_total = sum(products_by_category.values())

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
                "kind": kind_by_version.get(str(d.get("version_id")), "other"),
            }
            for d in included_docs
        ],
        "documents_by_kind": doc_breakdown,
        "included_policy_count": len(included_policies),
        "products_by_category": products_by_category_labeled,
        "products_total": products_total,
        "variants_total": variants_total,
        "products_in_current_session": in_session,
        "products_out_of_current_session": out_of_session,
        "excluded_documents": excluded_docs,
        "counts": (current.get("counts") if current else (snapshot.get("counts") if snapshot else {})),
        "images_in_docx": int(((current.get("counts") or {}) if current else {}).get("images") or 0),
        "images_persisted": int(((current.get("applied_counts") or {}) if current else {}).get("images_persisted") or 0),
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


@router.get("/sessions")
async def kb_sessions(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> List[Dict[str, Any]]:
    """List every data session with its headline counts.

    The admin portal uses this to populate the "phiên bản dữ liệu"
    selector. Older sessions are included so an operator can inspect
    them; the dashboard defaults to the current one.
    """
    db = get_database()
    rows = await db["docx_sessions"].find({}).sort("session_no", -1).to_list(length=200)
    out: List[Dict[str, Any]] = []
    for row in rows:
        counts = row.get("counts") or {}
        applied = row.get("applied_counts") or {}
        out.append({
            "id": str(row.get("_id")),
            "session_no": int(row.get("session_no") or 0),
            "session_name": row.get("session_name") or "",
            "filename": row.get("filename") or "",
            "status": row.get("status") or "",
            "uploaded_by": row.get("uploaded_by") or "",
            "uploaded_at": _iso(row.get("uploaded_at")),
            "approved_at": _iso(row.get("approved_at")),
            "products": int(counts.get("products") or 0),
            "product_groups": int(counts.get("product_groups") or 0),
            "guides": int(counts.get("guides") or 0),
            "policies": int(counts.get("policies") or 0),
            "others": int(counts.get("others") or 0),
            "images": int(counts.get("images") or 0),
            "images_persisted": int(applied.get("images_persisted") or 0),
        })
    return out


@router.get("/session-stats")
async def kb_session_stats(
    session_id: Optional[str] = Query(
        default=None,
        description="Session id; empty = the Current session.",
    ),
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Headline counts for ONE data session.

    Without ``session_id`` the current session is used. Products,
    documents and price lists are counted per session so the dashboard
    never mixes a new session with the historical ones.
    """
    from bson import ObjectId

    db = get_database()
    session = None
    if session_id:
        try:
            session = await db["docx_sessions"].find_one({"_id": ObjectId(session_id)})
        except Exception:
            session = None
        if session is None:
            session = await db["docx_sessions"].find_one({"id": session_id})
    else:
        session = await db["docx_sessions"].find_one({"status": "Current"})

    if session is None:
        return {
            "session": None,
            "products": 0,
            "variants": 0,
            "categories": 0,
            "documents": 0,
            "price_lists": 0,
            "images_in_docx": 0,
            "images_persisted": 0,
        }

    sid = str(session.get("_id"))
    counts = session.get("counts") or {}
    applied = session.get("applied_counts") or {}

    product_q = {"current_session_id": sid}
    products = await db["products"].count_documents(product_q)
    variants = 0
    async for row in db["products"].aggregate([
        {"$match": product_q},
        {"$project": {"n": {"$size": {"$ifNull": ["$variants", []]}}}},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ]):
        variants = int(row.get("total") or 0)

    category_ids = {
        p.get("category_id")
        async for p in db["products"].find(product_q, {"category_id": 1}).limit(2000)
        if p.get("category_id")
    }
    categories = len(category_ids)

    documents = await db["document_versions"].count_documents({
        "docx_session_id": sid,
        "status": {"$in": ["Approved", "Current"]},
    })
    price_lists = await db["price_lists"].count_documents({"session_id": sid})

    return {
        "session": _session_to_overview(session),
        "products": products,
        "variants": variants,
        "categories": categories,
        "documents": documents,
        "price_lists": price_lists,
        "images_in_docx": int(counts.get("images") or 0),
        "images_persisted": int(applied.get("images_persisted") or 0),
    }


@router.get("/capacity")
async def kb_capacity(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Token usage and the predicted context-builder mode."""
    snapshot = await knowledge_snapshot_repo.get_latest()
    total_tokens = int(snapshot.get("total_tokens") or 0) if snapshot else 0

    model_max = 131072
    configured = OLLAMA_NUM_CTX
    usage_pct = round(100.0 * total_tokens / max(configured, 1), 1)
    warning = usage_pct >= 90.0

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