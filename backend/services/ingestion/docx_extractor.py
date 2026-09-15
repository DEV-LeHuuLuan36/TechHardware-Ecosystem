"""DOCX text extractor for ingestion (T1.2b).

Same shape as :mod:`pdf_extractor` — wraps ``markitdown`` (which uses
``mammoth`` under the hood) and returns ``DocumentText`` with a real
``token_count`` from :mod:`core.tokenizer`.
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
    """See ``pdf_extractor._count_tokens_safe`` — identical contract."""
    try:
        from core.tokenizer import LlamaTokenizer  # type: ignore
        return int(LlamaTokenizer.count(text)), False
    except Exception as exc:
        logger.warning(
            "docx_extractor: LlamaTokenizer unavailable (%s); "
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
            "docx_extractor: markitdown failed for %s (%s)",
            file_path, exc,
        )
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except Exception:
        return ""


def extract(file_path: str, *, title: Optional[str] = None) -> DocumentText:
    """Parse ``file_path`` (.docx) into normalized text + token count.

    ``title`` is prepended as a Markdown heading so the resulting
    ``content_text`` has clear structural boundaries that the CAA layer
    can use (see T2.2 / T3.1 — DOS-RAG cuts on heading boundaries).
    """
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
