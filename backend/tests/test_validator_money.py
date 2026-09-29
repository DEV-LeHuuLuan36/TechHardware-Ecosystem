


from __future__ import annotations

import os
import sys

# Ensure backend root is on sys.path
BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import pytest

from schemas import AssistantCitation
from services.answer_validator import (
    RULE_NUMERIC_MISMATCH,
    ValidationOutcome,
    _closest_in_f,
    _format_vnd,
    _reply_has_zero_money_when_f_has_numbers,
    _to_vnd_number,
    _vnd_close,
    validate_answer,
)

# ---------------------------------------------------------------------------
# F-blocks used in this file
# ---------------------------------------------------------------------------

                                                           
F_BLOCK_IPHONE = (
    "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v1]\n"
    "--- GIÁ & CHIẾT KHẤU ---\n"
    "Bậc chiết khấu áp dụng (SL=30): 9% - chính sách CK v2.\n"
    "Giá niêm yết: 29.990.000đ/sp\n"
    "Giá sau chiết khấu: 27.290.900đ/sp\n"
    "Thành tiền 30 sp: 818.727.000đ"
)

# A citation so the validator does not emit the no-citations warning.
CITATION = [AssistantCitation(
    source_type="product", source_id="p1", version_no=1
)]


# ---------------------------------------------------------------------------
# Low-level: int normalisation + closest match
# ---------------------------------------------------------------------------

def test_to_vnd_number_strips_all_non_digits_and_parses():
    """Strip non-digits and parse as int."""
    assert _to_vnd_number("819.000.000 đồng") == 819_000_000
    assert _to_vnd_number("30.000.000đ") == 30_000_000
    assert _to_vnd_number("819,000,000 VNĐ") == 819_000_000
    assert _to_vnd_number("850.000.000") == 850_000_000
    assert _to_vnd_number("") is None
    assert _to_vnd_number("abc") is None


def test_to_vnd_number_keeps_only_digits_no_thousands_separator_loss():
    """The whole point of the spec — thousands separators MUST not
    cause silent number loss.  819.000.000 must parse as 819 000 000,
    not 819."""
    assert _to_vnd_number("819.000.000 đồng") == 819_000_000
    assert _to_vnd_number("819,000,000 đồng") == 819_000_000
    assert _to_vnd_number("819000000") == 819_000_000


def test_vnd_close_treats_thousands_separated_numbers_correctly():
    """Two ways of writing 819 million must compare equal at value level."""
    # Extract via _to_vnd_number to mirror the validator's own parsing.
    a = _to_vnd_number("819.000.000 đồng")   # 819_000_000
    b = _to_vnd_number("819,000,000 VNĐ")    # 819_000_000
    assert a == b == 819_000_000
    assert _vnd_close(a, b)


def test_closest_in_f_returns_real_value_not_zero():
    """When F-block contains real numbers, the closest match must be a
    real number, NEVER zero."""
    f_vnd = [29_990_000, 27_290_900, 818_727_000]
    # 850 million is far from all three — closest is 818 727 000.
    assert _closest_in_f(850_000_000, f_vnd) == 818_727_000
    # 800 thousand is close to 27 290 900 (26 M apart) vs 29 990 000
    # (29 M apart) — closer one wins.
    assert _closest_in_f(800_000, f_vnd) == 27_290_900
    # 0 itself — closest to 0 among positive numbers is the smallest,
    # NOT zero.  Never produces 0.
    closest_to_zero = _closest_in_f(0, f_vnd)
    assert closest_to_zero is not None
    assert closest_to_zero > 0


def test_closest_in_f_empty_returns_none_not_zero():
    """Spec: must NEVER return 0 from an empty F-block."""
    assert _closest_in_f(819_000_000, []) is None
    assert _closest_in_f(0, []) is None


# ---------------------------------------------------------------------------
                                                                      
                                                                      
                                                                      
# Invariant 4: "850.000.000"      replaces with 818.727.000, NOT 0
# ---------------------------------------------------------------------------

def _answers_with(answer: str) -> ValidationOutcome:
    return validate_answer(
        answer=answer,
        build=None,                        # product/hallucination not relevant
        f_block_text=F_BLOCK_IPHONE,
        citations=CITATION,
        llm_outcome="OK",
    )


def test_invariant_1_dotted_thousands_separator_match_unchanged():


    F_BLOCK_MATCH = (
        "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v1]\n"
        "Thành tiền 30 sp: 819.000.000đ"
    )
    out = validate_answer(
        answer="Tổng tiền là 819.000.000 đồng. Bảo hành 12 tháng.",
        build=None,
        f_block_text=F_BLOCK_MATCH,
        citations=CITATION,
        llm_outcome="OK",
    )
                                                                      
    # and saw the same number in the F-block. No replacement happened.
    assert not any(
        f.rule == RULE_NUMERIC_MISMATCH for f in out.findings
    ), f"unexpected numeric rewrite: {[f.original_value for f in out.findings]}"
    # The original text is preserved.
    assert "819.000.000 đồng" in out.corrected_answer


