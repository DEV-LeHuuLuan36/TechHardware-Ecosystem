


from __future__ import annotations

import logging
import re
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
from services.assistant_turn.intents import strip_diacritics
from services.conversation_state import (
    ConversationState,
    ensure_owned,
    new_conversation_id,
    upsert_state,
)
from core.security import get_current_user

logger = logging.getLogger(__name__)

_MARKETING_TYPES = {"marketing_post", "marketing_description"}

_INFERABLE_TYPES = {"customer_reply", "quote_email", "cskh_script"}

_MAX_INFERRED_QTY = 100_000

router = APIRouter(prefix="/content", tags=["content"])


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


_QTY_UNITS = (
    "may", "chiec", "cai", "bo", "hang", "san pham", "sp", "unit",
    "luon", "thung", "hop", "set", "pcs",
)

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
        if idx + 1 < len(tokens):
            nxt = tokens[idx + 1].strip(",.;:!?()[]")
            if any(u == nxt or nxt.startswith(u) for u in _QTY_UNITS):
                return min(qty, _MAX_INFERRED_QTY)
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


def _is_revision_request(source_query: str) -> bool:
    """True when the request edits a draft instead of naming a product.

    "Viết lại trang trọng hơn" carries no product name, and matching its
    instruction words against the catalogue would pin a random row. The
    text is folded to ASCII first: the patterns below are unaccented, so
    an accented request ("Viết lại", "Rút gọn") would never match.
    """
    text = (source_query or "").strip()
    if not text:
        return False
    folded = " ".join(
        strip_diacritics(text).lower().split()
    )
    return bool(
        re.search(
            r"(viet\s*lai|rut\s*gon|lam\s*lai|chinh\s*sua|vie\s*lai|"
            r"goi\s*y\s*ngan|ngan\s*gon\s*hon|trang\s*trong\s*hon|"
            r"gia\s*tieng\s*hon|thay\s*the\s*tu|do\s*lai\s*doan\s*nay|"
            r"cap\s*nhat\s+tin\s*nh|doi\s*thanh\s*\d+\s*chiec)",
            folded,
        )
    )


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
    return phrases[0]


async def _resolve_product_id(key: str | None) -> str:


    resolved = await product_repo.resolve_id(key)
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="product_not_found",
        )
    return resolved


def _is_comparison_request(text: str) -> bool:
    """True when the brief compares products rather than naming one target."""
    from services.assistant_turn.intents import strip_diacritics

    norm = " ".join(strip_diacritics(text or "").lower().split())
    if not norm:
        return False
    if "so sanh" in norm or "doi chieu" in norm:
        return True
    return bool(re.search(r"(^|\W)(vs|versus)($|\W)", norm))


def _split_comparison_sides(text: str) -> list[str]:
    """Split a comparison brief into at most two product sides."""
    from services.assistant_turn.intents import strip_diacritics

    parts = re.split(r"với|voi|\bvs\b|versus|và|\bwith\b|\band\b", text or "", flags=re.IGNORECASE)
    sides: list[str] = []
    for part in parts:
        side = re.sub(r"^(so\s*sánh|so\s*sanh|compare|comparison)\b[\s:]*", "", part.strip(" ,.;:?!"), flags=re.IGNORECASE).strip(" ,.;:?!")
        side = re.split(r"\s+về\s+|\s+ve\s+", side, flags=re.IGNORECASE)[0].strip(" ,.;:?!")
        if len(side) >= 4:
            sides.append(side)
    return sides[:2]


