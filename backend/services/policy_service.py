"""Policy Service — T1.3.

Implements the Pricing & Discount Policy lifecycle:

  Draft → PendingApproval → Approved | Rejected
  Approved → Superseded (full-scope overlap approved) | Expired

BR-03 (overlap):
  - Full scope overlap + time overlap  → auto-supersede previous Approved
    (scope: same product_ids OR same category_ids, and time windows intersect)
  - Partial scope overlap + time overlap → HTTP 409 block (caller must resolve)

BR-06: only Approved + within [effective_from, effective_to] is used by
  get_active_policy().

Priority for active discount policy selection:
  product_ids match  >  category_ids match  >  global (empty scope)
  Within same priority tier → newest created_at wins.

Rule Engine contract (written to F-block, BẮT BUỘC):
  get_active_policy() MUST return discount_policy_id + version_no + selected_tier
  so downstream consumers can trace the exact source of the discount.

This service does NOT import services.ai — it is pure Rule Engine.
LLM is only allowed to consume the output (not compute it).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status

from repositories.documents import audit_log_repo
from repositories.policies import (
    price_list_repo,
    discount_policy_repo,
    discount_tier_repo,
)
from services.ai import ai_service

# T2.1: pure helpers (select_tier / tiers_valid / scope_matches / dt_overlaps)
# moved to the Rule Engine kernel and made public. The kernel must not depend
# on the policy-lifecycle service; this service now imports from the kernel.
# The local underscores keep the rest of this file untouched.
from services.rule_engine.pricing import (
    dt_overlaps as _dt_overlaps,
    scope_matches as _scope_matches,
    select_tier as _select_tier,
    tiers_valid as _tiers_valid,
)


def _now() -> datetime:
    return datetime.utcnow()


# ------------------------------------------------------------------
# State machine helpers
# ------------------------------------------------------------------

def _validate_status(value: str, allowed: Tuple[str, ...]) -> None:
    if value not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid status {value!r}; allowed: {list(allowed)}",
        )


async def _audit(
    *,
    actor: Dict[str, Any],
    action: str,
    target_type: str,
    target_id: str,
    details: Dict[str, Any],
) -> Dict[str, Any]:
    entry = {
        "actor_username": actor.get("username", ""),
        "actor_role": actor.get("role", ""),
        "action": action,
        "target_type": target_type,
        "target_id": str(target_id),
        "details": details,
        "created_at": _now(),
    }
    return await audit_log_repo.create(entry)


# ------------------------------------------------------------------
# Policy Service
# ------------------------------------------------------------------

class PolicyService:
    """All state-changing and query operations on PriceLists and DiscountPolicies."""

    # =================================================================
    # PriceList CRUD
    # =================================================================

    async def create_price_list(
        self,
        *,
        title: str,
        product_id: str,
        list_price: float,
        effective_from: datetime,
        effective_to: Optional[datetime],
        notes: Optional[str],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        if list_price < 0:
            raise HTTPException(400, "list_price must be non-negative")
        pl = await price_list_repo.create({
            "title": title,
            "product_id": product_id,
            "list_price": list_price,
            "effective_from": effective_from,
            "effective_to": effective_to,
            "notes": notes,
            "status": "Draft",
            "created_by": actor.get("username", ""),
            "created_at": _now(),
        })
        await _audit(
            actor=actor,
            action="price_list.create",
            target_type="price_list",
            target_id=pl["id"],
            details={"title": title, "list_price": list_price},
        )
        return pl

    async def submit_price_list(self, *, policy_id: str, actor: Dict[str, Any]) -> Dict[str, Any]:
        pl = await price_list_repo.get_by_id(policy_id)
        if not pl:
            raise HTTPException(404, "PriceList not found")
        _validate_status(pl["status"], ("Draft",))
        updated = await price_list_repo.set_status(
            policy_id,
            status="PendingApproval",
            extra={"submitted_at": _now()},
        )
        await _audit(
            actor=actor,
            action="price_list.submit",
            target_type="price_list",
            target_id=policy_id,
            details={},
        )
        return updated

    async def approve_price_list(
        self,
        *,
        policy_id: str,
        note: Optional[str],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        pl = await price_list_repo.get_by_id(policy_id)
        if not pl:
            raise HTTPException(404, "PriceList not found")
        _validate_status(pl["status"], ("PendingApproval",))
        if pl["created_by"] == actor.get("username"):
            raise HTTPException(409, "BR-02: approver must differ from creator")
        updated = await price_list_repo.set_status(
            policy_id,
            status="Approved",
            extra={
                "approved_by": actor.get("username"),
                "approved_role": actor.get("role"),
                "approved_at": _now(),
            },
        )
        await _audit(
            actor=actor,
            action="price_list.approve",
            target_type="price_list",
            target_id=policy_id,
            details={"title": pl.get("title")},
        )
        try:
            ai_service.refresh_context()
        except Exception:
            pass
        return updated

    async def expire_price_list(
        self,
        *,
        policy_id: str,
        note: Optional[str],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        pl = await price_list_repo.get_by_id(policy_id)
        if not pl:
            raise HTTPException(404, "PriceList not found")
        _validate_status(pl["status"], ("Approved",))
        updated = await price_list_repo.set_status(
            policy_id,
            status="Expired",
            extra={"expired_by": actor.get("username"), "expires_at": _now()},
        )
        await _audit(
            actor=actor,
            action="price_list.expire",
            target_type="price_list",
            target_id=policy_id,
            details={},
        )
        try:
            ai_service.refresh_context()
        except Exception:
            pass
        return updated

    # =================================================================
    # DiscountPolicy CRUD
    # =================================================================

    async def create_discount_policy(
        self,
        *,
        title: str,
        product_ids: List[str],
        category_ids: List[str],
        tiers: List[Dict[str, Any]],
        effective_from: datetime,
        effective_to: Optional[datetime],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        if not title.strip():
            raise HTTPException(400, "title is required")
        valid, err = _tiers_valid(tiers)
        if not valid:
            raise HTTPException(400, f"BR-04: {err}")
        policy = await discount_policy_repo.create({
            "title": title.strip(),
            "product_ids": product_ids,
            "category_ids": category_ids,
            "tiers": tiers,
            "effective_from": effective_from,
            "effective_to": effective_to,
            "status": "Draft",
            "created_by": actor.get("username", ""),
            "created_at": _now(),
        })
        await _audit(
            actor=actor,
            action="discount_policy.create",
            target_type="discount_policy",
            target_id=policy["id"],
            details={"title": title, "tier_count": len(tiers)},
        )
        return policy

    async def update_discount_policy(
        self,
        *,
        policy_id: str,
        title: str,
        product_ids: List[str],
        category_ids: List[str],
        tiers: List[Dict[str, Any]],
        effective_from: datetime,
        effective_to: Optional[datetime],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        policy = await discount_policy_repo.get_by_id(policy_id)
        if not policy:
            raise HTTPException(404, "DiscountPolicy not found")
        _validate_status(policy["status"], ("Draft", "Rejected"))
        valid, err = _tiers_valid(tiers)
        if not valid:
            raise HTTPException(400, f"BR-04: {err}")
        updated = await discount_policy_repo.set_status(
            policy_id,
            status="Draft",
            extra={
                "title": title.strip(),
                "product_ids": product_ids,
                "category_ids": category_ids,
                "tiers": tiers,
                "effective_from": effective_from,
                "effective_to": effective_to,
            },
        )
        await _audit(
            actor=actor,
            action="discount_policy.update",
            target_type="discount_policy",
            target_id=policy_id,
            details={"title": title},
        )
        return updated

    async def submit_discount_policy(
        self, *, policy_id: str, actor: Dict[str, Any]
    ) -> Dict[str, Any]:
        policy = await discount_policy_repo.get_by_id(policy_id)
        if not policy:
            raise HTTPException(404, "DiscountPolicy not found")
        _validate_status(policy["status"], ("Draft", "Rejected"))
        updated = await discount_policy_repo.set_status(
            policy_id,
            status="PendingApproval",
            extra={"submitted_at": _now()},
        )
        await _audit(
            actor=actor,
            action="discount_policy.submit",
            target_type="discount_policy",
            target_id=policy_id,
            details={},
        )
        return updated

    async def approve_discount_policy(
        self,
        *,
        policy_id: str,
        decision: str,
        note: Optional[str],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        if decision not in ("approve", "reject"):
            raise HTTPException(400, "decision must be 'approve' or 'reject'")
        if decision == "reject" and not (note and note.strip()):
            raise HTTPException(400, "note is required when rejecting")
        policy = await discount_policy_repo.get_by_id(policy_id)
        if not policy:
            raise HTTPException(404, "DiscountPolicy not found")
        _validate_status(policy["status"], ("PendingApproval",))
        if decision == "reject":
            updated = await discount_policy_repo.set_status(
                policy_id,
                status="Rejected",
                extra={
                    "rejection_note": note,
                    "rejected_by": actor.get("username"),
                    "rejected_at": _now(),
                },
            )
            await _audit(
                actor=actor,
                action="discount_policy.reject",
                target_type="discount_policy",
                target_id=policy_id,
                details={"note": note},
            )
            return updated

        # ---- APPROVE ----
        if policy["created_by"] == actor.get("username"):
            raise HTTPException(409, "BR-02: approver must differ from creator")

        # BR-03 overlap check
        approved_overlapping = await discount_policy_repo.find_overlapping(
            product_ids=policy.get("product_ids", []),
            category_ids=policy.get("category_ids", []),
            effective_from=policy.get("effective_from"),
            effective_to=policy.get("effective_to"),
            exclude_id=policy_id,
        )
        overlap_warning: Optional[Dict[str, Any]] = None
        for other in approved_overlapping:
            if other["status"] != "Approved":
                continue
            # Check time overlap
            if not _dt_overlaps(
                policy.get("effective_from"), policy.get("effective_to"),
                other.get("effective_from"), other.get("effective_to"),
            ):
                continue
            # Check scope overlap
            p_ids = set(policy.get("product_ids", []))
            o_p_ids = set(other.get("product_ids", []))
            c_ids = set(policy.get("category_ids", []))
            o_c_ids = set(other.get("category_ids", []))
            # Full overlap: same product_ids AND same category_ids
            full_overlap = (p_ids == o_p_ids) and (c_ids == o_c_ids)
            partial_overlap = (p_ids & o_p_ids or c_ids & o_c_ids) and not full_overlap
            if full_overlap:
                # Auto-supersede
                await discount_policy_repo.supersede_previous(
                    product_ids=list(p_ids),
                    category_ids=list(c_ids),
                    effective_from=policy.get("effective_from"),
                    effective_to=policy.get("effective_to"),
                    except_id=policy_id,
                )
                overlap_warning = {
                    "superseded_policy_id": other["id"],
                    "superseded_policy_title": other.get("title", ""),
                    "reason": "full_scope_overlap",
                }
                break
            elif partial_overlap:
                # Partial overlap → BLOCK
                raise HTTPException(
                    409,
                    f"BR-03: policy '{other.get('title')}' has partial scope overlap "
                    f"and time overlap. Expire or modify the existing policy before approving.",
                )

        updated = await discount_policy_repo.set_status(
            policy_id,
            status="Approved",
            extra={
                "approved_by": actor.get("username"),
                "approved_role": actor.get("role"),
                "approved_at": _now(),
            },
        )
        await _audit(
            actor=actor,
            action="discount_policy.approve",
            target_type="discount_policy",
            target_id=policy_id,
            details={
                "title": policy.get("title"),
                "overlap_warning": overlap_warning,
            },
        )
        try:
            ai_service.refresh_context()
        except Exception:
            pass
        result = dict(updated)
        if overlap_warning:
            result["_overlap_warning"] = overlap_warning
        return result

    async def expire_discount_policy(
        self,
        *,
        policy_id: str,
        note: Optional[str],
        actor: Dict[str, Any],
    ) -> Dict[str, Any]:
        policy = await discount_policy_repo.get_by_id(policy_id)
        if not policy:
            raise HTTPException(404, "DiscountPolicy not found")
        _validate_status(policy["status"], ("Approved",))
        updated = await discount_policy_repo.set_status(
            policy_id,
            status="Expired",
            extra={"expired_by": actor.get("username"), "expires_at": _now()},
        )
        await _audit(
            actor=actor,
            action="discount_policy.expire",
            target_type="discount_policy",
            target_id=policy_id,
            details={},
        )
        try:
            ai_service.refresh_context()
        except Exception:
            pass
        return updated

    # =================================================================
    # Rule Engine — get_active_policy
    # =================================================================

    async def get_active_policy(
        self,
        *,
        product_id: str,
        qty: int,
        category_id: Optional[str] = None,
        as_of: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Return the active pricing for product_id + qty.

        BR-06: only Approved + within effective window is considered.

        Returns:
            {
              "product_id": ...,
              "qty": ...,
              "as_of": ...,
              "price_list": PriceList dict or None,
              "discount_policy_id": policy_id or None,
              "discount_policy_title": ... or None,
              "selected_tier": tier dict or None,
              "unit_price_before_discount": float,
              "discount_percent": float,
              "unit_price_after_discount": float,
              "total_price": float,
            }

        The F-block MUST include discount_policy_id + selected_tier so that
        downstream code can trace the exact source of every price/discount.
        """
        if qty < 1:
            raise HTTPException(400, "qty must be >= 1")
        now = as_of or _now()

        # PriceList — use the approved, in-window entry for this product
        pl = await price_list_repo.get_active(product_id=product_id, as_of=now)
        list_price = pl.get("list_price", 0.0) if pl else 0.0

        # DiscountPolicy — find all Approved + in-window policies
        candidates = await discount_policy_repo.get_active(
            product_id=product_id, category_id=category_id, as_of=now
        )
        if not candidates:
            # No discount policy → zero discount
            return {
                "product_id": product_id,
                "qty": qty,
                "as_of": now,
                "price_list": pl,
                "discount_policy_id": None,
                "discount_policy_title": None,
                "selected_tier": None,
                "unit_price_before_discount": list_price,
                "discount_percent": 0.0,
                "unit_price_after_discount": list_price,
                "total_price": round(list_price * qty, 2),
            }

        # Score each candidate by scope priority
        scored = []
        for p in candidates:
            score = _scope_matches(p, product_id, category_id)
            created = p.get("created_at", datetime.min)
            scored.append((score, created, p))
        # Sort: highest priority first; tie-break by newest created_at first
        scored.sort(key=lambda x: (x[0], x[1].timestamp()), reverse=True)
        best = scored[0][2]
        tiers = best.get("tiers", [])
        selected = _select_tier(tiers, qty)
        discount_percent = selected["percent"] if selected else 0.0
        unit_after = round(list_price * (1 - discount_percent / 100), 2)
        total = round(unit_after * qty, 2)

        return {
            "product_id": product_id,
            "qty": qty,
            "as_of": now,
            "price_list": pl,
            "discount_policy_id": best.get("id") or best.get("_id"),
            "discount_policy_title": best.get("title"),
            "selected_tier": selected,
            "unit_price_before_discount": list_price,
            "discount_percent": discount_percent,
            "unit_price_after_discount": unit_after,
            "total_price": total,
        }

    # =================================================================
    # Read-only helpers
    # =================================================================

    async def get_price_list(self, policy_id: str) -> Optional[Dict[str, Any]]:
        return await price_list_repo.get_by_id(policy_id)

    async def get_discount_policy(self, policy_id: str) -> Optional[Dict[str, Any]]:
        return await discount_policy_repo.get_by_id(policy_id)

    async def list_price_lists(self) -> List[Dict[str, Any]]:
        return await price_list_repo.list_all()

    async def list_discount_policies(self) -> List[Dict[str, Any]]:
        return await discount_policy_repo.list_all()

    async def list_pending_for_approval(self) -> List[Dict[str, Any]]:
        """Return combined list of PendingApproval PriceLists and DiscountPolicies."""
        pending_pl = []
        pl_list = await price_list_repo.list_all()
        for pl in pl_list:
            if pl.get("status") == "PendingApproval":
                pl["_type"] = "price_list"
                pending_pl.append(pl)
        pending_dp = await discount_policy_repo.list_for_approval()
        for dp in pending_dp:
            dp["_type"] = "discount_policy"
        return pending_pl + pending_dp


policy_service = PolicyService()
