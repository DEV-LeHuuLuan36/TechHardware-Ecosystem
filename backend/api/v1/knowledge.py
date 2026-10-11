from fastapi import APIRouter, Depends, HTTPException, status
from typing import Any, Dict, List
from datetime import datetime
from repositories.knowledge import group_repo as _group_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from services.knowledge_builder import knowledge_builder
from schemas import (
    KnowledgeGroupResponse,
    KnowledgeSnapshotResponse, KnowledgeSnapshotVersionsResponse,
)
from core.security import get_current_user
from core.rbac import Role, require_role

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

# ---------------------------------------------------------------------------
# GET  /knowledge/groups
#     List the available knowledge groups. DocumentManager uses this
#     to resolve the canonical group id when uploading a new document;
#     the AI context builder reads the same collection when it walks
#     included_doc_versions during a snapshot rebuild.
#
# GET  /knowledge/rebuild
#     Force a rebuild of the knowledge snapshot.
#
# GET  /knowledge/snapshot
#     Return the most recent knowledge snapshot.
#
# GET  /knowledge/snapshot/versions
#     Debug helper that lists all known snapshot versions, newest first.
#
# The legacy doc×prompt matrix endpoints (matrix, items/generate-one,
# items/missing-pairs, items/all-pairs, generate/{group_id}, excel
# export, prompts CRUD) were removed together with the legacy matrix
# tab — the production AI context builder reads from
# document_versions / discount_policies / products and never consumed
# the ``knowledge_items`` collection that the matrix rendered.
# ---------------------------------------------------------------------------


@router.get("/groups", response_model=List[KnowledgeGroupResponse])
async def list_groups(
    _user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
):
    """List every knowledge group with its document_count field filled in."""
    from repositories.documents import document_repo

    groups = await _group_repo.get_all(limit=100)
    res = []
    for g in groups:
        count = await document_repo.count({"group_id": g["id"]})
        g["document_count"] = count
        res.append(KnowledgeGroupResponse(**g))
    return res


@router.post("/rebuild", response_model=KnowledgeSnapshotResponse)
async def rebuild_snapshot(
    user: dict = Depends(require_role(Role.SYSTEM_ADMIN, Role.SALES_MANAGER)),
):
    """Force a rebuild of the knowledge snapshot."""

    try:
        snapshot = await knowledge_builder.rebuild()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"rebuild failed: {exc}",
        )
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="rebuild returned no snapshot",
        )
    return KnowledgeSnapshotResponse(**snapshot)


@router.get("/snapshot", response_model=KnowledgeSnapshotResponse)
async def get_snapshot(user: dict = Depends(get_current_user)):
    """Return the most recent knowledge snapshot."""

    snapshot = await knowledge_builder.get_latest()
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="no knowledge snapshot exists yet; POST /knowledge/rebuild",
        )
    return KnowledgeSnapshotResponse(**snapshot)


@router.get("/snapshot/versions", response_model=KnowledgeSnapshotVersionsResponse)
async def list_snapshot_versions(user: dict = Depends(get_current_user)):
    """List every snapshot version, newest first."""

    versions = await knowledge_snapshot_repo.list_versions(limit=200)
    return KnowledgeSnapshotVersionsResponse(
        versions=versions,
        latest=versions[0] if versions else None,
    )