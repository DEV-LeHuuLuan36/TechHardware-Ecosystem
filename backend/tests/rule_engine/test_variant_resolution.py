"""T5.8-fix: variant resolution in compute_pricing + facts.py."""
from __future__ import annotations
import asyncio
import os
import sys
from unittest.mock import patch, AsyncMock

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest

from services.rule_engine import pricing as re_pricing
from services.rule_engine import facts as re_facts


def _iphone_18_pro():
    return {
        "id": "P_IP18P",
        "name": "iPhone 18 Pro",
        "sku": "SKU-IP18-PRO",
        "brand": "Apple",
        "category": "Phone",
        "status": "Active",
        "model_family": "iPhone 18 Pro",
        "warranty": {"chinh_hang_months": 12, "nhap_khau_months": 6},
        "variants": [
            {"variant_sku": "IP18P-256-XAM", "storage": "256GB", "color": "Xam",
             "price": 30_000_000.0, "stock_qty": 45},
            {"variant_sku": "IP18P-512-BAC", "storage": "512GB", "color": "Bac",
             "price": 35_000_000.0, "stock_qty": 18},
        ],
    }


async def _empty_repo(*args, **kwargs):
    return None


async def _empty_list(*args, **kwargs):
    return []


@pytest.fixture(autouse=True)
def _patch_repos():
    """Patch price_list_repo / discount_policy_repo for the whole module so
    the render_facts -> compute_pricing chain does not touch MongoDB."""
    from repositories import policies
    with patch.object(policies, "price_list_repo") as plr, \
         patch.object(policies, "discount_policy_repo") as dpr:
        plr.get_active = AsyncMock(side_effect=_empty_repo)
        dpr.get_active = AsyncMock(side_effect=_empty_list)
        yield


@pytest.mark.asyncio
async def test_case1_exact_variant_256gb_prices_30m():
    product = _iphone_18_pro()
    v256 = product["variants"][0]
    result = await re_pricing.compute_pricing(
        product=product, qty=30, selected_variant=v256
    )
    assert result.list_price == 30_000_000.0
    assert result.selected_variant is v256
    assert result.all_variants == []
    assert result.data_error is False
    out = await re_facts.render_facts(
        products=[product],
        build_items=[{"product_id": product["id"], "variant_sku": v256["variant_sku"]}],
        qty=30,
    )
    assert "30.000.000" in out
    assert "35.000.000" not in out
    assert "IP18P-256-XAM" in out
    assert "IP18P-512-BAC" not in out


@pytest.mark.asyncio
async def test_case1_exact_variant_512gb_prices_35m():
    product = _iphone_18_pro()
    v512 = product["variants"][1]
    result = await re_pricing.compute_pricing(
        product=product, qty=30, selected_variant=v512
    )
    assert result.list_price == 35_000_000.0
    assert result.selected_variant is v512
    assert result.all_variants == []
    out = await re_facts.render_facts(
        products=[product],
        build_items=[{"product_id": product["id"], "variant_sku": v512["variant_sku"]}],
        qty=30,
    )
    assert "35.000.000" in out
    assert "30.000.000" not in out
    assert "IP18P-512-BAC" in out
    assert "IP18P-256-XAM" not in out


@pytest.mark.asyncio
async def test_case2_multiple_variants_same_price_use_single_price():
    product = {
        "id": "P_X",
        "name": "Product X",
        "status": "Active",
        "variants": [
            {"variant_sku": "X-256-XAM", "storage": "256GB", "color": "Xam",
             "price": 30_000_000.0, "stock_qty": 10},
            {"variant_sku": "X-256-BAC", "storage": "256GB", "color": "Bac",
             "price": 30_000_000.0, "stock_qty": 12},
        ],
    }
    v256_xam = product["variants"][0]
    result = await re_pricing.compute_pricing(
        product=product, qty=1, selected_variant=v256_xam
    )
    assert result.list_price == 30_000_000.0
    assert result.selected_variant is v256_xam


