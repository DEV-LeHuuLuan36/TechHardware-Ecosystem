"""T2.2: Repository for the ``knowledge_snapshots`` collection.

Schema (mirrors ``PHAN_TICH_THIET_KE_v2.md`` §6.2):

    {
      _id, snapshot_version,           # monotonically increasing; one row per rebuild
      built_at,
      included_doc_versions: [
          { doc_id, version_id, version_no, title, token_count }
      ],
      included_policy_versions: [
          { policy_id, version_no }
      ],
      product_data_hash,               # SHA-256 of sorted products snapshot
      total_tokens,                    # sum of token_count across included docs
    }

This collection is the contract between the Knowledge layer (T2.2)
and the Context Assembly Algorithm (T3.1). Every ``Message`` produced
by the AI copilot (T3.x) will reference one ``snapshot_version`` so we
can answer "what data did the model see when it answered this?".
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from repositories.base import BaseRepository


class KnowledgeSnapshotRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("knowledge_snapshots")

    async def get_latest(self) -> Optional[Dict[str, Any]]:
        """Return the snapshot with the highest ``snapshot_version``."""
        doc = await self.collection.find_one({}, sort=[("snapshot_version", -1)])
        return self._convert_id(doc)

    async def get_by_version(self, version: int) -> Optional[Dict[str, Any]]:
        doc = await self.collection.find_one({"snapshot_version": version})
        return self._convert_id(doc)

    async def list_versions(self, *, limit: int = 50) -> List[int]:
        """Return snapshot versions, newest first (debugging helper)."""
        cursor = self.collection.find(
            {}, projection={"snapshot_version": 1, "_id": 0}
        ).sort("snapshot_version", -1).limit(limit)
        versions: List[int] = []
        async for d in cursor:
            versions.append(int(d["snapshot_version"]))
        return versions


knowledge_snapshot_repo = KnowledgeSnapshotRepository()
