"""T4.1 — Persistence for assistant ``messages``.

Every successful ``POST /api/assistant/ask`` writes one row to the
``messages`` collection so the FE CitationPanel can fetch the
citations later (``GET /messages/{id}/citations``, UC-I02) and Sales
can submit thumbs-up/down feedback
(``POST /messages/{id}/feedback``, UC-I06).

The collection is append-only with one exception: a single ``$set`` on
the ``feedback`` sub-document. No other field is mutated.

The repository deliberately keeps the surface narrow (no ``update``/
``delete`` exposed) so the assistant endpoint cannot accidentally
rewrite an answer or a citation row.
"""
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
        rating: str,
        comment: Optional[str],
    ) -> Optional[dict[str, Any]]:
        """Persist feedback on a single message (UC-I06).

        Returns the updated row, or ``None`` if the message does not
        exist. A feedback entry overwrites any prior entry — we
        intentionally keep only the latest rating to match the FE UX
        (toggling thumbs-up clears a previous thumbs-down).
        """
        try:
            oid = ObjectId(message_id)
        except Exception:
            return None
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
