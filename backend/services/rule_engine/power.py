"""T2.1 — Power budget (pure functions).

Sums component TDPs, applies the safety headroom, and emits an Issue
if the selected PSU is too small.

The 80W base accounts for motherboard, fans, NVMe SSDs, RAM, and typical
losses. The 1.30 headroom covers transient peaks (GPU boost, CPU PL2).
These constants match the historical PC Builder behaviour, kept here so
the test of the previous behaviour remains valid.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

from schemas import CompatibilityIssue

# Historical constants — DO NOT change without revisiting test_api.py.
BASE_SYSTEM_WATTAGE = 80
PSU_HEADROOM = 1.30

_TDP_KEYS = ("tdp_watts", "tdp", "wattage", "tdp_w")


def _tdp_of(product: Dict[str, Any]) -> int:
    tags = product.get("compatibility_tags") or {}
    specs = product.get("specifications") or {}
    raw: Any = None
    for src in (tags, specs):
        for k in _TDP_KEYS:
            if k in src and src[k] is not None:
                raw = src[k]
                break
        if raw is not None:
            break
    if raw is None:
        return 0
    s = str(raw).replace("W", "").strip()
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def _wattage_of(product: Dict[str, Any]) -> int:
    tags = product.get("compatibility_tags") or {}
    specs = product.get("specifications") or {}
    raw = tags.get("wattage") or specs.get("wattage") or 0
    s = str(raw).replace("W", "").strip()
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def total_wattage(items: Iterable[Dict[str, Any]]) -> int:
    """Sum of base 80W + every component's TDP."""
    total = BASE_SYSTEM_WATTAGE
    for item in items:
        if item:
            total += _tdp_of(item)
    return total


def recommended_psu(total: int, headroom: float = PSU_HEADROOM) -> int:
    """PSU recommendation = total * 1.30 (or another headroom factor)."""
    if total <= 0:
        return 0
    return int(total * headroom)


def check_psu_capacity(
    psu: Optional[Dict[str, Any]],
    total: int,
    recommended: int,
) -> Optional[CompatibilityIssue]:
    """Compare selected PSU wattage to the calculated budget.

    - PSU < total        → error (Critical Power Shortage)
    - total ≤ PSU < rec  → warning (Tight Power Headroom)
    - PSU ≥ recommended  → info (Excellent Power Headroom)
    """
    if not psu:
        return None
    psu_w = _wattage_of(psu)
    if psu_w <= 0:
        return None
    psu_name = str(psu.get("name") or psu.get("id") or "?")
    if psu_w < total:
        return CompatibilityIssue(
            level="error",
            component_a=psu_name,
            component_b="System Total",
            message=(
                f"Critical Power Shortage: PSU is {psu_w}W while estimated "
                f"system load is {total}W."
            ),
        )
    if psu_w < recommended:
        return CompatibilityIssue(
            level="warning",
            component_a=psu_name,
            component_b="System Total",
            message=(
                f"Tight Power Headroom: PSU is {psu_w}W; we recommend at "
                f"least {recommended}W for peak transients."
            ),
        )
    return CompatibilityIssue(
        level="info",
        component_a=psu_name,
        component_b="System Total",
        message=(
            f"Excellent Power Headroom: {psu_w}W is sufficient for the "
            f"{total}W estimated load."
        ),
    )
