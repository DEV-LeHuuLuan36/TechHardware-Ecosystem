"""T3.1 — tests for :mod:`services.context_assembly.extractor`.

Pure sync tests — no DB, no LLM. Five cases:

  1. Empty/whitespace query → empty Entities.
  2. Scenario Vietnamese query → qty, intents, keywords detected.
  3. SKU literal → sku_mentions captured, keywords not duplicated.
  4. Pricing-only query → pricing intent detected, no product keywords.
  5. Nonsense English query → treated as no signal (BR-08).
"""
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
    # SKU must not appear twice in keywords (it should be excluded from there).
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
    # route this to the LLM (BR-08).
    e = extract("asdf qwer zxcv")
    assert not e.has_signal


def test_qty_patterns():
    # These queries may or may not have signal (no product noun). The
    # qty parser is the underlying primitive — call it directly so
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
