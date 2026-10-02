"""Sales-portal quote endpoint.

Powers the bulk-order quote flow used by the Content Studio
(``quote_email``) and any other Sales Portal surface that needs a
Rule-Engine quote plus AI-drafted intro/outro. Lookup was removed in
T43-S0 — that page is gone, so this router intentionally exposes
only ``/sales-tools/quote/compute``,
``/sales-tools/quote/compute-bulk`` and
``/sales-tools/quote/answer``.

The AI never writes the numbers in the body. Body is composed
deterministically from Rule Engine figures (see
``services.quote_content``); AI only drafts intro/outro and is
refused if it tries to insert any figure in either.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, conint

from core.security import get_current_user
from repositories.products import product_repo
from services.context_assembly.collector import _resolve_variant_sku
from services.context_assembly.extractor import extract
from services.llm_gateway import LLMRequest, llm_gateway
from services.quote_content import (
    DEFAULT_INTRO_VI,
    DEFAULT_OUTRO_VI,
    QuoteFigures,
    assemble_full_text,
    compose_quote_body,
    detect_numbers_in_text,
    validate_full_text,
)
from services.rule_engine.pricing import compute_pricing

router = APIRouter(prefix="/sales-tools", tags=["sales-tools (quote)"])


# ---------------------------------------------------------------------------
# Schemas — /quote/compute
# ---------------------------------------------------------------------------

class QuoteVariantOut(BaseModel):
    sku: str
    storage: str | None = None
    color: str | None = None
    region: str | None = None
    list_price: float | None = None
    stock_qty: int | None = None


class QuoteProductOut(BaseModel):
    id: str
    name: str
    brand: str | None = None
    category_id: str | None = None
    model_family: str | None = None
    list_price: float | None = None
    matched_variant_sku: str | None = None
    warranty_months: int | None = None


class QuoteRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    qty: int = Field(..., ge=1, le=100000)
    variant_sku: str | None = None


class QuoteResponse(BaseModel):
    query: str
    product: QuoteProductOut
    variant: QuoteVariantOut
    qty: int
    unit_price_before_discount: float
    discount_percent: float
    unit_price_after_discount: float
    total_price: float
    selected_tier: Optional[Dict[str, Any]] = None
    discount_policy_id: str | None = None
    discount_policy_title: str | None = None
    snapshot_version: int = 0
    elapsed_ms: int


# ---------------------------------------------------------------------------
# Schemas — /quote/answer
# ---------------------------------------------------------------------------

class QuoteAIRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    qty: int = Field(..., ge=1)
    variant_sku: Optional[str] = None
    product_id: Optional[str] = None
    unit_price_before_discount: float = Field(..., ge=0)
    discount_percent: float = Field(..., ge=0, le=100)
    unit_price_after_discount: float = Field(..., ge=0)
    total_price: float = Field(..., ge=0)
    selected_tier: Optional[Dict[str, Any]] = None
    discount_policy_title: Optional[str] = None
    warranty_months: Optional[int] = None


class QuoteAIResponse(BaseModel):
    content: str
    intro: str | None = None
    outro: str | None = None
    body: str | None = None
    ai_fallback: bool = False
    queue_position: int = 0
    ttft_ms: Optional[int] = None
    total_ms: int = 0
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    warnings: List[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _search_products(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Text-based product search used by the quote endpoint.

    Reuses the abbreviation-aware engine so ``iPhone 18 Pro 256GB``
    and ``ip18pm 256gb`` resolve to the same product / variant.
    """
    from services.product_search import search_products

    if not (query or "").strip():
        return []
    search = await search_products(product_repo, query, limit=limit)
    return [hit.doc for hit in search.items]


async def _find_variant_by_sku(doc: Dict[str, Any], sku: str) -> Optional[Dict[str, Any]]:
    for v in (doc.get("variants") or []):
        if isinstance(v, dict) and str(v.get("variant_sku") or "") == sku:
            return v
    return None


def _variant_to_out(v: Dict[str, Any]) -> QuoteVariantOut:
    price = v.get("price")
    try:
        price_f = float(price) if price is not None else None
    except (TypeError, ValueError):
        price_f = None
    stock = v.get("stock_qty")
    try:
        stock_i = int(stock) if stock is not None else None
    except (TypeError, ValueError):
        stock_i = None
    return QuoteVariantOut(
        sku=str(v.get("variant_sku") or ""),
        storage=v.get("storage"),
        color=v.get("color"),
        region=v.get("region"),
        list_price=price_f,
        stock_qty=stock_i,
    )


