"""T1.2b — Ingestion request/response schemas (preview + commit)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class IngestionCommitProductRow(BaseModel):
    """One row to commit. Matches ``excel_importer.ProductRow``."""

    sku: str = Field(..., max_length=64)
    name: str
    model_family: str
    category_slug: str
    brand: str
    variant_sku: Optional[str] = None
    price: Optional[float] = None
    stock_qty: Optional[int] = None
    accessory_fits: List[str] = Field(default_factory=list)
    warranty_months: Optional[int] = None
    warranty_type: Optional[str] = None
    status: str = "Active"
    short_desc: Optional[str] = None
    description: Optional[str] = None


class IngestionCommitRequest(BaseModel):
    """Body for ``POST /api/v1/ingestion/commit``."""

    kind: str = Field(..., description='"products" | "document_pdf" | "document_docx"')
    sha256: str = Field(..., description="Hash returned by /preview")
    filename: str
    decision: str = Field(
        "submit_for_review",
        description='"submit_for_review" by default; '
                    '"approve" requires SYSTEM_ADMIN role and '
                    'auto-publishes the row(s)',
    )
    title: Optional[str] = None
    products: List[IngestionCommitProductRow] = Field(default_factory=list)
    # Used by document kinds to fetch the original upload path.
    file_path: Optional[str] = None


class IngestionCommitResponse(BaseModel):
    created_documents: int = 0
    created_versions: int = 0
    updated_products: int = 0
    skipped_products: int = 0
    duplicate_documents_skipped: int = 0
    ingestion_log_id: Optional[str] = None
    version_ids: List[str] = Field(default_factory=list)
    doc_ids: List[str] = Field(default_factory=list)
    detail: List[Dict[str, Any]] = Field(default_factory=list)


class PreviewResponse(BaseModel):
    """Mirror of ``services.ingestion.preview.PreviewResult``."""

    kind: str
    filename: str
    file_size_bytes: int
    sha256: str
    row_count: int = 0
    preview_rows: List[Dict[str, Any]] = Field(default_factory=list)
    row_errors: List[Dict[str, str]] = Field(default_factory=list)
    detected_columns: List[str] = Field(default_factory=list)
    estimated_tokens: int = 0
    token_count_estimated: bool = False
    extracted_title: Optional[str] = None
    extracted_text_preview: Optional[str] = None
    # Opaque token echoed back by /commit so the operator can't switch
    # files between preview and commit.
    file_path: Optional[str] = None


class ImageUploadResponse(BaseModel):
    path: str
    sha256: str
    size_bytes: int
    mime_type: str
    extension: str
    sku: str
    thumbnail_path: Optional[str] = None


class ImageUploadBatchResponse(BaseModel):
    images: List[ImageUploadResponse]
    skipped: List[Dict[str, str]] = Field(default_factory=list)
