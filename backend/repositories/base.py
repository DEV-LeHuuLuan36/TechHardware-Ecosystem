from typing import Any, Dict, List, Optional
from bson import ObjectId
from core.database import get_database

class BaseRepository:
    def __init__(self, collection_name: str):
        self.collection_name = collection_name

    @property
    def collection(self):
        db = get_database()
        return db[self.collection_name]

    def _convert_id(self, doc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not doc:
            return None
        doc["id"] = str(doc["_id"])
        return doc

    async def get_by_id(self, doc_id: str) -> Optional[Dict[str, Any]]:
        try:
            doc = await self.collection.find_one({"_id": ObjectId(doc_id)})
            return self._convert_id(doc)
        except Exception:
            return None

    async def get_one(self, query: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        doc = await self.collection.find_one(query)
        return self._convert_id(doc)

    async def get_all(
        self,
        query: Dict[str, Any] = None,
        skip: int = 0,
        limit: int = 50,
        sort_by: str = "created_at",
        descending: bool = True
    ) -> List[Dict[str, Any]]:
        query = query or {}
        sort_order = -1 if descending else 1
        cursor = self.collection.find(query).sort(sort_by, sort_order).skip(skip).limit(limit)
        results = []
        async for doc in cursor:
            results.append(self._convert_id(doc))
        return results

    async def count(self, query: Dict[str, Any] = None) -> int:
        return await self.collection.count_documents(query or {})

    async def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        result = await self.collection.insert_one(data)
        data["_id"] = result.inserted_id
        return self._convert_id(data)

    async def update(self, doc_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            await self.collection.update_one({"_id": ObjectId(doc_id)}, {"$set": data})
            return await self.get_by_id(doc_id)
        except Exception:
            return None

    async def delete(self, doc_id: str) -> bool:
        try:
            res = await self.collection.delete_one({"_id": ObjectId(doc_id)})
            return res.deleted_count > 0
        except Exception:
            return False
