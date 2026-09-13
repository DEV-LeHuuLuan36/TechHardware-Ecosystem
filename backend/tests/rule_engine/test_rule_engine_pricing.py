"""T2.1 — Unit tests for ``services.rule_engine.pricing``.

Two halves:

  - Pure-function tests for the four promoted helpers (select_tier,
    tiers_valid, scope_matches, dt_overlaps). These used to be private
    inside ``services.policy_service``; T2.1 moved them to the kernel as
    public names.

  - ``PricingResult`` dataclass + ``compute_pricing`` async facade tests.
    BR-05: Discontinued products keep list_price, get discount_percent=0,
    total_price=None, discontinued=True.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import pytest

from services.rule_engine.pricing import (
    PricingResult,
    dt_overlaps,
    scope_matches,
    select_tier,
    tiers_valid,
)


def _t(min_qty: int, max_qty, percent: float) -> dict:
    return {"min_qty": min_qty, "max_qty": max_qty, "percent": percent}


# ---------------------------------------------------------------------------
# select_tier — exhaustive
# ---------------------------------------------------------------------------

class TestSelectTier:
    def test_qty_in_lowest_tier(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert select_tier(tiers, 3)["percent"] == 5.0

    def test_qty_in_middle_tier(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert select_tier(tiers, 7)["percent"] == 10.0

    def test_qty_in_unbounded_top_tier(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert select_tier(tiers, 100)["percent"] == 15.0

    def test_qty_below_lowest_tier(self):
        tiers = [_t(5, 9, 10.0), _t(10, None, 15.0)]
        assert select_tier(tiers, 3) is None

    def test_qty_zero_returns_none(self):
        assert select_tier([_t(1, 4, 5.0)], 0) is None

    def test_qty_negative_returns_none(self):
        assert select_tier([_t(1, 4, 5.0)], -1) is None

    def test_gap_between_tiers_returns_none(self):
        tiers = [_t(1, 4, 5.0), _t(7, 9, 10.0)]
        assert select_tier(tiers, 5) is None

    def test_empty_tiers_returns_none(self):
        assert select_tier([], 5) is None

    def test_single_unbounded_tier(self):
        tiers = [_t(1, None, 20.0)]
        assert select_tier(tiers, 999)["percent"] == 20.0


# ---------------------------------------------------------------------------
# tiers_valid — BR-04
# ---------------------------------------------------------------------------

class TestTiersValid:
    def test_valid_set(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        valid, err = tiers_valid(tiers)
        assert valid and err == ""

    def test_overlap_rejected(self):
        valid, err = tiers_valid([_t(1, 5, 5.0), _t(4, 9, 10.0)])
        assert not valid
        assert "overlap" in err.lower()

    def test_adjacent_ok(self):
        valid, err = tiers_valid([_t(1, 4, 5.0), _t(5, 9, 10.0)])
        assert valid

    def test_zero_min_qty_rejected(self):
        valid, err = tiers_valid([{"min_qty": 0, "max_qty": 4, "percent": 5.0}])
        assert not valid
        assert "min_qty" in err

    def test_percent_negative_rejected(self):
        valid, err = tiers_valid([_t(1, 4, -1.0)])
        assert not valid
        assert "percent" in err

    def test_percent_over_100_rejected(self):
        valid, err = tiers_valid([_t(1, 4, 150.0)])
        assert not valid
        assert "percent" in err

    def test_max_lt_min_rejected(self):
        valid, err = tiers_valid([_t(5, 3, 10.0)])
        assert not valid and "max_qty" in err

    def test_empty_rejected(self):
        valid, err = tiers_valid([])
        assert not valid

    def test_unsorted_input_still_valid(self):
        valid, _ = tiers_valid([_t(10, None, 15.0), _t(1, 4, 5.0), _t(5, 9, 10.0)])
        assert valid


# ---------------------------------------------------------------------------
# scope_matches — priority product > category > global
# ---------------------------------------------------------------------------

class TestScopeMatches:
    def test_product_match(self):
        p = {"product_ids": ["P1", "P2"], "category_ids": ["C1"]}
        assert scope_matches(p, "P1", "C1") == 3

    def test_category_fallback_when_product_not_listed(self):
        p = {"product_ids": ["P1"], "category_ids": ["C1"]}
        assert scope_matches(p, "P999", "C1") == 2

    def test_category_match_only(self):
        p = {"product_ids": [], "category_ids": ["C1"]}
        assert scope_matches(p, "P999", "C1") == 2

    def test_global(self):
        p = {"product_ids": [], "category_ids": []}
        assert scope_matches(p, "P1", "C1") == 1

    def test_no_match(self):
        p = {"product_ids": ["P1"], "category_ids": ["C1"]}
        assert scope_matches(p, "P999", "C999") == 0


# ---------------------------------------------------------------------------
# dt_overlaps
# ---------------------------------------------------------------------------

class TestDtOverlaps:
    def test_overlap(self):
        assert dt_overlaps(
            datetime(2025, 1, 1), datetime(2025, 6, 30),
            datetime(2025, 3, 1), datetime(2025, 9, 1),
        ) is True

    def test_no_overlap_before(self):
        assert dt_overlaps(
            datetime(2025, 1, 1), datetime(2025, 6, 30),
            datetime(2025, 7, 1), datetime(2025, 12, 31),
        ) is False

    def test_no_overlap_after(self):
        assert dt_overlaps(
            datetime(2025, 7, 1), datetime(2025, 12, 31),
            datetime(2025, 1, 1), datetime(2025, 6, 30),
        ) is False

    def test_adjacent_does_not_overlap(self):
        """End-of-A strictly before start-of-B is NOT overlap."""
        assert dt_overlaps(
            datetime(2025, 1, 1), datetime(2025, 6, 29),
            datetime(2025, 6, 30), datetime(2025, 12, 31),
        ) is False

    def test_none_start_returns_false(self):
        assert dt_overlaps(
            None, datetime(2025, 6, 30),
            datetime(2025, 1, 1), datetime(2025, 12, 31),
        ) is False

    def test_none_end_is_unbounded(self):
        assert dt_overlaps(
            datetime(2025, 1, 1), None,
            datetime(2025, 6, 1), datetime(2025, 12, 31),
        ) is True

    def test_full_containment(self):
        assert dt_overlaps(
            datetime(2025, 1, 1), datetime(2025, 12, 31),
            datetime(2025, 6, 1), datetime(2025, 8, 31),
        ) is True


# ---------------------------------------------------------------------------
# PricingResult dataclass
# ---------------------------------------------------------------------------

class TestPricingResultDataclass:
    def test_discontinued_sets_can_emit_price_line_false(self):
        r = PricingResult(
            product_id="x", qty=1, list_price=100.0, discontinued=True
        )
        assert r.can_emit_price_line is False
        assert r.has_discount is False
        assert r.total_price is None

    def test_active_with_discount_can_emit(self):
        r = PricingResult(
            product_id="x", qty=5, list_price=100.0,
            discount_percent=7.0, unit_price_after_discount=93.0,
            total_price=465.0, tier_min_qty=5, tier_max_qty=9,
        )
        assert r.can_emit_price_line is True
        assert r.has_discount is True

    def test_active_no_discount(self):
        r = PricingResult(
            product_id="x", qty=1, list_price=100.0,
            unit_price_after_discount=100.0, total_price=100.0,
        )
        assert r.can_emit_price_line is True
        assert r.has_discount is False


# ---------------------------------------------------------------------------
# compute_pricing — BR-05 Discontinued path (mocked Mongo layer)
# ---------------------------------------------------------------------------

class TestComputePricingDiscontinued:
    @pytest.mark.asyncio
    async def test_discontinued_keeps_list_price(self):
        """compute_pricing MUST NOT touch the database for Discontinued
        products, and must preserve list_price."""
        from unittest.mock import patch
        from services.rule_engine import pricing as re_pricing

        product = {
            "id": "P1", "name": "Old HDD", "price": 89.99,
            "status": "Discontinued",
        }

        # If compute_pricing tried to call price_list_repo or
        # discount_policy_repo, our patch would assert it's not called.
        with patch.object(re_pricing, "compute_pricing", wraps=re_pricing.compute_pricing):
            # We patch the repo imports inside compute_pricing by patching
            # repositories.policies which is lazy-imported inside the function.
            from repositories import policies
            with patch.object(policies, "price_list_repo") as plr, \
                 patch.object(policies, "discount_policy_repo") as dpr:
                result = await re_pricing.compute_pricing(
                    product=product, qty=5, category_id="hdd",
                )
                plr.get_active.assert_not_called()
                dpr.get_active.assert_not_called()

        assert result.discontinued is True
        assert result.list_price == 89.99
        assert result.discount_percent == 0.0
        assert result.total_price is None
        assert result.unit_price_after_discount is None
        # No discount policy was consulted.
        assert result.discount_policy_id is None
        assert result.discount_policy_version_no is None

    @pytest.mark.asyncio
    async def test_qty_below_one_raises(self):
        from services.rule_engine import pricing as re_pricing
        with pytest.raises(ValueError):
            await re_pricing.compute_pricing(
                product={"id": "P1", "price": 100}, qty=0
            )

    @pytest.mark.asyncio
    async def test_no_product_raises(self):
        from services.rule_engine import pricing as re_pricing
        with pytest.raises(ValueError):
            await re_pricing.compute_pricing(product=None, qty=1)

    @pytest.mark.asyncio
    async def test_no_product_id_raises(self):
        from services.rule_engine import pricing as re_pricing
        with pytest.raises(ValueError):
            await re_pricing.compute_pricing(product={"price": 100}, qty=1)


class TestComputePricingActiveNoPolicy:
    @pytest.mark.asyncio
    async def test_active_product_no_discount_policy_returns_full_price(self):
        from unittest.mock import patch
        from repositories import policies
        from services.rule_engine import pricing as re_pricing

        async def _empty(*args, **kwargs):
            return None

        async def _none_list(*args, **kwargs):
            return []

        with patch.object(policies, "price_list_repo") as plr, \
             patch.object(policies, "discount_policy_repo") as dpr:
            plr.get_active.side_effect = _empty
            dpr.get_active.side_effect = _none_list

            result = await re_pricing.compute_pricing(
                product={"id": "P1", "price": 100.0},
                qty=3,
            )

        assert result.discontinued is False
        assert result.list_price == 100.0
        assert result.discount_percent == 0.0
        assert result.total_price == 300.0
        assert result.unit_price_after_discount == 100.0
        assert result.discount_policy_id is None
