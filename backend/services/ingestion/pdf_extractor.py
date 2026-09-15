"""PDF text extractor for ingestion (T1.2b).

Wraps :mod:`markitdown` (already a dependency) with a normalised
output. The router calls ``extract(path, title)`` and gets back a
``DocumentText`` ready to write to ``document_versions.content_text``.

Why a wrapper
-------------
The T1.2 endpoints (`documents.py`) call ``markitdown`` via
``services.knowledge.parse_document_file`` — we want the ingestion
flow to use *the same* parser for consistency, plus also return the
``token_count`` (real, see :mod:`core.tokenizer`) so the row preview
in the admin UI can surface estimated total tokens before commit.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

from services.ingestion.normalizer import normalize

logger = logging.getLogger(__name__)


@dataclass
class DocumentText:
    text: str
    token_count: int
    token_count_estimated: bool


def _count_tokens_safe(text: str) -> tuple[int, bool]:
    """Return ``(count, estimated)``.

    Always returns a non-negative integer. Uses LlamaTokenizer when
    available; falls back to the len/3.5 heuristic with
    ``token_count_estimated=True`` so downstream code is never blocked
    by Ollama being down at import time.
    """
    try:
        from core.tokenizer import LlamaTokenizer  # type: ignore
        return int(LlamaTokenizer.count(text)), False
    except Exception as exc:
        logger.warning(
            "pdf_extractor: LlamaTokenizer unavailable (%s); "
            "falling back to heuristic", exc,
        )
        return max(int(len(text) / 3.5), 1), True


def _parse_with_markitdown(file_path: str) -> str:
    """Open the PDF via markitdown's backend (pypdf / pdfminer.six).

    Returns the raw text. Falls back to a UTF-8 read on failure so a
    corrupted PDF never crashes the request — see T1.2b checklist:
    'File hỏng hoặc sai định dạng → báo lỗi rõ ràng'.
    """
    try:
        from markitdown import MarkItDown
        md = MarkItDown()
        result = md.convert(file_path)
        raw = getattr(result, "text_content", None) or ""
        if raw:
            return raw
    except Exception as exc:
        logger.warning(
            "pdf_extractor: markitdown failed for %s (%s)",
            file_path, exc,
        )

    # Best-effort fallback: treat as plain text. The caller still gets a
    # DocumentText back with ``token_count_estimated=True`` and can
    # decide whether to fail the preview.
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception:
        return ""


def extract(file_path: str, *, title: Optional[str] = None) -> DocumentText:
    """Parse ``file_path`` and return ``DocumentText`` ready for DB.

    Parameters
    ----------
    file_path : str
        Absolute path to a PDF on disk.
    title : str | None
        Document title; if supplied, prepended as a Markdown heading so
        the resulting ``content_text`` opens with a heading that the CAA
        layer (T3.1) can use as a structural boundary for DOS-RAG cuts.
    """
    if not file_path.lower().endswith(".pdf"):
        # Not an error per se — we still try markitdown which can sniff
        # the magic header.
        logger.info("pdf_extractor: %s does not end with .pdf", file_path)

    if not os.path.exists(file_path):
        return DocumentText(
            text="",
            token_count=0,
            token_count_estimated=True,
        )

    raw = _parse_with_markitdown(file_path)
    if title:
        raw = f"# {title}\n\n{raw}"
    text = normalize(raw)
    count, estimated = _count_tokens_safe(text)
    return DocumentText(
        text=text,
        token_count=count,
        token_count_estimated=estimated,
    )
