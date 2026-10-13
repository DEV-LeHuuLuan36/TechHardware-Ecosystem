


from __future__ import annotations

import pytest

from services.context_assembly.extractor import (
    Entities,
    IntentKind,
    extract,
)


def test_empty_query_returns_empty_entities():
    for q in ("", "   ", None):
        e = extract(q or "")
        assert isinstance(e, Entities)
        assert not e.has_signal
        assert e.raw_query == (q or "")


def test_scenario_query_extracts_qty_intents_keywords():
    e = extract(
        "Bên em muốn lấy 30 chiếc iPhone 18 Pro 256GB, "
        "có ốp chính hãng kèm không, bảo hành bao lâu?"
    )
    assert e.qty == 30
    assert IntentKind.WARRANTY in e.intents
    assert IntentKind.ACCESSORY in e.intents
    keywords = [k.lower() for k in e.product_keywords]
    assert "iphone" in keywords
    assert "ốp" in keywords
    assert "256gb" in keywords
    assert e.has_signal


def test_sku_literal_captured_and_not_duplicated_as_keyword():
    e = extract("SKU-IP18-256-BLK-VN còn hàng không?")
    assert e.sku_mentions == ["SKU-IP18-256-BLK-VN"]
                                                                               
    upper_keywords = [k for k in e.product_keywords if k.upper() in e.sku_mentions]
    assert upper_keywords == []
    assert IntentKind.STOCK in e.intents


def test_pricing_only_query():
    e = extract("Giá chiếc Macbook này bao nhiêu?")
    assert IntentKind.PRICING in e.intents
    # "macbook" should still be a keyword.
    assert any("macbook" in k.lower() for k in e.product_keywords)


def test_nonsense_query_has_no_signal():
    # English noise without any product mention — extractor should NOT
                                    
    e = extract("asdf qwer zxcv")
    assert not e.has_signal


def test_qty_patterns():
    # These queries may or may not have signal (no product noun). The
                                                                  
    # we don't depend on has_signal returning True for the assertion.
    from services.context_assembly.extractor import _detect_qty
    assert _detect_qty("mua 5 cái") == 5
    assert _detect_qty("số lượng: 12") == 12
    assert _detect_qty("cần 100 bộ") == 100
    # Default qty is 1 when none mentioned.
    assert _detect_qty("iPhone 18 Pro") == 1
    # Real-world scenario qty comes through the public extract API too.
    e = extract("30 chiếc iPhone 18 Pro")
    assert e.qty == 30
    assert e.has_signal


# ---------------------------------------------------------------------------
# Budget detection (BR-CASE-1 / CASE-2 / CASE-3)
# ---------------------------------------------------------------------------

def test_budget_upper_bound_vnd():
    """Bare "8tr" → upper bound 8,000,000 VND."""
    e = extract("oppo thì mua giá 8tr có con nào không")
    assert e.budget_min is None
    assert e.budget_max == 8_000_000
    assert e.has_budget is True
    assert e.has_signal is True


def test_budget_dưới_upper_bound():
    """dưới X triệu → upper bound only."""
    e = extract("OPPO nào dưới 5 triệu")
    assert e.budget_min is None
    assert e.budget_max == 5_000_000


def test_budget_tầm_approximate_range():
    """tầm X triệu → ±10% range."""
    e = extract("tầm 5 triệu có máy gì")
    assert e.budget_min == 4_500_000
    assert e.budget_max == 5_500_000


def test_budget_range_vnd():
    """từ X đến Y triệu → min and max."""
    e = extract("tìm máy từ 5 đến 8 triệu")
    assert e.budget_min == 5_000_000
    assert e.budget_max == 8_000_000


def test_budget_củ_slang():
    """Vietnamese slang: củ = triệu."""
    e = extract("dưới 5 củ có gì không")
    assert e.budget_max == 5_000_000


def test_budget_no_signal_when_no_budget_keyword():
    """No budget keyword → no constraint."""
    e = extract("iPhone 18 Pro giá bao nhiêu")
    assert e.budget_min is None
    assert e.budget_max is None
    assert e.has_budget is False


def test_budget_giá_followup_does_not_invent_product():
    """Bare 'giá 8tr à' sets a budget but no product — extractor returns empty
    product_keywords. Conversation state must supply the active product.
    """
    e = extract("giá 8tr à")
    assert e.budget_max == 8_000_000
    assert e.has_budget is True
    # The query alone has no product noun — but it IS a valid price
    # follow-up; we don't assert has_signal because the conversation
    # state must provide the active product.
    assert e.storage == []


# ---------------------------------------------------------------------------
# Storage typo handling (BR-CASE-4)
# ---------------------------------------------------------------------------

def test_storage_typo_256gf():
    """"256gf" is a common typo (swapped 'b' for 'f'); must be
    normalized to 256GB so the variant resolver can match it."""
    e = extract("Find X8 Pro mua 18 cái 256gf")
    assert e.storage == ["256GB"]
    assert e.qty == 18


def test_storage_standard_gb():
    e = extract("iPhone 18 Pro 256GB")
    assert e.storage == ["256GB"]


def test_storage_tb_uppercase():
    e = extract("iPad 1TB giá bao nhiêu")
    assert e.storage == ["1TB"]
