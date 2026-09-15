"""Preview stage for ingestion (T1.2b).

``PreviewResult`` is the contract the admin UI consumes. It is computed
without touching the DB — that's the explicit "preview trước khi
ghi" requirement from T1.2b. The commit endpoint only ever sees a
``PreviewResult`` that was returned by this module.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from services.ingestion import excel_importer, pdf_extractor, docx_extractor

logger = logging.getLogger(__name__)

IngestionKind = str  # "products" | "document_pdf" | "document_docx" | "images"


@dataclass
class PreviewResult:
    """Schema-stable preview payload (serialised through
    ``schemas/ingestion.py::PreviewResponse``)."""

    kind: IngestionKind
    filename: str
    file_size_bytes: int
    sha256: str
    row_count: int = 0
    preview_rows: List[Dict[str, Any]] = field(default_factory=list)
    row_errors: List[Dict[str, str]] = field(default_factory=list)
    detected_columns: List[str] = field(default_factory=list)
    estimated_tokens: int = 0
    token_count_estimated: bool = False
    # For document ingestion
    extracted_title: Optional[str] = None
    extracted_text_preview: Optional[str] = None

    def public_dict(self) -> Dict[str, Any]:
        """Strip-down used by FastAPI."""
        return {
            "kind": self.kind,
            "filename": self.filename,
            "file_size_bytes": self.file_size_bytes,
            "sha256": self.sha256,
            "row_count": self.row_count,
            "preview_rows": self.preview_rows,
            "row_errors": self.row_errors,
            "detected_columns": self.detected_columns,
            "estimated_tokens": self.estimated_tokens,
            "token_count_estimated": self.token_count_estimated,
            "extracted_title": self.extracted_title,
            "extracted_text_preview": self.extracted_text_preview,
        }


def _file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _serialise_product_row(row) -> Dict[str, Any]:
    return {
        "sku": row.sku,
        "name": row.name,
        "model_family": row.model_family,
        "category_slug": row.category_slug,
        "brand": row.brand,
        "variant_sku": row.variant_sku,
        "price": row.price,
        "stock_qty": row.stock_qty,
        "accessory_fits": row.accessory_fits,
        "warranty_months": row.warranty_months,
        "warranty_type": row.warranty_type,
        "status": row.status,
        "short_desc": row.short_desc,
        "description": row.description,
    }


def preview_products(file_path: str, filename: str) -> PreviewResult:
    """Preview an Excel/CSV product catalog. Pure — no DB writes."""
    parsed = excel_importer.parse_excel(file_path)
    return PreviewResult(
        kind="products",
        filename=filename,
        file_size_bytes=os.path.getsize(file_path),
        sha256=_file_sha256(file_path),
        row_count=parsed.row_count,
        preview_rows=[_serialise_product_row(p) for p in parsed.products],
        row_errors=[e.to_dict() for e in parsed.row_errors],
        detected_columns=parsed.detected_columns,
    )


def preview_document(
    file_path: str, filename: str, *, kind: str
) -> PreviewResult:
    """Preview a PDF/DOCX. Returns text in 'preview' field; commit
    later writes the full content to a DocumentVersion Draft."""
    if kind == "document_pdf":
        extracted = pdf_extractor.extract(file_path)
    elif kind == "document_docx":
        extracted = docx_extractor.extract(file_path)
    else:
        raise ValueError(f"Unknown document kind {kind!r}")

    # Only show first 1 KB of the preview in the UI — full text is
    # only persisted on commit.
    snippet = extracted.text[:1024]
    return PreviewResult(
        kind=kind,
        filename=filename,
        file_size_bytes=os.path.getsize(file_path),
        sha256=_file_sha256(file_path),
        row_count=1,
        preview_rows=[],
        row_errors=[],
        detected_columns=[],
        estimated_tokens=extracted.token_count,
        token_count_estimated=extracted.token_count_estimated,
        extracted_title=filename,
        extracted_text_preview=snippet,
    )
