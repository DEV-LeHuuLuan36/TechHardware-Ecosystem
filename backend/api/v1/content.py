"""T4.2 — HTTP endpoints for content consultation (UC-I03 + UC-I04).

POST   /api/v1/content/consult            generate one draft (UC-I03)
PATCH  /api/v1/content/consult/{id}       save Sales edit (UC-I04)
GET    /api/v1/content/consult            list my drafts (UC-I04)
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from repositories.generated_contents import generated_contents_repo
from repositories.products import product_repo
from schemas import (
    ContentConsultRequest,
    ContentConsultResponse,
    ContentListResponse,
    ContentPatchRequest,
    ContentPatchResponse,
)
from services.content_consult import generate_content
from core.security import get_current_user

router = APIRouter(prefix="/content", tags=["content"])


async def _resolve_product_id(key: str | None) -> str:
    """Resolve a caller-supplied product key to Mongo ``str(_id)``.

    Accepts either the Mongo ``_id`` (24-hex ObjectId) or the SKU
    (e.g. ``APPLE-IP18P``). Returns the canonical ``str(_id)`` that
    every segment carries — the format the BR-09 validator narrows on.

    Raises 422 ``product_not_found`` if the key matches nothing. We do
    NOT fall back to the rest of the R-set: the validator would treat
    the empty ``target_norms`` as "every spec is fabricated" and emit
    false-positive warnings on real specs (T4.3 bug, 2026-09-22).
    """
    resolved = await product_repo.resolve_id(key)
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="product_not_found",
        )
    return resolved


@router.post(
    "/consult",
    response_model=ContentConsultResponse,
)
async def create_consult(
    payload: ContentConsultRequest,
    user: dict = Depends(get_current_user),
) -> ContentConsultResponse:
    """UC-I03 — generate one AI draft for the requested content type.

    Five ``content_type`` values:
      * ``customer_reply``        — thư trả lời khách hàng
      * ``quote_email``           — báo giá số lượng lớn
      * ``cskh_script``           — kịch bản CSKH / Zalo
      * ``marketing_post``        — bài Facebook (T4.3)
      * ``marketing_description`` — mô tả sản phẩm (T4.3)

    T4.3 validation:
      * ``marketing_post``        → ``selected_product_ids`` required.
      * ``marketing_description`` → ``target_product_id`` required.

    Both are enforced here (422) BEFORE the service layer is hit so we
    fail fast on bad input.

    The draft is saved to ``generated_contents`` with both
    ``content_generated`` (AI output, never touched) and
    ``content_final`` (Sales-edited, set to ``content_generated``
    on first create — Sales will PATCH if they want to edit).
    """
    # T4.3 — input gating for marketing types. Done at the HTTP edge
    # so unit tests around the service layer stay focused on prompts
    # and validators.
    if payload.content_type == "marketing_post":
        if not payload.selected_product_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="marketing_post_requires_selected_product_ids",
            )
    if payload.content_type == "marketing_description":
        if not payload.target_product_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="marketing_description_requires_target_product_id",
            )

    # T4.3 SKU→_id normalisation at the HTTP edge. Accept either
    # shape (Mongo _id OR sku) from the FE, normalise to ``str(_id)``
    # so the service layer and validator see a single key space. A
    # missing product is a 422 — never falls through to the validator
    # with a dangling target.
    resolved_target: str | None = None
    if payload.target_product_id:
        resolved_target = await _resolve_product_id(payload.target_product_id)
    resolved_selected: list[str] | None = None
    if payload.selected_product_ids:
        resolved_selected = [
            await _resolve_product_id(pid) for pid in payload.selected_product_ids
        ]

    result = await generate_content(
        user=user,
        content_type=payload.content_type,
        source_query=payload.source_query,
        tone=payload.tone or "friendly",
        selected_product_ids=resolved_selected,
        target_product_id=resolved_target,
        channel=payload.channel,
        context_build_id=payload.context_build_id,
    )
    return ContentConsultResponse(**result)


@router.patch(
    "/consult/{doc_id}",
    response_model=ContentPatchResponse,
)
async def patch_consult(
    doc_id: str,
    payload: ContentPatchRequest,
    user: dict = Depends(get_current_user),
) -> ContentPatchResponse:
    """UC-I04 — Sales edits ``content_final`` directly.

    Only the owner (matching ``user_id``) can edit.  ``content_generated``
    is never modified.
    """
    row = await generated_contents_repo.get_by_id(doc_id)
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="content_not_found",
        )
    user_id = str(user.get("id") or user.get("_id") or "")
    if row.get("user_id") != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="not_owner",
        )
    ok = await generated_contents_repo.patch_content(
        doc_id,
        content=payload.content,
        title=payload.title,
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="content_not_found",
        )
    return ContentPatchResponse(ok=True, id=doc_id)


@router.get(
    "/consult",
    response_model=ContentListResponse,
)
async def list_my_consults(
    user: dict = Depends(get_current_user),
    limit: int = Query(default=20, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
) -> ContentListResponse:
    """UC-I04 — list drafts owned by the current user, newest first."""
    user_id = str(user.get("id") or user.get("_id") or "")
    items, total = await generated_contents_repo.list_by_user(
        user_id, limit=limit, skip=skip,
    )
    mapped = []
    for row in items:
        mapped.append({
            "id": row.get("id") or "",
            "content_type": row.get("content_type", "customer_reply"),
            "title": row.get("title"),
            "source_query": row.get("source_query") or "",
            "content_generated": row.get("content_generated") or "",
            "content_final": row.get("content_final"),
            "created_at": row.get("created_at"),
            "edited_at": row.get("edited_at"),
            "snapshot_version": row.get("snapshot_version") or 0,
            "spec_warnings": row.get("spec_warnings") or [],
        })
    return ContentListResponse(items=mapped, total=total)
