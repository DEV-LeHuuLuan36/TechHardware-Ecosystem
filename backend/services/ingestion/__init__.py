"""Ingestion service — T1.2b.

Provides tools for importing structured product catalogs (Excel/CSV),
chính sách / warranty documents (PDF/DOCX), and product images into the
platform without bypassing the T1.2 document lifecycle (BR-02, BR-09) or
the T1.3 policy lifecycle (BR-03, BR-04). Concretely:

- `normalizer.normalize(text)` chuẩn hoá text trước khi tính ``token_count``
  hoặc sinh ``content_text`` của một DocumentVersion.
- `image_handler.save_image(...)` validates MIME, writes the file under
  ``uploads/products/<sku>/<sha>.<ext>`` and returns metadata. **Only
  the path is stored in MongoDB** (per T1.2b checklist "ảnh lưu ngoài
  Mongo").
- `pdf_extractor.extract(...)` and `docx_extractor.extract(...)`
  delegate to ``markitdown`` (already in requirements.txt) but wrap the
  call so we can normalise + count tokens uniformly.
- `excel_importer.parse(...)` parses Excel/CSV into a list of preview
  rows without touching the database.
- `preview.preview_in_xxx(...)` builds a :class:`PreviewResult` — the
  ingestion flow NEVER persists anything until :mod:`commit` is called.
- `commit.commit_previews(...)` writes Draft records (and, for SYSTEM_ADMIN
  with ``decision='approve'``, runs the full Draft→PendingApproval→Approved
  transition).

Public surface lives in submodules; this ``__init__`` re-exports the
naming the tests already agree on.
"""

__all__ = [
    "normalizer",
    "image_handler",
    "pdf_extractor",
    "docx_extractor",
    "excel_importer",
    "preview",
    "commit",
]
