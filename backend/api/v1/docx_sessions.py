"""DOCX version session endpoints (mục 3, 4, 5 of the master doc).

Endpoints:

- ``POST   /api/v1/docx-sessions/preview``  — read-only preview (counts,
  errors, warnings, diff vs current). No DB write. SALES_MANAGER +
  SYSTEM_ADMIN.

- ``POST   /api/v1/docx-sessions``           — upload the file AND
  create a PendingApproval session in one step. Same RBAC as above.

- ``GET    /api/v1/docx-sessions``           — list the sessions the
  caller may see (own uploads for Sales Manager, the review queue for
  Product Admin, all for System Admin).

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
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from core.config import settings
from core.rbac import Role, require_role
from core.rbac_sessions import (
    can_view_pending,
    can_view_session,
    scope_sessions,
)
from services.docx_versions import (
    CatalogueData,
    ExporterDocCatalogue,
    ReaderDocCatalogue,
    SessionError,
    docx_session_service,
)
from services.docx_versions.from_db import CatalogueFromDB

router = APIRouter(prefix="/docx-sessions", tags=["docx-sessions"])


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


_ATTACH_MAX_BYTES = 10 * 1024 * 1024
_ATTACH_MAX_FILES = 10
_ATTACH_ALLOWED_EXTS = {".pdf", ".docx", ".txt", ".md"}


class AttachError(ValueError):
    """Raised when an attached file fails to parse or is invalid.

    Carries ``filename`` so the FE can show which upload is the
    blocker (mục 1a: "File đọc lỗi hoặc rỗng là lỗi chặn, ghi rõ tên
    file").
    """

    def __init__(self, filename: str, message: str) -> None:
        super().__init__(f"{filename}: {message}")
        self.filename = filename
        self.message = message


def _parse_attached_document(path: str, original_name: str) -> str:
    """Run MarkItDown on an attached file; raise :class:`AttachError`.

    Empty output is a blocking error per mục 1a — the operator must
    see the filename in the response so they can fix the upload.
    """
    from services.ingestion.pdf_extractor import _parse_with_markitdown as _parse_pdf
    ext = os.path.splitext(original_name or path)[1].lower()
    if ext == ".pdf":
        text = _parse_pdf(path)
    elif ext in (".docx", ".txt", ".md"):
        from services.ingestion.docx_extractor import (
            _parse_with_markitdown as _parse_docx,
        )
        text = _parse_docx(path)
    else:
        raise AttachError(
            original_name,
            f"Định dạng {ext!r} không được hỗ trợ / Unsupported extension {ext!r}",
        )
    if not text or not text.strip():
        raise AttachError(
            original_name,
            "Tệp rỗng hoặc không trích xuất được nội dung / "
            "Empty or unparseable file",
        )
    return text


def _process_attached_documents(
    files: list[UploadFile],
) -> tuple[list[dict], list[str]]:
    """Parse a list of attached files into structured "Tài liệu khác" rows.

    Returns ``(rows, errors)``. Each row is ``{title, content_text,
    filename, size_bytes}``; errors is the list of human-readable
    per-file failures. The caller is responsible for raising
    :class:`HTTPException` if any error is present.
    """
    rows: list[dict] = []
    errors: list[str] = []
    if not files:
        return rows, errors
    if len(files) > _ATTACH_MAX_FILES:
        raise HTTPException(400, {
            "error": {
                "code": "TOO_MANY_ATTACHMENTS",
                "message": f"Tối đa {_ATTACH_MAX_FILES} tệp đính kèm / Max {_ATTACH_MAX_FILES} attached files.",
            }
        })
    for upload in files:
        original = upload.filename or "tai_lieu"
        ext = os.path.splitext(original)[1].lower()
        if ext not in _ATTACH_ALLOWED_EXTS:
            errors.append(
                f"{original}: định dạng {ext!r} không được hỗ trợ / "
                f"unsupported extension {ext!r}"
            )
            continue
        target_dir = os.path.join(settings.UPLOAD_DIR, "docx_attachments")
        os.makedirs(target_dir, exist_ok=True)
        stamp = int(datetime.utcnow().timestamp() * 1000)
        safe_name = f"{stamp}_{os.path.basename(original)}"
        target = os.path.join(target_dir, safe_name)
        try:
            with open(target, "wb") as out:
                shutil.copyfileobj(upload.file, out)
        except Exception as exc:
            errors.append(f"{original}: lỗi ghi tệp / write failed ({exc})")
            continue
        size = os.path.getsize(target)
        if size <= 0:
            errors.append(f"{original}: tệp rỗng / empty file")
            continue
        if size > _ATTACH_MAX_BYTES:
            errors.append(
                f"{original}: vượt quá {_ATTACH_MAX_BYTES // (1024*1024)} MB / exceeds limit"
            )
            continue
        try:
            text = _parse_attached_document(target, original)
        except AttachError as exc:
            errors.append(f"{exc.filename}: {exc.message}")
            continue
        except Exception as exc:
            errors.append(f"{original}: lỗi đọc tệp / read failed ({exc})")
            continue
        title = os.path.splitext(os.path.basename(original))[0]
        rows.append({
            "title": title,
            "content_text": text,
            "filename": original,
            "size_bytes": size,
        })
    return rows, errors


def _docx_has_phan1(path: str) -> bool:
    """Return True if the DOCX at ``path`` contains a paragraph whose
    text is ``PHẦN 1 – CATALOGUE`` (accent- and case-insensitive).

    Cheap heuristic: we read ``word/document.xml`` from the ZIP
    central directory, decode it as UTF-8, and look for the title.
    Anything that goes wrong (truncated file, password-protected,
    not actually a ZIP) is treated as "not a session file" so the
    UI surfaces the right label.
    """
    import re
    import zipfile
    try:
        with zipfile.ZipFile(path) as zf:
            try:
                xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
            except KeyError:
                return False
    except (zipfile.BadZipFile, OSError):
        return False
    norm = unicodedata.normalize("NFKD", "PHẦN 1 – CATALOGUE")
    norm = "".join(c for c in norm if not unicodedata.combining(c)).lower()
    text = unicodedata.normalize("NFKD", xml)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    plain = re.sub(r"<[^>]+>", " ", text)
    plain = re.sub(r"\s+", " ", plain)
    return norm in plain


@router.post("/classify-files")
async def classify_files(
    files: list[UploadFile] = File(default_factory=list),
    _actor: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Return one label per uploaded file: "session" or "attachment".

    The session file is the DOCX whose body contains the
    "PHẦN 1 – CATALOGUE" heading (mục 3). Non-DOCX files and DOCX
    files without that heading are attachments. The endpoint never
    fails: any unparseable file is reported as
    ``{"role": "attachment", "error": "..."}`` so the FE can flag it.
    """
    out: list[Dict[str, Any]] = []
    for upload in files:
        original = upload.filename or "tai_lieu"
        ext = os.path.splitext(original)[1].lower()
        saved = ""
        size = 0
        try:
            saved, size = _save_tmp(upload)
        except Exception as exc:
            out.append({
                "filename": original,
                "size_bytes": 0,
                "role": "attachment",
                "error": f"không lưu được tệp / could not save ({exc})",
            })
            continue
        if ext != ".docx":
            out.append({"filename": original, "size_bytes": size, "role": "attachment"})
            continue
        try:
            is_session = _docx_has_phan1(saved)
        except Exception as exc:
            out.append({
                "filename": original,
                "size_bytes": size,
                "role": "attachment",
                "error": f"không phân tích được DOCX / could not analyse ({exc})",
            })
            continue
        out.append({
            "filename": original,
            "size_bytes": size,
            "role": "session" if is_session else "attachment",
        })
    return {"files": out}


@router.post("/preview")
async def preview_docx_session(
    file: UploadFile = File(...),
    attached_documents: list[UploadFile] = File(default_factory=list),
    _actor: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Parse the uploaded DOCX and return counts, errors, warnings,
    and a diff vs the current DB snapshot. Does NOT create a session.

    ``attached_documents`` (mục 1a) are optional supporting files —
    PDF / DOCX / TXT / MD. Each one is parsed via MarkItDown and
    added to the "Tài liệu khác" group of the same session. Files
    that fail to read or come back empty are blocking errors.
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
        data: CatalogueData = result.data
        attach_rows, attach_errors = _process_attached_documents(
            attached_documents
        )
        if attach_errors:
            return {
                "ok": False,
                "filename": file.filename,
                "size_bytes": size,
                "sha256": _file_sha256(saved),
                "errors": [
                    {"row": "(attachment)", "column": "(file)",
                     "message": m}
                    for m in attach_errors
                ],
                "warnings": result.warnings,
            }
        from services.docx_versions.reader import OtherDocRow as _Other
        for row in attach_rows:
            data.others.append(_Other(title=row["title"], content=row["content_text"]))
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
            "attached_documents": attach_rows,
        }
    finally:
        pass


@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_docx_session(
    file: UploadFile = File(...),
    session_name: Optional[str] = Form(None),
    attached_documents: list[UploadFile] = File(default_factory=list),
    actor: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Upload the DOCX and create a PendingApproval session.

    Returns the session row. Fails with 409 if a pending session
    already exists. ``attached_documents`` (mục 1a) are optional
    supporting files; they are parsed via MarkItDown and merged into
    the session's ``others`` collection.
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
        attach_rows, attach_errors = _process_attached_documents(
            attached_documents
        )
        if attach_errors or result.errors:
            return {
                "ok": False,
                "errors": (
                    [e.to_dict() for e in result.errors]
                    + [
                        {"row": "(attachment)", "column": "(file)",
                         "message": m}
                        for m in attach_errors
                    ]
                ),
                "warnings": result.warnings,
                "filename": file.filename,
                "size_bytes": size,
            }
        from services.docx_versions.reader import OtherDocRow as _Other
        for row in attach_rows:
            result.data.others.append(
                _Other(title=row["title"], content=row["content_text"])
            )
        try:
            session = await docx_session_service.create_pending(
                data=result.data,
                filename=file.filename or "upload.docx",
                file_path=saved,
                file_size=size,
                sha256=_file_sha256(saved),
                session_name=session_name,
                actor=actor,
                errors=[e.to_dict() for e in result.errors],
                warnings=list(result.warnings),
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
        }) from exc


@router.get("")
async def list_docx_sessions(
    user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> List[Dict[str, Any]]:
    rows = await docx_session_service.list_sessions()
    return [_serialize_session(r) for r in scope_sessions(rows, user)]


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
    user: dict = Depends(require_role(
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
    if not can_view_pending(session, user):
        raise HTTPException(403, {
            "error": {
                "code": "SESSION_NOT_VISIBLE",
                "message": (
                    "Bạn không có quyền xem phiên chờ duyệt này. / "
                    "You may not view this pending session."
                ),
            }
        })
    return _serialize_session(session)




@router.get("/current/download")
async def download_current_docx(
    _user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Response:
    """Export the current DB state as a DOCX byte stream.

    Must reflect the currently approved session. If no session has
    been approved yet, the spec (mục 4) requires 404 — the endpoint
    must NOT silently return a snapshot of the seeded test data.
    """
    current = await docx_session_service.get_current()
    if current is None:
        raise HTTPException(404, {
            "error": {
                "code": "NO_CURRENT_SESSION",
                "message": (
                    "Chưa có phiên hiện tại nào được duyệt / "
                    "No current session has been approved yet."
                ),
            }
        })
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


@router.get("/{session_id}")
async def get_docx_session(
    session_id: str,
    user: dict = Depends(require_role(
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
    if not can_view_session(session, user):
        raise HTTPException(403, {
            "error": {
                "code": "SESSION_NOT_VISIBLE",
                "message": (
                    "Bạn không có quyền xem phiên này. / "
                    "You may not view this session."
                ),
            }
        })
    return _serialize_session(session)


@router.get("/{session_id}/diff")
async def get_docx_session_diff(
    session_id: str,
    user: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Return what approving this session would change.

    The reviewer uses this to judge the upload: added / removed rows
    per section plus the fields that changed on existing rows.
    """
    session = await docx_session_service.get(session_id)
    if session is None:
        raise HTTPException(404, {
            "error": {
                "code": "SESSION_NOT_FOUND",
                "message": "Phiên không tồn tại / Session not found.",
            }
        })
    if not can_view_session(session, user):
        raise HTTPException(403, {
            "error": {
                "code": "SESSION_NOT_VISIBLE",
                "message": (
                    "Bạn không có quyền xem phiên này. / "
                    "You may not view this session."
                ),
            }
        })
    try:
        diff = await docx_session_service.get_session_diff(session_id)
    except SessionError as exc:
        _raise_session_error(exc)
    return {
        "session_id": session_id,
        "counts": session.get("counts") or {},
        "errors": session.get("errors") or [],
        "warnings": session.get("warnings") or [],
        "diff_vs_current": diff,
    }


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
    reason: str = Field(
        ...,
        min_length=1,
        description="Lý do từ chối (bắt buộc) / Rejection reason (required)",
    )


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


@router.post("/{session_id}/resubmit")
async def resubmit_docx_session(
    session_id: str,
    actor: dict = Depends(require_role(
        Role.SALES_MANAGER, Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN
    )),
) -> Dict[str, Any]:
    """Send a rejected session back into the review queue."""
    try:
        session = await docx_session_service.resubmit(
            session_id=session_id, actor=actor
        )
    except SessionError as exc:
        _raise_session_error(exc)
    return _serialize_session(session)


@router.get("/{session_id}/download")
async def download_original_docx(
    session_id: str,
    user: dict = Depends(require_role(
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
    if not can_view_session(session, user):
        raise HTTPException(403, {
            "error": {
                "code": "SESSION_NOT_VISIBLE",
                "message": (
                    "Bạn không có quyền tải phiên này. / "
                    "You may not download this session."
                ),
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