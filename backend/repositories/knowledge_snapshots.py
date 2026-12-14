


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
