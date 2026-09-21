"""T4.2 — Repository for ``generated_contents`` collection.

Provides CRUD operations for AI-generated content drafts saved by Sales
(UC-I03 + UC-I04).  The collection stores both the raw LLM output
(``content_generated``) and the Sales-edited version (``content_final``),
which allows T5.2 to compute an objective "AI-edit rate" metric.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from bson import ObjectId
from pymongo.collection import Collection
from pymongo.database import Database


def _now() -> datetime:
    return datetime.utcnow()


class GeneratedContentsRepo:
    def __init__(self, db: Database | None = None) -> None:
        if db is not None:
            self._coll: Collection = db["generated_contents"]
        else:
            # Lazy binding so the module can be imported before the DB is up.
            self._coll: Collection | None = None

    @property
    def coll(self) -> Collection:
        if self._coll is None:
            from core.database import get_database
            db = get_database()
            if db is None:
                raise RuntimeError("database not available")
            self._coll = db["generated_contents"]
        return self._coll

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------
    def create(self, doc: dict[str, Any]) -> dict[str, Any]:
        """Insert one generated-content record.

        Returns the inserted document with ``_id`` as a string in ``id``.
        """
        doc.setdefault("created_at", _now())
        doc.setdefault("edited_at", None)
        doc.setdefault("content_final", None)
        doc.setdefault("warnings", [])
        doc.setdefault("prompt_tokens", None)
        doc.setdefault("completion_tokens", None)
        doc.setdefault("model_used", None)
        doc.setdefault("snapshot_version", 0)
        result = self.coll.insert_one(doc)
        doc["id"] = str(result.inserted_id)
        return doc

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------
    def get_by_id(self, doc_id: str) -> dict[str, Any] | None:
        try:
            oid = ObjectId(doc_id)
        except Exception:
            return None
        row = self.coll.find_one({"_id": oid})
        if row:
            row["id"] = str(row.pop("_id"))
        return row

    def list_by_user(
        self,
        user_id: str,
        limit: int = 20,
        skip: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Paginated list for a specific user, newest first."""
        query: dict[str, Any] = {"user_id": user_id}
        total = self.coll.count_documents(query)
        cursor = (
            self.coll.find(query)
            .sort("created_at", -1)
            .skip(skip)
            .limit(limit)
        )
        items = []
        for row in cursor:
            row["id"] = str(row.pop("_id"))
            items.append(row)
        return items, total

    # ------------------------------------------------------------------
    # Update
    # ------------------------------------------------------------------
    def patch_content(
        self,
        doc_id: str,
        *,
        content: str,
        title: str | None = None,
    ) -> bool:
        """Update ``content_final`` and ``edited_at`` (UC-I04).

        Does NOT touch ``content_generated``.
        """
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
        result = self.coll.update_one(
            {"_id": oid},
            {"$set": update},
        )
        return result.matched_count > 0

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------
    def delete(self, doc_id: str) -> bool:
        try:
            oid = ObjectId(doc_id)
        except Exception:
            return False
        result = self.coll.delete_one({"_id": oid})
        return result.deleted_count > 0


# Singleton for import convenience.
generated_contents_repo = GeneratedContentsRepo()
