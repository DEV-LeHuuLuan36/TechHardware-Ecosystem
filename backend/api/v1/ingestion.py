"""T1.2b — Multi-format ingestion API.

Endpoints:
- POST /api/v1/ingestion/preview          product_or_document (multipart)
- POST /api/v1/ingestion/commit           JSON
- POST /api/v1/ingestion/upload-document  one or more PDF/DOCX (multipart)
- POST /api/v1/ingestion/upload-images    one or more product images (multipart)

The router wires the ingestion services described in
:mod:`services.ingestion` to FastAPI request/response objects. RBAC is
applied consistently with the rest of the admin surface: Product Admins
and System Admins can ingest; Sales Managers cannot.
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from core.config import settings
from core.rbac import Role, require_role
from schemas.ingestion import (
    ImageUploadBatchResponse,
    ImageUploadResponse,
    IngestionCommitRequest,
    IngestionCommitResponse,
    PreviewResponse,
)
from services.ingestion import commit as ingest_commit
from services.ingestion import image_handler
from services.ingestion import preview as ingest_preview

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


ALLOWED_PRODUCT_EXT = {".xlsx", ".xls", ".csv"}
ALLOWED_PDF_EXT = {".pdf"}
ALLOWED_DOCX_EXT = {".docx"}


def _ext(name: str) -> str:
    return os.path.splitext(name or "")[1].lower()


def _save_tmp(upload: UploadFile) -> str:
    """Write the upload to ``UPLOAD_DIR/ingest_tmp/<ts>_<name>`` and
    return the absolute path. Caller is responsible for deleting."""
    upload_dir = settings.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    target_dir = os.path.join(upload_dir, "ingest_tmp")
    os.makedirs(target_dir, exist_ok=True)
    safe_name = upload.filename or "upload.bin"
    target = os.path.join(target_dir, f"{int(datetime.utcnow().timestamp())}_{safe_name}")
    with open(target, "wb") as out:
        shutil.copyfileobj(upload.file, out)
    return target


def _file_sha256(path: str) -> str:
    """Stream the file through SHA-256 (no `shell` rewrite, no race).

    Used by ``commit_ingestion`` to verify ``payload.sha256`` matches the
    file actually on disk — see BR-T12B-COMMIT. We do not trust
    ``payload.sha256`` on its own; an attacker who controls the
    ``file_path`` can supply any string they want, so the hash is
    re-derived here instead.
    """
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------

@router.post("/preview", response_model=PreviewResponse)
async def preview_ingestion(
    kind: str = Form(...),
    file: UploadFile = File(...),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Return a PreviewResult without writing to MongoDB.

    ``kind`` ∈ {products, document_pdf, document_docx}. The file is
    dropped under ``UPLOAD_DIR/ingest_tmp/`` for the commit step to pick
    up later — if the operator never commits, the temp file is leaked
    but never reaches the documents collection.
    """
    if kind not in {"products", "document_pdf", "document_docx"}:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_KIND",
                "message": f"kind must be one of "
                           f"{{'products','document_pdf','document_docx'}}",
            },
        )

    safe_name = file.filename or "upload.bin"
    extension = _ext(safe_name)

    if kind == "products" and extension not in ALLOWED_PRODUCT_EXT:
        raise HTTPException(400, {
            "error_code": "INVALID_EXTENSION",
            "message": "kind=products expects .xlsx, .xls, .csv",
        })
    if kind == "document_pdf" and extension not in ALLOWED_PDF_EXT:
        raise HTTPException(400, {
            "error_code": "INVALID_EXTENSION",
            "message": "kind=document_pdf expects .pdf",
        })
    if kind == "document_docx" and extension not in ALLOWED_DOCX_EXT:
        raise HTTPException(400, {
            "error_code": "INVALID_EXTENSION",
            "message": "kind=document_docx expects .docx",
        })

    saved = _save_tmp(file)
    try:
        if kind == "products":
            try:
                result = ingest_preview.preview_products(saved, safe_name)
            except Exception as exc:
                raise HTTPException(400, {
                    "error_code": "PARSE_FAILED",
                    "message": f"Could not parse product file: {exc}",
                    "file_path": None,
                    "saved_path": saved,  # client echoes in commit
                })
        elif kind == "document_pdf":
            result = ingest_preview.preview_document(saved, safe_name, kind="document_pdf")
        else:
            result = ingest_preview.preview_document(saved, safe_name, kind="document_docx")
    finally:
        file.file.close()

    payload = result.public_dict()
    payload["file_path"] = saved  # opaque to client, echoed by /commit
    return PreviewResponse(**payload)


# ---------------------------------------------------------------------------
# Commit
# ---------------------------------------------------------------------------

@router.post("/commit", response_model=IngestionCommitResponse,
             status_code=status.HTTP_201_CREATED)
