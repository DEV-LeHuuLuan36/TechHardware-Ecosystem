"""Base repository helpers used by every collection-backed module.

The `_convert_id` helper preserves ``_id`` as the original ObjectId
AND adds an ``id`` string field — several endpoints (e.g.
``api/v1/pricing.py``) walk the raw Mongo cursor for ``_id`` first
and rely on that key remaining the original value. The ObjectId is
harmless inside Python; what breaks is ``fastapi.jsonable_encoder``
when it reaches the response layer, which cannot serialise ObjectId
in the response body.

``serialize_for_response`` walks the document (and any nested dicts /
lists) and turns every ObjectId into its string form, drops the raw
``_id`` (the ``id`` field already carries the same string) and keeps
the rest of the shape. Endpoints that return raw dicts to the client
should run their payloads through this helper before returning.
"""
from typing import Any, Dict, List, Optional
from datetime import datetime
from bson import ObjectId
from core.database import get_database


def _oid_to_str(value: Any) -> Any:
    """Recursively replace ObjectId with ``str(value)``.

    Other types pass through untouched. This is intentionally
    permissive — repositories may yield dicts with mixed BSON types
    (datetime, Decimal128, etc.) and we only need to unblock the
    ObjectId path that ``jsonable_encoder`` chokes on.
    """
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, dict):
        return {k: _oid_to_str(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_oid_to_str(v) for v in value]
    if isinstance(value, tuple):
        return [_oid_to_str(v) for v in value]
    return value


def serialize_for_response(value: Any) -> Any:
    """Drop raw ``_id`` (already mirrored as ``id``) and stringify any
    remaining ObjectId values, including ones nested in dicts/lists.

    Use this on the final payload before returning from an endpoint
    that does NOT have a Pydantic response model — i.e. raw ``dict``
    responses where ``jsonable_encoder`` is what serialises the body.
    Endpoints with ``response_model=...`` are unaffected because Pydantic
    does the serialisation and either coerces or raises clearly.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for k, v in value.items():
            if k == "_id":
                continue
            out[k] = serialize_for_response(v)
        return out
    if isinstance(value, list):
        return [serialize_for_response(v) for v in value]
    if isinstance(value, tuple):
        return [serialize_for_response(v) for v in value]
    if isinstance(value, ObjectId):
        return str(value)
    return value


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