def test_invariant_2_30tr_niem_yet_match_unchanged():


    F_BLOCK_EXACT = (
        "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v1]\n"
        "Giá niêm yết: 30.000.000đ/sp\n"
        "Thành tiền 30 sp: 819.000.000đ"
    )
    out = validate_answer(
        answer=(
            "Giá niêm yết là 30.000.000đ từ F-block. "
            "Thành tiền 819.000.000đ."
        ),
        build=None,
        f_block_text=F_BLOCK_EXACT,
        citations=CITATION,
        llm_outcome="OK",
    )
    # Exact F-block match → no replacement.
    assert out.findings == [] or not any(
        f.rule == RULE_NUMERIC_MISMATCH for f in out.findings
    )


def test_invariant_3_comma_thousands_separator_match_unchanged():


    F_BLOCK_EXACT = (
        "[SỰ KIỆN ĐÃ XÁC MINH — nguồn: snapshot v1]\n"
        "Thành tiền 30 sp: 819.000.000đ"
    )
    out = validate_answer(
        answer="Tổng tiền khoảng 819,000,000 VNĐ tất cả.",
        build=None,
        f_block_text=F_BLOCK_EXACT,
        citations=CITATION,
        llm_outcome="OK",
    )
    # Value 819000000 is present in F → no numeric_mismatch finding.
    assert not any(
        f.rule == RULE_NUMERIC_MISMATCH for f in out.findings
    )


def test_invariant_4_wrong_total_replaced_with_real_value_not_zero():
    """'850.000.000' is NOT in F-block [29 990 000, 27 290 900, 818 727 000].
    The closest match is 818 727 000 — must replace with that, NOT zero."""
    out = _answers_with(
        "Thành tiền 30 sp là 850.000.000đ cuối cùng."
    )
    # Validator MUST NOT have produced 0.
    assert "0đ" not in out.corrected_answer.replace(" ", "")
    assert "0 đ" not in out.corrected_answer
    # The replacement must be a real, non-zero F-block value.
    numeric_finds = [f for f in out.findings if f.rule == RULE_NUMERIC_MISMATCH]
    assert numeric_finds, "expected at least one numeric_mismatch finding"
    repl = numeric_finds[0].replaced_with
    assert repl is not None
    # The replaced value, when parsed as int, must be the closest F-block
    # number (818 727 000) — NOT 0.
    assert _to_vnd_number(repl) == 818_727_000


def test_invariant_4_800k_op_replaced_with_real_value_not_zero():


    out = _answers_with(
        "Ốp chính hãng kèm giá 800.000đ tương thích."
    )
    # No zero replacement.
    assert "0đ" not in out.corrected_answer.replace(" ", "")
    numeric_finds = [f for f in out.findings if f.rule == RULE_NUMERIC_MISMATCH]
    assert numeric_finds, "expected a numeric_mismatch finding for the op"
    repl = numeric_finds[0].replaced_with
    assert _to_vnd_number(repl) == 27_290_900


# ---------------------------------------------------------------------------
# FALLBACK guard — answer with "0 sp" while F has real numbers
# ---------------------------------------------------------------------------

def test_zero_money_guard_triggers_when_validator_corrupts_with_zero():


    # Simulate a corrupted pre-validator input (we can't simulate the
    # validator itself producing 0 because the rules won't produce 0
    # when F-block has real numbers — but the GUARD must still fire if
                    
    out = validate_answer(
        answer="Giá niêm yết: 0 sp. Bảo hành 12 tháng.",
        build=None,
        f_block_text=F_BLOCK_IPHONE,            # 818.727.000 is non-zero
        citations=CITATION,
        llm_outcome="OK",
    )
    assert out.outcome == "FALLBACK"
    # The F-block facts must be returned, not the corrupted text.
    assert "Giá niêm yết: 0 sp." not in out.corrected_answer
    assert "818.727.000" in out.corrected_answer
    assert any(
        "validator replaced prices with 0" in w for w in out.warnings
    )


def test_fallback_guard_does_not_fire_when_zero_is_legitimate():
    """If F-block has only zero VND numbers (e.g. discontinued items),
    the guard must NOT fire — there is no F-block number to compare
    against, so '0 sp' is a legitimate answer."""
    out = validate_answer(
        answer="Giá niêm yết: 0 sp. Sản phẩm ngừng kinh doanh.",
        build=None,
        f_block_text="(empty F-block)",
        citations=CITATION,
        llm_outcome="OK",
    )
    # No FALLBACK because F-block has no monetary numbers.
    assert out.outcome != "FALLBACK"


def test_fallback_guard_does_not_fire_when_zero_inside_larger_number():
    """A '0' inside a larger number (30.000.000) is NOT a zero-payment
    — the guard must not fire."""
    out = validate_answer(
        answer=(
            "Giá niêm yết: 30.000.000đ. "
            "Bậc chiết khấu 9%. "
            "Thành tiền 818.727.000đ."
        ),
        build=None,
        f_block_text=F_BLOCK_IPHONE,
        citations=CITATION,
        llm_outcome="OK",
    )
    # F-block has 30.000.000 → closest_in_f to 30.000.000 is itself.
    # No mismatch → no replacement → no zero.
    assert out.outcome != "FALLBACK"
    assert "30.000.000" in out.corrected_answer
