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
_CONDITIONAL_RE = re.compile(
    r"(n[eê]u|tr[ừu] khi|trong tr[ưo][ờo]ng h[ợo]p|ch[ỉi] khi|"
    r"v[ớo]i [ñd]i[êề]u ki[ệe]n|mi[êễ]n l[àa]|\bap dung khi|\bvoi dieu kien)",
    re.IGNORECASE,
)
_CROSS_NEGATION_RE = re.compile(
    r"(nh[ưung]+g|tuy nhi[êe]n|tuy v[ậa]y|ngo[ạa]i tr[ừu]|"
    r"kh[ôo]ng [aá]p d[ụu]ng|[ñd][ií]nh ch[íi]nh|th[ựu]c ra kh[ôo]ng|xin l[ôỗ]i)",
    re.IGNORECASE,
)
_CROSS_REF_RE = re.compile(
    r"(m[âẫ]u n[àa]y|s[ảa]n ph[ẩâ]m n[àa]y|s[ảa]n ph[ẩâ]m tr[êe]n|"
    r"[ñd]i[êề]u n[àa]y|c[òo]n l[ạa]i|ngo[àa]i ra)",
    re.IGNORECASE,
)
_QTY_WORD_RE = re.compile(
    r"(\bchiec\b|\bchiec\b|\bcai\b|\bso luong\b|\bx\s?\d|\d\s?x\b)",
    re.IGNORECASE,
)
_MONEY_ASCII_RE = re.compile(r"\d[\d\.,]*\s*(d\b|dong|vnd|%)")
_CONDITIONAL_ASCII_RE = re.compile(
    r"(neu|tru khi|trong truong hop|chi khi|voi dieu kien|mien la|ap dung khi)",
    re.IGNORECASE,
)
_CROSS_NEGATION_ASCII_RE = re.compile(
    r"(nhung|tuy nhien|tuy vay|ngoai tru|khong ap dung|dinh chinh|"
    r"thuc ra khong|xin loi)",
    re.IGNORECASE,
)
_CROSS_REF_ASCII_RE = re.compile(
    r"(mau nay|san pham nay|san pham tren|dieu nay|con lai|ngoai ra)",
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
    if bool(re.search(r"\b(tong|thanh tien|tong cong|tong tien)\b", norm)):
        return True
    # Multi-line cart total: a quantity word plus money in one unit
    # depends on the whole basket, not on this sentence alone.
    if _QTY_WORD_RE.search(norm) and _MONEY_ASCII_RE.search(norm):
        return True
    return False


def _has_money(text: str) -> bool:
    from services.answer_validator import _PERCENT_RE, _VND_RE

    if _VND_RE.search(text or "") or _PERCENT_RE.search(text or ""):
        return True
    from services.answer_validator import _strip_diacritics

    norm = _strip_diacritics((text or "").lower())
    # ASCII fallback: tests and some model outputs use plain "d"
    # instead of "đ" (stripped to "d" either way).
    return bool(re.search(r"\d[\d\.,]*\s*(d\b|dong|vnd|%)", norm))


def _mentions_off_target_product(unit: str, ctx: StreamCheckContext) -> bool:
    from services.answer_validator import _candidate_model_families

    try:
        valid = _candidate_model_families(ctx.build)
    except Exception:
        return False
    if not valid:
        return False
    low = (unit or "").lower()
    mentioned = [n for n in valid if n and n.strip() and n.lower() in low]
    if not mentioned:
        return False
    target_ids = {str(x or "") for x in (ctx.target_product_ids or []) if x}
    if not target_ids:
        return False
    try:
        segs = list(getattr(ctx.build, "segments", None) or [])
    except Exception:
        segs = []
    target_names = set()
    for seg in segs:
        try:
            sid = str(getattr(seg, "source_id", "") or "")
        except Exception:
            continue
        if sid in target_ids:
            title = str(getattr(seg, "title", "") or "").strip().lower()
            if title:
                target_names.add(title)
    if not target_names:
        return False
    for name in mentioned:
        if name.lower() not in target_names:
            return True
    return False


def _cross_unit_hold_reason(unit: str) -> str | None:
    """HOLD units needing another sentence (condition/negation/reference)."""
    from services.answer_validator import _strip_diacritics

    text = unit or ""
    norm = _strip_diacritics(text.lower())
    if _CONDITIONAL_RE.search(text) or _CONDITIONAL_ASCII_RE.search(norm):
        return "conditional_needs_full"
    if _CROSS_NEGATION_RE.search(text) or _CROSS_NEGATION_ASCII_RE.search(norm):
        return "negation_needs_full"
    if _CROSS_REF_RE.search(text) or _CROSS_REF_ASCII_RE.search(norm):
        return "anaphora_needs_full"
    return None


def remainder_negates_prefix(final_answer: str, emitted_prefix: str) -> bool:
    """True when the validator suffix negates shown text."""
    if not emitted_prefix:
        return False
    final = final_answer or ""
    if not final.startswith(emitted_prefix):
        return False
    remainder = final[len(emitted_prefix):]
    if not remainder.strip():
        return False
    from services.answer_validator import _strip_diacritics

    norm = _strip_diacritics(remainder.lower())
    return bool(
        _CROSS_NEGATION_RE.search(remainder)
        or _CROSS_NEGATION_ASCII_RE.search(norm)
    )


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
        _balance_quotes,
        _detect_hallucinated_products,
        _detect_hallucinated_specs,
        _echo_matches_query,
        _normalize_answer_numeric_consistency,
        _reply_has_zero_money_when_f_has_numbers,
        _collect_f_numbers,
        _collect_structured_pricing,
        _unwrap_wrapping_quotes,
    )

    text = unit or ""
    if not text.strip():
        return "HOLD", text, "empty"
    if _REASONING_RE.search(text) or _FBLOCK_ECHO_RE.search(text):
        return "HOLD", text, "reasoning_or_fblock_echo"
    if _TEMPLATE_ECHO_RE.search(text):
        return "HOLD", text, "template_echo"

    # The model often opens the answer with a quote; the quote must not
    # reach the chat bubble, so it is stripped before any check runs.
    text = _unwrap_wrapping_quotes(text)
    # The model sometimes opens by repeating the question. The echo is
    # held back so the full validator answer replaces it instead of
    # shipping a prefix that no longer matches.
    _query = str(getattr(ctx.build, "query", "") or "")
    if _query:
        _first_line = text.strip().split("\n")[0].strip()
        if (
            "?" in _first_line
            and _echo_matches_query(_first_line, _query)
        ):
            return "HOLD", text, "echoed_question"
    text = _balance_quotes(text)
    scrubbed = text
    for pat in _INTERNAL_LABEL_PATTERNS:
        scrubbed = re.sub(pat, "", scrubbed, flags=re.IGNORECASE | re.MULTILINE)
    scrubbed = re.sub(r"\n{3,}", "\n\n", scrubbed)
    if not scrubbed.strip():
        return "HOLD", text, "scaffolding_only"

    cross = _cross_unit_hold_reason(scrubbed)
    if cross is not None:
        return "HOLD", text, cross

    if _mentions_off_target_product(scrubbed, ctx):
        return "HOLD", text, "product_switch_needs_full"

    if _is_cart_dependent(scrubbed) and _has_money(scrubbed):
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


