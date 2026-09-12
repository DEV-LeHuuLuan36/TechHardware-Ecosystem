from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from typing import List, Optional
from datetime import datetime
from repositories.knowledge import group_repo, prompt_repo, knowledge_item_repo, document_repo
from services.knowledge import knowledge_service
from schemas import (
    KnowledgeGroupCreate, KnowledgeGroupResponse,
    KnowledgePromptCreate, KnowledgePromptResponse,
    KnowledgeMatrixResponse, KnowledgeItemResponse
)
from core.security import require_staff_or_admin

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

@router.get("/groups", response_model=List[KnowledgeGroupResponse])
async def list_groups():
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
async def list_prompts():
    prompts = await prompt_repo.get_all(limit=100)
    return [KnowledgePromptResponse(**p) for p in prompts]

@router.post("/prompts", response_model=KnowledgePromptResponse, status_code=status.HTTP_201_CREATED)
async def create_prompt(prompt_in: KnowledgePromptCreate, user: dict = Depends(require_staff_or_admin)):
    data = prompt_in.model_dump()
    data["created_at"] = datetime.utcnow()
    created = await prompt_repo.create(data)
    return KnowledgePromptResponse(**created)

@router.get("/matrix/{group_id}", response_model=KnowledgeMatrixResponse)
async def get_matrix(group_id: str):
    return await knowledge_service.generate_matrix(group_id)

@router.get("/matrix/{group_id}/export/excel")
async def export_matrix_excel(group_id: str):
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