def _product_to_out(doc: Dict[str, Any], matched_sku: Optional[str] = None) -> QuoteProductOut:
    variants = doc.get("variants") or []
    list_price: Optional[float] = None
    root_price = doc.get("price")
    if root_price is not None:
        try:
            lp = float(root_price)
            if lp > 0:
                list_price = lp
        except (TypeError, ValueError):
            pass
    if list_price is None:
        for v in variants:
            if isinstance(v, dict):
                p = v.get("price")
                if p is not None:
                    try:
                        pf = float(p)
                        if pf > 0:
                            list_price = pf
                            break
                    except (TypeError, ValueError):
                        continue
    warranty = doc.get("warranty_months")
    try:
        warranty_i = int(warranty) if warranty is not None else None
    except (TypeError, ValueError):
        warranty_i = None
    return QuoteProductOut(
        id=str(doc.get("id") or doc.get("_id") or ""),
        name=doc.get("name") or "",
        brand=doc.get("brand"),
        category_id=str(doc.get("category_id") or "") or None,
        model_family=doc.get("model_family"),
        list_price=list_price,
        matched_variant_sku=matched_sku,
        warranty_months=warranty_i,
    )


def _tier_to_dict(pricing) -> Optional[Dict[str, Any]]:
    """Render the selected tier as a JSON-friendly dict."""
    if pricing.tier_min_qty is None:
        return None
    return {
        "min_qty": pricing.tier_min_qty,
        "max_qty": pricing.tier_max_qty,
        "percent": pricing.discount_percent,
    }


# ---------------------------------------------------------------------------
# /quote/compute — Rule Engine only
# ---------------------------------------------------------------------------

@router.post(
    "/quote/compute",
    response_model=QuoteResponse,
    summary="Compute a quote for one (product, qty) pair using the Rule Engine.",
)
async def quote_compute(
    payload: QuoteRequest,
    _user: dict = Depends(get_current_user),
) -> QuoteResponse:
    if payload.qty < 1:
        raise HTTPException(status_code=422, detail="qty must be >= 1")
    t0 = time.perf_counter()
    entities = extract(payload.query)
    docs = await _search_products(payload.query, limit=10)
    if not docs:
        raise HTTPException(status_code=404, detail="no product matches the query")

    target = docs[0]
    chosen_sku = payload.variant_sku or _resolve_variant_sku(
        target,
        storage=entities.storage or [],
        colors=entities.colors or [],
    )
    if not chosen_sku:
        candidates = [
            v for v in (target.get("variants") or [])
            if isinstance(v, dict) and v.get("variant_sku")
        ]
        if len(candidates) > 1:
            raise HTTPException(
                status_code=409,
                detail={
                    "reason": "ambiguous_variant",
                    "product_id": str(target.get("_id")),
                    "candidates": [
                        {
                            "sku": v.get("variant_sku"),
                            "storage": v.get("storage"),
                            "color": v.get("color"),
                            "region": v.get("region"),
                        }
                        for v in candidates
                    ],
                },
            )
        chosen_sku = str(candidates[0].get("variant_sku"))

    variant_doc = await _find_variant_by_sku(target, chosen_sku)
    if variant_doc is None:
        raise HTTPException(status_code=404, detail=f"variant {chosen_sku!r} not found")

    pricing = await compute_pricing(
        product=target,
        qty=payload.qty,
        category_id=str(target.get("category_id") or "") or None,
        selected_variant=variant_doc,
    )

    product_out = _product_to_out(target, matched_sku=chosen_sku)
    variant_raw = _variant_to_out(variant_doc).model_dump()
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return QuoteResponse(
        query=payload.query,
        product=product_out,
        variant=variant_raw,
        qty=payload.qty,
        unit_price_before_discount=float(pricing.list_price or 0.0),
        discount_percent=float(pricing.discount_percent or 0.0),
        unit_price_after_discount=float(pricing.unit_price_after_discount or 0.0),
        total_price=float(pricing.total_price or 0.0),
        selected_tier=_tier_to_dict(pricing),
        discount_policy_id=pricing.discount_policy_id,
        discount_policy_title=pricing.discount_policy_title,
        snapshot_version=int(pricing.price_list_version_no or 0),
        elapsed_ms=elapsed_ms,
    )


