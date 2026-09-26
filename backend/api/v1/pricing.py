"""Pricing API — backward-compatibility read-only adapter.

.. deprecated::
    This module is a thin read-only adapter that exposes the new T1.3
    discount data through the legacy ``/api/v1/pricing/policies`` URL
    shape (``{code, discount_percentage, min_order_amount, ...}``).

    It exists **only** to keep the frozen ``frontend/sales-web``
    checkout flow working while that frontend is being phased out.
    Do NOT add new endpoints here — new pricing/discount work must
    go through ``api/v1/policies.py`` instead.

Mapping rules (legacy shape synthesized from new model):

* Read Approved ``discount_policies`` whose ``effective_from <= as_of``
  and ``effective_to`` either ``null`` or ``> as_of``.
* For each policy, fetch child ``discount_tiers`` rows.
* Pick the tier with the **lowest** ``min_qty`` as the canonical
  legacy discount.  This matches the sales-web UX which only ever
  rendered a single ``discount_percentage`` number per promo.
* ``discount_percentage`` = ``tier.percent`` (float).
* ``min_order_amount`` = ``0`` (the new model has no order-floor
  concept; legacy clients can still apply the discount to any order).
* ``code`` = ``None`` (promo codes are not represented in the new
  model — the discount is now product/category/tier scoped).
* ``is_active`` = ``True`` iff the policy is Approved AND inside its
  effective window.

This endpoint is GET-only. POST and DELETE remain 410 Gone.
"""
from datetime import datetime
from typing import Any, Dict, List

from bson import ObjectId
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse

from core.database import db_instance
from core.security import get_current_user
from repositories.base import BaseRepository

router = APIRouter(prefix="/pricing", tags=["pricing (deprecated)"])


_DEPRECATED_NOTICE = (
    "Read-only backward-compatibility adapter for the frozen sales-web "
    "checkout. New pricing/discount work belongs in /api/v1/policies."
)


def _to_legacy(policy: Dict[str, Any], lowest_tier: Dict[str, Any] | None) -> Dict[str, Any]:
    """Map a new DiscountPolicy + its lowest-min_qty tier into the legacy shape."""
    return {
        "_id": str(policy.get("_id")),
        "name": policy.get("title") or policy.get("name") or "",
        "code": policy.get("code"),  # new model has no code → None
        "discount_percentage": float(lowest_tier["percent"]) if lowest_tier else 0.0,
        "min_order_amount": 0,  # new model has no order-floor
        "min_qty": int(lowest_tier["min_qty"]) if lowest_tier else 1,
        "is_active": policy.get("status") == "Approved",
        "description": policy.get("description") or "",
        "scope": {
            "product_ids": policy.get("product_ids", []),
            "category_ids": policy.get("category_ids", []),
        },
        "status": policy.get("status"),
        "effective_from": policy.get("effective_from"),
        "effective_to": policy.get("effective_to"),
        "created_at": policy.get("created_at"),
        "_deprecated_notice": _DEPRECATED_NOTICE,
    }


def _to_object_id(value: str) -> ObjectId | None:
    try:
        return ObjectId(value)
    except Exception:
        return None


async def _collect_legacy() -> List[Dict[str, Any]]:
    """Pull Approved discount_policies + their tiers, return legacy-shaped rows."""
    policies_repo = BaseRepository("discount_policies")
    tiers_repo = BaseRepository("discount_tiers")

    # as_of = now; treat policies with effective_from <= now and
    # (effective_to is null OR effective_to > now) as "active".
    as_of = datetime.utcnow()
    cursor = policies_repo.collection.find({
        "status": "Approved",
        "effective_from": {"$lte": as_of},
        "$or": [
            {"effective_to": None},
            {"effective_to": {"$gt": as_of}},
        ],
    }).sort("created_at", -1)

    out: List[Dict[str, Any]] = []
    async for policy in cursor:
        tiers = await tiers_repo.collection.find(
            {"discount_policy_id": policy["_id"]}
        ).sort("min_qty", 1).to_list(100)
        lowest = tiers[0] if tiers else None
        out.append(_to_legacy(policy, lowest))
    return out


@router.get(
    "/policies",
    summary="[DEPRECATED] Legacy list of discount policies (read-only adapter)",
    deprecated=True,
)
async def list_legacy_policies(
    _user: Dict[str, Any] = Depends(get_current_user),
):
    """Read-only adapter for the frozen sales-web checkout.

    Returns the legacy ``{_id, name, code, discount_percentage,
    min_order_amount, is_active, description, ...}`` shape, sourced
    from the new T1.3 ``discount_policies`` collection.
    """
    rows = await _collect_legacy()
    return rows


@router.post("/policies", include_in_schema=False)
async def _create_legacy_policy(
    _user: Dict[str, Any] = Depends(get_current_user),
):
    return JSONResponse(
        status_code=status.HTTP_410_GONE,
        content={"detail": _DEPRECATED_NOTICE},
    )


@router.delete("/policies/{policy_id}", include_in_schema=False)
async def _delete_legacy_policy(
    policy_id: str,
    _user: Dict[str, Any] = Depends(get_current_user),
):
    return JSONResponse(
        status_code=status.HTTP_410_GONE,
        content={"detail": _DEPRECATED_NOTICE},
    )
