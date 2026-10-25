


from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from services.rule_engine.effective_price import price_from_row


# ---------------------------------------------------------------------------
                                                                   
# ---------------------------------------------------------------------------

def dt_overlaps(
    a_from: Optional[datetime],
    a_to: Optional[datetime],
    b_from: Optional[datetime],
    b_to: Optional[datetime],
) -> bool:
    """Return True when two half-open intervals share any value."""

    if a_from is None or b_from is None:
        return False
    a_end = a_to or datetime.max
    b_end = b_to or datetime.max
    return a_from <= b_end and b_from <= a_end


def select_tier(
    tiers: List[Dict[str, Any]], qty: int
) -> Optional[Dict[str, Any]]:
    """Return the single best tier that matches the given quantity."""

    if qty < 1:
        return None
    for tier in sorted(tiers, key=lambda t: t["min_qty"]):
        max_q = tier.get("max_qty")
        if qty < tier["min_qty"]:
            return None
        if max_q is None or qty <= max_q:
            return tier
    return None


def tiers_valid(tiers: List[Dict[str, Any]]) -> Tuple[bool, str]:
    """Validate that tiers are non-overlapping and sorted. Returns
    (True, "") if valid; (False, error_message) otherwise."""
    if not tiers:
        return False, "At least one tier is required"
    for t in tiers:
        if t["min_qty"] < 1:
            return False, f"min_qty must be >= 1, got {t['min_qty']}"
        if t["percent"] < 0 or t["percent"] > 100:
            return False, f"percent must be 0..100, got {t['percent']}"
        max_q = t.get("max_qty")
        if max_q is not None and max_q < t["min_qty"]:
            return False, f"max_qty ({max_q}) < min_qty ({t['min_qty']})"
    sorted_tiers = sorted(tiers, key=lambda t: t["min_qty"])
    for i in range(len(sorted_tiers) - 1):
        a = sorted_tiers[i]
        b = sorted_tiers[i + 1]
        a_max = a.get("max_qty")
        if a_max is not None and a_max >= b["min_qty"]:
            return False, (
                f"Tiers overlap: [{a['min_qty']}..{a_max}] and "
                f"[{b['min_qty']}..]"
            )
    return True, ""


def scope_matches(
    policy: Dict[str, Any], product_id: str, category_id: Optional[str]
) -> int:
    """Return scope-match priority for ranking candidate policies:
    3 = product_ids match, 2 = category_ids match,
    1 = global (both empty), 0 = no match.
    """
    p_ids = policy.get("product_ids", [])
    c_ids = policy.get("category_ids", [])
    if p_ids and product_id in p_ids:
        return 3
    if c_ids and category_id and category_id in c_ids:
        return 2
    if not p_ids and not c_ids:
        return 1
    return 0


# ---------------------------------------------------------------------------
                      
# ---------------------------------------------------------------------------

