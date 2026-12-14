"""Effective price per catalogue SKU — the single source of truth.

The customer pays the price that is in effect RIGHT NOW: the promo
price of the approved ``price_lists`` row whose window covers today,
otherwise the row's list price, otherwise the variant's stored price.
Every part of the system that has to decide "is this product inside
the budget" or "what do I quote for it" must read that same number.

Before this module the budget filter in
``services/context_assembly/collector.py`` read ``variant.price``
directly — the pre-promo list price — while the F-block quoted the
promo price. The filter therefore dropped products that were really
inside the budget (a 16.990.000đ phone on promo at 14.990.000đ was
rejected by a 15 triệu budget) and the assistant told the customer
nothing was available. This module gives both sides the same price.

The rules below are the ones the Rule Engine already applies
(``services/rule_engine/pricing.py``), so the filter and the quoted
price cannot drift apart:

  * only rows with ``status == "Approved"`` count;
  * the row's ``[effective_from, effective_to]`` window must cover
    ``as_of``;
  * the row must belong to the current DOCX session;
  * a row that names a ``variant_sku`` prices THAT SKU only — a
    sibling variant never borrows it;
  * a row without a ``variant_sku`` prices the whole product.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)



@dataclass(frozen=True)
class EffectivePrice:
    """The price one SKU is sold at right now.

    ``amount`` is the number to compare against a budget and to quote.
    ``source`` names where it came from so callers can label it:
      * ``"promo"``   — in-window approved row carrying a promo price
      * ``"list"``    — in-window approved row without a promo price
      * ``"fallback"``— no in-window row; the variant's stored price
    """

    amount: Optional[float]
    source: str
    list_price: Optional[float] = None
    promo_price: Optional[float] = None
    price_list_id: Optional[str] = None


#: The two price roles the customer-facing copy distinguishes.
PROMO_PRICE_LABEL = "Giá khuyến mãi đang áp dụng"
LIST_PRICE_LABEL = "Giá niêm yết"


def price_source_label(source: str | None) -> str:
    """Name a price by where it came from, never by its amount.

    ``promo`` means the in-window approved row carries a promo price;
    every other source (``list``, ``fallback``) is the list price.
    """
    return PROMO_PRICE_LABEL if source == "promo" else LIST_PRICE_LABEL


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _aware(value: Any) -> Optional[datetime]:
    """Return ``value`` as a UTC-aware datetime (naive input = UTC)."""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def row_is_in_window(
    row: Dict[str, Any],
    *,
    as_of: datetime,
) -> bool:
    """True when the row's effective window covers ``as_of``.

    The window is half-open: a row is live from ``effective_from``
    (inclusive) until ``effective_to`` (exclusive). A row without a
    start date declares no window at all, so it never asserts an active
    promotion — the same rule the repository applies in its query.
    """
    if not isinstance(row, dict):
        return False
    start = _aware(row.get("effective_from"))
    end = _aware(row.get("effective_to"))
    if start is None:
        return False
    if as_of < start:
        return False
    if end is not None and as_of >= end:
        return False
    return True


def price_from_row(row: Optional[Dict[str, Any]]) -> EffectivePrice:
    """Turn one approved price row into its effective amount.

    A row carrying a positive ``promo_price`` wins; otherwise the row's
    ``list_price`` applies. A row without any usable amount yields
    ``amount=None`` so the caller falls back to the variant's stored
    price.
    """
    if not isinstance(row, dict):
        return EffectivePrice(amount=None, source="fallback")
    promo = _to_float(row.get("promo_price"))
    list_p = _to_float(row.get("list_price"))
    row_id = row.get("id") or row.get("_id")
    if promo is not None and promo > 0:
        return EffectivePrice(
            amount=promo,
            source="promo",
            list_price=list_p,
            promo_price=promo,
            price_list_id=str(row_id) if row_id else None,
        )
    if list_p is not None and list_p > 0:
        return EffectivePrice(
            amount=list_p,
            source="list",
            list_price=list_p,
            promo_price=promo,
            price_list_id=str(row_id) if row_id else None,
        )
    return EffectivePrice(
        amount=None,
        source="fallback",
        list_price=list_p,
        promo_price=promo,
        price_list_id=str(row_id) if row_id else None,
    )


def effective_price_for_variant(
    variant: Dict[str, Any],
    rows_by_sku: Dict[str, Dict[str, Any]],
    *,
    product_id: Optional[str] = None,
) -> EffectivePrice:
    """Return the effective price of one variant.

    ``rows_by_sku`` holds the in-window approved rows of the CURRENT
    session, keyed by ``variant_sku`` (and by ``"@<product_id>"`` for a
    row that prices a whole product). A row that names a SKU prices
    only that SKU, so a sibling variant of the same product can never
    borrow it. The variant's stored ``price`` is the last resort — it
    is the pre-promo list price, so it is only used when no approved
    row covers the SKU today.
    """
    sku = variant.get("variant_sku") if isinstance(variant, dict) else None
    row = rows_by_sku.get(str(sku)) if sku else None
    if not row and product_id:
        row = rows_by_sku.get("@" + str(product_id))
    if row:
        priced = price_from_row(row)
        if priced.amount is not None:
            return priced
    stored = _to_float(variant.get("price")) if isinstance(variant, dict) else None
    if stored is not None and stored > 0:
        return EffectivePrice(amount=stored, source="fallback")
    return EffectivePrice(amount=None, source="fallback")



async def load_effective_price_rows(
    *,
    session_id: Optional[str],
    as_of: Optional[datetime] = None,
    products: Optional[Iterable[Dict[str, Any]]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Return the live price rows of the current session, keyed for lookup.

    Only rows that are approved AND whose window covers ``as_of`` are
    returned, so an expired promo never lowers a price and a row that
    has not been approved yet never raises one.

    The result is keyed twice:

      * ``"<variant_sku>"`` — a row that names a SKU prices that SKU
        only, so a sibling variant never borrows it;
      * ``"@<product_id>"`` — a row without a SKU prices the whole
        product.

    When ``products`` is given only those products are looked up;
    otherwise every product of the session is priced.
    """
    from repositories.policies import price_list_repo

    now = as_of or datetime.now(timezone.utc)
    try:
        if products is None:
            product_ids: List[str] = []
        else:
            product_ids = [
                str(p.get("id") or p.get("_id") or "")
                for p in products
                if isinstance(p, dict)
            ]
            product_ids = [pid for pid in product_ids if pid]
        return await price_list_repo.get_active_for_products(
            product_ids=product_ids,
            as_of=now,
            session_id=session_id,
        )
    except Exception as exc:
        logger.warning("effective_price.load_effective_price_rows: %s", exc)
        return {}


def sku_pairs_for_products(
    products: Iterable[Dict[str, Any]],
) -> List[Tuple[str, str]]:
    """Return the (product_id, variant_sku) pairs of the given products."""
    pairs: List[Tuple[str, str]] = []
    for product in products or []:
        if not isinstance(product, dict):
            continue
        pid = str(product.get("id") or product.get("_id") or "")
        if not pid:
            continue
        for variant in product.get("variants") or []:
            if not isinstance(variant, dict):
                continue
            sku = str(variant.get("variant_sku") or "")
            if sku:
                pairs.append((pid, sku))
    return pairs
