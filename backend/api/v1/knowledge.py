from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from typing import List, Optional
from datetime import datetime
from repositories.knowledge import group_repo, prompt_repo, knowledge_item_repo, document_repo
from repositories.knowledge_snapshots import knowledge_snapshot_repo
from repositories.documents import document_version_repo
from services.knowledge import knowledge_service
from services.knowledge_builder import knowledge_builder
from services.llm_gateway import LLMRequest, llm_gateway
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
    _user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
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
    _user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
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
    _user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
):
    return await knowledge_service.generate_matrix(group_id)

@router.get("/matrix/{group_id}/export/excel")
async def export_matrix_excel(
    group_id: str,
    _user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
):
    file_path = await knowledge_service.export_matrix_excel(group_id)
    return FileResponse(
        path=file_path,
        filename=f"knowledge_matrix_{group_id}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

@router.post("/generate/{group_id}")
async def generate_knowledge_for_group(group_id: str, user: dict = Depends(require_staff_or_admin)):
    """Generate one Draft knowledge item per (document, prompt) pair.

    Iteration order is the document's ``created_at`` then the prompt's
    ``created_at`` so re-running yields the same missing-pair list.
    Items that already exist (any status) are skipped — this is the
    idempotency contract documented in master context K.4.

    Per K.4 the items are written with ``status="Draft"`` so the
    snapshot builder excludes them until a future approval flow
    flips them to ``Approved``. The LLM is called once per pair; we
    do NOT fan out multiple calls inside one HTTP request.
    """
    docs = await document_repo.get_by_group(group_id)
    prompts = await prompt_repo.get_all(limit=100)
    if not docs or not prompts:
        return {
            "message": "no documents or prompts in this group",
            "total_generated": 0,
        }

    created_count = 0
    skipped_existing = 0
    llm_unavailable = 0

    # Iterate deterministically so repeated runs are stable.
    for doc in sorted(docs, key=lambda d: str(d.get("created_at") or "")):
        for prompt in sorted(prompts, key=lambda p: str(p.get("created_at") or "")):
            existing = await knowledge_item_repo.get_one({
                "group_id": group_id,
                "document_id": doc["id"],
                "prompt_id": prompt["id"],
            })
            if existing:
                skipped_existing += 1
                continue

            # Single LLM call per pair — composed prompt + system rules
            # below; the response becomes the cell answer.
            doc_text = (doc.get("content") or doc.get("title") or "")[:1500]
            prompt_content = prompt.get("content") or prompt.get("name") or ""
            user_msg = (
                f"[TÀI LIỆU]\n{doc_text}\n\n"
                f"[CHỦ ĐỀ PHÂN TÍCH]\n{prompt_content}\n\n"
                "Hãy trả lời ngắn gọn bằng tiếng Việt (tối đa 6 câu). "
                "Không bịa thông số; nếu tài liệu không đủ dữ liệu, nói rõ."
            )
            sys_msg = (
                "Bạn là trợ lý SME hỗ trợ admin kho tri thức thiết bị công nghệ nguyên bộ. "
                "Trả lời dựa trên tài liệu được cung cấp; không bịa số liệu."
            )
            llm_result = await llm_gateway.ask(LLMRequest(
                messages=[
                    {"role": "system", "content": sys_msg},
                    {"role": "user", "content": user_msg},
                ],
                num_predict=400,
                timeout_seconds=300,
            ))
            if llm_result.ok and llm_result.answer:
                answer = llm_result.answer.strip()
            else:
                # FALLBACK: keep a stub so the matrix still has rows.
                answer = (
                    f"[Tạm thời chưa sinh được nội dung cho '{doc.get('title')}' - "
                    f"chủ đề '{prompt.get('name')}'] (LLM: "
                    f"{llm_result.error_class or 'unavailable'})."
                )
                llm_unavailable += 1

            await knowledge_item_repo.create({
                "group_id": group_id,
                "document_id": doc["id"],
                "prompt_id": prompt["id"],
                "document_title": doc["title"],
                "prompt_name": prompt["name"],
                "question": prompt_content,
                "answer": answer,
                "status": "Draft",
                "created_at": datetime.utcnow(),
            })
            created_count += 1

    # Only one knowledge_snapshot per call; the existing snapshot is kept
    # if one already exists. Snapshots never include Draft items, so
    # nothing changes for the snapshot until a future approval flow.

    return {
        "message": f"Successfully generated {created_count} knowledge items",
        "total_generated": created_count,
        "skipped_existing": skipped_existing,
        "llm_unavailable_count": llm_unavailable,
    }


# ----------------------------------------------------------------------
                                   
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
