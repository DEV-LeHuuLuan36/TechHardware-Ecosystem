"""Pricing Policy API — T1.3.

Endpoints:
  PriceList CRUD + workflow  (PRODUCT_ADMIN, SYSTEM_ADMIN → write;
                              any authenticated → read)
  DiscountPolicy CRUD + workflow
  Rule Engine  GET /policies/active
  Approval queue  GET /policies/pending

RBAC:
  - create / update / delete / submit  → PRODUCT_ADMIN, SYSTEM_ADMIN
  - approve / expire                   → SALES_MANAGER, SYSTEM_ADMIN
  - GET (all)                         → any authenticated role
  - GET /active                       → any authenticated role (used by sales-web)
  - GET /pending                      → SALES_MANAGER, SYSTEM_ADMIN
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from core.rbac import Role, require_role
from core.security import get_current_user
from repositories.products import product_repo
from schemas import (
    PriceListCreate,
    PriceListResponse,
    DiscountPolicyCreate,
    DiscountPolicyResponse,
    PolicyDecision,
    PolicyExpireRequest,
    ActivePolicyResponse,
    DiscountTierSchema,
)
from services.policy_service import policy_service

router = APIRouter(prefix="/policies", tags=["policies"])


def _policy_admin() -> Any:
    return require_role(Role.PRODUCT_ADMIN, Role.SYSTEM_ADMIN)


def _sales_approver() -> Any:
    return require_role(Role.SALES_MANAGER, Role.SYSTEM_ADMIN)


def _parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


# =====================================================================
# PriceList endpoints
# =====================================================================

@router.get("/price-lists", response_model=List[PriceListResponse])
async def list_price_lists(actor: dict = Depends(get_current_user)):
    rows = await policy_service.list_price_lists()
    return [PriceListResponse(**r) for r in rows]


@router.get("/price-lists/{policy_id}", response_model=PriceListResponse)
async def get_price_list(policy_id: str, actor: dict = Depends(get_current_user)):
    row = await policy_service.get_price_list(policy_id)
    if not row:
        raise HTTPException(404, "PriceList not found")
    return PriceListResponse(**row)


@router.post(
    "/price-lists",
    response_model=PriceListResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_price_list(
    payload: PriceListCreate,
    actor: dict = Depends(_policy_admin()),
):
    row = await policy_service.create_price_list(
        title=payload.title,
        product_id=payload.product_id,
        list_price=payload.list_price,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        notes=payload.notes,
        actor=actor,
    )
    return PriceListResponse(**row)


@router.put("/price-lists/{policy_id}", response_model=PriceListResponse)
async def update_price_list(
    policy_id: str,
    payload: PriceListCreate,
    actor: dict = Depends(_policy_admin()),
):
    # Only Draft or Rejected can be re-edited
    row = await policy_service.get_price_list(policy_id)
    if not row:
        raise HTTPException(404, "PriceList not found")
    if row["status"] not in ("Draft", "Rejected"):
        raise HTTPException(400, "Can only edit Draft or Rejected policies")
    # Re-create as new Draft
    new_row = await policy_service.create_price_list(
        title=payload.title,
        product_id=payload.product_id,
        list_price=payload.list_price,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        notes=payload.notes,
        actor=actor,
    )
    return PriceListResponse(**new_row)


@router.post(
    "/price-lists/{policy_id}/submit",
    response_model=PriceListResponse,
)
async def submit_price_list(
    policy_id: str,
    actor: dict = Depends(_policy_admin()),
):
    return PriceListResponse(
        **await policy_service.submit_price_list(policy_id=policy_id, actor=actor)
    )


@router.post(
    "/price-lists/{policy_id}/approve",
    response_model=PriceListResponse,
)
async def approve_price_list(
    policy_id: str,
    payload: PolicyDecision,
    actor: dict = Depends(_sales_approver()),
):
    if payload.decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be 'approve' or 'reject'")
    if payload.decision == "reject":
        if not (payload.note and payload.note.strip()):
            raise HTTPException(400, "note is required when rejecting")
    updated = await policy_service.approve_price_list(
        policy_id=policy_id,
        note=payload.note,
        actor=actor,
    )
    return PriceListResponse(**updated)


@router.post(
    "/price-lists/{policy_id}/expire",
    response_model=PriceListResponse,
)
async def expire_price_list(
    policy_id: str,
    payload: PolicyExpireRequest,
    actor: dict = Depends(_sales_approver()),
):
    return PriceListResponse(
        **await policy_service.expire_price_list(
            policy_id=policy_id, note=payload.note, actor=actor
        )
    )


@router.delete("/price-lists/{policy_id}")
async def delete_price_list(
    policy_id: str,
    actor: dict = Depends(_policy_admin()),
):
    """Delete a PriceList. Blocked if Approved (BR-09)."""
    from repositories.policies import price_list_repo
    row = await policy_service.get_price_list(policy_id)
    if not row:
        raise HTTPException(404, "PriceList not found")
    if row.get("status") == "Approved":
        raise HTTPException(
            409,
            "BR-09: cannot delete an Approved PriceList; expire it first",
        )
    await price_list_repo.delete(policy_id)
    return {"message": "PriceList deleted"}


# =====================================================================
# DiscountPolicy endpoints
# =====================================================================

@router.get("/discount-policies", response_model=List[DiscountPolicyResponse])
async def list_discount_policies(actor: dict = Depends(get_current_user)):
    rows = await policy_service.list_discount_policies()
    return [DiscountPolicyResponse(**r) for r in rows]


@router.get(
    "/discount-policies/{policy_id}",
    response_model=DiscountPolicyResponse,
)
async def get_discount_policy(
    policy_id: str, actor: dict = Depends(get_current_user)
):
    row = await policy_service.get_discount_policy(policy_id)
    if not row:
        raise HTTPException(404, "DiscountPolicy not found")
    return DiscountPolicyResponse(**row)


@router.post(
    "/discount-policies",
    response_model=DiscountPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_discount_policy(
    payload: DiscountPolicyCreate,
    actor: dict = Depends(_policy_admin()),
):
    row = await policy_service.create_discount_policy(
        title=payload.title,
        product_ids=payload.product_ids,
        category_ids=payload.category_ids,
        tiers=[t.model_dump() for t in payload.tiers],
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        actor=actor,
    )
    return DiscountPolicyResponse(**row)


@router.put(
    "/discount-policies/{policy_id}",
    response_model=DiscountPolicyResponse,
)
async def update_discount_policy(
    policy_id: str,
    payload: DiscountPolicyCreate,
    actor: dict = Depends(_policy_admin()),
):
    row = await policy_service.get_discount_policy(policy_id)
    if not row:
        raise HTTPException(404, "DiscountPolicy not found")
    if row["status"] not in ("Draft", "Rejected"):
        raise HTTPException(400, "Can only edit Draft or Rejected policies")
    new_row = await policy_service.update_discount_policy(
        policy_id=policy_id,
        title=payload.title,
        product_ids=payload.product_ids,
        category_ids=payload.category_ids,
        tiers=[t.model_dump() for t in payload.tiers],
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        actor=actor,
    )
    return DiscountPolicyResponse(**new_row)


@router.post(
    "/discount-policies/{policy_id}/submit",
    response_model=DiscountPolicyResponse,
)
async def submit_discount_policy(
    policy_id: str,
    actor: dict = Depends(_policy_admin()),
):
    return DiscountPolicyResponse(
        **await policy_service.submit_discount_policy(policy_id=policy_id, actor=actor)
    )


@router.post(
    "/discount-policies/{policy_id}/approve",
    response_model=DiscountPolicyResponse,
)
async def decide_discount_policy(
    policy_id: str,
    payload: PolicyDecision,
    actor: dict = Depends(_sales_approver()),
):
    if payload.decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be 'approve' or 'reject'")
    if payload.decision == "reject":
        if not (payload.note and payload.note.strip()):
            raise HTTPException(400, "note is required when rejecting")
    result = await policy_service.approve_discount_policy(
        policy_id=policy_id,
        decision=payload.decision,
        note=payload.note,
        actor=actor,
    )
    response = DiscountPolicyResponse(**result)
    # If auto-supersede happened, attach the warning so the caller knows
    if "_overlap_warning" in result:
        response._extra = {"overlap_warning": result["_overlap_warning"]}  # type: ignore
    return response


@router.post(
    "/discount-policies/{policy_id}/expire",
    response_model=DiscountPolicyResponse,
)
async def expire_discount_policy(
    policy_id: str,
    payload: PolicyExpireRequest,
    actor: dict = Depends(_sales_approver()),
):
    return DiscountPolicyResponse(
        **await policy_service.expire_discount_policy(
            policy_id=policy_id, note=payload.note, actor=actor
        )
    )


@router.delete("/discount-policies/{policy_id}")
async def delete_discount_policy(
    policy_id: str,
    actor: dict = Depends(_policy_admin()),
):
    """Delete a DiscountPolicy. Blocked if Approved (BR-09)."""
    from repositories.policies import discount_policy_repo
    row = await policy_service.get_discount_policy(policy_id)
    if not row:
        raise HTTPException(404, "DiscountPolicy not found")
    if row.get("status") == "Approved":
        raise HTTPException(
            409,
            "BR-09: cannot delete an Approved DiscountPolicy; expire it first",
        )
    await discount_policy_repo.delete(policy_id)
    return {"message": "DiscountPolicy deleted"}


# =====================================================================
# Rule Engine — get_active_policy
# =====================================================================

@router.get("/active", response_model=ActivePolicyResponse)
async def get_active_policy(
    product_id: str = Query(..., description="Product ID"),
    qty: int = Query(..., ge=1, description="Order quantity"),
    category_id: Optional[str] = Query(
        default=None,
        description="Category ID for category-level discount lookup",
    ),
    as_of: Optional[str] = Query(
        default=None,
        description="ISO-8601 datetime; defaults to now",
    ),
    actor: dict = Depends(get_current_user),
):
    """BR-06: return the active PriceList + DiscountPolicy + selected tier.

    This is the Rule Engine entry point consumed by:
    - Frontend admin (PolicyApproval preview)
    - sales-web (cart checkout price calculation)
    - LLM Post-Validator (BR-07: all prices must come from here)

    F-block MUST include discount_policy_id + selected_tier so downstream
    code can trace the exact source of every discount.
    """
    when = _parse_dt(as_of) or datetime.utcnow()
    result = await policy_service.get_active_policy(
        product_id=product_id,
        qty=qty,
        category_id=category_id,
        as_of=when,
    )
    return ActivePolicyResponse(**result)


# =====================================================================
# Approval queue
# =====================================================================

@router.get("/pending")
async def list_pending(
    actor: dict = Depends(_sales_approver()),
):
    """Combined PendingApproval queue for PriceLists and DiscountPolicies."""
    items = await policy_service.list_pending_for_approval()
    return items
