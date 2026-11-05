"""Cleanup of orphaned and synthetic test documents.

The document library accumulates rows that no data session owns:
synthetic load-test fixtures (``synthetic_dos_rag_*.md``), legacy
ingest drafts that were never bound to a session, and documents whose
versions were removed. They clutter the ``/documents`` screen and make
the session-scoped counts meaningless.

This module owns the detection and the removal so the rule lives in
one place instead of being re-implemented per caller.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from bson import ObjectId

from core.config import settings
from core.database import get_database

logger = logging.getLogger(__name__)

#: Titles created by the synthetic DoS / RAG load-test fixtures. They
#: never belong to a real data session and are safe to drop.
SYNTHETIC_TITLE_PREFIXES = ("synthetic_dos_rag_",)


def _is_synthetic_title(title: Optional[str]) -> bool:
    name = (title or "").strip().lower()
    return any(name.startswith(prefix) for prefix in SYNTHETIC_TITLE_PREFIXES)


def _resolve_upload_path(raw_path: str) -> Optional[Path]:
    """Map a stored ``file_path`` to a real path on disk.

    Uploaded documents store either an absolute path or a path relative
    to the upload directory. Both must resolve before we delete it.
    """
    candidate = Path(raw_path)
    if candidate.is_absolute():
        return candidate if candidate.is_file() else None
    for root in (Path(settings.UPLOAD_DIR), Path(settings.UPLOAD_DIR).parent):
        resolved = root / candidate
        if resolved.is_file():
            return resolved
    return None


async def find_orphan_documents() -> List[Dict[str, Any]]:
    """Return the documents that qualify for cleanup.

    A document is an orphan when it is EITHER a synthetic load-test
    fixture OR it owns no data session and no knowledge group while
    carrying nothing usable: either no version row at all, or only a
    draft whose source file has been removed from disk. Manually
    uploaded drafts that still have their file are left alone.
    """
    db = get_database()
    docs_col = db["documents"]
    versions_col = db["document_versions"]

    orphans: List[Dict[str, Any]] = []
    async for doc in docs_col.find({}):
        doc_id = str(doc["_id"])
        version_count = await versions_col.count_documents(
            {"document_id": doc_id}
        )
        if _is_synthetic_title(doc.get("title")):
            orphans.append({
                "id": doc_id,
                "title": doc.get("title"),
                "reason": "synthetic",
                "version_count": version_count,
            })
            continue
        if version_count:
            if doc.get("docx_session_id") or doc.get("group_id"):
                continue
            if not await _has_missing_source_file(doc_id):
                continue
            orphans.append({
                "id": doc_id,
                "title": doc.get("title"),
                "reason": "missing_source_file",
                "version_count": version_count,
            })
            continue
        if doc.get("docx_session_id"):
            continue
        orphans.append({
            "id": doc_id,
            "title": doc.get("title"),
            "reason": "no_versions",
            "version_count": 0,
        })
    return orphans


async def _has_missing_source_file(doc_id: str) -> bool:
    """True when every version of the document lost its source file."""
    db = get_database()
    versions_col = db["document_versions"]
    saw_version = False
    async for version in versions_col.find(
        {"document_id": doc_id}, {"file_path": 1}
    ):
        saw_version = True
        raw_path = version.get("file_path")
        if raw_path and _resolve_upload_path(raw_path) is not None:
            return False
    return saw_version


async def purge_orphan_documents(
    *, actor: Optional[Dict[str, Any]] = None, dry_run: bool = False
) -> Dict[str, Any]:
    """Delete orphan documents together with their versions and files.

    Returns a summary with the removed document titles so the caller
    can report what was purged.
    """
    db = get_database()
    docs_col = db["documents"]
    versions_col = db["document_versions"]

    orphans = await find_orphan_documents()
    if not orphans:
        return {
            "removed_documents": 0,
            "removed_versions": 0,
            "removed_files": 0,
            "details": [],
        }

    removed_versions = 0
    removed_files = 0
    details: List[Dict[str, Any]] = []

    for orphan in orphans:
        doc_id = orphan["id"]
        if dry_run:
            details.append(orphan)
            continue

        file_paths: Set[str] = set()
        async for version in versions_col.find(
            {"document_id": doc_id}, {"file_path": 1}
        ):
            path = version.get("file_path")
            if path:
                file_paths.add(path)

        version_result = await versions_col.delete_many({"document_id": doc_id})
        removed_versions += version_result.deleted_count
        await db["approval_records"].delete_many({"document_id": doc_id})
        await db["knowledge_items"].delete_many({"document_id": doc_id})
        await docs_col.delete_one({"_id": ObjectId(doc_id)})

        for raw_path in file_paths:
            resolved = _resolve_upload_path(raw_path)
            if resolved is None:
                continue
            try:
                resolved.unlink()
                removed_files += 1
            except OSError as exc:
                logger.warning(
                    "purge_orphan_documents: cannot delete %s: %s", resolved, exc
                )

        details.append(orphan)

    if not dry_run:
        logger.info(
            "purge_orphan_documents: removed %s documents / %s versions / %s files",
            len(details), removed_versions, removed_files,
        )
        try:
            from services.knowledge_builder import knowledge_builder
            await knowledge_builder.rebuild()
        except Exception as exc:
            logger.warning("purge_orphan_documents: snapshot rebuild failed: %s", exc)

    return {
        "removed_documents": len(details),
        "removed_versions": removed_versions,
        "removed_files": removed_files,
        "details": details,
    }


#: Backwards-compatible alias for callers that use the shorter name.
purge_garbage_documents = purge_orphan_documents
