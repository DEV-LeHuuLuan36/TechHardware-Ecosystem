"""T2.1b — F-block renderer for the new domain.

Verifies that ``render_facts`` produces the four sub-blocks expected by
TASKLIST.md (compatibility, warranty, stock, pricing) and that BR-05
discontinued products emit a blocker line and suppress pricing.
"""
from __future__ import annotations

import os
import sys

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import asyncio

import pytest

from schemas import BuildItem
from services.rule_engine.facts import (
    collect_compatibility_facts,
    collect_stock_facts,
    collect_warranty_facts,
    render_facts,
)


class _StubPricingResult:
    """Mimics services.rule_engine.pricing.PricingResult."""
    def __init__(
        self,
        product_id="P1",
        qty=1,
        list_price=100.0,
        data_error=False,
        discount_percent=0.0,
        unit_price_after_discount=None,
        total_price=None,
        discontinued=False,
        price_list_id=None,
        price_list_version_no=None,
        discount_policy_id=None,
        discount_policy_title=None,
        discount_policy_version_no=None,
        tier_min_qty=None,
        tier_max_qty=None,
    ):
        self.product_id = product_id
        self.qty = qty
        self.list_price = list_price
        self.data_error = data_error
        self.discount_percent = discount_percent
        self.unit_price_after_discount = unit_price_after_discount
        self.total_price = total_price
        self.discontinued = discontinued
        self.price_list_id = price_list_id
        self.price_list_version_no = price_list_version_no
        self.discount_policy_id = discount_policy_id
        self.discount_policy_title = discount_policy_title
        self.discount_policy_version_no = discount_policy_version_no
        self.tier_min_qty = tier_min_qty
        self.tier_max_qty = tier_max_qty

    @property
    def has_discount(self):
        return self.discount_percent > 0 and self.tier_min_qty is not None

    @property
    def can_emit_price_line(self):
        return not self.discontinued


def _stub_pricing_lookup(result):
    async def lookup(*args, **kwargs):
        return result
    return lookup


# render_facts: section presence ----------------------------------------------

class TestRenderFactsSections:
    def _products(self):
        return [{
            "id": "P1",
            "name": "iPhone 18 Pro",
            "category_id": "phone",
            "model_family": "iPhone 18 Pro",
            "status": "Active",
            "warranty": {"months": 12, "type": "ChinhHang"},
            "variants": [
                {"variant_sku": "V1", "price": 30000000, "stock_qty": 45}
            ],
        }]

    def _build_items(self):
        return [BuildItem(category="phone", product_id="P1")]

    @pytest.mark.asyncio
    async def test_header_contains_snapshot_version(self):
        product = self._products()[0]
        text = await render_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
            qty=1,
            snapshot_version=7,
            pricing_lookup=_stub_pricing_lookup(_StubPricingResult(product_id="P1")),
        )
        assert "snapshot v7" in text

    @pytest.mark.asyncio
    async def test_active_product_with_pricing_emits_all_sections(self):
        product = self._products()[0]
        pricing_result = _StubPricingResult(
            product_id="P1",
            qty=1,
            list_price=30000000,
            discount_percent=0.0,
            unit_price_after_discount=30000000,
            total_price=30000000,
        )
        text = await render_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
            qty=1,
            snapshot_version=1,
            pricing_lookup=_stub_pricing_lookup(pricing_result),
        )
        assert "BẢO HÀNH" in text
        assert "12 tháng" in text
        assert "TỒN KHO" in text
        assert "GIÁ & CHIẾT KHẤU" in text
        assert "30.000.000đ" in text

    @pytest.mark.asyncio
    async def test_discontinued_emits_blocker_and_skips_pricing(self):
        product = {
            "id": "P1",
            "name": "Old Phone",
            "category_id": "phone",
            "model_family": "X",
            "status": "Discontinued",
            "warranty": {"months": 12, "type": "ChinhHang"},
            "variants": [{"variant_sku": "V1", "price": 100, "stock_qty": 0}],
        }
        pricing_result = _StubPricingResult(product_id="P1", list_price=100, discontinued=True)
        text = await render_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
            qty=1,
            snapshot_version=1,
            pricing_lookup=_stub_pricing_lookup(pricing_result),
        )
        assert "ngừng kinh doanh" in text
        # Discontinued suppresses price line
        assert "Bậc chiết khấu" not in text
        # Discontinued suppresses stock line
        assert "TỒN KHO" not in text


# collect_compatibility_facts: BR-05 ------------------------------------------

