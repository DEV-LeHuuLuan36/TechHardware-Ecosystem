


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
    """Parse a PDF file and return a DocumentText ready for the DB."""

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