@pytest.mark.asyncio
async def test_case3_no_narrowing_enumerates_all_variants():
    product = _iphone_18_pro()
    result = await re_pricing.compute_pricing(product=product, qty=30)
    assert result.selected_variant is None
    assert len(result.all_variants) == 2
    skus = {v["variant_sku"] for v in result.all_variants}
    assert skus == {"IP18P-256-XAM", "IP18P-512-BAC"}
    out = await re_facts.render_facts(
        products=[product],
        build_items=[{"product_id": product["id"]}],
        qty=30,
    )
    assert "30.000.000" in out
    assert "35.000.000" in out
    assert "IP18P-256-XAM" in out
    assert "IP18P-512-BAC" in out


@pytest.mark.asyncio
async def test_case4_no_match_variant_emits_clear_message():
    product = _iphone_18_pro()
    out = await re_facts.render_facts(
        products=[product],
        build_items=[{"product_id": product["id"], "variant_sku": "IP18P-1024-XANH"}],
        qty=1,
    )
    assert "30.000.000" not in out
    assert "35.000.000" not in out
    assert "Không tìm thấy biến thể" in out
    assert "IP18P-1024-XANH" in out
    assert "không thể định giá" in out


class TestCollectorVariantResolution:
    def _call(self, product, storage, colors):
        from services.context_assembly.collector import _resolve_variant_sku
        return _resolve_variant_sku(product, storage=storage, colors=colors)

    def test_storage_only_picks_single_match(self):
        product = _iphone_18_pro()
        sku = self._call(product, storage=["256GB"], colors=[])
        assert sku == "IP18P-256-XAM"

    def test_storage_only_picks_other_single_match(self):
        product = _iphone_18_pro()
        sku = self._call(product, storage=["512GB"], colors=[])
        assert sku == "IP18P-512-BAC"

    def test_storage_and_color_narrows_to_single(self):
        product = _iphone_18_pro()
        sku = self._call(product, storage=["256GB"], colors=["Xam"])
        assert sku == "IP18P-256-XAM"

    def test_no_constraints_returns_none(self):
        product = _iphone_18_pro()
        sku = self._call(product, storage=[], colors=[])
        assert sku is None

    def test_no_match_returns_none(self):
        product = _iphone_18_pro()
        sku = self._call(product, storage=["1TB"], colors=[])
        assert sku is None

    def test_storage_with_two_matching_variants_same_price_collapses_to_one(self):
        product = {
            "id": "P_Y",
            "variants": [
                {"variant_sku": "Y-256-XAM", "storage": "256GB", "color": "Xam",
                 "price": 30_000_000.0},
                {"variant_sku": "Y-256-BAC", "storage": "256GB", "color": "Bac",
                 "price": 30_000_000.0},
            ],
        }
        sku = self._call(product, storage=["256GB"], colors=[])
        assert sku == "Y-256-XAM"

    def test_storage_with_two_matching_variants_different_price_returns_none(self):
        product = {
            "id": "P_Z",
            "variants": [
                {"variant_sku": "Z-256-XAM", "storage": "256GB", "color": "Xam",
                 "price": 30_000_000.0},
                {"variant_sku": "Z-256-BAC", "storage": "256GB", "color": "Bac",
                 "price": 35_000_000.0},
            ],
        }
        sku = self._call(product, storage=["256GB"], colors=[])
        assert sku is None


class TestExtractorVariantTokens:
    def test_storage_token_captured(self):
        from services.context_assembly.extractor import extract
        ent = extract("30 chiếc iPhone 18 Pro 256GB")
        assert ent.storage == ["256GB"]

    def test_storage_token_512gb(self):
        from services.context_assembly.extractor import extract
        ent = extract("tôi muốn mua iPhone 18 Pro 512GB")
        assert ent.storage == ["512GB"]

    def test_storage_token_with_space(self):
        from services.context_assembly.extractor import extract
        ent = extract("macbook 1 TB")
        assert ent.storage == ["1TB"]

    def test_color_token_captured(self):
        from services.context_assembly.extractor import extract
        ent = extract("iPhone 18 Pro 256GB Xám")
        assert "xám" in ent.colors
        assert ent.storage == ["256GB"]

    def test_no_variant_tokens(self):
        from services.context_assembly.extractor import extract
        ent = extract("30 chiếc iPhone 18 Pro")
        assert ent.storage == []
        assert ent.colors == []