class TestCompatibilityFacts:
    def test_discontinued_emits_blocker_fact(self):
        product = {"id": "P1", "name": "Old Phone", "status": "Discontinued"}
        facts = collect_compatibility_facts(
            build_items=[BuildItem(category="phone", product_id="P1")],
            products=[product],
        )
        assert any("ngừng kinh doanh" in f.text for f in facts)

    def test_active_emits_no_blocker(self):
        product = {"id": "P1", "name": "Phone", "status": "Active"}
        facts = collect_compatibility_facts(
            build_items=[BuildItem(category="phone", product_id="P1")],
            products=[product],
        )
        assert not any("ngừng kinh doanh" in f.text for f in facts)

    def test_accessory_fits_emits_facts(self):
        accessory = {
            "id": "A1", "name": "Ốp", "category_id": "accessory",
            "accessory_fits": ["iPhone 18 Pro"],
        }
        device = {
            "id": "D1", "name": "iPhone 18 Pro", "category_id": "phone",
            "model_family": "iPhone 18 Pro",
        }
        facts = collect_compatibility_facts(
            build_items=[
                BuildItem(category="accessory", product_id="A1"),
                BuildItem(category="phone", product_id="D1"),
            ],
            products=[accessory, device],
        )
        assert any("tương thích" in f.text.lower() for f in facts)

    def test_accessory_mismatch_emits_error(self):
        accessory = {
            "id": "A1", "name": "Ốp iPhone 18 Pro", "category_id": "accessory",
            "accessory_fits": ["iPhone 18 Pro"],
        }
        device = {
            "id": "D1", "name": "iPhone 18", "category_id": "phone",
            "model_family": "iPhone 18",
        }
        facts = collect_compatibility_facts(
            build_items=[
                BuildItem(category="accessory", product_id="A1"),
                BuildItem(category="phone", product_id="D1"),
            ],
            products=[accessory, device],
        )
        assert any("Không tương thích" in f.text for f in facts)


# collect_warranty_facts -------------------------------------------------------

class TestWarrantyFacts:
    def test_chinh_hang_appears(self):
        product = {
            "id": "P1", "name": "Phone",
            "warranty": {"months": 12, "type": "ChinhHang"},
        }
        facts = collect_warranty_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
        )
        assert any("chính hãng" in f.text for f in facts)
        assert any("12 tháng" in f.text for f in facts)

    def test_nhap_khau_appears(self):
        product = {
            "id": "P1", "name": "Phone",
            "warranty": {"months": 6, "type": "NhapKhau"},
        }
        facts = collect_warranty_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
        )
        assert any("nhập khẩu" in f.text for f in facts)
        assert any("6 tháng" in f.text for f in facts)

    def test_discontinued_skipped(self):
        product = {
            "id": "P1", "name": "Old",
            "status": "Discontinued",
            "warranty": {"months": 12, "type": "ChinhHang"},
        }
        facts = collect_warranty_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
        )
        assert facts == []


# collect_stock_facts ----------------------------------------------------------

class TestStockFacts:
    def test_quantity_exceeds_stock_emits_error(self):
        product = {
            "id": "P1", "name": "Phone",
            "variants": [{"variant_sku": "V1", "price": 100, "stock_qty": 5}],
        }
        facts = collect_stock_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
            qty=30,
        )
        assert any("Không đủ tồn kho" in f.text for f in facts)

    def test_discontinued_skipped(self):
        product = {
            "id": "P1", "name": "Old",
            "status": "Discontinued",
            "variants": [{"variant_sku": "V1", "price": 100, "stock_qty": 5}],
        }
        facts = collect_stock_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
            qty=30,
        )
        assert facts == []


# Pricing facet: discount tier -------------------------------------------------

class TestPricingFacet:
    @pytest.mark.asyncio
    async def test_discount_tier_appears(self):
        product = {
            "id": "P1", "name": "Phone",
            "variants": [{"variant_sku": "V1", "price": 100, "stock_qty": 45}],
        }
        pricing_result = _StubPricingResult(
            product_id="P1",
            qty=30,
            list_price=100,
            discount_percent=9.0,
            unit_price_after_discount=91.0,
            total_price=2730.0,
            discount_policy_id="POL1",
            discount_policy_title="Sỉ theo bậc",
            discount_policy_version_no=2,
            tier_min_qty=20,
            tier_max_qty=49,
        )
        text = await render_facts(
            products=[product],
            build_items=[BuildItem(category="phone", product_id="P1")],
            qty=30,
            snapshot_version=1,
            pricing_lookup=_stub_pricing_lookup(pricing_result),
        )
        # T5.10 — the F-block now renders the discount as a clean
        # Vietnamese phrase instead of leaking the policy title /
        # version / bracket. The validator already reads the
        # structured PricingResult, so this prose-only rewrite is
        # safe (see commit-message note).
        assert "Chiết khấu 9%" in text
        assert "từ 20 đến 49 chiếc" in text
        # The previous leakage markers MUST NOT appear.
        assert "Bậc chiết khấu áp dụng" not in text
        assert "[20–49]" not in text
        assert "Sỉ theo bậc" not in text
        assert "v2," not in text and "v2." not in text