# ---------------------------------------------------------------------------
# /quote/answer — deterministic body + AI intro/outro + post-validator
# ---------------------------------------------------------------------------

_LLM_TIMEOUT_SECONDS = 300


async def _call_llm_for_sales(
    *,
    system: str,
    user_prompt: str,
    num_predict: int,
) -> Dict[str, Any]:
    """Shared LLM call path used by quote AI.

    Returns a dict with the AI answer plus timing / token metadata so
    the FE can render the heartbeats promised by the Sales Portal copy.
    """
    t0 = time.perf_counter()
    res = await llm_gateway.ask(LLMRequest(
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_prompt},
        ],
        num_predict=num_predict,
        timeout_seconds=_LLM_TIMEOUT_SECONDS,
    ))
    total_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "answer": (res.answer or "").strip() if res.ok else "",
        "ok": res.ok,
        "error_class": res.error_class,
        "ttft_ms": res.ttft_ms,
        "total_ms": total_ms,
        "prompt_tokens": res.prompt_tokens,
        "completion_tokens": res.completion_tokens,
        "model_used": res.model_used,
    }


@router.post(
    "/quote/answer",
    response_model=QuoteAIResponse,
    summary="AI-drafted quote content (uses Rule Engine numbers).",
)
async def quote_ai_answer(
    payload: QuoteAIRequest,
    user: dict = Depends(get_current_user),
) -> QuoteAIResponse:
    """AI composes a short Vietnamese quote description from the
    Rule-Engine figures. Per spec Q.3 / T43-S0 §3:
      * numbers come only from the Rule Engine (request payload);
      * output is short, in Vietnamese;
      * a post-validator checks every number matches the payload;
      * we never modify the numbers in the answer (validator is the
        "chốt" that locks them in).
    """
    if not (payload.query or "").strip():
        raise HTTPException(422, "query is required")
    if payload.qty < 1:
        raise HTTPException(422, "qty must be >= 1")

    policy_version = int((payload.selected_tier or {}).get("version_no") or 0)
    body_text = compose_quote_body(
        unit_price_before_discount=payload.unit_price_before_discount,
        discount_percent=payload.discount_percent,
        unit_price_after_discount=payload.unit_price_after_discount,
        qty=payload.qty,
        total_price=payload.total_price,
        selected_tier=payload.selected_tier,
        discount_policy_title=payload.discount_policy_title,
        warranty_months=payload.warranty_months,
        policy_version=policy_version,
    )

    system = (
        "Bạn là trợ lý nội bộ của cửa hàng TechHardware, hỗ trợ nhân viên Sales "
        "soạn đoạn tin nhắn gửi cho khách hàng doanh nghiệp.\n"
        "Bạn sẽ nhận được phần số liệu đã được hệ thống tính sẵn từ Rule Engine "
        "và CHỈ viết phần mở đầu (tối đa 2 câu) và phần kết thúc (tối đa 2 câu) "
        "bằng tiếng Việt. Tuyệt đối KHÔNG chèn bất kỳ con số nào (giá, phần "
        "trăm, số lượng, ngày tháng, phiên bản, mã sản phẩm) trong phần bạn viết; "
        "các con số sẽ do hệ thống tự chèn vào giữa. Trả lời đúng 2 phần, "
        "phân cách bằng dòng '<<<OUTRO>>>'."
    )
    user_prompt = (
        f"Yêu cầu sales: \"{payload.query}\"\n\n"
        "Số liệu đã có (do hệ thống chèn tự động; bạn không cần lặp lại):\n"
        f"- Số lượng: {payload.qty}\n"
        f"- % chiết khấu: {payload.discount_percent:g}%\n"
        f"- Bảo hành: {payload.warranty_months or '—'} tháng\n"
        f"- Chính sách: {payload.discount_policy_title or '—'}\n\n"
        "Hãy trả lời gồm:\n"
        "1) Phần mở đầu (tối đa 2 câu tiếng Việt, lịch sự).\n"
        "2) Một dòng duy nhất chứa '<<<OUTRO>>>'.\n"
        "3) Phần kết thúc (tối đa 2 câu tiếng Việt).\n"
        "Không viết thêm bất kỳ con số nào."
    )

    out = await _call_llm_for_sales(
        system=system, user_prompt=user_prompt, num_predict=180
    )
    raw_answer = (out["answer"] or "").strip()

    warnings: List[str] = []
    if not out["ok"]:
        warnings.append(f"llm_unavailable:{out['error_class'] or 'unknown'}")

    intro: str
    outro: str
    ai_fallback = False
    if raw_answer and "<<<OUTRO>>>" in raw_answer:
        parts = raw_answer.split("<<<OUTRO>>>", 1)
        candidate_intro = parts[0].strip()
        candidate_outro = parts[1].strip()
        bad_intro = bool(detect_numbers_in_text(candidate_intro))
        bad_outro = bool(detect_numbers_in_text(candidate_outro))
        if bad_intro or bad_outro or not candidate_intro or not candidate_outro:
            intro = DEFAULT_INTRO_VI
            outro = DEFAULT_OUTRO_VI
            ai_fallback = True
            warnings.append("ai_fallback:numbered_or_malformed")
        else:
            intro = candidate_intro
            outro = candidate_outro
    else:
        intro = DEFAULT_INTRO_VI
        outro = DEFAULT_OUTRO_VI
        ai_fallback = True
        if not raw_answer:
            warnings.append("ai_fallback:empty_answer")
        else:
            warnings.append("ai_fallback:missing_sentinel")

    final_text = assemble_full_text(intro, body_text, outro)

    figures = QuoteFigures(
        unit_price_before_discount=payload.unit_price_before_discount,
        discount_percent=payload.discount_percent,
        unit_price_after_discount=payload.unit_price_after_discount,
        total_price=payload.total_price,
    )
    warnings.extend(validate_full_text(final_text, figures=figures))

    return QuoteAIResponse(
        content=final_text,
        intro=intro,
        outro=outro,
        body=body_text,
        ai_fallback=ai_fallback,
        ttft_ms=out["ttft_ms"],
        total_ms=out["total_ms"],
        prompt_tokens=out["prompt_tokens"],
        completion_tokens=out["completion_tokens"],
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Schemas — /quote/compute-bulk  (multi-line bulk quote, mục 2)
# ---------------------------------------------------------------------------

MAX_BULK_LINES = 20


class BulkQuoteLine(BaseModel):
    """One line of a bulk quote.

    ``product_id`` MUST be the product's Mongo _id string. ``qty`` is
    an integer >= 1. ``variant_sku`` is optional; when omitted the
    server picks the first positive-price variant for that product.
    """
    product_id: str = Field(..., min_length=1)
    qty: int = Field(..., ge=1, le=100_000)
    variant_sku: Optional[str] = None


class BulkQuoteRequest(BaseModel):
    lines: List[BulkQuoteLine] = Field(..., min_length=1, max_length=MAX_BULK_LINES)


class BulkQuoteLineOut(BaseModel):
    line_id: str
    product_id: str
    product_name: str
    variant_sku: Optional[str] = None
    qty: int
    unit_price_before_discount: float
    discount_percent: float
    discount_tier: Optional[Dict[str, Any]] = None
    unit_price_after_discount: float
    total_price: float
    combo_applied: bool = False
    combo_percent: Optional[float] = None
    applied_rule: Optional[str] = None  # "quantity_tier" | "combo" | "highest_wins"


class BulkQuoteResponse(BaseModel):
    lines: List[BulkQuoteLineOut]
    total_before_combo: float
    total_after_combo: float
    grand_total: float
    elapsed_ms: int


# ---------------------------------------------------------------------------
# Helpers — combo matching (mục 2: combo on accessory line, highest wins)
# ---------------------------------------------------------------------------

def _norm_lower(s: Any) -> str:
    return str(s or "").strip().lower()


def _product_matches_main_token(product_doc: Dict[str, Any], main_token: str) -> bool:
    """Return True when ``main_token`` matches this product.

    The DOCX format accepts:
    - a brand name (e.g. ``Apple``) — matches product.brand
    - a series / model family (e.g. ``iPhone 18 Pro``) — matches
      product.model_family
    - a SKU (e.g. ``IP18P-256-XAM-VN``) — matches any variant's
      variant_sku, or the product-level sku
    """
    needle = _norm_lower(main_token)
    if not needle:
        return False
    if _norm_lower(product_doc.get("brand")) == needle:
        return True
    if _norm_lower(product_doc.get("model_family")) == needle:
        return True
    if _norm_lower(product_doc.get("sku")) == needle:
        return True
    for v in product_doc.get("variants") or []:
        if isinstance(v, dict) and _norm_lower(v.get("variant_sku")) == needle:
            return True
    return False


def _product_matches_accessory_token(
    product_doc: Dict[str, Any], accessory_token: str
) -> bool:
    """Return True when ``accessory_token`` matches this product.

    The DOCX format accepts either a SKU (matches any variant) or
    a category label (matches product.category_id / category name).
    """
    needle = _norm_lower(accessory_token)
    if not needle:
        return False
    if _norm_lower(product_doc.get("sku")) == needle:
        return True
    if _norm_lower(product_doc.get("category_id")) == needle:
        return True
    cat = product_doc.get("category")
    if isinstance(cat, str) and _norm_lower(cat) == needle:
        return True
    for v in product_doc.get("variants") or []:
        if isinstance(v, dict) and _norm_lower(v.get("variant_sku")) == needle:
            return True
    return False


def _match_combo_for_accessory(
    accessory_doc: Dict[str, Any],
    other_lines: List[Dict[str, Any]],
    combo_rules: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Return the first combo rule that applies to the accessory
    line given the rest of the order. ``other_lines`` is a list of
    pricing + product dicts for the non-accessory rows; we look for a
    combo whose ``main`` matches any of those products and whose
    ``accessory`` matches the accessory."""
    for rule in combo_rules:
        accessory_ok = _product_matches_accessory_token(
            accessory_doc, rule.get("accessory")
        )
        if not accessory_ok:
            continue
        for other in other_lines:
            other_doc = other.get("product") or {}
            if other_doc.get("id") == accessory_doc.get("id"):
                # Don't match against itself
                continue
            if _product_matches_main_token(other_doc, rule.get("main")):
                return rule
    return None


# ---------------------------------------------------------------------------
# /quote/compute-bulk — multi-line Rule Engine quote, combo-aware
# ---------------------------------------------------------------------------

@router.post(
    "/quote/compute-bulk",
    response_model=BulkQuoteResponse,
    summary="Compute a multi-line quote: per-line tier, combo on accessory, no stacking.",
)
async def quote_compute_bulk(
    payload: BulkQuoteRequest,
    _user: dict = Depends(get_current_user),
) -> BulkQuoteResponse:
    """Bulk quote.

    The Rule Engine computes every line independently against the
    quantity tiers. After the per-line tier pass we look for an
    active combo rule whose ``main`` matches one of the non-accessory
    lines AND whose ``accessory`` matches the current line. When one
    matches, the combo percent is applied to the accessory line — but
    only if it strictly exceeds the quantity-tier percent. The higher
    of the two is kept (``applied_rule = "highest_wins"``); the lines
    that fall back to the quantity tier carry
    ``applied_rule = "quantity_tier"``; lines touched by a combo but
    capped by the tier carry ``applied_rule = "highest_wins"`` with
    ``combo_applied = False`` so the FE can show "đã chọn mức cao
    hơn".

    The LLM is NOT called from this endpoint. Numbers come only from
    the Rule Engine. ``elapsed_ms`` is wall-clock for the whole
    multi-line pass.
    """
    t0 = time.perf_counter()
    # ---- 1. Resolve every product + variant row ----
    docs_by_id: Dict[str, Dict[str, Any]] = {}
    for line in payload.lines:
        pid = line.product_id
        if pid in docs_by_id:
            continue
        prod = await product_repo.get_by_id(pid)
        if prod is None:
            raise HTTPException(
                status_code=404,
                detail={"reason": "product_not_found", "product_id": pid},
            )
        # pick variant
        variant: Optional[Dict[str, Any]] = None
        if line.variant_sku:
            for v in (prod.get("variants") or []):
                if isinstance(v, dict) and str(v.get("variant_sku") or "") == line.variant_sku:
                    variant = v
                    break
            if variant is None:
                raise HTTPException(
                    status_code=404,
                    detail={
                        "reason": "variant_not_found",
                        "product_id": pid,
                        "variant_sku": line.variant_sku,
                    },
                )
        else:
            for v in (prod.get("variants") or []):
                if isinstance(v, dict):
                    try:
                        if float(v.get("price") or 0) > 0:
                            variant = v
                            break
                    except (TypeError, ValueError):
                        continue
        if variant is None:
            # fall back to the product itself; compute_pricing will
            # surface a data_error which we treat as a 422 so the
            # FE can render a useful message.
            raise HTTPException(
                status_code=422,
                detail={"reason": "no_listed_variant", "product_id": pid},
            )
        prod["id"] = str(prod.get("id") or prod.get("_id") or pid)
        prod["_resolved_variant"] = variant
        docs_by_id[pid] = prod

    # ---- 2. Per-line pricing (tier pass) ----
    from repositories.combo_rules import combo_rule_repo
    combo_rules = await combo_rule_repo.list_active()

    line_outputs: List[BulkQuoteLineOut] = []
    line_products: List[Dict[str, Any]] = []  # parallel to line_outputs
    for idx, line in enumerate(payload.lines):
        prod = docs_by_id[line.product_id]
        variant = prod["_resolved_variant"]
        pricing = await compute_pricing(
            product=prod,
            qty=line.qty,
            category_id=str(prod.get("category_id") or "") or None,
            selected_variant=variant,
        )
        tier_dict: Optional[Dict[str, Any]] = None
        if pricing.tier_min_qty is not None:
            tier_dict = {
                "min_qty": pricing.tier_min_qty,
                "max_qty": pricing.tier_max_qty,
                "percent": float(pricing.discount_percent or 0.0),
            }
        line_outputs.append(BulkQuoteLineOut(
            line_id=f"L{idx+1}",
            product_id=prod["id"],
            product_name=str(prod.get("name") or ""),
            variant_sku=str(variant.get("variant_sku") or ""),
            qty=line.qty,
            unit_price_before_discount=float(pricing.list_price or 0.0),
            discount_percent=float(pricing.discount_percent or 0.0),
            discount_tier=tier_dict,
            unit_price_after_discount=float(pricing.unit_price_after_discount or 0.0),
            total_price=float(pricing.total_price or 0.0),
            applied_rule="quantity_tier" if pricing.has_discount else None,
        ))
        line_products.append({"product": prod, "variant": variant, "line": line})

    # ---- 3. Combo pass ----
    total_after_combo = 0.0
    for i, out in enumerate(line_outputs):
        prod = line_products[i]["product"]
        # Combo only ever applies to accessory-shaped lines. We try
        # to match the current line as the accessory of an active
        # rule whose ``main`` is present in some OTHER line.
        rule = _match_combo_for_accessory(
            prod,
            [lp for j, lp in enumerate(line_products) if j != i],
            combo_rules,
        )
        if rule is None:
            total_after_combo += out.total_price
            continue
        combo_pct = float(rule.get("percent") or 0.0)
        if combo_pct > out.discount_percent:
            # combo strictly higher — apply it, drop the tier
            unit_after = round(out.unit_price_before_discount * (1 - combo_pct / 100), 2)
            total_after = round(unit_after * out.qty, 2)
            out.discount_percent = combo_pct
            out.unit_price_after_discount = unit_after
            out.total_price = total_after
            out.combo_applied = True
            out.combo_percent = combo_pct
            out.applied_rule = "combo"
        elif combo_pct > 0:
            # both apply, keep the higher (tier already applied)
            out.applied_rule = "highest_wins"
            out.combo_percent = combo_pct
        else:
            # combo percent is 0 — record but don't override
            out.applied_rule = out.applied_rule or "highest_wins"
            out.combo_percent = combo_pct
        total_after_combo += out.total_price

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    total_before = sum(lo.unit_price_before_discount * lo.qty for lo in line_outputs)
    return BulkQuoteResponse(
        lines=line_outputs,
        total_before_combo=round(total_before, 2),
        total_after_combo=round(total_after_combo, 2),
        grand_total=round(total_after_combo, 2),
        elapsed_ms=elapsed_ms,
    )
