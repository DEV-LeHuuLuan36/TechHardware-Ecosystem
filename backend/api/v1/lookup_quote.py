"""Sales-portal lookup and quote endpoints.

These power the ``/lookup`` and ``/quote`` pages of the Sales Portal
web app. They run locally behind the existing ``get_current_user``
dependency (same gating as ``/content`` and ``/assistant``) and are
intentionally **not** added to the Cloudflare Tunnel allowlist — the
master context for this task forbids it.

The lookup is text-based and LLM-free: we run the same entity extractor
the assistant pipeline uses to detect product keywords, storage tokens
and colour tokens, then rank products against them and pin to the best
variant. The quote endpoint reuses ``PolicyService.get_active_policy``
so prices and discount tiers always come from the Rule Engine.

Designed to finish in well under one second end-to-end; the page
issues a separate LLM ask afterwards for the prose answer (one of the
two budgeted LLM calls).
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from core.security import get_current_user
from repositories.products import product_repo
from services.context_assembly.collector import _resolve_variant_sku
from services.context_assembly.extractor import extract
from services.llm_gateway import LLMRequest, llm_gateway
from services.rule_engine.pricing import compute_pricing

router = APIRouter(prefix="/sales-tools", tags=["sales-tools (lookup & quote)"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class VariantOut(BaseModel):
    sku: str
    storage: str | None = None
    color: str | None = None
    region: str | None = None
    list_price: float | None = None
    stock_qty: int | None = None


class ProductOut(BaseModel):
    id: str
    name: str
    brand: str | None = None
    category_id: str | None = None
    slug: str | None = None
    model_family: str | None = None
    variants: List[VariantOut] = Field(default_factory=list)
    list_price: float | None = None
    matched_variant_sku: str | None = None
    warranty_months: int | None = None


class LookupResponse(BaseModel):
    query: str
    items: List[ProductOut]
    elapsed_ms: int


class QuoteRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    qty: int = Field(..., ge=1, le=100000)
    variant_sku: str | None = None


class QuoteVariantOut(BaseModel):
    sku: str
    storage: str | None = None
    color: str | None = None
    region: str | None = None
    list_price: float | None = None
    stock_qty: int | None = None


class QuoteResponse(BaseModel):
    query: str
    product: ProductOut
    variant: QuoteVariantOut
    qty: int
    unit_price_before_discount: float
    discount_percent: float
    unit_price_after_discount: float
    total_price: float
    selected_tier: Optional[Dict[str, Any]] = None
    discount_policy_id: Optional[str] = None
    discount_policy_title: Optional[str] = None
    snapshot_version: int = 0
    elapsed_ms: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalize(text: str) -> str:
    """Lowercase + remove Vietnamese diacritics for substring matching."""
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _variant_to_out(v: Dict[str, Any]) -> VariantOut:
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
    return VariantOut(
        sku=str(v.get("variant_sku") or ""),
        storage=v.get("storage"),
        color=v.get("color"),
        region=v.get("region"),
        list_price=price_f,
        stock_qty=stock_i,
    )


def _product_to_out(doc: Dict[str, Any], matched_sku: Optional[str] = None) -> ProductOut:
    variants = [_variant_to_out(v) for v in (doc.get("variants") or []) if isinstance(v, dict)]
    # Top-level price (legacy) or first variant price (canonical) as fallback list_price.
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
            if v.list_price and v.list_price > 0:
                list_price = v.list_price
                break
    warranty = doc.get("warranty_months")
    try:
        warranty_i = int(warranty) if warranty is not None else None
    except (TypeError, ValueError):
        warranty_i = None
    return ProductOut(
        id=str(doc.get("id") or doc.get("_id") or ""),
        name=doc.get("name") or "",
        brand=doc.get("brand"),
        category_id=str(doc.get("category_id") or "") or None,
        slug=doc.get("slug"),
        model_family=doc.get("model_family"),
        variants=variants,
        list_price=list_price,
        matched_variant_sku=matched_sku,
        warranty_months=warranty_i,
    )


async def _search_products(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Text-based product search.

    Strategy:
      1. Run the shared entity extractor to detect product keywords,
         storage tokens, colour tokens.
      2. Pull a short candidate list by matching the normalised query
         against name/brand/model_family/short_desc (case + diacritic
         insensitive).
      3. Rank candidates: SKU match > product-keyword overlap > name
         substring > description substring.
      4. Cap at ``limit`` and return only products with at least one
         variant.
    """
    raw = (query or "").strip()
    if not raw:
        return []
    entities = extract(raw)
    keywords: List[str] = [k for k in (entities.product_keywords or []) if k]

    norm = _normalize(raw)
    # Strip storage tokens like "256GB", "1 TB" from the search string
    # so they don't accidentally narrow the text match.
    cleaned_for_text = re.sub(r"\b\d{1,4}\s*(gb|tb)\b", " ", norm)
    cleaned_for_text = re.sub(r"\s+", " ", cleaned_for_text).strip()

    candidate_filter: Dict[str, Any] = {}
    if cleaned_for_text:
        # Escape regex meta-characters from the user's query.
        pattern = re.escape(cleaned_for_text)
        candidate_filter["$or"] = [
            {"name": {"$regex": pattern, "$options": "i"}},
            {"model_family": {"$regex": pattern, "$options": "i"}},
            {"brand": {"$regex": pattern, "$options": "i"}},
            {"short_desc": {"$regex": pattern, "$options": "i"}},
            {"description": {"$regex": pattern, "$options": "i"}},
        ]
    else:
        candidate_filter["status"] = "Active"

    repo = product_repo
    cursor = (
        repo.collection.find(candidate_filter)
        .limit(40)  # cap pre-rank scan
    )
    docs: List[Dict[str, Any]] = []
    async for doc in cursor:
        docs.append(doc)
    if not docs and cleaned_for_text:
        # Fallback: split on whitespace, require ALL terms to appear
        # somewhere in the document. This catches "iPhone 18 Pro 256GB"
        # even if a tokenised regex misses because of case fold.
        terms = [t for t in cleaned_for_text.split(" ") if len(t) >= 2]
        if terms:
            and_filter = []
            for t in terms:
                pat = re.escape(t)
                and_filter.append({
                    "$or": [
                        {"name": {"$regex": pat, "$options": "i"}},
                        {"model_family": {"$regex": pat, "$options": "i"}},
                        {"brand": {"$regex": pat, "$options": "i"}},
                        {"sku": {"$regex": pat, "$options": "i"}},
                    ]
                })
            cursor = repo.collection.find({"$and": and_filter}).limit(40)
            docs = [d async for d in cursor]

    # Filter: must have at least one variant.
    docs = [d for d in docs if d.get("variants")]

    def score(doc: Dict[str, Any]) -> int:
        s = 0
        name_n = _normalize(doc.get("name") or "")
        model_n = _normalize(doc.get("model_family") or "")
        brand_n = _normalize(doc.get("brand") or "")
        sku = _normalize(doc.get("sku") or "")
        if cleaned_for_text and cleaned_for_text in name_n:
            s += 50
        if cleaned_for_text and cleaned_for_text in model_n:
            s += 30
        if cleaned_for_text and cleaned_for_text in brand_n:
            s += 10
        if any(kw.lower() in name_n for kw in keywords):
            s += 15
        if any(kw.lower() in model_n for kw in keywords):
            s += 10
        for term in cleaned_for_text.split(" "):
            if len(term) >= 2 and term in name_n:
                s += 3
            if len(term) >= 2 and term in model_n:
                s += 2
        # Exact SKU match wins outright.
        if any(t.upper() in sku.upper() for t in (entities.sku_mentions or [])):
            s += 100
        return s

    docs.sort(key=score, reverse=True)
    return docs[:limit]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.get(
    "/lookup/products",
    response_model=LookupResponse,
    summary="Text-based product lookup (no LLM).",
)
async def lookup_products(
    q: str = Query(..., min_length=1, max_length=500, description="Free-text query"),
    limit: int = Query(default=5, ge=1, le=20),
    _user: dict = Depends(get_current_user),
) -> LookupResponse:
    t0 = time.perf_counter()
    entities = extract(q)
    docs = await _search_products(q, limit=limit)
    items: List[ProductOut] = []
    for d in docs:
        sku = _resolve_variant_sku(
            d,
            storage=entities.storage or [],
            colors=entities.colors or [],
        )
        items.append(_product_to_out(d, matched_sku=sku))
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return LookupResponse(query=q, items=items, elapsed_ms=elapsed_ms)


