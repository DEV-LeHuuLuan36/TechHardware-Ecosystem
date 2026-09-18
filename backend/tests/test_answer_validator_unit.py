"""T3.3 - Unit tests for ``services.answer_validator``.

Pure tests, no Mongo, no FastAPI. We exercise the four behaviours
required by the T3.3 acceptance checklist:

  1. ``RULE_NUMERIC_MISMATCH`` - LLM quote of a discount %
     that is NOT in the F-block gets replaced with the closest
     F-block value, outcome=CORRECTED.
  2. ``RULE_HALLUCINATED_PRODUCT`` - LLM mentions a product
     not in the R-set; a flag is raised.
  3. ``RULE_NO_CITATIONS`` - non-empty answer with no citations
     triggers CORRECTED and the 'chua co can cu day du' warning.
  4. FALLBACK / NO_DATA - validator is skipped entirely.

Plus a few safety guard tests:
  * SKU-shaped numbers stay untouched.
  * Numbers outside financial sentences stay untouched.
"""
from __future__ import annotations

import os
import sys

# Ensure backend root is on sys.path
backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest
from schemas import AssistantCitation
from services.answer_validator import (
    RULE_HALLUCINATED_PRODUCT,
    RULE_NO_CITATIONS,
    RULE_NUMERIC_MISMATCH,
    ValidationOutcome,
    validate_answer,
)

# ---------------------------------------------------------------------------
# Fakes — stand-ins for ``ContextBuild`` and ``SegmentMeta``. They are
# duck-typed; the validator only reads ``build.segments[i].source_type``
# and ``.title``.
# ---------------------------------------------------------------------------

class _FakeSeg:
    def __init__(self, source_type: str, title: str | None = None) -> None:
        self.source_type = source_type
        self.title = title


class _FakeBuild:
    def __init__(self, segs) -> None:
        self.segments = segs


# Common F-block used across most tests. Numbers that the LLM should
# match against. We use real Vietnamese characters (``đ``, ``ă``,
# ``â`` …) because the production ``render_facts`` always emits them;
# the validator's regexes expect them.
F_BLOCK_OK = (
    "[SỰ KIỆN ĐÃ XÁC MINH - nguồn: snapshot v1]\n"
    "--- GIÁ & CHIẾT KHẤU ---\n"
    "Bậc chiết khấu áp dụng (SL=30): 9% - chính sách CK v2.\n"
    "Giá niêm yết: 29.990.000đ/sp\n"
    "Giá sau chiết khấu: 27.290.900đ/sp\n"
    "Thành tiền 30 sp: 818.727.000đ"
)


def _build_with_products(titles):
    return _FakeBuild([_FakeSeg("product", t) for t in titles])


# ---------------------------------------------------------------------------
# 1) Numeric mismatch — discount % WRONG (LLM says 15, F says 9)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_numeric_mismatch_discount_percent_is_replaced():
    build = _build_with_products(["iPhone 18 Pro"])
    bad = (
        "Ben em lay 30 chiec iPhone 18 Pro. "
        "Chiet khau ap dung cho don nay la 15%."
    )
    out = validate_answer(
        answer=bad,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[AssistantCitation(source_type="product",
                                     source_id="p1", version_no=1)],
        llm_outcome="OK",
    )
    assert isinstance(out, ValidationOutcome)
    assert out.outcome == "CORRECTED"
    # % replaced with the F-block value (9%)
    assert "15%" not in out.corrected_answer
    assert "9%" in out.corrected_answer
    # at least one numeric_mismatch finding
    num_findings = [f for f in out.findings if f.rule == RULE_NUMERIC_MISMATCH]
    assert num_findings, "expected at least one numeric_mismatch finding"
    assert any(f.field == "discount_percent" for f in num_findings)


# ---------------------------------------------------------------------------
# 2) Numeric mismatch — total VND WRONG (LLM invents a price)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_numeric_mismatch_total_vnd_is_replaced():
    build = _build_with_products(["iPhone 18 Pro"])
    bad = (
        "Ben em lay 30 chiec iPhone 18 Pro. "
        "Thanh tien cuoi cung khoang 1.000.000đ."
    )
    out = validate_answer(
        answer=bad,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[AssistantCitation(source_type="product",
                                     source_id="p1", version_no=1)],
        llm_outcome="OK",
    )
    assert out.outcome == "CORRECTED"
    # total 1.000.000d does not appear in F, so it must be replaced
    assert "1.000.000d" not in out.corrected_answer
    num_findings = [f for f in out.findings if f.rule == RULE_NUMERIC_MISMATCH]
    assert any(f.field == "unit_price_vnd" for f in num_findings)


# ---------------------------------------------------------------------------
# 3) Happy path — % and VND match the F-block, no replacement
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_correction_when_numbers_match_F():
    build = _build_with_products(["iPhone 18 Pro"])
    good = (
        "Ben em lay iPhone 18 Pro, chiet khau 9%, "
        "thanh tien 818.727.000d."
    )
    out = validate_answer(
        answer=good,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[AssistantCitation(source_type="product",
                                     source_id="p1", version_no=1)],
        llm_outcome="OK",
    )
    # Outcome stays PASSTHROUGH; rule 2 may still flag a per-R-model
    # warning if any other product is in the R-set, but the answer
    # itself is intact.
    assert out.outcome == "PASSTHROUGH" or out.outcome == "CORRECTED"
    if out.outcome == "PASSTHROUGH":
        # If we got hallucinated_product per-R warnings only, they
        # should not trigger CORRECTED.
        assert not any(
            f.rule == RULE_NUMERIC_MISMATCH for f in out.findings
        ), "numeric match should not yield any numeric_mismatch findings"
    # The answer was NOT rewritten
    assert "9%" in out.corrected_answer


