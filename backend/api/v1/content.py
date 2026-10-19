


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

#: mirror of ``services.content_consult._MARKETING_TYPES`` so the
#: HTTP layer can branch on the new ``product_id`` resolution path
#: without importing a private name from the service module.
_MARKETING_TYPES = {"marketing_post", "marketing_description"}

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

    # Resolve ``product_id`` / ``selected_product_ids`` into a single
    # ``str(_id)`` so the service layer and validator see a unified key
    # space. New clients send ``product_id``; legacy clients still
    # send ``selected_product_ids`` (an array). For marketing types
    # exactly one of the two must resolve to a valid product — missing
    # or dangling target is a 422, never a silent write.
    resolved_target: str | None = None
    legacy_selected: list[str] | None = None

    if payload.product_id:
        resolved_target = await _resolve_product_id(payload.product_id)
        if not resolved_target:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="product_not_found",
            )
        legacy_selected = [resolved_target]
    elif payload.selected_product_ids:
        legacy_selected = [
            (await _resolve_product_id(pid)) for pid in payload.selected_product_ids
        ]
        legacy_selected = [pid for pid in legacy_selected if pid]
        if legacy_selected:
            resolved_target = legacy_selected[0]

    # Legacy ``target_product_id`` field still wins when the new
    # ``product_id`` is not supplied, so old clients that pinned the
    # target explicitly keep working.
    if payload.target_product_id and resolved_target is None:
        resolved_target = await _resolve_product_id(payload.target_product_id)

    # Build the ``source_query`` that gets sent to the AI. For marketing
    # types the product name comes from the resolved target — the user's
    # ``topic`` may contain ANY text (including other product names) and
    # the AI is still bound to the target product via the snapshot + R-block.
    source_query = (payload.source_query or "").strip()
    if payload.content_type in _MARKETING_TYPES and resolved_target:
        product_row = await product_repo.get_by_id(resolved_target)
        product_name = str((product_row or {}).get("name") or "")
        topic = (payload.topic or "").strip()
        if topic:
            source_query = f"{product_name} — {topic}" if product_name else topic
        else:
            source_query = product_name or topic
        if not source_query:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="marketing_topic_required",
            )

    # input gating for marketing types. Done at the HTTP edge so
    # unit tests around the service layer stay focused on prompts and
    # validators.
    if payload.content_type == "marketing_post":
        if not resolved_target:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="marketing_post_requires_product_id",
            )
    if payload.content_type == "marketing_description":
        if not resolved_target:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="marketing_description_requires_product_id",
            )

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
        source_query=source_query or (payload.source_query or ""),
        tone=payload.tone or "friendly",
        selected_product_ids=legacy_selected,
        target_product_id=resolved_target,
        channel=payload.channel,
        context_build_id=payload.context_build_id,
        quote_figures=quote_figures,
    )
    return ContentConsultResponse(**result)


@router.get(
    "/products",
    response_model=dict,
)
async def list_marketing_target_products(
    _user: dict = Depends(get_current_user),
) -> dict:
    """Return products the marketing form can target.

    Eligible products are Active, have stock > 0, and the catalog has
    at least one Approved document version. The ``excluded`` map
    counts how many products were dropped per reason — the FE reports
    these numbers in the "Báo cáo số sản phẩm bị loại" line.
    """
    items, excluded = await product_repo.list_for_marketing_target()
    return {"items": items, "excluded": excluded}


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
        feedback = row.get("feedback") or None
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
            "feedback_rating": (feedback.get("rating") if feedback else None),
        })
    return ContentListResponse(items=mapped, total=total)


@router.post(
    "/consult/{doc_id}/feedback",
)
async def submit_content_feedback(
    doc_id: str,
    payload: dict,
    user: dict = Depends(get_current_user),
) -> dict:
    """Persist Sales' thumbs-up/down on a single generated draft.

    Mirrors ``/assistant/messages/{id}/feedback``: a second submission
    overwrites the first; pass ``rating: null`` to clear. The endpoint
    is owner-gated (SALES can only rate their own drafts); SM / SA can
    rate any draft. Used by the FE when the user clicks the thumb
    buttons on a content / marketing answer inside the Assistant chat.
    """
    rating = payload.get("rating")
    comment = payload.get("comment")
    if rating is not None and rating not in ("up", "down"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="invalid_rating",
        )
    row = await generated_contents_repo.get_by_id(doc_id)
    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="content_not_found",
        )
    user_role = user.get("role")
    if user_role == "SALES":
        owner_id = str(row.get("user_id") or "")
        caller_id = str(user.get("id") or user.get("_id") or "")
        if owner_id and caller_id and owner_id != caller_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="not_owner",
            )
    await generated_contents_repo.set_feedback(
        doc_id,
        rating=rating,
        comment=comment,
    )
    return {"ok": True, "id": doc_id}