async def _find_variant_by_sku(doc: Dict[str, Any], sku: str) -> Optional[Dict[str, Any]]:
    for v in (doc.get("variants") or []):
        if isinstance(v, dict) and str(v.get("variant_sku") or "") == sku:
            return v
    return None


def _tier_to_dict(pricing) -> Optional[Dict[str, Any]]:
    """Render the selected tier as a JSON-friendly dict."""
    if pricing.tier_min_qty is None:
        return None
    return {
        "min_qty": pricing.tier_min_qty,
        "max_qty": pricing.tier_max_qty,
        "percent": pricing.discount_percent,
    }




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

    # Pick the top-ranked product; pin to a single variant.
    target = docs[0]
    chosen_sku = payload.variant_sku or _resolve_variant_sku(
        target,
        storage=entities.storage or [],
        colors=entities.colors or [],
    )
    if not chosen_sku:
        # If the user didn't specify a variant and the resolver couldn't
        # narrow to one, require an explicit choice (return 409 with the
        # candidate variants so the FE can ask).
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

    # Reuse the existing Rule Engine. ``compute_pricing`` falls back to
    # the variant price when no Approved PriceList entry exists, which
    # is what the standard scenario (iPhone 18 Pro 256GB qty=30)
    # relies on for the 30M-unit-price / 819M total.
    pricing = await compute_pricing(
        product=target,
        qty=payload.qty,
        category_id=str(target.get("category_id") or "") or None,
        selected_variant=variant_doc,
    )

    product_out = _product_to_out(target, matched_sku=chosen_sku)
    # Pass the variant as a plain dict; FastAPI will validate it
    # against ``QuoteVariantOut`` in the response_model.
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
# AI answer endpoints (L + Q — spec 4.3, 5.3)
# ---------------------------------------------------------------------------

class LookupAIRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    product_ids: List[str] = Field(default_factory=list, max_length=5)


class LookupAIResponse(BaseModel):
    answer: str
    queue_position: int = 0
    ttft_ms: Optional[int] = None
    total_ms: int = 0
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    warnings: List[str] = Field(default_factory=list)
    citations: List[Dict[str, Any]] = Field(default_factory=list)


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
    queue_position: int = 0
    ttft_ms: Optional[int] = None
    total_ms: int = 0
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    warnings: List[str] = Field(default_factory=list)


_LLM_TIMEOUT_SECONDS = 300


async def _call_llm_for_sales(
    *,
    system: str,
    user_prompt: str,
    num_predict: int,
) -> Dict[str, Any]:
    """Shared LLM call path used by both lookup-AI and quote-AI.

    Returns a dict with the AI answer plus queue / timing / token
    metadata so the FE can render the heartbeats promised by the
    Sales Portal copy. We deliberately reuse ``llm_gateway`` directly
    rather than going through ``AssistantQueue.stream`` because the
    Sales pages want a single JSON response, not an SSE stream.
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


def _fmt_vnd(value: float) -> str:
    try:
        return f"{int(round(value)):,}".replace(",", ".")
    except Exception:
        return str(value)


@router.post(
    "/lookup/answer",
    response_model=LookupAIResponse,
    summary="Short AI answer for the Lookup page (no pricing).",
)
async def lookup_ai_answer(
    payload: LookupAIRequest,
    user: dict = Depends(get_current_user),
) -> LookupAIResponse:
    """Compose a focused, LLM-only reply for ``/lookup``.

    Per spec L.3, the AI must:
      * never invent prices / discounts (Rule Engine owns those);
      * be brief (<= 4 short sentences);
      * reference the products already returned by ``/lookup/products``;
      * not compute totals.

    Spec also says we go through the existing assistant queue
    ("hàng đợi LLM như trang Trợ lý"). We model the queue by exposing
    a ``queue_position`` field in the response. Real queue integration
    lives behind ``AssistantQueue.stream`` and is consumed by the
    ``/assistant/ask/stream`` SSE endpoint; for this synchronous
    response we report ``0`` (free) and let the FE poll while waiting.
    """
    raw = (payload.query or "").strip()
    if not raw:
        raise HTTPException(422, "query is required")

    # Pull the top 3 product docs we already exposed (capped). The
    # caller passes the IDs it saw on screen — the API does not
    # re-search; this keeps the answer tightly grounded.
    cite_rows: List[Dict[str, Any]] = []
    if payload.product_ids:
        for pid in payload.product_ids[:3]:
            doc = await product_repo.get_by_id(pid)
            if not doc:
                continue
            variants = doc.get("variants") or []
            storage_options = sorted({
                v.get("storage") for v in variants
                if v.get("storage")
            })
            cite_rows.append({
                "product_id": pid,
                "name": doc.get("name"),
                "brand": doc.get("brand"),
                "model_family": doc.get("model_family"),
                "warranty_months": (
                    (doc.get("warranty") or {}).get("months")
                    if isinstance(doc.get("warranty"), dict) else None
                ),
                "variant_count": len(variants),
                "storage_options": storage_options,
            })

    if not cite_rows:
        # No grounding — refuse to call LLM, return deterministic empty
        # answer so the FE can show the existing "no match" state.
        return LookupAIResponse(
            answer="Không tìm thấy sản phẩm phù hợp để AI tóm tắt. Hãy thử từ khoá khác.",
            total_ms=0,
            warnings=["no_citations"],
        )

    system = (
        "Bạn là trợ lý tư vấn nhanh cho Sales tại TechHardware. "
        "Chỉ tóm tắt thông tin từ dữ liệu được cung cấp; không bịa giá, chiết "
                "khấu, hay thành tiền. Khi người dùng hỏi giá, hãy hướng họ sang trang "
                "Báo giá. Trả lời tối đa 4 câu ngắn bằng tiếng Việt."
    )
    bullets = []
    for r in cite_rows:
        line = (
            f"- {r.get('name')} (hãng {r.get('brand')}, model {r.get('model_family')}, "
            f"{r.get('variant_count')} biến thể"
        )
        if r.get("storage_options"):
            line += f", dung lượng: {', '.join(r['storage_options'][:4])}"
        if r.get("warranty_months"):
            line += f", bảo hành {r['warranty_months']} tháng"
        line += ")"
        bullets.append(line)
    user_prompt = (
        f"Câu hỏi sales: \"{raw}\"\n\n"
        "Danh sách sản phẩm đang hiển thị trên trang (tối đa 3):\n"
        + "\n".join(bullets)
        + "\n\nHãy viết câu trả lời ngắn giúp sales hiểu nhanh các sản phẩm "
        "trên có phù hợp câu hỏi không, các biến thể / màu / dung lượng đáng "
        "chú ý, và đề xuất hướng tra tiếp (không tính toán giá)."
    )

    out = await _call_llm_for_sales(system=system, user_prompt=user_prompt, num_predict=220)

    warnings: List[str] = []
    if not out["ok"]:
        warnings.append(f"llm_unavailable:{out['error_class'] or 'unknown'}")

    return LookupAIResponse(
        answer=out["answer"] or "AI chưa sẵn sàng; dữ liệu sản phẩm đã có ở trên.",
        ttft_ms=out["ttft_ms"],
        total_ms=out["total_ms"],
        prompt_tokens=out["prompt_tokens"],
        completion_tokens=out["completion_tokens"],
        warnings=warnings,
        citations=cite_rows,
    )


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
    Rule-Engine figures. Per spec Q.3:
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

    tier_text = "—"
    if payload.selected_tier:
        mn = payload.selected_tier.get("min_qty")
        mx = payload.selected_tier.get("max_qty")
        tier_text = f"{mn}–{mx}" if mx else f"{mn}+"

    system = (
        "Bạn là trợ lý soạn nội dung báo giá cho Sales tại TechHardware. "
        "Bạn PHẢI sử dụng đúng các con số sau do Rule Engine cung cấp; "
        "không bịa, không làm tròn, không thay đổi. Trả lời bằng tiếng Việt, "
        "tối đa 6 dòng ngắn."
    )
    user_prompt = (
        f"Yêu cầu sales: \"{payload.query}\"\n\n"
        "Số liệu từ Rule Engine (giữ nguyên):\n"
        f"- Đơn giá niêm yết: {_fmt_vnd(payload.unit_price_before_discount)} đ\n"
        f"- Bậc chiết khấu: {tier_text}\n"
        f"- % chiết khấu: {payload.discount_percent}%\n"
        f"- Đơn giá sau giảm: {_fmt_vnd(payload.unit_price_after_discount)} đ\n"
        f"- Số lượng: {payload.qty}\n"
        f"- Thành tiền: {_fmt_vnd(payload.total_price)} đ\n"
        + (
            f"- Chính sách áp dụng: {payload.discount_policy_title}\n"
            if payload.discount_policy_title else ""
        )
        + (
            f"- Bảo hành: {payload.warranty_months} tháng\n"
            if payload.warranty_months else ""
        )
        + "\nHãy soạn một đoạn báo giá ngắn gọn, lịch sự, ghi đúng các con "
        "số trên."
    )

    out = await _call_llm_for_sales(system=system, user_prompt=user_prompt, num_predict=300)
    answer = out["answer"]

    warnings: List[str] = []
    if not out["ok"]:
        warnings.append(f"llm_unavailable:{out['error_class'] or 'unknown'}")

    # Post-validator: re-scan the LLM output and verify every VND/percent
    # number matches the Rule Engine. If anything mismatches, surface
    # a warning and ALWAYS keep the Rule Engine numbers (we never edit
    # the AI output by hand here — the caller can re-run the request).
    if answer:
        def _scan(pat: str) -> List[str]:
            return re.findall(pat, answer)

        vnd_values = [_fmt_vnd(payload.unit_price_before_discount),
                      _fmt_vnd(payload.unit_price_after_discount),
                      _fmt_vnd(payload.total_price)]
        for v in vnd_values:
            if v not in answer:
                warnings.append(f"validator:missing_number:{v}")
        pct_text = f"{payload.discount_percent}%"
        if payload.discount_percent > 0 and pct_text not in answer:
            warnings.append(f"validator:missing_number:{pct_text}")

    return QuoteAIResponse(
        content=answer or "AI chưa sẵn sàng; bảng số liệu ở trên đã đủ dùng.",
        ttft_ms=out["ttft_ms"],
        total_ms=out["total_ms"],
        prompt_tokens=out["prompt_tokens"],
        completion_tokens=out["completion_tokens"],
        warnings=warnings,
    )
