"""T3.1 — Repository for the ``context_builds`` collection.

Schema mirrors PHAN_TICH_THIET_KE_v2.md §6.2:

    {
      _id, created_at,
      snapshot_version,
      mode,                       # "FULL_CONTEXT" | "DOS_RAG" | "NO_DATA"
      token_budget,               # B_EFF at the time of build
      tokens_used,                # sum of tokens in C
      segments: [
          {
            source_type,          # "doc" | "product" | "policy" | "fact"
            source_id,
            version_no,           # never null for included segments (NFR-06)
            original_order_index, # monotonic in the build output
            token_count,
          }
      ],
      build_latency_ms,
      query,
      F_size, R_size, P_size, D_size,
      policy_snapshots: [      # T4.1 BR-10 fix — immutable snapshot
          { policy_id, version_no, title, approved_at, tiers }
      ],
    }

``context_builds`` is append-only. The CAA orchestrator writes one row
per ``build_context`` call so every AI message downstream can be
traced back to the exact prompt that produced it (BR-10 / BR-12).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from bson import ObjectId

from repositories.base import BaseRepository


class ContextBuildRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("context_builds")

    async def list_recent(self, *, limit: int = 100) -> List[Dict[str, Any]]:
        return await self.get_all(limit=limit, sort_by="created_at", descending=True)

    async def list_for_snapshot(
        self, snapshot_version: int, *, limit: int = 100
    ) -> List[Dict[str, Any]]:
        return await self.get_all(
            query={"snapshot_version": int(snapshot_version)},
            limit=limit,
            sort_by="created_at",
            descending=False,
        )

    async def get_by_build_id(self, build_id: str) -> Optional[Dict[str, Any]]:
        """Return the context_build row for the given ``context_build_id``.

        The message row carries ``context_build_id`` (string form of the
        ``_id``), so this lookup is a straight equality match. Returns
        ``None`` when the id has been freed or is malformed. The id is
        a raw ObjectId hex; non-hex input short-circuits to ``None``.
        """
        try:
            oid = ObjectId(build_id)
        except Exception:
            return None
        doc = await self.collection.find_one({"_id": oid})
        return self._convert_id(doc)


context_build_repo = ContextBuildRepository()