async def commit_ingestion(
    payload: IngestionCommitRequest,
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Persist a previously-previewed batch.

    For ``document_pdf`` / ``document_docx`` kinds, recompute the file's
    SHA-256 (it lives on disk under ``payload.file_path``) and reject with
    409 if it does not match ``payload.sha256`` from the preview step —
    "preview file A, commit file B" is the only file-hash bypass and we
    close it. ``products`` never has ``payload.file_path`` (rows are
    inline JSON) so there is nothing to rehash; the field is a constant
    in that branch.
    """
    if payload.kind in {"document_pdf", "document_docx"}:
        if not payload.file_path or not os.path.exists(payload.file_path):
            raise HTTPException(400, {
                "error_code": "MISSING_TMP_FILE",
                "message": "Preview-stage temp file is gone; preview again",
            })

        # BR-T12B-COMMIT: re-hash the file about to be persisted and
        # refuse to commit if it no longer matches what the operator
        # previewed. Without this check any actor with PRODUCT_ADMIN
        # could preview a known-good file, swap ``file_path`` to a
        # attacker-supplied path, and persist whatever bytes are there.
        actual_sha = _file_sha256(payload.file_path)
        if actual_sha != payload.sha256:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "error_code": "FILE_HASH_MISMATCH",
                    "message": (
                        "SHA-256 của file sắp commit khác với file đã preview. "
                        "Preview lại trước khi commit."
                    ),
                    "expected_sha256": payload.sha256,
                    "actual_sha256": actual_sha,
                    "file_path": payload.file_path,
                },
            )

    if payload.kind == "products":
        return await ingest_commit.commit_products(payload, actor=actor)

    if payload.kind in {"document_pdf", "document_docx"}:
        if payload.kind == "document_pdf":
            from services.ingestion import pdf_extractor
            extracted = pdf_extractor.extract(payload.file_path)
        else:
            from services.ingestion import docx_extractor
            extracted = docx_extractor.extract(payload.file_path)

        size = os.path.getsize(payload.file_path)
        return await ingest_commit.commit_document(
            payload,
            actor=actor,
            content_text=extracted.text,
            token_count=extracted.token_count,
            file_path=payload.file_path,
            file_size=size,
        )

    raise HTTPException(400, {
        "error_code": "INVALID_KIND",
        "message": f"Unsupported kind {payload.kind!r}",
    })


# ---------------------------------------------------------------------------
# Document uploads (batch)
# ---------------------------------------------------------------------------

@router.post("/upload-document", response_model=List[Dict[str, Any]],
             status_code=status.HTTP_201_CREATED)
async def upload_documents(
    files: List[UploadFile] = File(...),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Shortcut for the "nhiều tài liệu cùng lúc → Draft" use case.

    Each file is parsed + persisted as a single Document + v1 Draft.
    The lifecycle service handles the rest; manual approval can be
    done from the existing approval queue UI.
    """
    if not files:
        raise HTTPException(400, "No files supplied")

    results: List[Dict[str, Any]] = []
    from services.ingestion import pdf_extractor, docx_extractor

    for upload in files:
        safe_name = upload.filename or "upload.bin"
        ext = _ext(safe_name)
        if ext == ".pdf":
            saved = _save_tmp(upload)
            extracted = pdf_extractor.extract(saved)
        elif ext == ".docx":
            saved = _save_tmp(upload)
            extracted = docx_extractor.extract(saved)
        else:
            upload.file.close()
            raise HTTPException(400, {
                "error_code": "INVALID_EXTENSION",
                "message": f"{safe_name}: only .pdf / .docx accepted here",
            })

        upload.file.close()
        size = os.path.getsize(saved)

        resp = await ingest_commit.commit_document(
            IngestionCommitRequest(
                kind=(
                    "document_pdf" if ext == ".pdf" else "document_docx"
                ),
                sha256="",  # no preview step in this shortcut
                filename=safe_name,
                decision="submit_for_review",
                title=safe_name,
            ),
            actor=actor,
            content_text=extracted.text,
            token_count=extracted.token_count,
            file_path=saved,
            file_size=size,
        )
        results.append(resp.detail[0] if resp.detail else {})

    return results


# ---------------------------------------------------------------------------
# Image uploads
# ---------------------------------------------------------------------------

@router.post("/upload-images", response_model=ImageUploadBatchResponse,
             status_code=status.HTTP_201_CREATED)
async def upload_images(
    sku: str = Form(...),
    files: List[UploadFile] = File(...),
    actor: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)),
):
    """Save product images to disk and return their paths.

    Per T1.2b "Ảnh lưu ngoài Mongo, DB chỉ giữ đường dẫn", we return
    the relative path; the caller is expected to add it to
    ``product.images`` via the existing ``PUT /api/v1/products/{id}``
    endpoint.
    """
    if not files:
        raise HTTPException(400, "No files supplied")

    images: List[ImageUploadResponse] = []
    skipped: List[Dict[str, str]] = []

    for upload in files:
        safe_name = upload.filename or "image.bin"
        ext = _ext(safe_name)
        if ext.lower() not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}:
            upload.file.close()
            skipped.append({
                "filename": safe_name,
                "reason": "extension not in {png, jpg, gif, webp, bmp}",
            })
            continue

        saved = _save_tmp(upload)
        upload.file.close()
        try:
            meta = image_handler.save_image(
                file_path=saved,
                content_type=upload.content_type,
                sku=sku,
            )
            images.append(ImageUploadResponse(**{
                "path": meta.path,
                "sha256": meta.sha256,
                "size_bytes": meta.size_bytes,
                "mime_type": meta.mime_type,
                "extension": meta.extension,
                "sku": meta.sku,
                "thumbnail_path": meta.thumbnail_path,
            }))
        except image_handler.ImageValidationError as exc:
            skipped.append({"filename": safe_name, "reason": str(exc)})

    return ImageUploadBatchResponse(images=images, skipped=skipped)
