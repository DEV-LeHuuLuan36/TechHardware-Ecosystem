"""T2.1 — PC Builder compatibility service.

Body delegates to the pure-rule functions in :mod:`services.rule_engine`.
This file keeps the historical public method signature so the API and
existing tests (``tests/test_api.py::test_compatibility_checker``) work
without changes.

T2.1 also adds BR-05: a Discontinued product yields a ``blocker`` Issue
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
from services.rule_engine import power as re_power
from services.rule_engine.compatibility import BLOCKER


class CompatibilityService:
    async def check_build_compatibility(
        self, items: List[BuildItem]
    ) -> CompatibilityCheckResponse:
        product_ids = [item.product_id for item in items]
        products = await product_repo.get_by_ids(product_ids)
        # product_map keyed by string id — same shape as before.
        product_map: Dict[str, Dict[str, Any]] = {}
        for p in products:
            pid = str(p.get("id") or p.get("_id") or "")
            if pid:
                product_map[pid] = p

        issues: List[CompatibilityIssue] = []
        cpu_item: Dict[str, Any] | None = None
        mb_item: Dict[str, Any] | None = None
        ram_items: List[Dict[str, Any]] = []
        psu_item: Dict[str, Any] | None = None
        case_item: Dict[str, Any] | None = None

        total_price = 0.0
        product_data_for_power: List[Dict[str, Any]] = []

        for item in items:
            prod = product_map.get(item.product_id)
            if not prod:
                continue
            total_price += float(prod.get("price", 0.0))
            product_data_for_power.append(prod)
            cat = item.category.lower()
            if cat in ("cpu", "processor"):
                cpu_item = prod
            elif cat in ("motherboard", "mainboard"):
                mb_item = prod
            elif cat in ("ram", "memory"):
                ram_items.append(prod)
            elif cat in ("psu", "power_supply"):
                psu_item = prod
            elif cat in ("case", "chassis"):
                case_item = prod

        # ----- BR-05 first: blockers before everything else.
        for item in items:
            prod = product_map.get(item.product_id)
            if not prod:
                continue
            blocker_issue = re_compat.check_discontinued(prod)
            if blocker_issue is not None:
                issues.append(blocker_issue)

        # ----- Socket
        if cpu_item and mb_item:
            sock_issue = re_compat.check_socket(cpu_item, mb_item)
            if sock_issue is not None:
                issues.append(sock_issue)

        # ----- RAM standard
        if mb_item:
            for ram in ram_items:
                ram_issue = re_compat.check_ram_type(mb_item, ram)
                if ram_issue is not None:
                    issues.append(ram_issue)

        # ----- Form factor
        if case_item and mb_item:
            ff_issue = re_compat.check_form_factor(case_item, mb_item)
            if ff_issue is not None:
                issues.append(ff_issue)

        # ----- Power budget
        total_wattage = re_power.total_wattage(product_data_for_power)
        recommended_psu_wattage = re_power.recommended_psu(total_wattage)
        if psu_item:
            psu_issue = re_power.check_psu_capacity(
                psu_item, total_wattage, recommended_psu_wattage
            )
            if psu_issue is not None:
                issues.append(psu_issue)

        # ----- T2.1: BR-05 blocker must mark the build as incompatible.
        # Old behaviour: has_errors = any(level == "error").
        # New behaviour: blockers also disqualify the build.
        has_blockers = any(i.level == BLOCKER for i in issues)
        has_errors = any(i.level == "error" for i in issues)

        return CompatibilityCheckResponse(
            is_compatible=not (has_blockers or has_errors),
            total_wattage=total_wattage,
            recommended_psu_wattage=recommended_psu_wattage,
            issues=issues,
            total_price=round(total_price, 2),
        )


compatibility_service = CompatibilityService()
