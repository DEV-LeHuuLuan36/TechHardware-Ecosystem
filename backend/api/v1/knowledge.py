from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
import asyncio
from typing import Any, Dict, List, Optional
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

# Process-wide LLM queue: serialize every knowledge-generation
# request so a background-fill loop firing many
# ``/items/generate-one`` calls in parallel does not hammer Ollama
# and does not blow past its one-request-at-a-time budget. One
# in-flight LLM call per worker, extra callers queue in order.
_LLM_SERIALIZE_LOCK = asyncio.Lock()
_LLM_QUEUE_DEPTH = 0


def _llm_queue_snapshot() -> Dict[str, Any]:
    return {"in_flight": 1 if _LLM_SERIALIZE_LOCK.locked() else 0, "queued": _LLM_QUEUE_DEPTH}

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

async def _generate_one_pair(
    *,
    group_id: str,
    document_id: str,
    prompt_id: str,
    force: bool = False,
) -> Dict[str, Any]:
    """Generate exactly one Draft knowledge item for one (doc, prompt) pair.

    One HTTP call = one LLM call. The actual LLM round-trip runs
    under a process-wide ``_LLM_SERIALIZE_LOCK`` so the FE's
    background-fill loop (which calls this endpoint one cell at a
    time) goes through a serial queue instead of hitting Ollama in
    parallel. Per spec P.6, approved items are immutable:
    regenerating a cell whose current row is ``Approved`` creates a
    new ``Draft`` (next version) without touching the approved row.
    Regenerating a cell that only has a ``Draft`` overwrites it in
    place so the reviewer sees the latest content.

    ``force=true`` is the per-row regen trigger:
      * existing row is ``Approved`` -> create a new Draft, keep Approved
      * existing row is ``Draft``/``PendingApproval``/``Rejected`` -> update existing
      * no existing row -> create new Draft
    """
    global _LLM_QUEUE_DEPTH
    _LLM_QUEUE_DEPTH += 1
    try:
        await _LLM_SERIALIZE_LOCK.acquire()
    except Exception:
        _LLM_QUEUE_DEPTH = max(0, _LLM_QUEUE_DEPTH - 1)
        raise
    try:
        return await _generate_one_pair_inner(
            group_id=group_id,
            document_id=document_id,
            prompt_id=prompt_id,
            force=force,
        )
    finally:
        _LLM_QUEUE_DEPTH = max(0, _LLM_QUEUE_DEPTH - 1)
        try:
            _LLM_SERIALIZE_LOCK.release()
        except RuntimeError:
            pass


async def _generate_one_pair_inner(
    *,
    group_id: str,
    document_id: str,
    prompt_id: str,
    force: bool = False,
) -> Dict[str, Any]:
    doc = await document_repo.get_by_id(document_id)
    if not doc or doc.get("group_id") != group_id:
        return {"ok": False, "skipped": True, "reason": "document_not_in_group"}
    prompt = await prompt_repo.get_by_id(prompt_id)
    if not prompt:
        return {"ok": False, "skipped": True, "reason": "prompt_not_found"}

    existing = await knowledge_item_repo.get_one({
        "group_id": group_id,
        "document_id": document_id,
        "prompt_id": prompt_id,
    })
    if existing and not force:
        return {
            "ok": True,
            "skipped": True,
            "item_id": str(existing.get("id")),
            "status": existing.get("status"),
        }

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
        llm_unavailable = False
    else:
        answer = (
            f"[Tạm thời chưa sinh được nội dung cho '{doc.get('title')}' - "
            f"chủ đề '{prompt.get('name')}'] (LLM: "
            f"{llm_result.error_class or 'unavailable'})."
        )
        llm_unavailable = True

    # Immutable approved branch: keep the existing Approved row,
    # create a new Draft so the reviewer can swap it in once reviewed.
    if existing and force and existing.get("status") == "Approved":
        created = await knowledge_item_repo.create({
            "group_id": group_id,
            "document_id": document_id,
            "prompt_id": prompt_id,
            "document_title": doc.get("title"),
            "prompt_name": prompt.get("name"),
            "question": prompt_content,
            "answer": answer,
            "status": "Draft",
            "supersedes": str(existing.get("id")),
            "created_at": datetime.utcnow(),
        })
        return {
            "ok": True,
            "skipped": False,
            "llm_unavailable": llm_unavailable,
            "item_id": str(created.get("id")),
            "status": "Draft",
            "superseded_approved": str(existing.get("id")),
            "approved_kept": True,
        }

    if existing and force:
        await knowledge_item_repo.update(str(existing.get("id")), {
            "answer": answer,
            "status": "Draft",
            "regenerated_at": datetime.utcnow(),
        })
        return {
            "ok": True,
            "skipped": False,
            "llm_unavailable": llm_unavailable,
            "item_id": str(existing.get("id")),
            "status": "Draft",
            "regenerated": True,
        }

    created = await knowledge_item_repo.create({
        "group_id": group_id,
        "document_id": document_id,
        "prompt_id": prompt_id,
        "document_title": doc.get("title"),
        "prompt_name": prompt.get("name"),
        "question": prompt_content,
        "answer": answer,
        "status": "Draft",
        "created_at": datetime.utcnow(),
    })
    return {
        "ok": True,
        "skipped": False,
        "llm_unavailable": llm_unavailable,
        "item_id": str(created.get("id")),
        "status": "Draft",
    }


