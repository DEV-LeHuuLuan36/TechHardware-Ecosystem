


from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from bson import ObjectId

from repositories.base import BaseRepository


class MessagesRepository(BaseRepository):
    """Thin wrapper around the ``messages`` collection."""

    def __init__(self) -> None:
        super().__init__("messages")

    async def create(self, data: dict[str, Any]) -> dict[str, Any]:
        """Insert one assistant message and return the row with id."""
        data.setdefault("created_at", datetime.utcnow())
        return await super().create(data)

    async def get_by_id(self, doc_id: str) -> Optional[dict[str, Any]]:
        return await super().get_by_id(doc_id)

    async def set_feedback(
        self,
        message_id: str,
        *,
        rating: Optional[str],
        comment: Optional[str],
        suggested_answer: Optional[str] = None,
        reviewer: Optional[str] = None,
        expected_version: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """Persist Sales' thumbs-up/down on a single assistant answer.

        Pass ``rating=None`` to clear the existing feedback (e.g.
        when the user un-clicks a thumbs-up). The stored shape keeps
        the current vote plus a ``history`` list so edits never delete
        prior versions or multiply the vote count.
        """
        try:
            oid = ObjectId(message_id)
        except Exception:
            return None
        current = await self.collection.find_one({"_id": oid})
        if current is None:
            return None
        prev = current.get("feedback") or {}
        prev_version = int(prev.get("version") or 0)
        if expected_version is not None and prev_version != expected_version:
            raise ValueError(f"version_conflict:{prev_version}")
        history = list(prev.get("history") or [])
        if prev.get("rating") in ("up", "down"):
            history.append({
                "rating": prev.get("rating"),
                "comment": prev.get("comment"),
                "suggested_answer": prev.get("suggested_answer"),
                "reviewer": prev.get("reviewer"),
                "at": prev.get("at"),
                "version": prev_version,
            })
        if rating is None:
            await self.collection.update_one(
                {"_id": oid},
                {"$unset": {"feedback": ""}},
            )
        else:
            now = datetime.utcnow()
            await self.collection.update_one(
                {"_id": oid},
                {
                    "$set": {
                        "feedback": {
                            "rating": rating,
                            "comment": comment,
                            "suggested_answer": suggested_answer,
                            "reviewer": reviewer,
                            "at": now,
                            "version": prev_version + 1,
                            "history": history[-20:],
                        }
                    }
                },
            )
        return await self.get_by_id(message_id)

    async def list_recent_for_user(
        self, user_id: str, *, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return recent messages for a single user (helper for tests / FE)."""
        return await self.get_all(
            query={"user_id": str(user_id)},
            limit=limit,
            sort_by="created_at",
            descending=True,
        )


messages_repo = MessagesRepository()

__all__ = ["MessagesRepository", "messages_repo"]