@dataclass
class PricingResult:
    """Structured pricing for one (product, qty) pair.

    Traceability fields are mandatory: every monetary number in the F-block
    must be traceable back to a (source_kind, source_id, source_version_no)
    tuple per §7.4 of the design doc.
    """
    product_id: str
    qty: int
    list_price: float                       # never 0 for a known product
                                                                         
                                                                        
                                                                      
                                               
    data_error: bool = False
    discount_percent: float = 0.0
    unit_price_after_discount: Optional[float] = None
    total_price: Optional[float] = None                              
    discontinued: bool = False

    # Source traceability — all three MUST be set for any line emitted
                             
    price_list_id: Optional[str] = None
    price_list_version_no: Optional[int] = None
    # True when the price came from the PriceList's ``promo_price``
    # field rather than its base ``list_price``. Exposed so the FE
    # can tag the row as "khuyến mãi" when rendering.
    price_list_promo: bool = False
    discount_policy_id: Optional[str] = None
    discount_policy_title: Optional[str] = None
    discount_policy_version_no: Optional[int] = None
    tier_min_qty: Optional[int] = None
    tier_max_qty: Optional[int] = None

    # Optional carry-through for callers that want the raw lookup result.
    raw_price_list: Optional[Dict[str, Any]] = field(default=None, repr=False)
    raw_discount_policy: Optional[Dict[str, Any]] = field(default=None, repr=False)

    # ------------------------------------------------------------------
    # Convenience predicates used by facts.py
    # ------------------------------------------------------------------
    @property
    def has_discount(self) -> bool:
        return self.discount_percent > 0 and self.tier_min_qty is not None

    @property
    def can_emit_price_line(self) -> bool:
        """Return True when a price line may be emitted for this product."""
        return not self.discontinued

                                                                  
    #: (e.g. "iPhone 18 Pro 256GB"), this carries the exact variant
                                                                    
    #: price line with the variant's SKU/color/storage label.
    selected_variant: Optional[Dict[str, Any]] = None

                                                                        
                                                                         
    #: ``facts.py`` can enumerate each with its own price line instead
                                                      
    all_variants: List[Dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
                               
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.utcnow()


async def compute_pricing(
    *,
    product: Dict[str, Any],
    qty: int,
    category_id: Optional[str] = None,
    as_of: Optional[datetime] = None,
                                                                           
                                                                             
    #: we price the EXACT variant rather than the first positive price in
    #: ``variants[]``. When ``None`` the function falls back to the old
    #: first-positive-price behaviour.
    selected_variant: Optional[Dict[str, Any]] = None,
) -> PricingResult:
    """Compute the PricingResult for a (product, quantity) pair."""

    if qty < 1:
        raise ValueError("qty must be >= 1")
    if not product:
        raise ValueError("product is required")

    # Lazy import to keep this module free of MongoDB driver at import time.
    # Tests that don't actually call compute_pricing never touch the driver.
    from repositories.policies import price_list_repo, discount_policy_repo

    product_id = str(product.get("id") or product.get("_id") or "")
    if not product_id:
        raise ValueError("product.id is required")

    # fix — read list_price from the right place.
    #
    # Two product shapes coexist in the corpus:
    #   (a) legacy/seed-data: ``product["price"]`` is the root-level list price
    #   (b) canonical (T1.x): the price lives inside ``product["variants"]``
    #       and there is NO root-level ``price`` field at all
    #
    # The old code only knew about (a) and silently returned 0 for every
                                                                           
    # and made the LLM echo "0" verbatim. Try (a) first, then walk
    # ``variants`` for the first valid price; if both paths are empty
    # flag the product as a data error and force ``list_price = 0``
                                                                 
                                                   
    root_price = product.get("price")
    list_price: Optional[float] = None
    if root_price is not None:
        try:
            candidate = float(root_price)
            if candidate > 0:
                list_price = candidate
        except (TypeError, ValueError):
            pass
    if list_price is None:
        for variant in (product.get("variants") or []):
            if not isinstance(variant, dict):
                continue
            v_price = variant.get("price")
            if v_price is None:
                continue
            try:
                candidate = float(v_price)
            except (TypeError, ValueError):
                continue
            if candidate > 0:
                list_price = candidate
                break

    # fix: resolve which variant to price
    all_product_variants = list(product.get('variants') or [])
    variant_skus = [
        v.get("variant_sku") for v in all_product_variants
        if isinstance(v, dict) and v.get("variant_sku")
    ]
    resolved_variant = None
    data_error = False  # set explicitly below for each branch

    if selected_variant is not None:
                                     
        vp = selected_variant.get('price')
        if vp is not None:
            try:
                list_price = float(vp)
            except (TypeError, ValueError):
                list_price = 0.0
        else:
            list_price = 0.0
        data_error = list_price is None or list_price <= 0
        if data_error:
            list_price = 0.0
        resolved_variant = selected_variant
        result_all_variants = []  # one variant priced; no enumeration
    elif list_price is not None and list_price > 0:
        # (c) root price found, no narrowing needed; enumerate all variants
        data_error = False
        resolved_variant = None
    else:
        # (d) no selected variant, no root price; enumerate all variants
        for v in all_product_variants:
            vp = v.get('price')
            if vp is None:
                continue
            try:
                candidate = float(vp)
            except (TypeError, ValueError):
                continue
            if candidate > 0:
                list_price = candidate
                break
        data_error = list_price is None or list_price <= 0
        if data_error:
            list_price = 0.0
        # resolved_variant stays None: enumerate all variants in F-block

    # Populate all_variants: when resolved_variant is None AND we have
    # variants, enumerate all so the LLM sees the full range.
    result_all_variants = all_product_variants if resolved_variant is None and all_product_variants else []

    result = PricingResult(
        product_id=product_id,
        qty=qty,
        list_price=list_price,
        data_error=data_error,
        selected_variant=resolved_variant,
        all_variants=result_all_variants,
    )

    # ------------------------------------------------------------------
    # Discontinued products keep their list_price but no discount
    # is queried and no total is computed.
    # ------------------------------------------------------------------
    if product.get('status') == 'Discontinued':
        result.discontinued = True
        result.discount_percent = 0.0
        return result

    # fix: if the product has no real price anywhere
    if data_error:
        return result

    now = as_of or _utcnow()

    # ------------------------------------------------------------------
    # PriceList lookup
    #
    # PriceList rows are written per ``variant_sku`` and may hold a
    # different price per storage/colour, so resolve the row for the
    # variant actually being priced. Falling back to the product-level
    # row keeps legacy products (whose rows carry no ``variant_sku``)
    # working as before.
    #
    # The rows are scoped to the session the product belongs to
    # (``current_session_id``) and priced through
    # ``services.rule_engine.effective_price`` — the same module the
    # budget filter reads — so the quoted price and the price the
    # filter judged can never disagree.
    # ------------------------------------------------------------------
    session_id = product.get("current_session_id")

    async def price_list_for_variant(sku: Optional[str]) -> Optional[Dict[str, Any]]:
        if not sku or not variant_skus:
            return None
        by_sku = await price_list_repo.get_active_by_variant_sku(
            product_id=product_id, variant_skus=variant_skus, as_of=now,
            session_id=session_id,
        )
        return by_sku.get(sku)

    def apply_price_list(pl: Optional[Dict[str, Any]]) -> None:
        """Charge the in-window promo, else the base list price."""
        nonlocal list_price
        if not pl:
            return
        priced = price_from_row(pl)
        if priced.amount is None:
            return
        list_price = priced.amount
        result.list_price = list_price
        result.price_list_promo = priced.source == "promo"

    def tag_price_list(pl: Optional[Dict[str, Any]]) -> None:
        if not pl:
            return
        result.price_list_id = str(pl.get("id") or pl.get("_id") or "") or None
        result.price_list_version_no = pl.get("version_no")
        result.raw_price_list = pl

    priced_sku = (
        (selected_variant or {}).get("variant_sku")
        if selected_variant is not None else None
    )
    pl = await price_list_for_variant(priced_sku)
    if pl is None and priced_sku is None:
        # No variant narrowed down: fall back to the product-level row
        # (legacy products carry rows with no ``variant_sku``). A row
        # that names a SKU prices THAT SKU only — it must never be
        # borrowed for the whole product. The per-variant pass below
        # still corrects each enumerated variant.
        try:
            product_rows = await price_list_repo.get_active_for_products(
                product_ids=[product_id], as_of=now, session_id=session_id,
            )
        except Exception:
            product_rows = {}
        pl = product_rows.get("@" + product_id)
    apply_price_list(pl)
    tag_price_list(pl)

    # ------------------------------------------------------------------
    # Per-variant effective prices for F-block rendering
    #
    # ``all_variants`` still holds each variant's STORED price, so facts.py
    # would print that raw number and ignore the approved promo. Overlay the
    # in-window PriceList price per SKU so the rendered line matches what is
    # billed. Runs before the discount lookup because the no-policy branch
    # returns early.
    # ------------------------------------------------------------------
    if result_all_variants and variant_skus:
        try:
            rows = await price_list_repo.get_active_by_variant_sku(
                product_id=product_id, variant_skus=variant_skus, as_of=now,
                session_id=session_id,
            )
        except Exception:
            rows = {}
        for v in result_all_variants:
            if not isinstance(v, dict):
                continue
            row = rows.get(v.get("variant_sku"))
            if not row:
                continue
            priced = price_from_row(row)
            if priced.amount is None:
                continue
            v["effective_price"] = priced.amount
            v["effective_price_is_promo"] = priced.source == "promo"
            v["effective_price_source"] = (
                "price_lists.promo_price"
                if priced.source == "promo"
                else "price_lists.list_price"
            )
            v["price_list_id"] = priced.price_list_id

    # ------------------------------------------------------------------
    # DiscountPolicy lookup
    # ------------------------------------------------------------------
    candidates = await discount_policy_repo.get_active(
        product_id=product_id, category_id=category_id, as_of=now
    )
    if not candidates:
        result.unit_price_after_discount = list_price
        result.total_price = round(list_price * qty, 2)
        return result

    # Rank: scope priority then newest created_at first.
    scored = []
    for p in candidates:
        score = scope_matches(p, product_id, category_id)
        created = p.get("created_at") or datetime.min
        scored.append((score, created, p))
    scored.sort(
        key=lambda x: (
            x[0],
            x[1].timestamp() if isinstance(x[1], datetime) else 0,
        ),
        reverse=True,
    )
    best = scored[0][2]
    tiers = best.get("tiers", [])
    selected = select_tier(tiers, qty)
    result.discount_policy_id = str(
        best.get("id") or best.get("_id") or ""
    ) or None
    result.discount_policy_title = best.get("title")
    result.discount_policy_version_no = best.get("version_no")
    result.raw_discount_policy = best

    if selected:
        result.discount_percent = float(selected.get("percent", 0.0))
        result.tier_min_qty = selected.get("min_qty")
        result.tier_max_qty = selected.get("max_qty")

    unit_after = round(list_price * (1 - result.discount_percent / 100), 2)
    result.unit_price_after_discount = unit_after
    result.total_price = round(unit_after * qty, 2)
    return result
