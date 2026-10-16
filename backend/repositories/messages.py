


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
    ) -> Optional[dict[str, Any]]:
        """Persist Sales' thumbs-up/down on a single assistant answer.

        Pass ``rating=None`` to clear the existing feedback (e.g.
        when the user un-clicks a thumbs-up). The stored shape is
        always either a full feedback object with ``rating`` +
        ``at``, or absent entirely. The Quality Dashboard counts only
        messages where ``feedback.rating`` is set, so a clear returns
        the message to the un-rated pool and immediately drops the
        "useful rate" contribution.
        """
        try:
            oid = ObjectId(message_id)
        except Exception:
            return None
        if rating is None:
            # Clear: drop the field entirely. We use $unset (not a
            # $set of null) so the dashboard query (`feedback.rating`
            # exists) treats it as un-rated.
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
                            "at": now,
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
