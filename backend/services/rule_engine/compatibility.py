"""T2.1 — Compatibility checks (pure functions).

Extracted from services.compatibility.CompatibilityService so they can be
unit-tested without HTTP, MongoDB, or AI dependencies. Public-facing
checks return an Issue | None — None means OK.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from schemas import CompatibilityIssue

# Issue levels follow the existing API contract:
#   "error"   — incompatibility, the build must NOT proceed
#   "warning" — physical clearance / tight power, proceed with care
#   "info"    — neutral confirmation
# T2.1 added "blocker" — BR-05 forbids recommending a Discontinued product;
#   unlike "warning", a blocker removes the product from recommendations
#   and the F-block does not emit a price line for it.
BLOCKER = "blocker"


# ---------------------------------------------------------------------------
# Field helpers (product dicts in this project store the values in two
# places: ``compatibility_tags`` (preferred, normalised) and ``specifications``
# (free-form). We read both for resilience.)
# ---------------------------------------------------------------------------

def _socket_of(product: Optional[Dict[str, Any]]) -> str:
    if not product:
        return ""
    tags = product.get("compatibility_tags") or {}
    specs = product.get("specifications") or {}
    raw = tags.get("socket") or specs.get("socket") or ""
    return str(raw).strip().upper()


def _memory_of(product: Optional[Dict[str, Any]]) -> str:
    if not product:
        return ""
    tags = product.get("compatibility_tags") or {}
    specs = product.get("specifications") or {}
    raw = (
        tags.get("memory")
        or tags.get("memory_type")
        or specs.get("memory")
        or specs.get("memory_type")
        or specs.get("memory_support")
        or ""
    )
    return str(raw).strip().upper()


def _form_factor_of(product: Optional[Dict[str, Any]]) -> str:
    if not product:
        return ""
    tags = product.get("compatibility_tags") or {}
    specs = product.get("specifications") or {}
    raw = tags.get("form_factor") or specs.get("form_factor") or ""
    return str(raw).strip().upper()


def _name_of(product: Optional[Dict[str, Any]]) -> str:
    if not product:
        return ""
    return str(product.get("name") or product.get("id") or "?")


# ---------------------------------------------------------------------------
# Public checks
# ---------------------------------------------------------------------------

def check_socket(
    cpu: Optional[Dict[str, Any]], mb: Optional[Dict[str, Any]]
) -> Optional[CompatibilityIssue]:
    """CPU vs Motherboard socket match. None == OK.

    Returns an Issue(level="error") on mismatch, Issue(level="info") on match
    (so the consumer sees a confirmation in the build report).
    """
    if not cpu or not mb:
        return None
    cs, ms = _socket_of(cpu), _socket_of(mb)
    if not cs or not ms:
        # If either side has no socket info, we cannot conclude incompatibility.
        return None
    if cs != ms:
        return CompatibilityIssue(
            level="error",
            component_a=_name_of(cpu),
            component_b=_name_of(mb),
            message=f"Incompatible Sockets: CPU uses {cs}; motherboard supports {ms}.",
        )
    return CompatibilityIssue(
        level="info",
        component_a=_name_of(cpu),
        component_b=_name_of(mb),
        message=f"Socket Match: both components use {cs}.",
    )


def check_ram_type(
    mb: Optional[Dict[str, Any]], ram: Optional[Dict[str, Any]]
) -> Optional[CompatibilityIssue]:
    """Motherboard memory standard vs RAM memory standard."""
    if not mb or not ram:
        return None
    mm, rm = _memory_of(mb), _memory_of(ram)
    if not mm or not rm:
        return None
    # Some specs say "DDR5-5600, DDR4-3200" — we only flag if there's a
    # *primary* mismatch where one side is exclusively the other standard.
    if mm == rm:
        return None
    # Tolerate mb spec that lists both DDR4 and DDR5 (rare boards).
    if rm in mm:
        return None
    return CompatibilityIssue(
        level="error",
        component_a=_name_of(mb),
        component_b=_name_of(ram),
        message=f"Memory Standard Mismatch: motherboard requires {mm}, but RAM is {rm}.",
    )


def check_form_factor(
    case: Optional[Dict[str, Any]], mb: Optional[Dict[str, Any]]
) -> Optional[CompatibilityIssue]:
    """Motherboard form factor vs case supported list. Warning only."""
    if not case or not mb:
        return None
    mf = _form_factor_of(mb)
    case_tags = (case.get("compatibility_tags") or {})
    case_specs = (case.get("specifications") or {})
    supported = (
        case_tags.get("supported_motherboards")
        or case_specs.get("supported_motherboards")
        or case_specs.get("form_factor_support")
        or ""
    )
    supported = str(supported).upper()
    if not mf or not supported:
        return None
    if mf in supported:
        return None
    return CompatibilityIssue(
        level="warning",
        component_a=_name_of(mb),
        component_b=_name_of(case),
        message=(
            f"Check Physical Clearance: motherboard is {mf}; case supports "
            f"{supported}. Please verify case specs."
        ),
    )


def check_discontinued(
    product: Optional[Dict[str, Any]],
) -> Optional[CompatibilityIssue]:
    """BR-05: a Discontinued product MUST NOT be suggested for new builds.

    Returns a ``level='blocker'`` Issue. The build is reported incompatible
    (downstream consumers can still price the historical record but MUST
    not let the customer add this to a new order).
    """
    if not product:
        return None
    status = product.get("status")
    if status == "Discontinued":
        name = _name_of(product)
        return CompatibilityIssue(
            level=BLOCKER,
            component_a=name,
            component_b="—",
            message=(
                f"BR-05: sản phẩm {name} đã ngừng kinh doanh, "
                f"không đề xuất cho đơn mới."
            ),
        )
    return None
