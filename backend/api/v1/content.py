


from __future__ import annotations

import time
from typing import Any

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
from services.content_consult import _REVISION_TYPES, generate_content
from services.conversation_state import (
    ConversationState,
    ensure_owned,
    new_conversation_id,
    upsert_state,
)
from core.security import get_current_user

#: mirror of ``services.content_consult._MARKETING_TYPES`` so the
#: HTTP layer can branch on the new ``product_id`` resolution path
#: without importing a private name from the service module.
_MARKETING_TYPES = {"marketing_post", "marketing_description"}

#: Content types the server may infer from the message wording when
#: the client sets ``infer_content_type: true``. Mirrors
#: ``services.content_type_inference.INFERABLE_CONTENT_TYPES``.
_INFERABLE_TYPES = {"customer_reply", "quote_email", "cskh_script"}

#: Hard cap on the quantity we price for an inferred bulk quote. The
#: Rule Engine handles larger orders fine, but the Sales Portal never
#: drafts a quote for a 100k-unit order out of a chat message — that
#: flow belongs to the bulk-quote screen.
_MAX_INFERRED_QTY = 100_000

router = APIRouter(prefix="/content", tags=["content"])


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


#: Words that must appear next to a number for it to read as an order
#: quantity. A bare digit is never enough: "iPhone 18 Pro 256GB" would
#: otherwise be priced as "18 units of the 256GB variant".
_QTY_UNITS = (
    "may", "chiec", "cai", "bo", "hang", "san pham", "sp", "unit",
    "luon", "thung", "hop", "set", "pcs",
)

#: Lead words that introduce a quantity even without a unit word, e.g.
#: "mua 50", "sl 50", "số lượng 50".
_QTY_LEADS = (
    "mua", "sl", "so luong", "so luong la", "can", "lay", "dat",
    "tong", "hoa don", "dong",
)


def _extract_qty(text: str) -> int | None:
    """Pull an order quantity out of a free-text message.

    Returns ``None`` unless the number is clearly a quantity — either a
    unit word follows it ("50 máy", "100 chiếc") or a lead word
    precedes it ("mua 50", "sl: 30"). A bare number is ignored so a
    model name or a storage capacity is never mistaken for an order
    size. ``None`` makes the caller fall back to qty=1, which simply
    means no tier discount applies.
    """
    from services.assistant_turn.intents import strip_diacritics

    norm = " ".join(strip_diacritics(text or "").lower().split())
    if not norm:
        return None

    tokens = norm.split()
    for idx, tok in enumerate(tokens):
        bare = tok.strip(",.;:!?()[]")
        if not bare.isdigit():
            continue
        try:
            qty = int(bare)
        except ValueError:
            continue
        if qty < 1:
            continue
        # Unit word AFTER the number: "50 may".
        if idx + 1 < len(tokens):
            nxt = tokens[idx + 1].strip(",.;:!?()[]")
            if any(u == nxt or nxt.startswith(u) for u in _QTY_UNITS):
                return min(qty, _MAX_INFERRED_QTY)
        # Lead word BEFORE the number: "mua 50", "sl 30".
        prev = tokens[idx - 1].strip(",.;:!?()[]") if idx > 0 else ""
        if prev and any(prev.startswith(lead) for lead in _QTY_LEADS):
            return min(qty, _MAX_INFERRED_QTY)
    return None


async def _infer_quote_figures(
    *,
    source_query: str,
    product_id: str | None,
    qty_hint: int | None,
) -> dict[str, Any] | None:
    """Compute the Rule Engine figures for an inferred bulk quote.

    Mirrors the body of ``POST /sales-tools/quote/compute`` but never
    raises: when the product, variant or quantity cannot be resolved
    we return ``None`` so the request degrades to the 422
    ``quote_email_requires_rule_engine_figures`` path instead of a
    confusing 404. Numbers still come only from the Rule Engine.
    """
    if not source_query.strip():
        return None

    from services.context_assembly.extractor import extract
    from services.rule_engine.pricing import compute_pricing
    from services.product_search import search_products

    # Explicit product: load it by id. Otherwise search by the message.
    product: dict[str, Any] | None = None
    if product_id:
        product = await product_repo.get_by_id(product_id)
    if product is None:
        hits = await search_products(product_repo, source_query, limit=5)
        if not hits.items:
            return None
        product = hits.items[0].doc
    if product is None:
        return None

    variants = [
        v for v in (product.get("variants") or []) if isinstance(v, dict)
    ]
    if not variants:
        return None

    entities = extract(source_query)
    chosen_sku: str | None = None
    for v in variants:
        if str(v.get("storage") or "") in (entities.storage or []):
            chosen_sku = str(v.get("variant_sku") or "")
            break
    if not chosen_sku:
        priced = [
            v for v in variants
            if (_as_float(v.get("price")) or 0.0) > 0
        ]
        pool = priced or variants
        if len(pool) > 1:
            # Ambiguous variant with no storage hint — refuse to guess.
            return None
        chosen_sku = str(pool[0].get("variant_sku") or "")

    variant = next(
        (v for v in variants if str(v.get("variant_sku") or "") == chosen_sku),
        None,
    )
    if variant is None:
        return None

    qty = qty_hint if qty_hint and qty_hint >= 1 else 1
    pricing = await compute_pricing(
        product=product,
        qty=qty,
        category_id=str(product.get("category_id") or "") or None,
        selected_variant=variant,
    )
    if pricing.data_error:
        return None

    selected_tier: dict[str, Any] | None = None
    if pricing.tier_min_qty is not None:
        selected_tier = {
            "min_qty": pricing.tier_min_qty,
            "max_qty": pricing.tier_max_qty,
            "percent": float(pricing.discount_percent or 0.0),
            "version_no": int(pricing.discount_policy_version_no or 0),
        }

    warranty = product.get("warranty_months")
    return {
        "unit_price_before_discount": float(pricing.list_price or 0.0),
        "discount_percent": float(pricing.discount_percent or 0.0),
        "unit_price_after_discount": float(pricing.unit_price_after_discount or 0.0),
        "total_price": float(pricing.total_price or 0.0),
        "qty": qty,
        "selected_tier": selected_tier,
        "discount_policy_title": pricing.discount_policy_title,
        "warranty_months": int(warranty) if isinstance(warranty, int) else None,
    }


