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
