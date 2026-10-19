


from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId
from core.database import get_database
from motor.motor_asyncio import AsyncIOMotorCollection


def _now() -> datetime:
    return datetime.utcnow()


class GeneratedContentsRepo:
    """Async repository for ``generated_contents``.

    Uses Motor's async collection (the project standard; see
    ``repositories/base.py``).
    """

    @property
    def coll(self) -> AsyncIOMotorCollection:
        db = get_database()
        if db is None:
            raise RuntimeError("database not available")
        return db["generated_contents"]

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------
    async def create(self, doc: dict[str, Any]) -> dict[str, Any]:
        """Insert one generated-content record.

        Returns the inserted document with ``_id`` as a string in ``id``.
        """
        doc.setdefault("created_at", _now())
        doc.setdefault("edited_at", None)
        doc.setdefault("content_final", None)
        doc.setdefault("warnings", [])
        doc.setdefault("spec_warnings", [])
        doc.setdefault("prompt_tokens", None)
        doc.setdefault("completion_tokens", None)
        doc.setdefault("model_used", None)
        doc.setdefault("snapshot_version", 0)
        doc.setdefault("target_product_id", None)
        doc.setdefault("channel", None)
        result = await self.coll.insert_one(doc)
        doc["id"] = str(result.inserted_id)
        return doc

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------
    async def get_by_id(self, doc_id: str) -> dict[str, Any] | None:
        try:
            oid = ObjectId(doc_id)
        except Exception:
            return None
        row = await self.coll.find_one({"_id": oid})
        if row:
            row["id"] = str(row.pop("_id"))
        return row

    async def list_by_user(
        self,
        user_id: str,
        limit: int = 20,
        skip: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Paginated list for a specific user, newest first."""
        query: dict[str, Any] = {"user_id": user_id}
        total = await self.coll.count_documents(query)
        cursor = (
            self.coll.find(query)
            .sort("created_at", -1)
            .skip(skip)
            .limit(limit)
        )
        items = []
        async for row in cursor:
            row["id"] = str(row.pop("_id"))
            items.append(row)
        return items, total

    # ------------------------------------------------------------------
    # Update
    # ------------------------------------------------------------------
    async def patch_content(
        self,
        doc_id: str,
        *,
        content: str,
        title: str | None = None,
    ) -> bool:


        try:
            oid = ObjectId(doc_id)
        except Exception:
            return False
        update: dict[str, Any] = {
            "content_final": content,
            "edited_at": _now(),
        }
        if title is not None:
            update["title"] = title
        result = await self.coll.update_one(
            {"_id": oid},
            {"$set": update},
        )
        return result.matched_count > 0

    # ------------------------------------------------------------------
    # Feedback
    # ------------------------------------------------------------------
    async def set_feedback(
        self,
        doc_id: str,
        *,
        rating: str | None,
        comment: str | None = None,
    ) -> dict[str, Any] | None:
        """Persist Sales' thumbs-up/down on a single generated draft.

        Mirrors ``messages_repo.set_feedback``: pass ``rating=None``
        to clear the field via ``$unset`` so the dashboard query
        (``feedback.rating`` exists) treats the row as un-rated.
        Returns the updated row, or ``None`` if the id is invalid.
        """
        try:
            oid = ObjectId(doc_id)
        except Exception:
            return None
        if rating is None:
            await self.coll.update_one(
                {"_id": oid},
                {"$unset": {"feedback": ""}},
            )
        else:
            now = _now()
            await self.coll.update_one(
                {"_id": oid},
                {
                    "$set": {
                        "feedback": {
                            "rating": rating,
                            "comment": comment,
                            "at": now,
                        }
                    }
                },
            )
        return await self.get_by_id(doc_id)

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------
    async def delete(self, doc_id: str) -> bool:
        try:
            oid = ObjectId(doc_id)
        except Exception:
            return False
        result = await self.coll.delete_one({"_id": oid})
        return result.deleted_count > 0


# Singleton for import convenience.
generated_contents_repo = GeneratedContentsRepo()
