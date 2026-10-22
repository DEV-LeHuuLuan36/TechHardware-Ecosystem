


from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from bson import ObjectId

from repositories.base import BaseRepository


def _dt_ordered(a: Optional[datetime], b: Optional[datetime]) -> bool:
    """Return True if [a_from, a_to] fully covers [b_from, b_to]."""
    if a is None or b is None:
        return False
    return a <= b


def _dt_overlaps(
    a_from: Optional[datetime],
    a_to: Optional[datetime],
    b_from: Optional[datetime],
    b_to: Optional[datetime],
) -> bool:
    """Return True if [a_from, a_to] overlaps [b_from, b_to]."""
    if a_from is None or b_from is None:
        return False
    a_end = a_to or datetime.max
    b_end = b_to or datetime.max
    return a_from <= b_end and b_from <= a_end


class PriceListRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("price_lists")

    async def list_all(self, *, limit: int = 200) -> List[Dict[str, Any]]:
        return await self.get_all(limit=limit, sort_by="created_at", descending=True)

    async def list_for_product(
        self, product_id: str, *, status: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        q: Dict[str, Any] = {"product_id": product_id}
        if status:
            q["status"] = status
        return await self.get_all(query=q, limit=500, sort_by="version_no"
                                  if "version_no" in await self.collection.find_one({}) or True else "created_at",
                                  descending=True)

    async def get_active(
        self, product_id: str, *, as_of: datetime
    ) -> Optional[Dict[str, Any]]:
        """Return the most recent Approved PriceList within its effective window."""
        cursor = self.collection.find({
            "product_id": product_id,
            "status": "Approved",
            "effective_from": {"$lte": as_of},
            "$or": [
                {"effective_to": None},
                {"effective_to": {"$gt": as_of}},
            ],
        }).sort("created_at", -1).limit(1)
        async for doc in cursor:
            return self._convert_id(doc)
        return None

    async def get_active_by_variant_sku(
        self,
        *,
        product_id: str,
        variant_skus: Sequence[str],
        as_of: datetime,
    ) -> Dict[str, Dict[str, Any]]:
        """Return ``{variant_sku: row}`` for in-window Approved PriceLists.

        ``get_active`` collapses a whole product to ONE row, so a product
        whose variants carry different prices (e.g. ``iPhone 17 Pro
        256GB``: 34.990.000 vs 41.490.000đ) would keep only the newest
        row and lose the promo for the other variants. F-block rendering
        is per-variant, so it needs every in-window row keyed by SKU.
        When a SKU has several rows the newest ``created_at`` wins,
        mirroring ``get_active``.
        """
        skus = [s for s in (variant_skus or []) if s]
        if not skus:
            return {}
        cursor = self.collection.find({
            "product_id": product_id,
            "variant_sku": {"$in": skus},
            "status": "Approved",
            "effective_from": {"$lte": as_of},
            "$or": [
                {"effective_to": None},
                {"effective_to": {"$gt": as_of}},
            ],
        }).sort("created_at", -1)
        out: Dict[str, Dict[str, Any]] = {}
        async for doc in cursor:
            sku = doc.get("variant_sku")
            if sku and sku not in out:
                out[str(sku)] = self._convert_id(doc)
        return out

    async def set_status(
        self,
        policy_id: str,
        *,
        status: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        try:
            oid = ObjectId(policy_id)
        except Exception:
            return None
        fields: Dict[str, Any] = {"status": status}
        if extra:
            fields.update(extra)
        await self.collection.update_one({"_id": oid}, {"$set": fields})
        return await self.get_by_id(policy_id)


class DiscountPolicyRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("discount_policies")

    async def list_all(self, *, limit: int = 200) -> List[Dict[str, Any]]:
        return await self.get_all(limit=limit, sort_by="created_at", descending=True)

    async def list_for_approval(self) -> List[Dict[str, Any]]:
        return await self.get_all(
            query={"status": "PendingApproval"},
            limit=500,
            sort_by="submitted_at",
            descending=False,
        )

    async def get_active(
        self,
        *,
        product_id: Optional[str] = None,
        category_id: Optional[str] = None,
        as_of: datetime,
    ) -> List[Dict[str, Any]]:
        """Return all Approved discount policies within their effective window
        whose scope covers product_id and/or category_id."""
        q: Dict[str, Any] = {
            "status": "Approved",
            "effective_from": {"$lte": as_of},
            "$or": [
                {"effective_to": None},
                {"effective_to": {"$gt": as_of}},
            ],
        }
        if product_id:
            q["$or"] = [
                {"product_ids": {"$size": 0}},
                {"product_ids": product_id},
            ]
        elif category_id:
            q["$or"] = [
                {"category_ids": {"$size": 0}},
                {"category_ids": category_id},
            ]
        return await self.get_all(query=q, limit=100, sort_by="created_at", descending=True)

    async def find_overlapping(
        self,
        *,
        product_ids: List[str],
        category_ids: List[str],
        effective_from: datetime,
        effective_to: Optional[datetime],
        exclude_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Find Approved or PendingApproval policies whose time window overlaps
        and whose scope intersects (full or partial overlap check done by caller)."""
        q: Dict[str, Any] = {
            "status": {"$in": ["Approved", "PendingApproval"]},
            "$or": [
                {"effective_to": None},
                {"effective_to": {"$gte": effective_from}},
            ],
            "effective_from": {"$lte": effective_to or datetime.max},
        }
        if exclude_id:
            try:
                q["_id"] = {"$ne": ObjectId(exclude_id)}
            except Exception:
                pass
        return await self.get_all(query=q, limit=100)

    async def set_status(
        self,
        policy_id: str,
        *,
        status: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        try:
            oid = ObjectId(policy_id)
        except Exception:
            return None
        fields: Dict[str, Any] = {"status": status}
        if extra:
            fields.update(extra)
        await self.collection.update_one({"_id": oid}, {"$set": fields})
        return await self.get_by_id(policy_id)

    async def supersede_previous(
        self,
        *,
        product_ids: List[str],
        category_ids: List[str],
        effective_from: datetime,
        effective_to: Optional[datetime],
        except_id: str,
    ) -> int:
        """Supersede every Approved policy that fully overlaps in scope AND time.
        Returns count of superseded documents."""
        try:
            exc_oid = ObjectId(except_id)
        except Exception:
            return 0
        approved = await self.collection.find({
            "status": "Approved",
            "_id": {"$ne": exc_oid},
        }).to_list(100)
        to_supersede = []
        for p in approved:
            # Scope overlap: at least one shared product_id or category_id
            p_ids = set(p.get("product_ids", []))
            c_ids = set(p.get("category_ids", []))
            scope_a = set(product_ids) if product_ids else set()
            scope_b = set(category_ids) if category_ids else set()
            scope_overlaps = (
                (not scope_a or (scope_a & p_ids)) or
                (not scope_b or (scope_b & c_ids)) or
                (not scope_a and not scope_b)
            )
            if not scope_overlaps:
                continue
            # Time overlap
            if _dt_overlaps(
                effective_from, effective_to,
                p.get("effective_from"), p.get("effective_to"),
            ):
                to_supersede.append(p["_id"])
        if not to_supersede:
            return 0
        res = await self.collection.update_many(
            {"_id": {"$in": to_supersede}},
            {"$set": {"status": "Superseded", "superseded_at": datetime.utcnow()}},
        )
        return res.modified_count


class DiscountTierRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("discount_tiers")

    async def list_for_policy(self, policy_id: str) -> List[Dict[str, Any]]:
        try:
            oid = ObjectId(policy_id)
        except Exception:
            return []
        return await self.get_all(
            query={"discount_policy_id": oid},
            limit=50,
            sort_by="min_qty",
            descending=False,
        )

    async def replace_for_policy(
        self, policy_id: str, tiers: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Delete all existing tiers for policy_id, then insert new ones.
        Returns the newly inserted tier rows."""
        try:
            oid = ObjectId(policy_id)
        except Exception:
            return []
        await self.collection.delete_many({"discount_policy_id": oid})
        if not tiers:
            return []
        docs = [{"discount_policy_id": oid, **t, "created_at": datetime.utcnow()} for t in tiers]
        await self.collection.insert_many(docs)
        return await self.list_for_policy(policy_id)


price_list_repo = PriceListRepository()
discount_policy_repo = DiscountPolicyRepository()
discount_tier_repo = DiscountTierRepository()