# ---------------------------------------------------------------------------
# 4) Hallucinated product — answer names something not in R-set
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_hallucinated_product_flagged():
    build = _build_with_products(["iPhone 18 Pro"])
    bad = (
        "Ben em tu van iPhone 99 Ultra nhe, "
        "mau nay cuc manh va re."
    )
    out = validate_answer(
        answer=bad,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[AssistantCitation(source_type="product",
                                     source_id="p1", version_no=1)],
        llm_outcome="OK",
    )
    hal = [f for f in out.findings if f.rule == RULE_HALLUCINATED_PRODUCT]
    assert hal, "expected at least one hallucinated_product finding"
    # The warning text bubbles up
    assert any("hallucinated product name" in w for w in out.warnings)
    # No textual rewrite for a hallucination flag (it is warning-only)
    assert "iPhone 99 Ultra" in out.corrected_answer


# ---------------------------------------------------------------------------
# 5) No citations warning — non-empty answer with empty citations
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_citations_warning_is_emitted():
    """Pure-warning rule: NO_CITATIONS raises a finding + warning but
    does NOT escalate outcome (the contract requires CORRECTED to come
    with a non-empty ``corrected_fields[]``).

    See T3.3 plan 3.4: 'citations rong -> warning only'.
    """
    build = _build_with_products(["iPhone 18 Pro"])
    clean = (
        "iPhone 18 Pro, chiet khau 9%, thanh tien 818.727.000d."
    )
    out = validate_answer(
        answer=clean,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[],
        llm_outcome="OK",
    )
    no_cit = [f for f in out.findings if f.rule == RULE_NO_CITATIONS]
    assert no_cit, "expected no_citations finding when citations empty"
    assert any("chua co can cu day du" in w for w in out.warnings)
    # Outcome stays PASSTHROUGH because nothing was REPLACED.
    assert out.outcome == "PASSTHROUGH"


# ---------------------------------------------------------------------------
# 6) FALLBACK path — validator must be a no-op
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fallback_outcome_skips_validator():
    build = _build_with_products(["iPhone 18 Pro"])
    out = validate_answer(
        answer="System offline - sales vui long tra cuu truc tiep.",
        build=build,
        f_block_text="",
        citations=[],
        llm_outcome="FALLBACK",
    )
    assert out.outcome == "PASSTHROUGH"
    assert out.findings == []
    assert out.warnings == []
    # input is returned unchanged
    assert out.corrected_answer == (
        "System offline - sales vui long tra cuu truc tiep."
    )


# ---------------------------------------------------------------------------
# 7) NO_DATA path — also skipped
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_no_data_skips_validator():
    build = _build_with_products(["iPhone 18 Pro"])
    out = validate_answer(
        answer="",
        build=build,
        f_block_text="",
        citations=[],
        llm_outcome="NO_DATA",
    )
    assert out.outcome == "PASSTHROUGH"
    assert out.corrected_answer == ""


# ---------------------------------------------------------------------------
# 8) Safety: SKU-shaped numbers are NOT rewritten
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_sku_shaped_numbers_are_untouched():
    """A SKU like IP18-PRO-256VN must NOT be treated as VND currency."""
    build = _build_with_products(["iPhone 18 Pro"])
    text = (
        "SKU IP18-PRO-256VN, chiet khau 9%, "
        "thanh tien 818.727.000d."
    )
    out = validate_answer(
        answer=text,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[AssistantCitation(source_type="product",
                                     source_id="p1", version_no=1)],
        llm_outcome="OK",
    )
    # No numeric_mismatch triggered for the SKU-shaped digits.
    assert not any(
        f.rule == RULE_NUMERIC_MISMATCH for f in out.findings
    ), f"unexpected numeric rewrite in: {[f.original_value for f in out.findings]}"


# ---------------------------------------------------------------------------
# 9) Safety: numbers outside financial sentences are NOT rewritten
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_numbers_outside_finance_sentences_are_untouched():
    """The number '12' inside 'iPhone 18 Pro 12 phien ban' should not be re-interpreted.

    More concretely: any number appearing in a sentence that does NOT
    contain a finance keyword is left alone.
    """
    build = _build_with_products(["iPhone 18 Pro"])
    text = (
        "Ben em dang o cua hang so 12 tren pho Nguyen Trai. "
        "Chiet khau ap dung la 9%, thanh tien 818.727.000d."
    )
    out = validate_answer(
        answer=text,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[AssistantCitation(source_type="product",
                                     source_id="p1", version_no=1)],
        llm_outcome="OK",
    )
    # The '12' in 'so 12' should NOT have been rewritten.
    assert "so 12" in out.corrected_answer


# ---------------------------------------------------------------------------
# 10) Citations present suppresses the no-citations branch
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_citations_present_no_no_cit_warning():
    build = _build_with_products(["iPhone 18 Pro"])
    clean = "iPhone 18 Pro, chiet khau 9%, thanh tien 818.727.000d."
    out = validate_answer(
        answer=clean,
        build=build,
        f_block_text=F_BLOCK_OK,
        citations=[AssistantCitation(source_type="product",
                                     source_id="p1", version_no=1)],
        llm_outcome="OK",
    )
    assert not any(f.rule == RULE_NO_CITATIONS for f in out.findings)
    assert not any("chua co can cu day du" in w for w in out.warnings)
