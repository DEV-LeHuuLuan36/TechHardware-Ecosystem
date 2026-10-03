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
        session_id: Optional[str] = None,
        session_filter: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
        sort_by: str = "created_at",
        descending: bool = True,
    ) -> Tuple[List[Dict[str, Any]], int]:


        query: Dict[str, Any] = {}

        if category_id:
            # The category filter on the FE carries the option's
            # ``id`` / ``slug`` / ``name`` interchangeably (the page
            # stores whatever the category-row item gave back).
            # Match whichever form is present on the product so the
            # count returned matches the Knowledge Base overview
            # (mục 3c).
            from repositories.base import get_database
            db = get_database()
            cat_keys: list[str] = [category_id]
            cat_doc = await db["categories"].find_one(
                {"$or": [
                    {"_id": category_id} if ObjectId.is_valid(category_id)
                    else {"_id": None},
                    {"id": category_id},
                    {"slug": category_id},
                    {"name": category_id},
                ]}
            )
            if cat_doc:
                cat_keys.extend([
                    str(cat_doc.get("_id") or ""),
                    cat_doc.get("id") or "",
                    cat_doc.get("slug") or "",
                    cat_doc.get("name") or "",
                ])
            cat_keys = [k for k in {k for k in cat_keys if k}]
            query["category_id"] = {"$in": cat_keys}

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

        if session_filter in ("current", "out_of_session"):
            from core.database import get_database
            db = get_database()
            current_session_id = session_id
            if not current_session_id:
                try:
                    cur = await db["docx_sessions"].find_one({"status": "Current"})
                    current_session_id = str(cur.get("_id")) if cur else None
                except Exception:
                    current_session_id = None
            if current_session_id:
                if session_filter == "current":
                    query["current_session_id"] = current_session_id
                else:  # out_of_session: either no field or different id
                    query["$or"] = [
                        {"current_session_id": {"$exists": False}},
                        {"current_session_id": None},
                        {"current_session_id": {"$ne": current_session_id}},
                    ]
            else:
                # No current session — "current" filter returns nothing
                # and "out_of_session" returns everything that is not
                # associated with a future session (none).
                if session_filter == "current":
                    query["current_session_id"] = None  # impossible to match
                # else: leave query as-is (no extra filter)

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

    # ------------------------------------------------------------------
    # Marketing target picker — only show products that are Active,
    # have at least one variant in stock AND belong to the current
    # DOCX session (i.e. ``current_session_id == the current session
    # _id`` OR the catalog has NO current session — legacy fallback).
    # The exclusion reasons are counted so the FE can report them in
    # the "Báo cáo số sản phẩm bị loại theo từng lý do" line.
    # ------------------------------------------------------------------
    async def list_for_marketing_target(self) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        """Return ``(eligible_products, exclusion_counts)``.

        Eligible products meet ALL rules:

        1. ``status == "Active"`` — not Discontinued.
        2. ``sum(variants.stock_qty) > 0`` — at least one variant has
           inventory.
        3. ``current_session_id`` matches the currently-Approved DOCX
           session (when one exists). When no session is current we
           fall back to the legacy "any Active in-stock product" path
           so the picker stays useful on installations that have not
           yet approved a session.

        Exclusion counts: ``not_active``, ``out_of_stock``,
        ``no_current_session``. Each product can contribute to AT MOST
        one reason (checked in the order of the rules).
        """
        from core.database import get_database

        db = get_database()
        current_session: Optional[Dict[str, Any]] = None
        try:
            current_session = await db["docx_sessions"].find_one(
                {"status": "Current"}
            )
        except Exception:
            current_session = None
        current_session_id: Optional[str] = None
        if current_session is not None:
            current_session_id = str(current_session.get("_id") or "")

        cursor = self.collection.find({})
        eligible: List[Dict[str, Any]] = []
        counts: Dict[str, int] = {
            "not_active": 0,
            "out_of_stock": 0,
            "no_current_session": 0,
        }
        async for raw in cursor:
            doc = self._convert_id(raw)
            if doc is None:
                continue
            if str(doc.get("status") or "") != "Active":
                counts["not_active"] += 1
                continue
            total_stock = 0
            for v in doc.get("variants") or []:
                if isinstance(v, dict):
                    try:
                        total_stock += int(v.get("stock_qty") or 0)
                    except (TypeError, ValueError):
                        continue
            if total_stock <= 0:
                counts["out_of_stock"] += 1
                continue
            # New rule: the product must belong to the current DOCX
            # session. If no session is current we accept the legacy
            # fallback (no exclusion counted). The DB column is
            # ``current_session_id`` (set by the apply path).
            if current_session_id is not None:
                prod_session = doc.get("current_session_id")
                if prod_session is None or str(prod_session) != current_session_id:
                    counts["no_current_session"] += 1
                    continue
            eligible.append({
                "id": doc.get("id") or "",
                "name": str(doc.get("name") or ""),
                "brand": str(doc.get("brand") or ""),
                "model_family": str(doc.get("model_family") or ""),
            })

        # Stable order: brand asc, then name asc — predictable for the
        # FE search box. Empty strings sort last.
        eligible.sort(
            key=lambda p: (
                str(p.get("brand") or "").lower(),
                str(p.get("name") or "").lower(),
            )
        )
        return eligible, counts


product_repo = ProductRepository()
