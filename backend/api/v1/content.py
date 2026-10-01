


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
    """Generate one AI draft for the requested content type."""

    # input gating for marketing types. Done at the HTTP edge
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

    # SKU→_id normalisation at the HTTP edge. Accept either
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

    quote_figures: dict[str, Any] | None = None
    if payload.content_type == "quote_email":
        # Caller MUST supply every required figure for quote_email so the
        # body comes from the Rule Engine. Returning 422 (not a silent
        # LLM write) keeps the Sales Portal contract honest.
        raw = {
            "unit_price_before_discount": payload.quote_unit_price_before_discount,
            "discount_percent": payload.quote_discount_percent,
            "unit_price_after_discount": payload.quote_unit_price_after_discount,
            "qty": payload.quote_qty,
            "total_price": payload.quote_total_price,
            "selected_tier": payload.quote_selected_tier,
            "discount_policy_title": payload.quote_discount_policy_title,
            "warranty_months": payload.quote_warranty_months,
        }
        missing = [
            k for k in (
                "unit_price_before_discount",
                "discount_percent",
                "unit_price_after_discount",
                "qty",
                "total_price",
            )
            if raw.get(k) is None
        ]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "reason": "quote_email_requires_rule_engine_figures",
                    "missing": missing,
                },
            )
        quote_figures = raw

    result = await generate_content(
        user=user,
        content_type=payload.content_type,
        source_query=payload.source_query,
        tone=payload.tone or "friendly",
        selected_product_ids=resolved_selected,
        target_product_id=resolved_target,
        channel=payload.channel,
        context_build_id=payload.context_build_id,
        quote_figures=quote_figures,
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
    """Edit content_final on an existing draft."""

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
    """List drafts owned by the current user, newest first."""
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
            "quote_figures": row.get("quote_figures") or None,
        })
    return ContentListResponse(items=mapped, total=total)
