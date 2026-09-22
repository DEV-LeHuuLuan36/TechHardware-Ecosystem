from typing import Any, Dict, List, Optional, Tuple
from bson import ObjectId
from repositories.base import BaseRepository


class ProductRepository(BaseRepository):
    def __init__(self):
        super().__init__("products")

    async def search_and_filter(
        self,
        category_id: Optional[str] = None,
        brand: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        search: Optional[str] = None,
        in_stock_only: bool = False,
        model_family: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
        sort_by: str = "created_at",
        descending: bool = True,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """T2.1b — search on the new product schema.

        `min_price` / `max_price` are matched against the cheapest variant
        price. `in_stock_only` checks ``variants[].stock_qty > 0``. Removed
        the old ``socket`` / ``memory_type`` filters — those fields don't
        exist anymore.
        """
        query: Dict[str, Any] = {}

        if category_id:
            query["category_id"] = category_id

        if brand:
            query["brand"] = {"$regex": f"^{brand}$", "$options": "i"}

        if min_price is not None or max_price is not None:
            price_query: Dict[str, Any] = {}
            if min_price is not None:
                price_query["$gte"] = min_price
            if max_price is not None:
                price_query["$lte"] = max_price
            query["variants.price"] = price_query

        if in_stock_only:
            query["variants.stock_qty"] = {"$gt": 0}

        if model_family:
            query["model_family"] = {"$regex": f"^{model_family}$", "$options": "i"}

        if search:
            query["$or"] = [
                {"name": {"$regex": search, "$options": "i"}},
                {"brand": {"$regex": search, "$options": "i"}},
                {"description": {"$regex": search, "$options": "i"}},
                {"short_desc": {"$regex": search, "$options": "i"}},
                {"model_family": {"$regex": search, "$options": "i"}},
            ]

        total = await self.collection.count_documents(query)
        sort_order = -1 if descending else 1
        cursor = (
            self.collection.find(query)
            .sort(sort_by, sort_order)
            .skip(skip)
            .limit(limit)
        )

        items: List[Dict[str, Any]] = []
        async for doc in cursor:
            items.append(self._convert_id(doc))

        return items, total

    async def get_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        return await self.get_one({"slug": slug})

    async def get_featured(self, limit: int = 8) -> List[Dict[str, Any]]:
        cursor = self.collection.find({"is_featured": True}).limit(limit)
        items = []
        async for doc in cursor:
            items.append(self._convert_id(doc))
        return items

    async def get_by_ids(self, product_ids: List[str]) -> List[Dict[str, Any]]:
        obj_ids = []
        for pid in product_ids:
            try:
                obj_ids.append(ObjectId(pid))
            except Exception:
                pass
        cursor = self.collection.find({"_id": {"$in": obj_ids}})
        items = []
        async for doc in cursor:
            items.append(self._convert_id(doc))
        return items

    async def upsert_by_sku(self, product: Dict[str, Any]) -> Dict[str, Any]:
        """Seed helper — idempotent on ``sku``."""
        sku = product.get("sku")
        if not sku:
            raise ValueError("product.sku is required for upsert")
        existing = await self.collection.find_one({"sku": sku})
        if existing:
            await self.collection.update_one({"_id": existing["_id"]}, {"$set": product})
            return await self.collection.find_one({"_id": existing["_id"]})
        result = await self.collection.insert_one(product)
        return await self.collection.find_one({"_id": result.inserted_id})

    async def resolve_id(self, key: str) -> Optional[str]:
        """Return ``str(_id)`` for a product keyed by EITHER Mongo ``_id``
        OR ``sku``.

        The T4.3 BR-09 post-validator narrows by ``source_id`` (Mongo
        ``_id``) of the product segment, but callers historically
        passed the SKU (e.g. ``APPLE-IP18P``). To stop forcing every
        caller to know which one segments carry, this resolver accepts
        either shape and returns the canonical ``str(_id)``.

        Returns ``None`` when no product matches — the HTTP layer
        should map that to a 422 so the request never reaches the
        LLM with a dangling target.

        Order of lookup:
            1. Try ``ObjectId(key)`` — covers the segment ``source_id``.
            2. Fall back to ``{"sku": key}`` — covers the human key.
        """
        if not key:
            return None
        key = str(key)
        # 1) Try as Mongo _id (most common for segments).
        try:
            from bson import ObjectId

            doc = await self.collection.find_one({"_id": ObjectId(key)})
        except Exception:
            doc = None
        if doc:
            return str(doc.get("_id"))
        # 2) Fall back to sku.
        doc = await self.collection.find_one({"sku": key})
        if doc:
            return str(doc.get("_id"))
        return None


product_repo = ProductRepository()
