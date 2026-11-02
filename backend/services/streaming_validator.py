"""Branch A incremental gate: emit a unit only after unit-level verification."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

_REASONING_RE = re.compile(
    r"(suy\s*lu[aậ]n|reasoning|chain[\s\-_]*of[\s\-_]*thought|<think>)",
    re.IGNORECASE,
)
_FBLOCK_ECHO_RE = re.compile(
    r"(\[SỰ KIỆN ĐÃ XÁC MINH|===\s*[A-ZÀ-Ỹ]|[Rr]\-block\b"
    r"|\[product\s*×|\bBẢNG SẢN PHẨM \(R\)|\bTÀI LIỆU \(D\)|\bCHÍNH SÁCH \(P\))"
)
_TEMPLATE_ECHO_RE = re.compile(
    r"(<\|start_header_id\|>|<\|eot_id\|>|<\|end_of_text\|>|assistant\s*:)",
    re.IGNORECASE,
)


def extract_complete_units(buffer: str) -> tuple[list[str], str]:
    """Split complete units; keep the tail. Prices like 27.290.900d never split."""
    if not buffer:
        return [], ""
    units: list[str] = []
    pos = 0
    for m in re.finditer(r"(?:[.;!?]\s+|\n+)", buffer):
        end = m.end()
        units.append(buffer[pos:end])
        pos = end
    if not units:
        return [], buffer
    return units, buffer[pos:]


def _is_cart_dependent(unit: str) -> bool:
    from services.answer_validator import _strip_diacritics

    norm = _strip_diacritics((unit or "").lower())
    return bool(re.search(r"\b(tong|thanh tien|tong cong|tong tien)\b", norm))


@dataclass
class StreamCheckContext:
    """Canonical inputs one unit is checked against."""

    build: Any = None
    f_block_text: str = ""
    pricing_results: Sequence[Any] = field(default_factory=list)
    target_product_ids: list[str] = field(default_factory=list)
    target_variant_skus: list[str] = field(default_factory=list)


def check_unit(unit: str, ctx: StreamCheckContext) -> tuple[str, str, str]:
    """Check one unit. Returns ``(status, text, reason)``.

    ``PASS`` emits ``text`` as-is, ``CORRECTED`` emits the fixed ``text``,
    ``HOLD`` emits nothing and waits for the full validator.
    """
    from services.answer_validator import (
        _INTERNAL_LABEL_PATTERNS,
        _PERCENT_RE,
        _VND_RE,
        _detect_hallucinated_products,
        _detect_hallucinated_specs,
        _normalize_answer_numeric_consistency,
        _reply_has_zero_money_when_f_has_numbers,
        _collect_f_numbers,
        _collect_structured_pricing,
    )

    text = unit or ""
    if not text.strip():
        return "HOLD", text, "empty"
    if _REASONING_RE.search(text) or _FBLOCK_ECHO_RE.search(text):
        return "HOLD", text, "reasoning_or_fblock_echo"
    if _TEMPLATE_ECHO_RE.search(text):
        return "HOLD", text, "template_echo"

    scrubbed = text
    for pat in _INTERNAL_LABEL_PATTERNS:
        scrubbed = re.sub(pat, "", scrubbed, flags=re.IGNORECASE | re.MULTILINE)
    scrubbed = re.sub(r"\n{3,}", "\n\n", scrubbed)
    if not scrubbed.strip():
        return "HOLD", text, "scaffolding_only"

    if _is_cart_dependent(scrubbed) and (
        _VND_RE.search(scrubbed) or _PERCENT_RE.search(scrubbed)
    ):
        return "HOLD", text, "cart_total_needs_full"

    corrected, findings = _normalize_answer_numeric_consistency(
        scrubbed,
        ctx.f_block_text or "",
        structured_pricing_results=list(ctx.pricing_results or []),
    )
    for fnd in findings:
        if fnd.replaced_with is None:
            return "HOLD", text, "uncorrectable_amount"

    if _detect_hallucinated_products(corrected, ctx.build):
        return "HOLD", text, "unverified_product"

    _spec_findings, _ = _detect_hallucinated_specs(
        corrected,
        ctx.build,
        scrub=False,
        target_product_ids=list(ctx.target_product_ids or []) or None,
        target_variant_skus=list(ctx.target_variant_skus or []) or None,
    )
    if _spec_findings:
        return "HOLD", text, "unverified_spec"

    s_vnd, _ = _collect_structured_pricing(list(ctx.pricing_results or []))
    f_vnd, _ = _collect_f_numbers(ctx.f_block_text or "")
    canonical = s_vnd or f_vnd
    if _reply_has_zero_money_when_f_has_numbers(corrected, canonical):
        return "HOLD", text, "zero_money"

    if corrected != text:
        return "CORRECTED", corrected, "deterministic_fix"
    if scrubbed != text:
        return "CORRECTED", corrected, "scaffolding_removed"
    return "PASS", corrected, "verified"


def corrected_prefix_matches(final_answer: str, emitted_prefix: str) -> bool:
    if not emitted_prefix:
        return True
    return (final_answer or "").startswith(emitted_prefix)


__all__ = [
    "StreamCheckContext",
    "check_unit",
    "corrected_prefix_matches",
    "extract_complete_units",
]