def partition_in_order(
    units: Sequence[str], ctx: StreamCheckContext
) -> tuple[list[str], list[str]]:
    """Split units into (emitted, held); stop at first non-PASS."""
    emitted: list[str] = []
    for i, unit in enumerate(units):
        try:
            status, text, _ = check_unit(unit, ctx)
        except Exception:
            return emitted, list(units[i:])
        if status in ("PASS", "CORRECTED") and (text or "").strip():
            emitted.append(text)
        else:
            return emitted, list(units[i:])
    return emitted, []


__all__ = [
    "StreamCheckContext",
    "check_unit",
    "corrected_prefix_matches",
    "extract_complete_units",
    "remainder_negates_prefix",
    "resolve_stream_final",
    "verified_replacement_for",
    "STREAM_RETRACTED_LABEL",
    "STREAM_FALLBACK_NOTICE",
    "STREAM_MISMATCH_NOTICE",
    "STREAM_NEGATION_NOTICE",
    "STREAM_REPLACEMENT_LABEL",
]


STREAM_RETRACTED_LABEL = (
    "Nội dung chưa được xác minh — không dùng để tư vấn."
)
STREAM_REPLACEMENT_LABEL = "Đáp án thay thế đã kiểm chứng"
STREAM_FALLBACK_NOTICE = (
    "Hệ thống chưa kiểm chứng đủ toàn bộ đáp án nên dừng phần "
    "tiếp theo; phần đã hiện bên trên chỉ để đối chiếu."
)
STREAM_MISMATCH_NOTICE = (
    "Đáp án sau kiểm tra toàn bộ khác với phần đã hiện; phần đã "
    "hiện bên trên chỉ để đối chiếu, xem đáp án thay thế đã "
    "kiểm chứng bên dưới."
)
STREAM_NEGATION_NOTICE = (
    "Phần kiểm tra bổ sung có nội dung phủ định/điều chỉnh phần đã "
    "hiện; phần đã hiện bên trên chỉ để đối chiếu, không coi là "
    "kết luận cuối."
)


def verified_replacement_for(
    conflict: str, validator_outcome: str, validator_answer: str
) -> str | None:
    """Return verified replacement for mismatch only, else None."""
    answer = (validator_answer or "").strip()
    if not answer or validator_outcome == "FALLBACK":
        return None
    if conflict == "prefix_mismatch":
        return answer
    return None


def resolve_stream_final(
    emitted_prefix: str,
    validator_outcome: str,
    validator_answer: str,
    validator_warnings: Sequence[str] | None = None,
) -> tuple[str, str, list[str]]:
    """Resolve display text; retracted prefix stays labeled, never effective."""
    warnings = list(validator_warnings or [])
    if not emitted_prefix:
        return validator_answer, "none", []
    if validator_outcome == "FALLBACK":
        display = f"{emitted_prefix}\n\n[{STREAM_RETRACTED_LABEL}]\n{STREAM_FALLBACK_NOTICE}"
        return (
            display,
            "fallback",
            [
                *warnings,
                "stream_conflict:fallback_shown_kept_remainder_held",
                "stream_validator_outcome:FALLBACK",
            ],
        )
    if not corrected_prefix_matches(validator_answer, emitted_prefix):
        display = f"{emitted_prefix}\n\n[{STREAM_RETRACTED_LABEL}]\n{STREAM_MISMATCH_NOTICE}"
        return (
            display,
            "prefix_mismatch",
            [
                *warnings,
                "stream_conflict:prefix_mismatch_shown_kept_remainder_held",
            ],
        )
    if remainder_negates_prefix(validator_answer, emitted_prefix):
        display = f"{emitted_prefix}\n\n[{STREAM_RETRACTED_LABEL}]\n{STREAM_NEGATION_NOTICE}"
        return (
            display,
            "suffix_negation",
            [
                *warnings,
                "stream_conflict:suffix_negates_shown_text_held",
            ],
        )
    return validator_answer, "none", list(warnings)
