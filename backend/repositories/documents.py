"""Repositories for T1.2 Document Lifecycle.

Collections:
- ``documents``           — logical document (title, file_type, group_id, ...)
- ``document_versions``   — one row per upload iteration (Draft → ... → Approved)
- ``approval_records``    — append-only log of state transitions
- ``audit_logs``          — cross-cutting audit trail for SYSTEM_ADMIN review

All four collections are MongoDB-native (no ORM). Repositories expose a
narrower surface than ``BaseRepository`` so that the lifecycle service
cannot accidentally mutate fields it shouldn't.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from bson import ObjectId

from repositories.base import BaseRepository


class DocumentRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("documents")

    async def list_all(self, *, limit: int = 100) -> List[Dict[str, Any]]:
        return await self.get_all(limit=limit, sort_by="created_at", descending=True)

    async def set_latest_version(
        self, doc_id: str, *, version_no: int, status: str
    ) -> Optional[Dict[str, Any]]:
        """Atomically update ``latest_version_no`` and ``latest_status``.

        Called by the lifecycle service after a new version is created
        (Draft) or after a transition (PendingApproval / Approved / ...).
        """
        try:
            oid = ObjectId(doc_id)
        except Exception:
            return None
        await self.collection.update_one(
            {"_id": oid},
            {"$set": {"latest_version_no": version_no, "latest_status": status}},
        )
        return await self.get_by_id(doc_id)

    async def get_by_group(self, group_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        return await self.get_all(query={"group_id": group_id}, limit=limit)


class DocumentVersionRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("document_versions")

    async def list_for_document(self, doc_id: str) -> List[Dict[str, Any]]:
        # T1.2 lifecycle stores ``document_id`` as a STRING (schema is
        # ``str``). Earlier versions queried by ObjectId and silently
        # returned empty lists, which made ``create_new_version``
        # produce ``version_no=1`` instead of incrementing.
        return await self.get_all(
            query={"document_id": doc_id},
            limit=500,
            sort_by="version_no",
            descending=True,
        )

    async def get_one(self, doc_id: str, version_id: str) -> Optional[Dict[str, Any]]:
        try:
            oid_ver = ObjectId(version_id)
        except Exception:
            return None
        return await super().get_one(
            {"_id": oid_ver, "document_id": doc_id}
        )

    async def count_versions(self, doc_id: str) -> int:
        # Stored as string; query by string.
        return await self.collection.count_documents({"document_id": doc_id})

    async def supersede_previous_approved(
        self, doc_id: str, *, except_version_id: str
    ) -> int:
        """Mark every Approved version of ``doc_id`` other than ``except_version_id``
        as ``Superseded``. Returns the number of documents updated.
        """
        try:
            oid_exc = ObjectId(except_version_id)
        except Exception:
            return 0
        res = await self.collection.update_many(
            {
                "document_id": doc_id,
                "status": "Approved",
                "_id": {"$ne": oid_exc},
            },
            {"$set": {"status": "Superseded", "superseded_at": datetime.utcnow()}},
        )
        return res.modified_count

    async def update_status(
        self, version_id: str, *, status: str, extra: Optional[Dict[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        try:
            oid = ObjectId(version_id)
        except Exception:
            return None
        fields: Dict[str, Any] = {"status": status}
        if extra:
            fields.update(extra)
        await self.collection.update_one({"_id": oid}, {"$set": fields})
        return await self.get_by_id(version_id)


class ApprovalRecordRepository(BaseRepository):
    def __init__(self) -> None:
        super().__init__("approval_records")

    async def list_for_document(self, doc_id: str) -> List[Dict[str, Any]]:
        # ``document_id`` is stored as a string in this collection
        # (matches the ApprovalRecordResponse schema).
        return await self.get_all(
            query={"document_id": doc_id}, limit=500, sort_by="created_at", descending=True
        )

    async def list_for_version(self, version_id: str) -> List[Dict[str, Any]]:
        # ``version_id`` is stored as a string in this collection.
        return await self.get_all(
            query={"version_id": version_id}, limit=100, sort_by="created_at", descending=True
        )


class AuditLogRepository(BaseRepository):
    """Append-only audit trail.

    ``AuditLog`` rows are written from the lifecycle service via ``record()``
    and never updated or deleted by application code. SYSTEM_ADMIN reads
    them via the ``/audit-logs`` API.
    """

    def __init__(self) -> None:
        super().__init__("audit_logs")

    async def list_recent(self, *, limit: int = 100) -> List[Dict[str, Any]]:
        return await self.get_all(limit=limit, sort_by="created_at", descending=True)

    async def list_for_target(
        self, *, target_type: str, target_id: str, limit: int = 100
    ) -> List[Dict[str, Any]]:
        return await self.get_all(
            query={"target_type": target_type, "target_id": str(target_id)},
            limit=limit,
            sort_by="created_at",
            descending=True,
        )


document_repo = DocumentRepository()
document_version_repo = DocumentVersionRepository()
approval_record_repo = ApprovalRecordRepository()
audit_log_repo = AuditLogRepository()
