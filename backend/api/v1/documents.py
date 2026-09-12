from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status
from typing import List, Optional
import os
import shutil
from datetime import datetime
from core.config import settings
from core.security import require_staff_or_admin
from repositories.knowledge import document_repo
from services.knowledge import knowledge_service
from schemas import DocumentResponse

router = APIRouter(prefix="/documents", tags=["documents"])

@router.get("/", response_model=List[DocumentResponse])
async def list_documents(group_id: Optional[str] = None):
    query = {"group_id": group_id} if group_id else {}
    docs = await document_repo.get_all(query=query, limit=100)
    res = []
    for d in docs:
        content = d.get("content", "")
        preview = content[:200] + ("..." if len(content) > 200 else "")
        d["extracted_text_preview"] = preview
        res.append(DocumentResponse(**d))
    return res

@router.post("/upload", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    title: Optional[str] = Form(None),
    group_id: Optional[str] = Form(None),
    user: dict = Depends(require_staff_or_admin)
):
    upload_dir = settings.UPLOAD_DIR
    os.makedirs(upload_dir, exist_ok=True)
    
    file_path = os.path.join(upload_dir, f"{int(datetime.utcnow().timestamp())}_{file.filename}")
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    extracted_text = await knowledge_service.parse_document_file(file_path, file.filename)
    
    doc_data = {
        "title": title or file.filename,
        "file_type": file.filename.split(".")[-1].lower() if "." in file.filename else "unknown",
        "file_path": file_path,
        "content": extracted_text,
        "group_id": group_id,
        "created_at": datetime.utcnow()
    }
    
    created = await document_repo.create(doc_data)
    from services.ai import ai_service
    ai_service.refresh_context()
    preview = extracted_text[:200] + ("..." if len(extracted_text) > 200 else "")
    created["extracted_text_preview"] = preview
    return DocumentResponse(**created)

@router.delete("/{document_id}")
async def delete_document(document_id: str, user: dict = Depends(require_staff_or_admin)):
    doc = await document_repo.get_by_id(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.get("file_path") and os.path.exists(doc["file_path"]):
        try:
            os.remove(doc["file_path"])
        except Exception:
            pass
    await document_repo.delete(document_id)
    from services.ai import ai_service
    ai_service.refresh_context()
    return {"message": "Document deleted successfully"}
