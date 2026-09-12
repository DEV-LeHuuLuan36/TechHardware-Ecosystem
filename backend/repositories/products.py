from typing import Any, Dict, List, Optional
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
        socket: Optional[str] = None,
        memory_type: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
        sort_by: str = "created_at",
        descending: bool = True
    ) -> (List[Dict[str, Any]], int):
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
            query["price"] = price_query
            
        if in_stock_only:
            query["stock"] = {"$gt": 0}
            
        if socket:
            query["compatibility_tags.socket"] = {"$regex": f"^{socket}$", "$options": "i"}
            
        if memory_type:
            query["compatibility_tags.memory"] = {"$regex": f"^{memory_type}$", "$options": "i"}
            
        if search:
            query["$or"] = [
                {"name": {"$regex": search, "$options": "i"}},
                {"brand": {"$regex": search, "$options": "i"}},
                {"description": {"$regex": search, "$options": "i"}},
                {"short_desc": {"$regex": search, "$options": "i"}}
            ]
            
        total = await self.collection.count_documents(query)
        sort_order = -1 if descending else 1
        cursor = self.collection.find(query).sort(sort_by, sort_order).skip(skip).limit(limit)
        
        items = []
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

product_repo = ProductRepository()