async def _resolve_comparison_side(repo: Any, side: str) -> tuple[str | None, list[dict]]:
    """Resolve one comparison side to a product id, keeping sides independent."""
    from services.product_mention import resolve_named_product, resolve_product_mention

    named = await resolve_named_product(repo, side)
    if named and named.status == "resolved" and named.product_id:
        return str(named.product_id), []
    mention = await resolve_product_mention(repo, side, context_build_id=None)
    if mention.status == "resolved" and mention.product_id:
        return str(mention.product_id), []
    cands = [c.to_dict() for c in (mention.candidates if mention else [])]
    if named and named.status == "ambiguous" and named.candidates:
        cands = [c.to_dict() for c in named.candidates]
    return None, cands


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

    conversation_id = (payload.conversation_id or "").strip()
    if not conversation_id:
        conversation_id = new_conversation_id()
    state = await ensure_owned(conversation_id, user)
    if state is None:
        state = ConversationState()
        state.conversation_id = conversation_id
        state.user_id = str(user.get("id") or user.get("_id") or "")
        state.username = user.get("username", "")
        await upsert_state(state)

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
        if len(legacy_selected) == 1:
            resolved_target = legacy_selected[0]

    if payload.target_product_id and resolved_target is None:
        resolved_target = await _resolve_product_id(payload.target_product_id)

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

    # The product of the turn. A revision request ("viết lại ngắn gọn")
    # names no product, and its instruction words would be matched
    # against the catalogue, so a revision takes the product from the
    # draft it edits or from the conversation state. The conversation
    # state is consulted FIRST: it is the handle the previous turn
    # stored, while the draft being edited may name the product loosely
    # ("iPhone 18 Pro Max" for a phone case) and pin the wrong row.
    if not resolved_target and state.active_product_id:
        resolved_target = str(state.active_product_id)
        legacy_selected = [resolved_target]

    if content_type in _REVISION_TYPES and not resolved_target and payload.previous_content:
        from services.product_mention import resolve_session_product

        # The revision request itself rarely names a product ("viết lại
        # ngắn gọn"), and the instruction words it does contain would
        # otherwise be matched against the catalogue. The draft being
        # edited is the reliable source, so it is resolved instead.
        prior = await resolve_session_product(
            product_repo, _revision_source(payload.previous_content),
        )
        if prior:
            resolved_target = prior
            legacy_selected = [resolved_target]

    if content_type in _INFERABLE_TYPES and not resolved_target:
        from services.product_mention import resolve_session_product

        # A revision request ("viết lại ngắn gọn") names no product, and
        # its instruction words would be matched against the catalogue.
        # Only a request that actually names a product is resolved from
        # its own text; a revision takes the product from the draft it
        # edits or from the conversation state. The rule applies to every
        # inferable type: a bulk quote names its product too, and a quote
        # without a product cannot be priced.
        if not _is_revision_request(source_query):
            session_product = await resolve_session_product(
                product_repo, source_query,
            )
            if session_product:
                resolved_target = session_product
                legacy_selected = [resolved_target]

    # The Rule Engine prices against the approved snapshot, so the draft
    # must quote the row the CURRENT session holds — a product that only
    # exists outside it has no verifiable price and no F-block.
    if resolved_target:
        from services.product_mention import prefer_current_session

        session_target = await prefer_current_session(product_repo, resolved_target)
        if session_target and session_target != resolved_target:
            resolved_target = session_target
            legacy_selected = [resolved_target]

    if content_type in _MARKETING_TYPES and not resolved_target:
        from services.product_mention import resolve_product_mention

        topic_text = (payload.topic or payload.source_query or "").strip()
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
        from api.v1.assistant import _is_pure_greeting

        if _is_pure_greeting(topic_text):
            answer = (
                "Chào bạn! Bạn muốn viết bài Marketing cho sản phẩm nào? "
                "Hãy nhập tên sản phẩm cụ thể, ví dụ tên hãng và dòng máy."
            )
            return ContentConsultResponse(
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
            pass
        else:
            from services.product_mention import resolve_named_product

            named_first = await resolve_named_product(product_repo, topic_text)
            if named_first and named_first.status == "resolved" and named_first.product_id:
                resolved_target = str(named_first.product_id)
                legacy_selected = [resolved_target]
            elif named_first and named_first.status == "ambiguous" and named_first.candidates:
                if _is_comparison_request(topic_text):
                    sides = _split_comparison_sides(topic_text)
                    if len(sides) == 2:
                        side_ids: list[str] = []
                        missing: list[dict] = []
                        for idx, side in enumerate(sides):
                            pid, cands = await _resolve_comparison_side(product_repo, side)
                            if pid:
                                side_ids.append(pid)
                            else:
                                missing.append({"side": side, "candidates": cands})
                        if len(side_ids) == 2 and not missing:
                            legacy_selected = side_ids
                            resolved_target = None
                        else:
                            raise HTTPException(
                                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail={
                                    "reason": "marketing_comparison_needs_clarification",
                                    "missing_sides": missing,
                                },
                            )
                    else:
                        seen: dict[str, dict] = {}
                        for cand in named_first.candidates:
                            seen.setdefault(str(cand.id), cand.to_dict())
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail={
                                "reason": "marketing_product_ambiguous",
                                "candidates": list(seen.values()),
                            },
                        )
                else:
                    seen: dict[str, dict] = {}
                    for cand in named_first.candidates:
                        seen.setdefault(str(cand.id), cand.to_dict())
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={
                            "reason": "marketing_product_ambiguous",
                            "candidates": list(seen.values()),
                        },
                    )
            else:
                from services.product_mention import (
                    resolve_product_mention as _resolve_mention_fn,
                )

                mention = await _resolve_mention_fn(
                    product_repo,
                    topic_text,
                    context_build_id=payload.context_build_id,
                )
                if mention.status == "resolved" and mention.product_id:
                    resolved_target = str(mention.product_id)
                    legacy_selected = [resolved_target]
                elif mention.status == "ambiguous" and mention.candidates:
                    if _is_comparison_request(topic_text):
                        sides = _split_comparison_sides(topic_text)
                        if len(sides) == 2:
                            side_ids2: list[str] = []
                            missing2: list[dict] = []
                            for side in sides:
                                pid2, cands2 = await _resolve_comparison_side(product_repo, side)
                                if pid2:
                                    side_ids2.append(pid2)
                                else:
                                    missing2.append({"side": side, "candidates": cands2})
                            if len(side_ids2) == 2 and not missing2:
                                legacy_selected = side_ids2
                                resolved_target = None
                            else:
                                raise HTTPException(
                                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    detail={
                                        "reason": "marketing_comparison_needs_clarification",
                                        "missing_sides": missing2,
                                    },
                                )
                        else:
                            raise HTTPException(
                                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail={
                                    "reason": "marketing_product_ambiguous",
                                    "candidates": [c.to_dict() for c in mention.candidates],
                                },
                            )
                    else:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail={
                                "reason": "marketing_product_ambiguous",
                                "candidates": [c.to_dict() for c in mention.candidates],
                            },
                        )
                elif mention.status == "ambiguous":
                    named_retry = named_first
                    if named_retry is None:
                        named_retry = await resolve_named_product(product_repo, topic_text)
                    if named_retry and named_retry.status == "resolved" and named_retry.product_id:
                        resolved_target = str(named_retry.product_id)
                        legacy_selected = [resolved_target]
                    else:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail={
                                "reason": "marketing_product_ambiguous",
                                "candidates": [c.to_dict() for c in mention.candidates],
                            },
                        )
                elif mention.status == "data_unavailable":
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="marketing_product_lookup_unavailable",
                    )
                else:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail={
                            "reason": "marketing_product_not_found",
                            "candidates": [],
                        },
                    )

    if content_type in _MARKETING_TYPES and (resolved_target or (legacy_selected and len(legacy_selected) > 1)):
        topic = (payload.topic or "").strip()
        if legacy_selected and len(legacy_selected) > 1:
            names: list[str] = []
            for pid in legacy_selected:
                row = await product_repo.get_by_id(pid)
                nm = str((row or {}).get("name") or "").strip()
                if nm and nm not in names:
                    names.append(nm)
            prefix = " — ".join(names)
            source_query = f"{prefix} — {topic}" if topic else prefix
            resolved_target = None
        else:
            product_row = await product_repo.get_by_id(resolved_target)
            product_name = str((product_row or {}).get("name") or "")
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

    # The quantity the draft quotes. A revision turn states it in the
    # request ("khách đổi thành 20 chiếc"), and the Rule Engine must
    # price that quantity instead of a single unit. The saved state
    # only applies when the request itself is silent, so a new order
    # never inherits the previous turn's quantity.
    draft_qty = _extract_qty(source_query)
    if draft_qty is None and payload.previous_content:
        draft_qty = _extract_qty(payload.previous_content)
    if draft_qty is None and state.confirmed_qty:
        draft_qty = int(state.confirmed_qty)

    # The product this chat is about. A revision turn rarely names it,
    # so it is remembered here for the next turn to pick up.
    if resolved_target:
        state.active_product_id = str(resolved_target)
        try:
            from repositories.products import product_repo as _product_repo
            _row = await _product_repo.get_by_id(resolved_target)
            state.active_product_name = str((_row or {}).get("name") or "") or None
        except Exception:
            pass
    if draft_qty:
        state.confirmed_qty = int(draft_qty)
    try:
        await upsert_state(state)
    except Exception:
        logger.exception("content.state_save_failed for conversation %s", conversation_id)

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
        qty=draft_qty or 1,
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
