"""Deterministic quote-body composition + AI intro/outro wrapper.

This module owns two things the Sales Portal relies on:

1. ``compose_quote_body`` — pure formatter that builds the body of a
   quote from the Rule Engine numbers. The body is deterministic and
   must never be written by an LLM.
2. ``build_quote_content`` — orchestrates body + AI-generated
   intro/outro + post-validator. The numbers come from the caller
   (the Rule Engine), the prose comes from the LLM (Vietnamese
   greeting + closing). AI is refused if it tries to insert any
   figure in the prose.

Originally lived in ``api/v1/lookup_quote.py`` (commit 4b46d74).
Extracted here so the Content Studio's ``quote_email`` flow can
reuse the same single source of truth instead of duplicating it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional


# Default intro/outro strings — kept here so the lookup page and the
# Content Studio fall back to the same wording.
DEFAULT_INTRO_VI = (
    "Chào anh/chị, cảm ơn anh/chị đã quan tâm đến sản phẩm của TechHardware. "
    "Em xin gửi báo giá chi tiết cho đơn hàng của anh/chị như sau."
)
DEFAULT_OUTRO_VI = (
    "Trên đây là báo giá áp dụng theo chính sách hiện hành của TechHardware. "
    "Anh/chị vui lòng phản hồi nếu cần điều chỉnh số lượng hoặc cần thêm "
    "thông tin; em sẵn sàng hỗ trợ."
)
DEFAULT_INTRO_EN = (
    "Thank you for your interest in TechHardware. "
    "Please find the detailed quotation for your order below."
)
DEFAULT_OUTRO_EN = (
    "The above quotation reflects our current policy. "
    "Please let us know if you need to adjust the quantity or require "
    "additional information; we are happy to help."
)


def fmt_vnd(value: float) -> str:
    """Vietnamese-style currency: 30.000.000đ."""
    try:
        v = int(round(float(value)))
    except Exception:
        return str(value)
    return f"{v:,}".replace(",", ".") + "đ"


def fmt_qty(value: int) -> str:
    try:
        return f"{int(value):,}".replace(",", ".")
    except Exception:
        return str(value)


def fmt_tier_text(tier: Optional[Mapping[str, Any]]) -> str:
    if not tier:
        return "—"
    mn = tier.get("min_qty")
    mx = tier.get("max_qty")
    if mn is None:
        return "—"
    return f"{mn}–{mx}" if mx else f"{mn}+"


def compose_quote_body(
    *,
    unit_price_before_discount: float,
    discount_percent: float,
    unit_price_after_discount: float,
    qty: int,
    total_price: float,
    selected_tier: Optional[Mapping[str, Any]],
    discount_policy_title: Optional[str],
    warranty_months: Optional[int],
    policy_version: int = 0,
) -> str:
    """Build the deterministic body of the quote from Rule Engine numbers."""
    lines: List[str] = []
    lines.append(
        f"• Đơn giá niêm yết: {fmt_vnd(unit_price_before_discount)}"
    )
    tier_text = fmt_tier_text(selected_tier)
    lines.append(
        f"• Bậc chiết khấu: {tier_text} (-{discount_percent:g}%)"
    )
    lines.append(
        f"• Đơn giá sau chiết khấu: {fmt_vnd(unit_price_after_discount)}"
    )
    lines.append(f"• Số lượng: {fmt_qty(qty)}")
    lines.append(f"• Thành tiền: {fmt_vnd(total_price)}")
    if warranty_months:
        lines.append(f"• Bảo hành: {warranty_months} tháng")
    if discount_policy_title:
        version_suffix = f" (phiên bản {policy_version})" if policy_version else ""
        lines.append(
            f"• Chính sách áp dụng: {discount_policy_title}{version_suffix}"
        )
    return "\n".join(lines)


def detect_numbers_in_text(text: str) -> List[str]:
    """Find any sequence of digits / percent in the AI intro/outro."""
    if not text:
        return []
    found: List[str] = []
    found.extend(re.findall(r"\d[\d.]{3,}", text))
    found.extend(re.findall(r"\d+\s*%", text))
    return found


@dataclass
class QuoteFigures:
    """Subset of Rule Engine figures the validator needs."""
    unit_price_before_discount: float
    discount_percent: float
    unit_price_after_discount: float
    total_price: float


def validate_full_text(text: str, *, figures: QuoteFigures) -> List[str]:
    """Scan the final quote text for all required figures.

    Returns a list of warning strings — empty list means the body is
    complete and every Rule Engine figure appears in the final text.
    """
    warnings: List[str] = []
    if not text:
        warnings.append("validator:empty_text")
        return warnings
    vnd_before = fmt_vnd(figures.unit_price_before_discount)
    vnd_after = fmt_vnd(figures.unit_price_after_discount)
    vnd_total = fmt_vnd(figures.total_price)
    for _label, value in (
        ("list_price", vnd_before),
        ("after_discount", vnd_after),
        ("total_price", vnd_total),
    ):
        if value not in text:
            warnings.append(f"validator:missing_number:{value}")
    if figures.discount_percent and figures.discount_percent > 0:
        pct_text = f"{figures.discount_percent:g}%"
        if pct_text not in text and f"{figures.discount_percent}%" not in text:
            warnings.append(f"validator:missing_percent:{pct_text}")
    return warnings


def assemble_full_text(intro: str, body: str, outro: str) -> str:
    return f"{intro}\n\n{body}\n\n{outro}"