@router.post("/items/generate-one")
async def generate_one_item(
    payload: Dict[str, Any],
    _user: dict = Depends(require_staff_or_admin),
):
    """Generate exactly one Draft item for one (document, prompt) pair.

    Request body: ``{"group_id": "...", "document_id": "...", "prompt_id": "...", "force": bool}``
    Response: ``{"ok": bool, "skipped": bool, "item_id": str|None, "status": "Draft"}``

    The pair must belong to the same group. One LLM call per invocation —
    this is the building block the FE background job uses to backfill the
    matrix one cell at a time. ``force=true`` skips the idempotent early
    return and re-runs the LLM to refresh the existing Draft answer.
    """
    group_id = (payload or {}).get("group_id")
    document_id = (payload or {}).get("document_id")
    prompt_id = (payload or {}).get("prompt_id")
    force = bool((payload or {}).get("force"))
    if not (group_id and document_id and prompt_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "MISSING_FIELDS",
                "message": "group_id, document_id and prompt_id are required",
            },
        )
    return await _generate_one_pair(
        group_id=group_id,
        document_id=document_id,
        prompt_id=prompt_id,
        force=force,
    )


@router.get("/items/missing-pairs")
async def list_missing_pairs(
    group_id: str,
    _user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
):
    """List every (document_id, prompt_id) pair that does NOT yet have a
    knowledge_item. Used by the FE background job to backfill one cell at
    a time; pairs are returned in the same stable order as the matrix
    endpoint (document ``created_at`` then prompt ``created_at``).
    """
    docs = await document_repo.get_by_group(group_id)
    prompts = await prompt_repo.get_all(limit=100)
    if not docs or not prompts:
        return {"group_id": group_id, "pairs": [], "total": 0}

    sorted_docs = sorted(docs, key=lambda d: str(d.get("created_at") or ""))
    sorted_prompts = sorted(prompts, key=lambda p: str(p.get("created_at") or ""))

    pairs: List[Dict[str, str]] = []
    for d in sorted_docs:
        for p in sorted_prompts:
            existing = await knowledge_item_repo.get_one({
                "group_id": group_id,
                "document_id": d["id"],
                "prompt_id": p["id"],
            })
            if existing:
                continue
            pairs.append({
                "document_id": d["id"],
                "prompt_id": p["id"],
                "document_title": d.get("title"),
                "prompt_name": p.get("name"),
            })
    return {"group_id": group_id, "pairs": pairs, "total": len(pairs)}


@router.get("/items/all-pairs")
async def list_all_pairs(
    group_id: str,
    _user: dict = Depends(require_role(Role.PRODUCT_ADMIN, Role.SALES_MANAGER, Role.SYSTEM_ADMIN)),
):
    """List every (document_id, prompt_id) pair for the group, with a
    ``has_item`` flag. Lets the FE render a per-row "Sinh" button that
    knows the IDs of an already-filled cell so the user can re-run a
    single LLM call for that row.
    """
    docs = await document_repo.get_by_group(group_id)
    prompts = await prompt_repo.get_all(limit=100)
    if not docs or not prompts:
        return {"group_id": group_id, "pairs": [], "total": 0}

    sorted_docs = sorted(docs, key=lambda d: str(d.get("created_at") or ""))
    sorted_prompts = sorted(prompts, key=lambda p: str(p.get("created_at") or ""))

    pairs: List[Dict[str, Any]] = []
    for d in sorted_docs:
        for p in sorted_prompts:
            existing = await knowledge_item_repo.get_one({
                "group_id": group_id,
                "document_id": d["id"],
                "prompt_id": p["id"],
            })
            pairs.append({
                "document_id": d["id"],
                "prompt_id": p["id"],
                "document_title": d.get("title"),
                "prompt_name": p.get("name"),
                "has_item": existing is not None,
                "item_id": str(existing.get("id")) if existing else None,
                "item_status": (existing.get("status") if existing else None),
            })
    return {"group_id": group_id, "pairs": pairs, "total": len(pairs)}


@router.post("/generate/{group_id}")
async def generate_knowledge_for_group(group_id: str, user: dict = Depends(require_staff_or_admin)):
    """Backwards-compatible wrapper kept so old callers don't break.

    Internally fans out by iterating ``_generate_one_pair`` so every cell
    becomes its own LLM call (one HTTP request at a time per pair). The
    FE SHOULD use ``/items/generate-one`` directly instead, because that
    path lets a background job pause / resume / render per-cell progress.
    This handler is kept for scripts and admin scripts only.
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

    for doc in sorted(docs, key=lambda d: str(d.get("created_at") or "")):
        for prompt in sorted(prompts, key=lambda p: str(p.get("created_at") or "")):
            res = await _generate_one_pair(
                group_id=group_id,
                document_id=doc["id"],
                prompt_id=prompt["id"],
            )
            if res.get("skipped"):
                skipped_existing += 1
                continue
            if res.get("llm_unavailable"):
                llm_unavailable += 1
            created_count += 1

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
