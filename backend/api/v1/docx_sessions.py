"""DOCX version session endpoints (mục 3, 4, 5 of the master doc).

Endpoints:

- ``POST   /api/v1/docx-sessions/preview``  — read-only preview (counts,
  errors, warnings, diff vs current). No DB write. SALES_MANAGER +
  SYSTEM_ADMIN.

- ``POST   /api/v1/docx-sessions``           — upload the file AND
  create a PendingApproval session in one step. Same RBAC as above.

- ``GET    /api/v1/docx-sessions``           — list all sessions (history).

- ``GET    /api/v1/docx-sessions/current``   — current active session.

- ``GET    /api/v1/docx-sessions/pending``  — the pending session, if
  any.

- ``GET    /api/v1/docx-sessions/{id}``     — one session detail.

- ``POST   /api/v1/docx-sessions/{id}/approve`` — approve (PRODUCT_ADMIN +
  SYSTEM_ADMIN, not self).

- ``POST   /api/v1/docx-sessions/{id}/reject``  — reject (same RBAC,
  reason required).

- ``GET    /api/v1/docx-sessions/{id}/download`` — download original DOCX.

- ``GET    /api/v1/docx-sessions/current/download`` — download current
  session as DOCX.

- ``GET    /api/v1/docx-sessions/template`` — download empty template.

SALES gets 403 everywhere. The first approved session replaces
the legacy DB state; subsequent sessions supersede the previous
current.
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from core.config import settings
from core.rbac import Role, require_role
from services.docx_versions import (
    CatalogueData,
    ExporterDocCatalogue,
    ReaderDocCatalogue,
    SessionError,
    docx_session_service,
)
from services.docx_versions.from_db import CatalogueFromDB

router = APIRouter(prefix="/docx-sessions", tags=["docx-sessions"])


# ---------------------------------------------------------------------------
# Local helpers
# ---------------------------------------------------------------------------
def _save_tmp(upload: UploadFile) -> tuple[str, int]:
    upload_dir = settings.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    target_dir = os.path.join(upload_dir, "docx_sessions")
    os.makedirs(target_dir, exist_ok=True)
    safe_name = upload.filename or "upload.docx"
    stamp = int(datetime.utcnow().timestamp() * 1000)
    target = os.path.join(target_dir, f"{stamp}_{safe_name}")
    with open(target, "wb") as out:
        shutil.copyfileobj(upload.file, out)
    return target, os.path.getsize(target)


def _file_sha256(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _serialize_session(session: Dict[str, Any]) -> Dict[str, Any]:
    if session is None:
        return {}
    out = dict(session)
    for key in ("_id",):
        if key in out:
            out.pop(key, None)
    out["id"] = str(session.get("id") or session.get("_id") or "")
    for ts in ("created_at", "uploaded_at", "approved_at", "rejected_at",
               "superseded_at", "applied_at"):
        v = out.get(ts)
        if isinstance(v, datetime):
            out[ts] = v.isoformat()
    if out.get("data") and isinstance(out["data"], dict):
        out["data"] = {"has_payload": True}
    return out


def _raise_session_error(exc: SessionError) -> None:
    """Map :class:`SessionError` to an HTTPException preserving code+status."""
    raise HTTPException(
        status_code=exc.http_status,
        detail={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "detail": exc.detail,
            }
        },
    )


# ---------------------------------------------------------------------------
# Preview (no DB write)
# ---------------------------------------------------------------------------
@router.post("/preview")
async def preview_docx_session(
    file: UploadFile = File(...),
    _actor: dict = Depends(require_role(Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
) -> Dict[str, Any]:
    """Parse the uploaded DOCX and return counts, errors, warnings,
    and a diff vs the current DB snapshot. Does NOT create a session."""
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, {
            "error": {
                "code": "INVALID_EXTENSION",
                "message": "Chỉ chấp nhận tệp .docx / Only .docx files are accepted.",
            }
        })

    saved, size = _save_tmp(file)
    try:
        reader = ReaderDocCatalogue()
        result = reader.read(saved)
        data: CatalogueData = result.data
        counts = {
            "products": sum(len(p.variants) for p in data.products),
            "product_groups": len(data.products),
            "guides": len(data.guides),
            "policies": len([p for p in data.policies if not p.is_discount]),
            "discount_tiers": len(data.discount_tiers),
            "combos": len(data.combos),
            "others": len(data.others),
            "images": len(data.images),
        }
        # Diff vs current.
        diff = await docx_session_service.get_diff_vs_current(data)

        return {
            "ok": not bool(result.errors),
            "filename": file.filename,
            "size_bytes": size,
            "sha256": _file_sha256(saved),
            "counts": counts,
            "errors": [e.to_dict() for e in result.errors],
            "warnings": result.warnings,
            "diff_vs_current": diff,
        }
    finally:
        # Keep the file so the submit step can echo it; a later
        # /submit picks it up again. If the user never submits, the
        # file is leaked under uploads/docx_sessions/ — same trade-off
        # as the ingestion preview endpoint.
        pass


# ---------------------------------------------------------------------------
# Create pending session (upload + create)
# ---------------------------------------------------------------------------
@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_docx_session(
    file: UploadFile = File(...),
    session_name: Optional[str] = Form(None),
    actor: dict = Depends(require_role(Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
) -> Dict[str, Any]:
    """Upload the DOCX and create a PendingApproval session.

    Returns the session row. Fails with 409 if a pending session
    already exists.
    """
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, {
            "error": {
                "code": "INVALID_EXTENSION",
                "message": "Chỉ chấp nhận tệp .docx / Only .docx files are accepted.",
            }
        })

    saved, size = _save_tmp(file)
    try:
        reader = ReaderDocCatalogue()
        result = reader.read(saved)
        if result.errors:
            return {
                "ok": False,
                "errors": [e.to_dict() for e in result.errors],
                "warnings": result.warnings,
                "filename": file.filename,
                "size_bytes": size,
            }
        try:
            session = await docx_session_service.create_pending(
                data=result.data,
                filename=file.filename or "upload.docx",
                file_path=saved,
                file_size=size,
                sha256=_file_sha256(saved),
                session_name=session_name,
                actor=actor,
            )
        except SessionError as exc:
            _raise_session_error(exc)
        return {"ok": True, "session": _serialize_session(session)}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, {
            "error": {
                "code": "PREVIEW_FAILED",
                "message": f"Không xử lý được tệp / Failed to process file: {exc}",
            }
        })


# ---------------------------------------------------------------------------
# List / detail
# ---------------------------------------------------------------------------
@router.get("")
async def list_docx_sessions(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> List[Dict[str, Any]]:
    rows = await docx_session_service.list_sessions()
    return [_serialize_session(r) for r in rows]


@router.get("/current")
async def get_current_docx_session(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    session = await docx_session_service.get_current()
    if session is None:
        raise HTTPException(404, {
            "error": {
                "code": "NO_CURRENT_SESSION",
                "message": (
                    "Chưa có phiên hiện tại nào được duyệt / "
                    "No current session has been approved yet."
                ),
            }
        })
    return _serialize_session(session)


@router.get("/pending")
async def get_pending_docx_session(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    session = await docx_session_service.get_pending()
    if session is None:
        raise HTTPException(404, {
            "error": {
                "code": "NO_PENDING_SESSION",
                "message": "Không có phiên chờ duyệt / No pending session.",
            }
        })
    return _serialize_session(session)


@router.get("/{session_id}")
async def get_docx_session(
    session_id: str,
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    session = await docx_session_service.get(session_id)
    if session is None:
        raise HTTPException(404, {
            "error": {
                "code": "SESSION_NOT_FOUND",
                "message": "Phiên không tồn tại / Session not found.",
            }
        })
    return _serialize_session(session)


# ---------------------------------------------------------------------------
# Approve / Reject
# ---------------------------------------------------------------------------
@router.post("/{session_id}/approve")
async def approve_docx_session(
    session_id: str,
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
) -> Dict[str, Any]:
    try:
        session = await docx_session_service.approve(
            session_id=session_id, actor=actor
        )
    except SessionError as exc:
        _raise_session_error(exc)
    return _serialize_session(session)


class RejectBody(BaseModel):
    reason: str


@router.post("/{session_id}/reject")
async def reject_docx_session(
    session_id: str,
    payload: RejectBody,
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
) -> Dict[str, Any]:
    try:
        session = await docx_session_service.reject(
            session_id=session_id, reason=payload.reason, actor=actor
        )
    except SessionError as exc:
        _raise_session_error(exc)
    return _serialize_session(session)


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------
@router.get("/{session_id}/download")
async def download_original_docx(
    session_id: str,
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> FileResponse:
    session = await docx_session_service.get(session_id)
    if session is None:
        raise HTTPException(404, {
            "error": {
                "code": "SESSION_NOT_FOUND",
                "message": "Phiên không tồn tại / Session not found.",
            }
        })
    file_path = session.get("file_path")
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(410, {
            "error": {
                "code": "FILE_GONE",
                "message": "File DOCX gốc không còn trên máy / Original DOCX is gone.",
            }
        })
    return FileResponse(
        path=file_path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=session.get("filename") or "session.docx",
    )


@router.get("/current/download")
async def download_current_docx(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Response:
    """Export the current DB state as a DOCX byte stream."""
    data = await CatalogueFromDB().load()
    exporter = ExporterDocCatalogue()
    raw = exporter.write(data)
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": 'attachment;filename="phien_hien_tai.docx"'
        },
    )


@router.get("/template")
async def download_template_docx(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Response:
    """Build an empty DOCX with the four sections + header rows."""
    data = CatalogueData(
        session_name="Phiên mẫu trống",
        products=[],
        guides=[],
        policies=[],
        discount_tiers=[],
        combos=[],
        others=[],
    )
    exporter = ExporterDocCatalogue()
    raw = exporter.write(data)
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": 'attachment;filename="mau_trong.docx"'
        },
    )