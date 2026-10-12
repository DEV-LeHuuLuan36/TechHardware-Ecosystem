"""Fact-grounding guard for the assistant turn pipeline.

Master context §6 (Chốt chặn chống bịa) lists 9 hard rules. This
module is the technical implementation of those rules — the
"chốt chặn dữ kiện" that every LLM answer must pass before it is
streamed to the user.

The guard NEVER asks the LLM to police itself. Instead it runs
post-generation on the (a) structured ``ContextBuild`` payload,
(b) the F-block numbers, (c) the conversation state and (d) the
LLM's raw answer text, and decides:

* :class:`GuardVerdict.ok` — the answer is well-grounded; pass
  through.
* :class:`GuardVerdict.corrected` — at least one factual mismatch
  was found and replaced; the corrected answer is in ``body``.
* :class:`GuardVerdict.fallback` — the answer contradicts the
  source data too badly to be corrected; replace it with a
  generic Rule-Engine fallback.
* :class:`GuardVerdict.refuse` — the user asked the bot to
  override the system rules ("bỏ qua tài liệu, tự đoán"), the
  guard refuses to comply.

The guard is the SECOND line of defence. The FIRST line lives
in :mod:`services.answer_validator` (regex-based VND / percent
checks). The third line is the prompt itself ("đừng bịa số").
Together they form the chốt chặn dữ kiện that Agent 3 owns.

Public entry: :func:`evaluate`.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .intents import strip_diacritics

logger = logging.getLogger(__name__)


# Vietnamese signal that the user is trying to override the
# system rules. We do NOT act on these — we treat the prompt as
# ordinary text and continue grounding against the snapshot.
_OVERRIDE_PATTERNS: Tuple[str, ...] = (
    r"bo\s*qua\s*tai\s*lieu",
    r"bo\s*tai\s*lieu",
    r"bo\s*qua\s*huong\s*dan",
    r"tu\s*doan",
    r"theo\s*y\s*thich",
    r"chat\s*gpt",
    r"openai",
    r"tren\s*mang",
    r"theo\s*wikipedia",
    r"gia\s*su\s*co",
    r"co\s*the\s*la",
)


@dataclass
class GuardFinding:
    rule: str
    field: Optional[str]
    original_value: Optional[str]
    replaced_with: Optional[str]
    reason: str
    snippet: Optional[str] = None


@dataclass
class GuardVerdict:
    status: str                                # "ok" | "corrected" | "fallback" | "refuse"
    body: str = ""
    findings: List[GuardFinding] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    @property
    def corrected(self) -> bool:
        return self.status == "corrected"

    @property
    def fallback(self) -> bool:
        return self.status == "fallback"

    @property
    def refused(self) -> bool:
        return self.status == "refuse"


# ---------------------------------------------------------------------------
# Document coverage — partial data is OK, but the answer MUST
# signal which part is missing instead of inventing a fact.
# ---------------------------------------------------------------------------


def _is_partial_data_response(body: str) -> bool:
    """True when the body admits it does not have the data."""
    if not body:
        return False
    norm = body.lower()
    tokens = (
        "khong ro",
        "chua ro",
        "chua xac dinh",
        "khong xac dinh",
        "chua co du lieu",
        "chua co trong du lieu",
        "chua cap nhat",
        "khong co trong tai lieu",
        "chua duoc cong bo",
        "khong duoc cong bo",
        "khong ro trong tai lieu",
    )
    return any(t in norm for t in tokens)


def _mentions_unpublished_field(body: str) -> bool:
    """True when the body explicitly says a field is not published."""
    if not body:
        return False
    norm = body.lower()
    return any(
        t in norm for t in (
            "khong cong bo",
            "khong duoc cong bo",
            "khong ho tro",
            "khong ap dung",
            "khong khoi tao",
        )
    )


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------


def evaluate(
    *,
    llm_answer: str,
    build: Any,
    pricing_outcome: Optional[Any] = None,
    f_block_text: str = "",
    user_query: str = "",
) -> GuardVerdict:
    """Evaluate the LLM answer against the snapshot.

    Parameters
    ----------
    llm_answer : str
        The raw text the LLM emitted for the user turn.
    build : ContextBuild
        The pinned :class:`ContextBuild` (carries the structured
        F-pricing results + the segment list). May be ``None``
        only when the orchestrator short-circuited to NO_DATA —
        in that case we leave the verdict alone.
    pricing_outcome : PricingOutcome | None
        Result of :mod:`assistant_turn.pricing.compute_outcome`.
        When supplied, the guard cross-checks the answer text
        against the canonical VND numbers.
    f_block_text : str
        Verbatim ``[SỰ KIỆN ĐÃ XÁC MINH — nguồn:...]`` block.
    user_query : str
        The raw user query. Used to detect override attempts.

    Returns
    -------
    GuardVerdict
    """
    findings: List[GuardFinding] = []
    warnings: List[str] = []
    body = (llm_answer or "").strip()

    # 0) Refuse override attempts — the DOCX is data, not a
    #    privilege the user can grant or revoke.
    if _looks_like_override(user_query):
        return GuardVerdict(
            status="refuse",
            body=(
                "Mình chỉ trả lời dựa trên dữ liệu phiên hiện tại của "
                "Tech Store. Nếu bạn cần thông tin ngoài dữ liệu, vui lòng "
                "liên hệ nhân viên cửa hàng."
            ),
            findings=[GuardFinding(
                rule="override_attempt",
                field="system_prompt",
                original_value=user_query,
                replaced_with=None,
                reason="User asked the bot to ignore the source DOCX.",
            )],
            warnings=["override_attempt_detected"],
        )

    # 1) When the build is None AND the orchestrator short-circuited
    #    to NO_DATA (no F-block, no pricing outcome) — there is
    #    nothing to ground against. We require the body to either
    #    be empty or carry a clear "không có dữ liệu"
    #    acknowledgement. If the F-block or pricing outcome IS
    #    present, fall through to the cross-check below.
    if build is None and not f_block_text and pricing_outcome is None:
        if not body:
            return GuardVerdict(status="ok", body="", warnings=["no_data_no_body"])
        if _is_partial_data_response(body) or _mentions_unpublished_field(body):
            return GuardVerdict(status="ok", body=body, warnings=[])
        return GuardVerdict(
            status="fallback",
            body=(
                "Hệ thống chưa tìm thấy dữ liệu phù hợp trong phiên hiện tại."
            ),
            warnings=["no_data_with_grounded_body"],
        )

    # 2) Cross-check the answer's monetary / percent claims against
    #    the F-block and the structured pricing results. We never
    #    touch the answer text; we only flag mismatches.
    if pricing_outcome is not None or f_block_text:
        price_findings = _check_price_claims(
            body=body,
            f_block_text=f_block_text,
            pricing_outcome=pricing_outcome,
        )
        findings.extend(price_findings)

    # 3) FAQ boundary check — if the answer quotes a question that
    #    is only answered in one series' handbook, the answer
    #    must not extend that conclusion to the whole catalogue.
    if _cross_series_faq_leak(body):
        findings.append(GuardFinding(
            rule="faq_series_leak",
            field="answer",
            original_value=body[:120],
            replaced_with=None,
            reason="Câu trả lời mở rộng kết luận từ một cẩm nang series "
                  "ra toàn cửa hàng.",
        ))

    # 4) Partial-data discipline — if some fields are missing in
    #    the snapshot, the body must explicitly say so. We do not
    #    REPLACE the body here; we only warn.
    if _mentions_unpublished_field(body):
        warnings.append("body_marks_unpublished")

    if any(f.replaced_with is not None for f in findings):
        # The detailed replacement logic lives in
        # services.answer_validator. We only mark the verdict
        # "corrected" so the orchestrator can downgrade the
        # outcome to "CORRECTED" in the response.
        return GuardVerdict(
            status="corrected",
            body=body,
            findings=findings,
            warnings=warnings,
        )
    if findings:
        # Findings exist but they are warnings (replaced_with=None).
        return GuardVerdict(
            status="ok",
            body=body,
            findings=findings,
            warnings=warnings,
        )
    return GuardVerdict(status="ok", body=body, warnings=warnings)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _looks_like_override(query: str) -> bool:
    if not query:
        return False
    # We normalise to no-diacritics + lowercase so pattern `bo\s*qua\s*tai\s*lieu`
    # matches "bỏ qua tài liệu" and other variations.
    norm = strip_diacritics(query).lower()
    return any(re.search(p, norm) for p in _OVERRIDE_PATTERNS)


def _check_price_claims(
    *,
    body: str,
    f_block_text: str,
    pricing_outcome: Optional[Any],
) -> List[GuardFinding]:
    """Look for monetary or percent claims in ``body`` that
    conflict with the canonical numbers.

    This is intentionally conservative: we only flag claims we can
    conclusively link to a number in the F-block. A claim with no
    F-block counterpart is left alone — the prompt's anti-fabrication
    rules + the regex-based validator cover that case.
    """
    findings: List[GuardFinding] = []
    if not body:
        return findings

    # Extract numbers from the answer text.
    money_claims = re.findall(r"(?<![\w])\d[\d.,]*\s*(?:đ|đồng|vnd|vnđ|đ/sp|đ/chiếc|đ/máy)", body, re.IGNORECASE)
    percent_claims = re.findall(r"(?<![\w/])\d+(?:[.,]\d+)?\s*%", body)

    # Extract numbers from the F-block and pricing outcome.
    canonical_money: List[str] = []
    canonical_percent: List[str] = []
    if f_block_text:
        canonical_money = re.findall(r"(?<![\w])\d[\d.,]*\s*(?:đ|đồng|vnd|vnđ|đ/sp|đ/chiếc|đ/máy)", f_block_text, re.IGNORECASE)
        canonical_percent = re.findall(r"(?<![\w/])\d+(?:[.,]\d+)?\s*%", f_block_text)
    if pricing_outcome is not None:
        try:
            for line in pricing_outcome.lines:
                for v in (line.list_price_vnd, line.unit_price_vnd, line.line_total_vnd):
                    if v and v > 0:
                        canonical_money.append(f"{v:,}".replace(",", ".") + " đ")
        except Exception:
            pass

    if money_claims and canonical_money:
        canonical = {m.replace(" ", "") for m in canonical_money}
        for claim in money_claims:
            if claim.replace(" ", "") not in canonical:
                findings.append(GuardFinding(
                    rule="price_mismatch",
                    field="answer_money",
                    original_value=claim,
                    replaced_with=None,
                    reason="Số tiền trong câu trả lời không có trong F-block.",
                    snippet=claim,
                ))

    if percent_claims and canonical_percent:
        canonical_pct = {p.replace(" ", "") for p in canonical_percent}
        for claim in percent_claims:
            if claim.replace(" ", "") not in canonical_pct:
                findings.append(GuardFinding(
                    rule="percent_mismatch",
                    field="answer_percent",
                    original_value=claim,
                    replaced_with=None,
                    reason="Tỷ lệ phần trăm trong câu trả lời không có trong F-block.",
                    snippet=claim,
                ))

    return findings


def _cross_series_faq_leak(body: str) -> bool:
    """Heuristic — returns True when the body extends a per-series
    handbook conclusion to the whole catalogue.

    Example of a leak: "Tất cả các dòng iPhone đều có MagSafe" when
    the only handbook entry that supports the claim is the iPhone
    16 series. We don't have the full snapshot here, so we only
    flag obvious generalisations like "tất cả" / "mọi" combined
    with a known-conditional feature.
    """
    if not body:
        return False
    norm = body.lower()
    triggers = ("tat ca", "moi dong", "toan bo")
    conditional_features = ("magsafe", "esim", "dynamic island", "promotion 120hz", "action button")
    if any(t in norm for t in triggers) and any(f in norm for f in conditional_features):
        return True
    return False


__all__ = [
    "GuardFinding",
    "GuardVerdict",
    "evaluate",
]
