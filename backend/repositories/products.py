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
    # have at least one variant in stock AND have an approved knowledge
    # source somewhere in the catalog. The exclusion reasons are counted
    # so the FE can report them in the "Báo cáo số sản phẩm bị loại
    # theo từng lý do" line.
    # ------------------------------------------------------------------
    async def list_for_marketing_target(self) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
        """Return ``(eligible_products, exclusion_counts)``.

        Eligible products meet ALL three rules:

        1. ``status == "Active"`` — not Discontinued.
        2. ``sum(variants.stock_qty) > 0`` — at least one variant has
           inventory.
        3. The catalog contains at least one Approved
           ``document_version`` — "có dữ liệu đã duyệt" is interpreted
           as the system-wide presence of approved docs (see comment
           below for the per-category variant).

        Exclusion counts: ``not_active``, ``out_of_stock``, ``no_approved_docs``.
        Each product can contribute to AT MOST one reason (checked in the
        order of the rules). The system-wide approved-doc count is computed
        once and re-applied per-product, so the total is O(N) without
        re-querying the document collection per product.
        """
        # System-wide approved docs — proxy for "the catalog has
        # approved knowledge". If no approved doc exists yet, every
        # product falls into the ``no_approved_docs`` bucket and the
        # picker stays empty. This matches the FE contract: the picker
        # shows only products the AI can write about with grounded data.
        from repositories.documents import document_version_repo

        has_approved_docs = await document_version_repo.collection.count_documents(
            {"status": "Approved"}
        ) > 0

        cursor = self.collection.find({})
        eligible: List[Dict[str, Any]] = []
        counts: Dict[str, int] = {
            "not_active": 0,
            "out_of_stock": 0,
            "no_approved_docs": 0,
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
            if not has_approved_docs:
                counts["no_approved_docs"] += 1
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