def _revision_source(previous_content: str) -> str:
    """Pick the product-name phrase out of a previously generated draft.

    A revision request ("rút gọn còn 3 câu") carries no product name, so
    the target has to come from the article being edited. Marketing
    drafts repeat the product name verbatim, so the FIRST product phrase
    found in the text is the handle. Reusing the validator's extractor
    keeps one definition of "this looks like a product name" instead of
    a second, looser guess here.
    """
    from services.answer_validator import _extract_product_phrases

    text = (previous_content or "").strip()
    if not text:
        return ""
    phrases = _extract_product_phrases(text)
    if not phrases:
        return ""
    # The opener names the target; later mentions are comparisons.
    return phrases[0]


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
    t_start = time.perf_counter()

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

    # ---- Intent-driven content_type -------------------------------
    # The Sales Portal "Trả lời khách hàng" function has no manual
    # sub-type buttons any more: the server reads the message and
    # decides whether this is a normal reply, a bulk quote or a CSKH
    # script. Marketing types are never inferred — the Marketing
    # dropdown owns that choice explicitly.
    source_query = (payload.source_query or "").strip()
    content_type = payload.content_type
    if (
        payload.infer_content_type
        and content_type in _INFERABLE_TYPES
        and not payload.product_id
        and not payload.selected_product_ids
    ):
        from services.content_type_inference import infer_content_type

        inferred = infer_content_type(source_query)
        if inferred in _INFERABLE_TYPES:
            content_type = inferred

    # A revision turn names no product: it edits the draft already on
    # screen. Resolve the target from THAT article so the new draft keeps
    # the SAME product and variant instead of asking the Sales to pick a
    # new one. Scoped to the caller's own turn — the base text travels in
    # ``previous_content``, so another conversation can never supply it.
    if content_type in _REVISION_TYPES and not resolved_target and payload.previous_content:
        from services.product_mention import resolve_product_mention

        prior = await resolve_product_mention(
            product_repo,
            _revision_source(payload.previous_content),
            context_build_id=payload.context_build_id,
        )
        if prior.status == "resolved" and prior.product_id:
            resolved_target = str(prior.product_id)
            legacy_selected = [resolved_target]

    # A FIRST customer-reply turn ("khách vừa mua X, máy bị lỗi…")
    # names the product inside the message but sends no product id, so
    # the draft had no target at all: BR-09 could not narrow the check
    # to the product being discussed and the stored row carried
    # target_product_id=None. Resolve the name the Sales typed. A
    # genuinely ambiguous or unknown name is left unresolved on purpose
    # — the draft must not silently pick a product for the reader.
    if content_type == "customer_reply" and not resolved_target:
        from services.product_mention import (
            resolve_named_product,
            resolve_product_mention,
        )

        # The message names the product inside a sentence, so the
        # token search (which AND-matches every word) cannot match
        # it. Look for a catalogue name written verbatim first.
        named = await resolve_named_product(product_repo, source_query)
        if named and named.status == "resolved" and named.product_id:
            resolved_target = str(named.product_id)
            legacy_selected = [resolved_target]
        else:
            mention = await resolve_product_mention(
                product_repo,
                source_query,
                context_build_id=payload.context_build_id,
            )
            if mention.status == "resolved" and mention.product_id:
                resolved_target = str(mention.product_id)
                legacy_selected = [resolved_target]

    # Marketing resolves its target through the CONVERSATION: when the
    # client sends no product id we infer one from the request text.
    # Ambiguity is never auto-resolved — the server asks the Sales to
    # confirm instead of picking a product on their behalf.
    if content_type in _MARKETING_TYPES and not resolved_target:
        from services.product_mention import resolve_product_mention

        topic_text = (payload.topic or payload.source_query or "").strip()
        # A revision ("rút gọn còn 3 câu", "đổi giọng") names no product —
        # it edits the article already on screen. Resolve the target from
        # that article so the shortened draft keeps the SAME product
        # instead of asking the Sales to pick a new one.
        if payload.previous_content:
            prior = await resolve_product_mention(
                product_repo,
                _revision_source(payload.previous_content),
                context_build_id=payload.context_build_id,
            )
            if prior.status == "resolved" and prior.product_id:
                resolved_target = str(prior.product_id)
                legacy_selected = [resolved_target]
        if not topic_text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "reason": "marketing_topic_required",
                    "candidates": [],
                },
            )
        # A bare greeting ("Chào bạn.") names no product, so the
        # mention resolver would report not_found and the Sales would
        # read a 422 for a greeting. Reuse the assistant's shared
        # greeting test and answer in code — no draft, no model call.
        from api.v1.assistant import _is_pure_greeting

        if _is_pure_greeting(topic_text):
            answer = (
                "Chào bạn! Bạn muốn viết bài Marketing cho sản phẩm nào? "
                "Hãy nhập tên sản phẩm cụ thể, ví dụ tên hãng và dòng máy."
            )
            return ContentConsultResponse(
                # No draft row is created for a greeting, but ``id`` has
                # a min_length of 1, so use a stable sentinel rather
                # than an empty string (which would fail validation).
                id="marketing_greeting",
                content_type=content_type,
                content=answer,
                content_generated="",
                source_query=topic_text,
                context_build_id=None,
                model_used=None,
                prompt_tokens=None,
                completion_tokens=None,
                latency_ms=int((time.perf_counter() - t_start) * 1000),
                warnings=["marketing_greeting"],
            )
        if resolved_target:
            # The revision already pinned the product, so the request
            # text ("rút gọn còn 3 câu", naming none) is not re-resolved.
            pass
        else:
            mention = await resolve_product_mention(
                product_repo,
                topic_text,
                context_build_id=payload.context_build_id,
            )
            if mention.status == "resolved" and mention.product_id:
                resolved_target = str(mention.product_id)
                legacy_selected = [resolved_target]
            elif mention.status == "ambiguous":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "reason": "marketing_product_ambiguous",
                        "candidates": [c.to_dict() for c in mention.candidates],
                    },
                )
            elif mention.status == "data_unavailable":
                # A repo/network fault, NOT "no such product". Keeping
                # these apart stops a data outage from reading as an
                # empty catalogue.
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="marketing_product_lookup_unavailable",
                )
            else:
                # Keep the same ``{reason, ...}`` shape as the ambiguous
                # branch above. A bare string detail is serialised into
                # ``error.message`` with ``error.detail = null``, which
                # the client cannot classify — it then falls through to
                # the generic "không thể kết nối backend" banner and
                # reports a 422 as a transport error.
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "reason": "marketing_product_not_found",
                        "candidates": [],
                    },
                )

    # Build the ``source_query`` that gets sent to the AI. For marketing
    # types the product name comes from the resolved target — the user's
    # ``topic`` may contain ANY text (including other product names) and
    # the AI is still bound to the target product via the snapshot + R-block.
    if content_type in _MARKETING_TYPES and resolved_target:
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

    quote_figures: dict[str, Any] | None = None
    if content_type == "quote_email":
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
        # An inferred bulk quote carries no figures from the client, so
        # we price it server-side with the Rule Engine. A client that
        # sent figures always wins (older quote screens do that).
        if (
            payload.quote_total_price is None
            and payload.quote_qty is None
        ):
            quote_figures = await _infer_quote_figures(
                source_query=source_query,
                product_id=resolved_target,
                qty_hint=_extract_qty(source_query),
            )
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
            # An inferred bulk quote that the Rule Engine could not
            # price is a data gap, not a caller mistake. Fall back to
            # the generic reply template instead of hard-failing, so
            # the Sales still gets a usable draft to send.
            if payload.infer_content_type:
                content_type = "customer_reply"
                quote_figures = None
            else:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "reason": "quote_email_requires_rule_engine_figures",
                        "missing": missing,
                    },
                )
        elif quote_figures is None:
            quote_figures = raw

    # Every draft needs a thread id so a reload can replay it. Reuse the
    # caller's chat when it sent one, otherwise mint a fresh id owned by
    # this user.
    conversation_id = (payload.conversation_id or "").strip()
    if not conversation_id:
        conversation_id = new_conversation_id()
    # Never attach a draft to another user's conversation.
    state = await ensure_owned(conversation_id, user)
    if state is None:
        state = ConversationState()
        state.conversation_id = conversation_id
        state.user_id = str(user.get("id") or user.get("_id") or "")
        state.username = user.get("username", "")
        await upsert_state(state)

    result = await generate_content(
        user=user,
        content_type=content_type,
        source_query=source_query or (payload.source_query or ""),
        tone=payload.tone or "friendly",
        selected_product_ids=legacy_selected,
        target_product_id=resolved_target,
        channel=payload.channel,
        context_build_id=payload.context_build_id,
        quote_figures=quote_figures,
        previous_content=payload.previous_content,
        conversation_id=conversation_id,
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
