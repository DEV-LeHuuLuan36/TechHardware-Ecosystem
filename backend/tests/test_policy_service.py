"""T1.3 Policy Service unit tests.

Tests pure functions (no MongoDB required):
  - _select_tier(tiers, qty) — tier boundary logic
  - _tiers_valid(tiers)       — tier overlap validation (BR-04)
  - _scope_matches(...)        — scope priority (product > category > global)
  - _dt_overlaps(...)          — datetime interval overlap
"""
from __future__ import annotations

import sys
from datetime import datetime
from typing import Any, Dict

import pytest

backend_dir = __file__.rsplit("/", 2)[0] if "/" in __file__ else r"..\.."
sys.path.insert(0, backend_dir)

from services.rule_engine.pricing import (
    select_tier as _select_tier,
    tiers_valid as _tiers_valid,
    scope_matches as _scope_matches,
    dt_overlaps as _dt_overlaps,
)


def _t(min_qty: int, max_qty: int | None, percent: float) -> Dict[str, Any]:
    return {"min_qty": min_qty, "max_qty": max_qty, "percent": percent}


# ---------------------------------------------------------------------------
# _select_tier tests — BR-04 tier boundary
# ---------------------------------------------------------------------------

class TestSelectTier:
    def test_qty_in_lowest_tier(self):
        """qty=3 falls in tier [1-4] → 5%"""
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert _select_tier(tiers, 3)["percent"] == 5.0

    def test_qty_in_tier1(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert _select_tier(tiers, 4)["percent"] == 5.0

    def test_qty_in_tier2(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert _select_tier(tiers, 5)["percent"] == 10.0

    def test_qty_in_tier2_mid(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert _select_tier(tiers, 7)["percent"] == 10.0

    def test_qty_in_tier3_unbounded(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        assert _select_tier(tiers, 100)["percent"] == 15.0

    def test_qty_below_lowest_tier(self):
        """qty=3 is below lowest tier [5] → no discount"""
        tiers = [_t(5, 9, 10.0), _t(10, None, 15.0)]
        assert _select_tier(tiers, 3) is None

    def test_qty_zero_invalid(self):
        tiers = [_t(1, 4, 5.0)]
        assert _select_tier(tiers, 0) is None

    def test_qty_negative_invalid(self):
        tiers = [_t(1, 4, 5.0)]
        assert _select_tier(tiers, -1) is None

    def test_single_tier_unbounded(self):
        tiers = [_t(1, None, 20.0)]
        assert _select_tier(tiers, 999)["percent"] == 20.0

    def test_single_tier_exact_max(self):
        tiers = [_t(1, 4, 5.0)]
        assert _select_tier(tiers, 4)["percent"] == 5.0

    def test_empty_tiers(self):
        assert _select_tier([], 5) is None

    def test_gap_between_tiers_qty_in_gap(self):
        """Tier [1-4] and [7-9] have a gap. qty=5 falls in the gap → no discount"""
        tiers = [_t(1, 4, 5.0), _t(7, 9, 10.0)]
        assert _select_tier(tiers, 5) is None


# ---------------------------------------------------------------------------
# _tiers_valid tests — BR-04 validation
# ---------------------------------------------------------------------------

class TestTiersValid:
    def test_valid_non_overlapping(self):
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0), _t(10, None, 15.0)]
        valid, err = _tiers_valid(tiers)
        assert valid is True
        assert err == ""

    def test_overlapping_tiers_rejected(self):
        """[1-5] and [4-9] overlap at 4-5 → rejected"""
        tiers = [_t(1, 5, 5.0), _t(4, 9, 10.0)]
        valid, err = _tiers_valid(tiers)
        assert valid is False
        assert "overlap" in err.lower()

    def test_adjacent_tiers_ok(self):
        """[1-4] and [5-9] are adjacent (end+1 = start) → no overlap → OK"""
        tiers = [_t(1, 4, 5.0), _t(5, 9, 10.0)]
        valid, err = _tiers_valid(tiers)
        assert valid is True

    def test_min_qty_zero_invalid(self):
        tiers = [{"min_qty": 0, "max_qty": 4, "percent": 5.0}]
        valid, err = _tiers_valid(tiers)
        assert valid is False
        assert "min_qty" in err

    def test_percent_negative_invalid(self):
        tiers = [{"min_qty": 1, "max_qty": 4, "percent": -5.0}]
        valid, err = _tiers_valid(tiers)
        assert valid is False
        assert "percent" in err

    def test_percent_over_100_invalid(self):
        tiers = [{"min_qty": 1, "max_qty": 4, "percent": 150.0}]
        valid, err = _tiers_valid(tiers)
        assert valid is False
        assert "percent" in err

    def test_max_qty_less_than_min_qty_invalid(self):
        tiers = [{"min_qty": 5, "max_qty": 3, "percent": 10.0}]
        valid, err = _tiers_valid(tiers)
        assert valid is False
        assert "max_qty" in err

    def test_empty_tiers_invalid(self):
        valid, err = _tiers_valid([])
        assert valid is False

    def test_unsorted_tiers_still_valid(self):
        """Unsorted input order is fine as long as there is no actual overlap"""
        tiers = [_t(10, None, 15.0), _t(1, 4, 5.0), _t(5, 9, 10.0)]
        valid, err = _tiers_valid(tiers)
        assert valid is True


# ---------------------------------------------------------------------------
# _scope_matches tests — priority: product_ids > category_ids > global
# ---------------------------------------------------------------------------

class TestScopeMatches:
    def test_product_ids_match(self):
        p = {"product_ids": ["P1", "P2"], "category_ids": ["C1"]}
        assert _scope_matches(p, "P1", "C1") == 3

    def test_product_not_in_list_falls_to_category(self):
        """product_id not in product_ids list, but category_id is in category_ids → score 2"""
        p = {"product_ids": ["P1", "P2"], "category_ids": ["C1"]}
        assert _scope_matches(p, "P999", "C1") == 2

    def test_category_ids_match(self):
        p = {"product_ids": [], "category_ids": ["C1", "C2"]}
        assert _scope_matches(p, "P999", "C1") == 2

    def test_global_empty_scope(self):
        p = {"product_ids": [], "category_ids": []}
        assert _scope_matches(p, "P1", "C1") == 1

    def test_no_product_match_no_category_match(self):
        """product not in list, category not in list → score 0 (no match)"""
        p = {"product_ids": ["P1"], "category_ids": ["C1"]}
        assert _scope_matches(p, "P999", "C999") == 0


# ---------------------------------------------------------------------------
# _dt_overlaps tests
# ---------------------------------------------------------------------------

class TestDtOverlaps:
    def test_overlapping_ranges(self):
        assert _dt_overlaps(
            datetime(2025,1,1), datetime(2025,6,30),
            datetime(2025,3,1), datetime(2025,9,1)) is True

    def test_no_overlap_before(self):
        assert _dt_overlaps(
            datetime(2025,1,1), datetime(2025,6,30),
            datetime(2025,7,1), datetime(2025,12,31)) is False

    def test_no_overlap_after(self):
        assert _dt_overlaps(
            datetime(2025,7,1), datetime(2025,12,31),
            datetime(2025,1,1), datetime(2025,6,30)) is False

    def test_adjacent_no_overlap(self):
        """Boundary touch (end = start) is NOT an overlap"""
        assert _dt_overlaps(
            datetime(2025,1,1), datetime(2025,6,30),
            datetime(2025,7,1), datetime(2025,12,31)) is False

    def test_none_start_returns_false(self):
        assert _dt_overlaps(None, datetime(2025,6,30),
                           datetime(2025,1,1), datetime(2025,12,31)) is False

    def test_none_end_is_unbounded(self):
        """None end = unbounded → always overlaps with any bounded range"""
        assert _dt_overlaps(
            datetime(2025,1,1), None,
            datetime(2025,6,1), datetime(2025,12,31)) is True

    def test_full_containment(self):
        assert _dt_overlaps(
            datetime(2025,1,1), datetime(2025,12,31),
            datetime(2025,6,1), datetime(2025,8,31)) is True
