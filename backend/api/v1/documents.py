


from __future__ import annotations

import os
import shutil
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status

from core.config import settings
from core.rbac import Role, require_role
from core.security import get_current_user
from repositories.documents import (
    document_repo,
    document_version_repo,
    approval_record_repo,
)
from bson import ObjectId as _oid
from schemas import (
    DocumentResponse,
    DocumentVersionResponse,
    DocumentVersionWithContent,
    ApprovalDecision,
    ExpireRequest,
    VersionDiffResponse,
    ApprovalRecordResponse,
)
from services.document_lifecycle import document_lifecycle_service
from services.knowledge import knowledge_service

router = APIRouter(prefix="/documents", tags=["documents"])


# Allowed file extensions for upload. Enforced at the API layer so a
                                                      
ALLOWED_EXTENSIONS = frozenset({"txt", "md", "pdf", "docx"})


def _is_allowed_extension(filename: str) -> bool:
    if "." not in filename:
        return False
    return filename.rsplit(".", 1)[-1].lower() in ALLOWED_EXTENSIONS


# ---------------------------------------------------------------------------
# Read endpoints (any authenticated user can list / view).
# ---------------------------------------------------------------------------

@router.get("/", response_model=List[DocumentResponse])
async def list_documents(
    group_id: Optional[str] = None,
    _user: dict[str, Any] = Depends(get_current_user),
):
    if group_id:
        docs = await document_repo.get_by_group(group_id)
    else:
        docs = await document_repo.list_all()
    # Augment every document with the metadata of its latest version so
    # the FE table can render the type / scope / session columns without
    # a per-row version call.
    from core.database import get_database
    db = get_database()
    if db is not None and docs:
        doc_ids = [d["id"] for d in docs]
        # One bulk query for the latest version per document.
        pipeline = [
            {"$match": {"document_id": {"$in": doc_ids}}},
            {"$sort": {"version_no": -1}},
            {"$group": {
                "_id": "$document_id",
                "kind": {"$first": "$kind"},
                "scope": {"$first": "$scope"},
                "docx_session_id": {"$first": "$docx_session_id"},
            }},
        ]
        latest_by_doc = {}
        async for row in db["document_versions"].aggregate(pipeline):
            sid = row.get("docx_session_id")
            session_no = None
            if sid:
                # ``document_versions.docx_session_id`` is stored as a
                # string (the session's ObjectId hex form) while
                # ``docx_sessions._id`` is an ObjectId. Coerce here
                # so the join works; otherwise every document shows
                # "–" in the Phiên column even when it belongs to
                # session #1.
                try:
                    sess = await db["docx_sessions"].find_one(
                        {"_id": _oid(sid)}, {"session_no": 1}
                    )
                except Exception:
                    sess = None
                session_no = (sess or {}).get("session_no")
            latest_by_doc[row["_id"]] = {
                "kind": row.get("kind") or "other",
                "scope": row.get("scope"),
                "docx_session_id": sid,
                "docx_session_no": session_no,
            }
        for d in docs:
            extra = latest_by_doc.get(d["id"], {})
            d.update(extra)
    return [DocumentResponse(**d) for d in docs]


