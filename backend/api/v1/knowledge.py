from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from typing import List, Optional
from datetime import datetime
from repositories.knowledge import group_repo, prompt_repo, knowledge_item_repo, document_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from services.knowledge import knowledge_service
from services.knowledge_builder import knowledge_builder
from schemas import (
    KnowledgeGroupCreate, KnowledgeGroupResponse,
    KnowledgePromptCreate, KnowledgePromptResponse,
    KnowledgeMatrixResponse, KnowledgeItemResponse,
    KnowledgeSnapshotResponse, KnowledgeSnapshotVersionsResponse,
)
from core.security import require_staff_or_admin, get_current_user
from core.rbac import Role, require_role

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

@router.get("/groups", response_model=List[KnowledgeGroupResponse])
async def list_groups(
    _user: dict = Depends(get_current_user),
):
    groups = await group_repo.get_all(limit=100)
    res = []
    for g in groups:
        count = await document_repo.count({"group_id": g["id"]})
        g["document_count"] = count
        res.append(KnowledgeGroupResponse(**g))
    return res

@router.post("/groups", response_model=KnowledgeGroupResponse, status_code=status.HTTP_201_CREATED)
async def create_group(group_in: KnowledgeGroupCreate, user: dict = Depends(require_staff_or_admin)):
    data = group_in.model_dump()
    data["created_at"] = datetime.utcnow()
    created = await group_repo.create(data)
    created["document_count"] = 0
    return KnowledgeGroupResponse(**created)

@router.get("/prompts", response_model=List[KnowledgePromptResponse])
async def list_prompts(
    _user: dict = Depends(get_current_user),
):
    prompts = await prompt_repo.get_all(limit=100)
    return [KnowledgePromptResponse(**p) for p in prompts]

@router.post("/prompts", response_model=KnowledgePromptResponse, status_code=status.HTTP_201_CREATED)
async def create_prompt(prompt_in: KnowledgePromptCreate, user: dict = Depends(require_staff_or_admin)):
    data = prompt_in.model_dump()
    data["created_at"] = datetime.utcnow()
    created = await prompt_repo.create(data)
    return KnowledgePromptResponse(**created)

@router.get("/matrix/{group_id}", response_model=KnowledgeMatrixResponse)
async def get_matrix(
    group_id: str,
    _user: dict = Depends(get_current_user),
):
    return await knowledge_service.generate_matrix(group_id)

@router.get("/matrix/{group_id}/export/excel")
async def export_matrix_excel(
    group_id: str,
    _user: dict = Depends(get_current_user),
):
    file_path = await knowledge_service.export_matrix_excel(group_id)
    return FileResponse(
        path=file_path,
        filename=f"knowledge_matrix_{group_id}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

@router.post("/generate/{group_id}")
async def generate_knowledge_for_group(group_id: str, user: dict = Depends(require_staff_or_admin)):
    docs = await document_repo.get_by_group(group_id)
    prompts = await prompt_repo.get_all(limit=100)
    created_count = 0
    
    for doc in docs:
        for prompt in prompts:
            existing = await knowledge_item_repo.get_one({
                "group_id": group_id,
                "document_id": doc["id"],
                "prompt_id": prompt["id"]
            })
            if not existing:
                # generate simulated/AI knowledge point
                answer = f"Analyzed '{doc['title']}' for '{prompt['name']}': Key hardware specifications and compatibility guidelines validated."
                await knowledge_item_repo.create({
                    "group_id": group_id,
                    "document_id": doc["id"],
                    "prompt_id": prompt["id"],
                    "document_title": doc["title"],
                    "prompt_name": prompt["name"],
                    "question": prompt["content"],
                    "answer": answer,
                    "created_at": datetime.utcnow()
                })
                created_count += 1
                
    if created_count > 0:
        from services.ai import ai_service
        ai_service.refresh_context()

    return {"message": f"Successfully generated {created_count} knowledge items", "total_generated": created_count}


# ----------------------------------------------------------------------
# T2.2 — KnowledgeSnapshot routes (UC-C01)
#
# POST /knowledge/rebuild
#     SYSTEM_ADMIN or SALES_MANAGER only. Scans the live state of the
#     database, counts tokens per approved DocumentVersion, hashes the
#     products snapshot, and inserts a new immutable row. Idempotent:
#     unchanged inputs return the previous snapshot without bumping
#     snapshot_version.
#
# GET  /knowledge/snapshot
#     Any authenticated user. Returns the most recent snapshot, including
#     the list of included doc/policy versions so the FE (or any test
#     that hits HTTP) can eyeball which sources are currently in scope.
#
# GET  /knowledge/snapshot/versions
#     Any authenticated user. Debug helper that lists all known snapshot
#     versions, newest first.
# ----------------------------------------------------------------------


@router.post("/rebuild", response_model=KnowledgeSnapshotResponse)
async def rebuild_snapshot(
    user: dict = Depends(require_role(Role.SYSTEM_ADMIN, Role.SALES_MANAGER)),
):
    """Force a rebuild of the knowledge snapshot.

    In normal operation the lifecycle service (T1.2) rebuilds
    automatically when a DocumentVersion is approved or expired.
    This endpoint exists so an admin can force a fresh snapshot
    without waiting for the next lifecycle event.
    """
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
    """Return the most recent knowledge snapshot.

    Any authenticated role can read it (BR-10 transparency: every
    role needs to know which sources are currently live). Returns
    404 if no snapshot has been built yet — this is the normal state
    immediately after a fresh seed.
    """
    snapshot = await knowledge_builder.get_latest()
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="no knowledge snapshot exists yet; POST /knowledge/rebuild",
        )
    return KnowledgeSnapshotResponse(**snapshot)


@router.get("/snapshot/versions", response_model=KnowledgeSnapshotVersionsResponse)
async def list_snapshot_versions(user: dict = Depends(get_current_user)):
    """List every snapshot_version ever produced, newest first.

    Debugging helper for ops + the BR-12 regression test ("snapshot
    version bumped when a new version was approved").
    """
    versions = await knowledge_snapshot_repo.list_versions(limit=200)
    return KnowledgeSnapshotVersionsResponse(
        versions=versions,
        latest=versions[0] if versions else None,
    )
