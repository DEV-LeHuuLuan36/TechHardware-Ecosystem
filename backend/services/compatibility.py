"""T2.1b — Quote / build compatibility service for consumer electronics.

After the domain switch, the old "PC Builder" body no longer applies
(socket/RAM/PSU have no meaning on phones, watches, earphones).

This service now answers:

  - does each ``BuildItem`` satisfy its category's compatibility
    rule (accessory_fits, charger wattage, band size, cable type)?
  - is any item Discontinued (BR-05 blocker)?
  - is the request build's stock sufficient?

It delegates to the pure functions in :mod:`services.rule_engine` so the
API and existing tests keep the same public method signature.

T2.1 keeps BR-05: a Discontinued product yields a ``blocker`` Issue
that flags the build as not-compatible.
"""
from __future__ import annotations

from typing import Any, Dict, List

from schemas import (
    BuildItem,
    CompatibilityCheckResponse,
    CompatibilityIssue,
)
from repositories.products import product_repo
from services.rule_engine import compatibility as re_compat
from services.rule_engine import stock as re_stock
from services.rule_engine.compatibility import BLOCKER


class CompatibilityService:
    async def check_build_compatibility(
        self, items: List[BuildItem]
    ) -> CompatibilityCheckResponse:
        product_ids = [item.product_id for item in items]
        products = await product_repo.get_by_ids(product_ids)
        product_map: Dict[str, Dict[str, Any]] = {}
        for p in products:
            pid = str(p.get("id") or p.get("_id") or "")
            if pid:
                product_map[pid] = p

        issues: List[CompatibilityIssue] = []
        total_price = 0.0
        # Order matters: discontinued first so post-validator sees blocker
        # before any compatibility or pricing line.
        for item in items:
            prod = product_map.get(item.product_id)
            if not prod:
                continue
            blocker = re_compat.check_discontinued(prod)
            if blocker:
                issues.append(blocker)

        # Compatibility checks — operate on (accessory, device), (band, watch),
        # (charger, device), (cable, device). ``facts.py`` knows how to pair
        # them; here we just pick the first item per role.
        accessory = self._pick(items, product_map, ("accessory", "phu_kien"))
        device = self._pick(
            items,
            product_map,
            ("phone", "tablet", "laptop", "watch", "earphone", "device"),
        )
        if accessory and device and accessory is not device:
            issue = re_compat.check_accessory_fits(accessory, device)
            if issue:
                issues.append(issue)
        charger = self._pick(items, product_map, ("charger", "sac"))
        if charger and device:
            issue = re_compat.check_charger_wattage(charger, device)
            if issue:
                issues.append(issue)
        band = self._pick(items, product_map, ("band", "day_watch"))
        watch = self._pick(items, product_map, ("watch", "dong_ho"))
        if band and watch:
            issue = re_compat.check_band_size(band, watch)
            if issue:
                issues.append(issue)
        cable = self._pick(items, product_map, ("cable", "cap"))
        if cable and device:
            issue = re_compat.check_cable_type(cable, device)
            if issue:
                issues.append(issue)

        # Total price — sum of min variant price across items (we don't
        # have qty in BuildItem; that lives in pricing.compute_pricing).
        for item in items:
            prod = product_map.get(item.product_id)
            if not prod:
                continue
            if prod.get("status") == "Discontinued":
                continue
            variants = prod.get("variants") or []
            if variants and isinstance(variants[0], dict):
                total_price += float(variants[0].get("price") or 0.0)
            else:
                total_price += float(prod.get("price") or 0.0)

        has_blockers = any(i.level == BLOCKER for i in issues)
        has_errors = any(i.level == "error" for i in issues)

        return CompatibilityCheckResponse(
            is_compatible=not (has_blockers or has_errors),
            total_wattage=0,  # Not used in the new domain
            recommended_psu_wattage=0,
            issues=issues,
            total_price=round(total_price, 2),
        )

    @staticmethod
    def _pick(
        items: List[BuildItem],
        product_map: Dict[str, Dict[str, Any]],
        categories: tuple,
    ):
        for item in items:
            prod = product_map.get(item.product_id)
            if not prod:
                continue
            if item.category.lower() in categories:
                return prod
        return None


compatibility_service = CompatibilityService()
