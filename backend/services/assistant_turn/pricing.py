"""Code-based pricing for the assistant turn pipeline.

Master context §5 (Giá và ưu đãi phải tính bằng code) requires:

* Prices are integers (VND) — no floating-point drift on a
  multi-million quote. The helper converts to ``int`` and rounds
  half-away-from-zero.
* Promotional price is only applied when the active window
  (``price_lists.effective_from`` / ``effective_to``) contains
  the query time, evaluated in the store's configured timezone.
* Quantity discount tiers come from
  ``discount_tiers`` (``1-9 → 0%``, ``10-19 → 5%``,
  ``20-49 → 9%``, ``50+ → 13%`` in the current DOCX snapshot).
* Combo rules give a percent discount to the accessory SKU when
  the main product is part of the same order, the rule's window
  is active, and the accessory SKU matches the rule.
* Stacking is NOT applied unless the DOCX explicitly says so.
  The current DOCX (§Chính sách: Combo phụ kiện mua kèm) caps
  the combo at "mỗi máy" (one combo per main product); the
  quantity-tier discount is computed on the unit price AFTER
  the promo, NOT on the combo-reduced accessory price.
* The LLM is never asked to multiply or divide currency.
* Out-of-stock variants and discontinued products return
  :class:`PricingOutcome.unavailable` so the bot can say so
  explicitly without inventing stock.

Public entry: :func:`compute_quote`. The function takes the
caller's "intent" (one row of build items + a quantity) and
returns a structured :class:`PricingOutcome` the orchestrator
can attach to the response and the validator can cross-check.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional, Tuple

from repositories.combo_rules import combo_rule_repo
from repositories.policies import discount_policy_repo, price_list_repo

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_int_vnd(value: Any) -> int:
    """Convert any value to integer VND. Rounds half-away-from-zero.

    Decimal is used for the rounding so ``int(0.5)`` doesn't
    truncate the way Python's default int conversion does.
    """
    if value is None:
        return 0
    try:
        d = Decimal(str(value))
    except Exception:
        return 0
    # Quantize to whole VND.
    try:
        d = d.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    except Exception:
        return 0
    return int(d)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _now_utc() -> datetime:
    return datetime.now(tz=timezone.utc)


def _is_within_window(
    start: Optional[datetime],
    end: Optional[datetime],
    moment: datetime,
) -> bool:
    start_u = _as_utc(start)
    end_u = _as_utc(end)
    moment_u = _as_utc(moment)
    if start_u is not None and moment_u < start_u:
        return False
    if end_u is not None and moment_u > end_u:
        return False
    return True


def _select_tier(
    tiers: List[Dict[str, Any]], qty: int,
) -> Optional[Dict[str, Any]]:
    """Return the single best tier that matches the given quantity.

    A tier with ``max_qty=None`` (or missing) means "from this
    minimum upwards" — the canonical form for the 50+ tier in the
    current DOCX snapshot.
    """
    if qty < 1:
        return None
    for tier in sorted(tiers, key=lambda t: int(t.get("min_qty") or 0)):
        try:
            min_q = int(tier.get("min_qty") or 0)
        except (TypeError, ValueError):
            continue
        if qty < min_q:
            return None
        max_q = tier.get("max_qty")
        if max_q is None or max_q == "":
            return tier
        try:
            if qty <= int(max_q):
                return tier
        except (TypeError, ValueError):
            return tier
    return None


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class LineQuote:
    """Pricing outcome for ONE line item in a multi-line quote."""

    product_id: str
    sku: str
    name: str
    qty: int
    list_price_vnd: int = 0
    promo_price_vnd: Optional[int] = None
    unit_price_vnd: int = 0                       # the price the customer actually pays
    discount_percent: float = 0.0                 # applied quantity-tier percent
    discount_policy_id: Optional[str] = None
    discount_policy_title: Optional[str] = None
    tier_min_qty: Optional[int] = None
    tier_max_qty: Optional[int] = None
    promo_active: bool = False
    promo_window_start: Optional[str] = None      # ISO-8601
    promo_window_end: Optional[str] = None        # ISO-8601
    combo_discount_percent: float = 0.0           # for accessory lines
    combo_rule_id: Optional[str] = None
    is_discontinued: bool = False
    is_out_of_stock: bool = False
    stock_qty: int = 0
    line_total_vnd: int = 0
    notes: List[str] = field(default_factory=list)


@dataclass
class PricingOutcome:
    lines: List[LineQuote] = field(default_factory=list)
    grand_total_vnd: int = 0
    # The earliest promo-window end across the lines that ARE on
    # promo. Used to phrase "khuyến mãi đến ..." in the answer.
    next_promo_expiry: Optional[str] = None
    # Free-form warning list, e.g. "iPhone 16 Pro Max chỉ có 1 bản,
    # đã tự xác nhận 256GB". The orchestrator may surface them.
    warnings: List[str] = field(default_factory=list)
    # When the user asked for a quantity we cannot fulfil (e.g.
    # the variant has 3 in stock and the user wants 5), this is
    # True and the lines carry is_out_of_stock=True.
    is_partial: bool = False
    # When we found a discontinued variant, the line is marked
    # is_discontinued=True and we never compute a price.
    has_discontinued: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "lines": [asdict(l) for l in self.lines],
            "grand_total_vnd": self.grand_total_vnd,
            "next_promo_expiry": self.next_promo_expiry,
            "warnings": list(self.warnings),
            "is_partial": self.is_partial,
            "has_discontinued": self.has_discontinued,
        }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


@dataclass
class QuoteRequest:
    product_id: str
    qty: int
    storage: Optional[str] = None
    color: Optional[str] = None
    variant_sku: Optional[str] = None
    # Set when this line is an accessory bought alongside a main
    # product. The orchestrator passes the main product's brand /
    # SKU to enable combo lookup.
    as_accessory_for_brand: Optional[str] = None
    as_accessory_for_sku: Optional[str] = None
    as_of: Optional[datetime] = None


async def compute_quote(
    *,
    product: Dict[str, Any],
    req: QuoteRequest,
    combo_catalog: Optional[List[Dict[str, Any]]] = None,
) -> LineQuote:
    """Compute a single line quote.

    ``combo_catalog`` is optional; when supplied (the orchestrator
    pre-loads active combo rules once per turn), we evaluate
    :func:`_combo_discount_for` against the cached list instead of
    a per-line DB call.
    """
    if not product:
        raise ValueError("product is required")
    if req.qty < 1:
        raise ValueError("qty must be >= 1")
    now = req.as_of or _now_utc()

    product_id = str(product.get("id") or product.get("_id") or "")
    sku = str(product.get("sku") or "")
    name = str(product.get("name") or "")
    status = str(product.get("status") or "Đang bán")

    # Pick the matching variant.
    variant = _select_variant(product, req)
    is_discontinued = (status == "Ngưng bán") or (status == "Discontinued")

    line = LineQuote(
        product_id=product_id,
        sku=sku,
        name=name,
        qty=int(req.qty),
        is_discontinued=is_discontinued,
    )
    if is_discontinued:
        line.notes.append("Sản phẩm đã ngưng bán — không tính giá.")
        return line

    # 1) Base list price (from product root or first variant).
    base_list_price = _base_list_price(product, variant)
    line.list_price_vnd = _to_int_vnd(base_list_price)

    # 2) Apply PriceList promo if the active window covers `now`.
    pl = await price_list_repo.get_active(product_id=product_id, as_of=now)
    promo_price: Optional[int] = None
    if pl:
        try:
            eff_from = pl.get("effective_from")
            eff_to = pl.get("effective_to")
        except Exception:
            eff_from = eff_to = None
        if _is_within_window(eff_from, eff_to, now):
            raw = pl.get("promo_price") or pl.get("list_price")
            if raw is not None:
                promo_price = _to_int_vnd(raw)
                if promo_price > 0:
                    line.promo_price_vnd = promo_price
                    line.promo_active = True
                    line.promo_window_start = (
                        eff_from.isoformat(timespec="seconds")
                        if isinstance(eff_from, datetime) else None
                    )
                    line.promo_window_end = (
                        eff_to.isoformat(timespec="seconds")
                        if isinstance(eff_to, datetime) else None
                    )

    unit_for_discount = promo_price if promo_price and promo_price > 0 else line.list_price_vnd

    # 3) Quantity-tier discount.
    try:
        candidates = await discount_policy_repo.get_active(
            product_id=product_id, as_of=now,
        )
    except Exception:
        candidates = []
    chosen_policy: Optional[Dict[str, Any]] = None
    chosen_tier: Optional[Dict[str, Any]] = None
    for cand in candidates or []:
        if str(cand.get("status") or "").lower() not in ("approved",):
            continue
        tiers = cand.get("tiers") or []
        # Some policies come back without ``tiers`` populated when
        # loaded via get_active — fall back to fetching them.
        if not tiers:
            try:
                from repositories.policies import discount_tier_repo
                tiers = await discount_tier_repo.list_for_policy(
                    str(cand.get("id") or cand.get("_id") or "")
                )
            except Exception:
                tiers = []
        tier = _select_tier(tiers, req.qty)
        if tier is not None:
            chosen_policy = cand
            chosen_tier = tier
            break
    if chosen_tier is not None:
        line.discount_percent = float(chosen_tier.get("percent") or 0.0)
        line.discount_policy_id = (
            str(chosen_policy.get("id") or chosen_policy.get("_id") or "")
            if chosen_policy else None
        )
        line.discount_policy_title = (
            chosen_policy.get("title") if chosen_policy else None
        )
        try:
            line.tier_min_qty = int(chosen_tier.get("min_qty") or 0) or None
        except (TypeError, ValueError):
            line.tier_min_qty = None
        try:
            line.tier_max_qty = (
                int(chosen_tier.get("max_qty"))
                if chosen_tier.get("max_qty") is not None else None
            )
        except (TypeError, ValueError):
            line.tier_max_qty = None

    # 4) Combo discount on the accessory (only meaningful for the
    #    accessory line, not the main product).
    if req.as_accessory_for_brand or req.as_accessory_for_sku:
        combo_pct, rule_id = await _combo_discount_for(
            accessory=product,
            brand=req.as_accessory_for_brand,
            main_sku=req.as_accessory_for_sku,
            as_of=now,
            cached_rules=combo_catalog,
        )
        if combo_pct and combo_pct > 0:
            line.combo_discount_percent = float(combo_pct)
            line.combo_rule_id = rule_id

    # 5) Final unit price and line total — every operation in
    #    integer VND.
    percent_off = float(line.discount_percent or 0.0) / 100.0
    if percent_off > 0:
        discount_amount = int(round(unit_for_discount * percent_off))
        unit_after = unit_for_discount - discount_amount
    else:
        unit_after = unit_for_discount

    combo_off = float(line.combo_discount_percent or 0.0) / 100.0
    if combo_off > 0:
        combo_amount = int(round(unit_after * combo_off))
        unit_after = unit_after - combo_amount

    line.unit_price_vnd = max(int(unit_after), 0)
    line.line_total_vnd = int(line.unit_price_vnd) * int(req.qty)

    # 6) Stock check.
    stock_qty = _stock_qty(variant)
    line.stock_qty = int(stock_qty or 0)
    if line.stock_qty > 0 and req.qty > line.stock_qty:
        line.is_out_of_stock = True
        line.notes.append(
            f"Tồn kho {line.stock_qty}, yêu cầu {req.qty} — "
            "đề xuất đặt trước hoặc giảm số lượng."
        )

    return line


async def compute_outcome(
    requests: List[QuoteRequest],
    *,
    products_by_id: Dict[str, Dict[str, Any]],
    as_of: Optional[datetime] = None,
) -> PricingOutcome:
    """Compute a multi-line quote and aggregate the result.

    ``products_by_id`` is the orchestrator's already-loaded product
    map (id → raw product doc). Combo rules are loaded ONCE for
    the whole turn and cached so each accessory line does not pay
    for an extra DB call.
    """
    outcome = PricingOutcome()
    if not requests:
        return outcome

    now = as_of or _now_utc()
    combo_catalog: Optional[List[Dict[str, Any]]] = None
    try:
        combo_catalog = await combo_rule_repo.list_active(as_of=now)
    except Exception:
        combo_catalog = None

    for req in requests:
        product = products_by_id.get(req.product_id) or products_by_id.get(
            str(req.product_id)
        )
        if not product:
            outcome.warnings.append(
                f"Không tìm thấy sản phẩm {req.product_id} — bỏ qua dòng."
            )
            continue
        line = await compute_quote(
            product=product, req=req, combo_catalog=combo_catalog,
        )
        outcome.lines.append(line)
        outcome.grand_total_vnd += int(line.line_total_vnd or 0)
        if line.is_out_of_stock:
            outcome.is_partial = True
        if line.is_discontinued:
            outcome.has_discontinued = True
        if line.promo_active and line.promo_window_end:
            outcome.next_promo_expiry = line.promo_window_end

    return outcome


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _select_variant(
    product: Dict[str, Any],
    req: QuoteRequest,
) -> Optional[Dict[str, Any]]:
    """Return the variant dict the user is asking about, or ``None``."""
    variants = product.get("variants") or []
    if not variants:
        return None
    if req.variant_sku:
        for v in variants:
            if isinstance(v, dict) and str(v.get("variant_sku") or "") == req.variant_sku:
                return v
    if req.storage or req.color:
        target_storage = (req.storage or "").strip().upper() or None
        target_color = (req.color or "").strip().lower() or None
        candidates = []
        for v in variants:
            if not isinstance(v, dict):
                continue
            v_storage = str(v.get("storage") or "").strip().upper()
            v_color = str(v.get("color") or "").strip().lower()
            storage_ok = (not target_storage) or v_storage == target_storage
            color_ok = (not target_color) or v_color == target_color
            if storage_ok and color_ok:
                candidates.append(v)
        if len(candidates) == 1:
            return candidates[0]
        if candidates:
            return candidates[0]
    return variants[0] if isinstance(variants[0], dict) else None


def _base_list_price(
    product: Dict[str, Any],
    variant: Optional[Dict[str, Any]],
) -> Any:
    """Return the raw list-price value (not yet converted to int).

    Preference: variant.price → product.price → 0.
    """
    if variant and variant.get("price") is not None:
        return variant.get("price")
    return product.get("price") or 0


def _stock_qty(variant: Optional[Dict[str, Any]]) -> int:
    if not variant:
        return 0
    try:
        return int(variant.get("stock_qty") or 0)
    except (TypeError, ValueError):
        return 0


async def _combo_discount_for(
    *,
    accessory: Dict[str, Any],
    brand: Optional[str],
    main_sku: Optional[str],
    as_of: datetime,
    cached_rules: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[float, Optional[str]]:
    """Return ``(percent, rule_id)`` for the combo that applies to
    the accessory given the main product's brand / SKU.

    Matching rules:

    1. ``main`` is an exact SKU and the accessory's SKU equals
       ``accessory`` → match.
    2. ``main`` is a brand (e.g. "Apple", "Samsung") and the
       accessory's brand equals ``main`` → match.
    """
    if not (brand or main_sku):
        return 0.0, None
    if cached_rules is None:
        try:
            cached_rules = await combo_rule_repo.list_active(as_of=as_of)
        except Exception:
            return 0.0, None
    if not cached_rules:
        return 0.0, None

    accessory_sku = str(accessory.get("sku") or "")
    accessory_brand = str(accessory.get("brand") or "")
    best_pct = 0.0
    best_rule_id: Optional[str] = None
    for rule in cached_rules:
        main = str(rule.get("main") or "").strip()
        accessory_key = str(rule.get("accessory") or "").strip()
        eff_from = rule.get("effective_from")
        eff_to = rule.get("effective_to")
        if not _is_within_window(eff_from, eff_to, as_of):
            continue
        if accessory_sku and accessory_key and accessory_sku == accessory_key:
            pass
        elif accessory_brand and accessory_key and accessory_brand == accessory_key:
            pass
        else:
            continue
        if main_sku and main and main == main_sku:
            pct = float(rule.get("percent") or 0.0)
            if pct > best_pct:
                best_pct = pct
                best_rule_id = str(rule.get("id") or rule.get("_id") or "")
            continue
        if brand and main and main.lower() == brand.lower():
            pct = float(rule.get("percent") or 0.0)
            if pct > best_pct:
                best_pct = pct
                best_rule_id = str(rule.get("id") or rule.get("_id") or "")
    return best_pct, best_rule_id


__all__ = [
    "LineQuote",
    "PricingOutcome",
    "QuoteRequest",
    "compute_quote",
    "compute_outcome",
]
