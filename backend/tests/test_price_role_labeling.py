"""Price-role labelling regression (offline, no LLM calls).

A quote must name where the base price came from, so a promo amount is never
announced as the list price (DEFECT-M5-02) and the copy stays stable when the
conversation switches products.
"""
from __future__ import annotations

from types import SimpleNamespace

from api.v1 import assistant as asst
from services.context_assembly.deterministic import (
    _variant_price_label,
    variant_capacity_and_price,
    variant_price,
)
from services.rule_engine.effective_price import (
    LIST_PRICE_LABEL,
    PROMO_PRICE_LABEL,
    price_source_label,
)


def test_price_source_label_maps_source_to_role():
    assert price_source_label("promo") == PROMO_PRICE_LABEL
    assert price_source_label("list") == LIST_PRICE_LABEL
    assert price_source_label("fallback") == LIST_PRICE_LABEL
    assert price_source_label(None) == LIST_PRICE_LABEL
    assert PROMO_PRICE_LABEL != LIST_PRICE_LABEL


def test_variant_price_label_names_the_price_role():
    variant = {"storage": "256GB", "color": "Tím", "stock_qty": 45}
    promo = _variant_price_label(variant, 31990000.0, "promo")
    assert PROMO_PRICE_LABEL.lower() in promo.lower()
    assert "giá niêm yết" not in promo.lower()
    listed = _variant_price_label(variant, 36990000.0, "list")
    assert LIST_PRICE_LABEL.lower() in listed.lower()
    assert "khuyến mãi" not in listed.lower()


def _stub_pricing(**kwargs):
    return SimpleNamespace(
        discount_percent=13.5, unit_price_after_discount=31990000.0,
        total_price=31990000.0, tier_min_qty=1, tier_max_qty=9,
        price_list_id=None, price_list_version_no=None,
        discount_policy_id=None, discount_policy_version_no=None,
    )


async def _idx():
    return {}


async def test_single_unit_quote_keeps_the_promo_role(monkeypatch):
    monkeypatch.setattr(
        "services.context_assembly.deterministic._price_index_for_current_session", _idx)
    monkeypatch.setattr(
        "services.context_assembly.deterministic._effective_price_for_variant",
        lambda v, idx: (31990000.0, "promo"))
    monkeypatch.setattr(
        "services.rule_engine.pricing.compute_pricing", _stub_pricing)

    product = {"_id": "p1", "id": "p1", "name": "Samsung Galaxy S26 Ultra 256GB"}
    variant = {"variant_sku": "SS26U-12-256-TIM-VN", "storage": "12GB/256GB",
               "color": "Tím", "price": 36990000.0, "stock_qty": 45}
    ans = await variant_price(product, variant, qty=1, qty_confirmed=True)
    text = ans.answer or ""
    assert "31.990.000" in text
    assert PROMO_PRICE_LABEL.lower() in text.lower()
    assert "giá niêm yết" not in text.lower()


async def test_single_unit_quote_keeps_the_list_role(monkeypatch):
    monkeypatch.setattr(
        "services.context_assembly.deterministic._price_index_for_current_session", _idx)
    monkeypatch.setattr(
        "services.context_assembly.deterministic._effective_price_for_variant",
        lambda v, idx: (36990000.0, "list"))
    monkeypatch.setattr(
        "services.rule_engine.pricing.compute_pricing", _stub_pricing)

    product = {"_id": "p1", "id": "p1", "name": "Samsung Galaxy S26 Ultra 256GB"}
    variant = {"variant_sku": "SS26U-12-256-TIM-VN", "storage": "12GB/256GB",
               "color": "Tím", "price": 36990000.0, "stock_qty": 45}
    ans = await variant_price(product, variant, qty=1, qty_confirmed=True)
    text = ans.answer or ""
    assert "36.990.000" in text
    assert LIST_PRICE_LABEL.lower() in text.lower()
    assert "khuyến mãi" not in text.lower()


def test_quote_facts_block_uses_the_shared_role_label():
    priced = SimpleNamespace(
        price_list_promo=True, discount_percent=13.5, list_price=31990000.0,
        unit_price_after_discount=31990000.0, total_price=31990000.0,
        tier_min_qty=1, tier_max_qty=9,
    )
    text = asst._build_quote_facts(
        display="Samsung Galaxy S26 Ultra", sku="SS26U-12-256-TIM-VN",
        qty=1, priced=priced, stock=SimpleNamespace(stock_qty=45), approx=False,
    )
    assert PROMO_PRICE_LABEL in text
    assert LIST_PRICE_LABEL not in text