@router.get("/{doc_id}", response_model=DocumentResponse)
async def get_document(
    doc_id: str,
    _user: dict[str, Any] = Depends(get_current_user),
):
    doc = await document_repo.get_by_id(doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return DocumentResponse(**doc)


@router.get("/{doc_id}/versions", response_model=List[DocumentVersionResponse])
async def list_versions(
    doc_id: str,
    _user: dict[str, Any] = Depends(get_current_user),
):
    if not await document_repo.get_by_id(doc_id):
        raise HTTPException(404, "Document not found")
    versions = await document_version_repo.list_for_document(doc_id)
    return [DocumentVersionResponse(**v) for v in versions]


@router.get(
    "/{doc_id}/versions/{version_id}",
    response_model=DocumentVersionWithContent,
)
async def get_version(
    doc_id: str,
    version_id: str,
    _user: dict[str, Any] = Depends(get_current_user),
):
    version = await document_version_repo.get_one(doc_id, version_id)
    if not version:
        raise HTTPException(404, "Document version not found")
    return DocumentVersionWithContent(**version)


@router.get(
    "/{doc_id}/versions/{v1_no}/diff/{v2_no}",
    response_model=VersionDiffResponse,
)
async def get_version_diff(
    doc_id: str,
    v1_no: int,
    v2_no: int,
    _user: dict[str, Any] = Depends(get_current_user),
):
    diff = await document_lifecycle_service.get_diff(
        document_id=doc_id, v1_no=v1_no, v2_no=v2_no
    )
    return VersionDiffResponse(**diff)


@router.get(
    "/{doc_id}/approval-records", response_model=List[ApprovalRecordResponse]
)
async def list_approval_records(
    doc_id: str,
    _user: dict[str, Any] = Depends(get_current_user),
):
    if not await document_repo.get_by_id(doc_id):
        raise HTTPException(404, "Document not found")
    records = await approval_record_repo.list_for_document(doc_id)
    return [ApprovalRecordResponse(**r) for r in records]


# ---------------------------------------------------------------------------
# Write endpoints — RBAC enforced via core.rbac.
# ---------------------------------------------------------------------------

@router.post(
    "/",
    response_model=Dict[str, Any],
    status_code=status.HTTP_201_CREATED,
)
async def create_document(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    group_id: Optional[str] = Form(None),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Upload a new document and create the initial Draft version."""
    if not _is_allowed_extension(file.filename or ""):
        raise HTTPException(
            400,
            f"File extension not allowed. Allowed: {sorted(ALLOWED_EXTENSIONS)}",
        )
    upload_dir = settings.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    safe_name = file.filename or "upload.bin"
    file_path = os.path.join(upload_dir, f"{int(datetime.utcnow().timestamp())}_{safe_name}")
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    file_size = os.path.getsize(file_path)
    content_text = await knowledge_service.parse_document_file(file_path, safe_name)

    result = await document_lifecycle_service.create_document_with_first_version(
        title=title or safe_name,
        file_type=safe_name.rsplit(".", 1)[-1].lower(),
        group_id=group_id,
        content_text=content_text,
        file_path=file_path,
        file_size=file_size,
        actor=actor,
    )
    # Fire-and-forget cache invalidation — first version changes the
    # knowledge set, so any cached context is stale.
    try:
        from services.ai import ai_service
        ai_service.refresh_context()
    except Exception:
        pass
    return {
        "document": DocumentResponse(**result["document"]).model_dump(),
        "version": DocumentVersionResponse(**result["version"]).model_dump(),
    }


@router.post(
    "/{doc_id}/versions",
    response_model=Dict[str, Any],
    status_code=status.HTTP_201_CREATED,
)
async def create_new_version(
    doc_id: str,
    file: UploadFile = File(...),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Upload a new version of an existing document."""
    if not _is_allowed_extension(file.filename or ""):
        raise HTTPException(
            400,
            f"File extension not allowed. Allowed: {sorted(ALLOWED_EXTENSIONS)}",
        )
    upload_dir = settings.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    safe_name = file.filename or "upload.bin"
    file_path = os.path.join(upload_dir, f"{int(datetime.utcnow().timestamp())}_{safe_name}")
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
    file_size = os.path.getsize(file_path)
    content_text = await knowledge_service.parse_document_file(file_path, safe_name)

    result = await document_lifecycle_service.create_new_version(
        document_id=doc_id,
        content_text=content_text,
        file_path=file_path,
        file_size=file_size,
        actor=actor,
    )
    return {
        "document": DocumentResponse(**result["document"]).model_dump(),
        "version": DocumentVersionResponse(**result["version"]).model_dump(),
    }


@router.post("/{doc_id}/versions/{version_id}/submit",
             response_model=DocumentVersionResponse)
async def submit_version(
    doc_id: str,
    version_id: str,
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Submit a Draft version for approval."""
    return DocumentVersionResponse(
        **await document_lifecycle_service.submit_for_approval(
            document_id=doc_id, version_id=version_id, actor=actor
        )
    )


@router.post("/{doc_id}/versions/{version_id}/approve",
             response_model=DocumentVersionResponse)
async def decide_version(
    doc_id: str,
    version_id: str,
    payload: ApprovalDecision,
    # Legacy document approval queue: PRODUCT_ADMIN + SYSTEM_ADMIN.
    # SALES_MANAGER is NOT permitted to approve these (they only
    # see status, per the RBAC matrix in master context).
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Approve or reject a pending version."""
    return DocumentVersionResponse(
        **await document_lifecycle_service.approve_or_reject(
            document_id=doc_id,
            version_id=version_id,
            decision=payload.decision,
            note=payload.note,
            actor=actor,
        )
    )


@router.post("/{doc_id}/versions/{version_id}/expire",
             response_model=DocumentVersionResponse)
async def expire_version(
    doc_id: str,
    version_id: str,
    payload: ExpireRequest,
    # Same matrix as approve above.
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Expire an Approved version."""
    return DocumentVersionResponse(
        **await document_lifecycle_service.expire(
            document_id=doc_id,
            version_id=version_id,
            note=payload.note,
            actor=actor,
        )
    )


@router.delete("/{doc_id}")
async def delete_document(
    doc_id: str,
    actor: dict = Depends(get_current_user),
):
    """Delete a document; blocked while any version is Approved."""

    doc = await document_repo.get_by_id(doc_id)
    if not doc:
        raise HTTPException(404, "Không tìm thấy tài liệu")

    versions = await document_version_repo.list_for_document(doc_id)
    approved = [v for v in versions if v["status"] == "Approved"]
    if approved:
        raise HTTPException(
            409,
            {
                "error": {
                    "code": "DOC_HAS_APPROVED_VERSION",
                    "message": (
                        f"Không thể xoá tài liệu đang có {len(approved)} phiên bản "
                        f"đã được duyệt. Vui lòng hết hạn các phiên bản trước "
                        f"(phiên bản mới nhất: {approved[0]['version_no']})."
                    ),
                    "detail": {"approved_version_count": len(approved)},
                }
            },
        )

    # RBAC: SYSTEM_ADMIN, or creator of any non-Approved version.
    if actor.get("role") != Role.SYSTEM_ADMIN.value:
        creators = {v.get("created_by") for v in versions}
        if actor.get("username") not in creators:
            raise HTTPException(403, "Only System Admin or a version creator may delete this document")

    # Remove files referenced by any remaining version (best-effort).
    for v in versions:
        fp = v.get("file_path")
        if fp and os.path.exists(fp):
            try:
                os.remove(fp)
            except Exception:
                pass

    # Cascade-delete child rows. We do NOT use Mongo transactions
    # because the demo deployment has no replica set; sequential
    # deletes are good enough for a prototype and idempotent.
    await document_version_repo.collection.delete_many({"document_id": doc["_id"]})
    await approval_record_repo.collection.delete_many({"document_id": doc["_id"]})
    await document_repo.delete(doc_id)

    try:
        from services.ai import ai_service
        ai_service.refresh_context()
    except Exception:
        pass

    return {"message": "Document deleted successfully"}


# ---------------------------------------------------------------------------
# Legacy compatibility — keep the old POST /upload endpoint working.
# ---------------------------------------------------------------------------

@router.post("/upload", response_model=Dict[str, Any],
             status_code=status.HTTP_201_CREATED, deprecated=True)
async def upload_document_legacy(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    group_id: Optional[str] = Form(None),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Legacy alias kept for backward compatibility."""

    return await create_document(
        file=file, title=title, group_id=group_id, actor=actor
    )
