"""T2.1 — Pricing / discount logic (pure functions + async facade).

Three layers:

  1. BR-04 + scope + datetime pure functions: ``select_tier``,
     ``tiers_valid``, ``scope_matches``, ``dt_overlaps``.
     These used to live as private helpers inside ``services.policy_service``.
     T2.1 promotes them to public so downstream callers (T3.1 ContextBuild)
     can import the kernel without dragging the policy lifecycle service.

  2. ``PricingResult`` dataclass: a structured return value that always
     carries traceability fields (policy_id + policy_version_no +
     tier_min_qty + tier_max_qty) so that ``facts.py`` can render the
     F-block aligned with §7.4 of the design doc.

  3. ``compute_pricing`` async facade: looks up the approved PriceList
     and DiscountPolicy for a product and assembles a PricingResult.
     BR-05 (Discontinued): returns a PricingResult with ``discontinued=True``
     and ``total_price=None`` -- the list_price is preserved (the historical
     record still has a price) but no transaction value is computed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Pure helpers (moved from services.policy_service as PUBLIC, T2.1)
# ---------------------------------------------------------------------------

def dt_overlaps(
    a_from: Optional[datetime],
    a_to: Optional[datetime],
    b_from: Optional[datetime],
    b_to: Optional[datetime],
) -> bool:
    """Half-open interval overlap: [a_from, a_to] ∩ [b_from, b_to] != ∅.

    None end  = unbounded (no upper limit).
    None start = "not yet started" → never overlaps (caller should treat
    missing effective_from as inactive per BR-06).
    """
    if a_from is None or b_from is None:
        return False
    a_end = a_to or datetime.max
    b_end = b_to or datetime.max
    return a_from <= b_end and b_from <= a_end


def select_tier(
    tiers: List[Dict[str, Any]], qty: int
) -> Optional[Dict[str, Any]]:
    """Return the single best tier for quantity ``qty``.

    Rules:
      - qty must be >= 1.
      - Tier is selected if: min_qty <= qty <= (max_qty or infinity).
      - Tiers must NOT overlap (enforced at create time by BR-04).
      - If qty is below the lowest tier's min_qty → None (no discount).
      - If qty is above all tiers → None (no discount, no fallback).
      - Returns the FIRST matching tier (tiers must be sorted by min_qty asc).
    """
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
# PricingResult (T2.1)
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
    #: T5.7-fix — ``True`` when neither ``product.price`` nor any variant
    #: carries a positive price. The F-block must render a "giá sản phẩm
    #: chưa hợp lệ" line and the assistant must return FALLBACK rather
    #: than let the LLM echo "0 đồng" to Sales.
    data_error: bool = False
    discount_percent: float = 0.0
    unit_price_after_discount: Optional[float] = None
    total_price: Optional[float] = None     # None == "không áp dụng"
    discontinued: bool = False

    # Source traceability — all three MUST be set for any line emitted
    # in the F-block (BR-10).
    price_list_id: Optional[str] = None
    price_list_version_no: Optional[int] = None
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
        """BR-05: a Discontinued product MUST NOT emit a price line."""
        return not self.discontinued

    #: T5.8-fix — when the question narrowed to a specific variant
    #: (e.g. "iPhone 18 Pro 256GB"), this carries the exact variant
    #: dict used for pricing. ``facts.py`` uses it to scope the unit
    #: price line with the variant's SKU/color/storage label.
    selected_variant: Optional[Dict[str, Any]] = None

    #: T5.8-fix — when the question did NOT narrow to a specific variant
    #: and the product has multiple variants, this carries all of them so
    #: ``facts.py`` can enumerate each with its own price line instead
    #: of collapsing them to one representative price.
    all_variants: List[Dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# compute_pricing facade (T2.1)
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.utcnow()


async def compute_pricing(
    *,
    product: Dict[str, Any],
    qty: int,
    category_id: Optional[str] = None,
    as_of: Optional[datetime] = None,
    #: T5.8-fix — when the query resolved a specific variant_sku (e.g. from
    #: the ProductRecord.variant_sku field in the collector), pass it here so
    #: we price the EXACT variant rather than the first positive price in
    #: ``variants[]``. When ``None`` the function falls back to the old
    #: first-positive-price behaviour.
    selected_variant: Optional[Dict[str, Any]] = None,
) -> PricingResult:
    """Compute the PricingResult for a (product, qty) pair.

    BR-05: if the product is Discontinued, return a PricingResult with
        discontinued=True, discount_percent=0, total_price=None and
        list_price preserved. NO MongoDB query for discount policies is
        made in that case (the product is not for sale).

    BR-06: only Approved + within effective window is considered for the
        discount policy. Same for the price list.

    The function expects ``price_list_repo`` and ``discount_policy_repo``
    to expose ``get_active(product_id=, as_of=, category_id=)`` matching
    the existing T1.3 contract.
    """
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

    # T5.7-fix — read list_price from the right place.
    #
    # Two product shapes coexist in the corpus:
    #   (a) legacy/seed-data: ``product["price"]`` is the root-level list price
    #   (b) canonical (T1.x): the price lives inside ``product["variants"]``
    #       and there is NO root-level ``price`` field at all
    #
    # The old code only knew about (a) and silently returned 0 for every
    # canonical product, which made the F-block print "Giá niêm yết: 0đ/sp"
    # and made the LLM echo "0" verbatim. Try (a) first, then walk
    # ``variants`` for the first valid price; if both paths are empty
    # flag the product as a data error and force ``list_price = 0``
    # so the F-block can render a "giá sản phẩm chưa hợp lệ" line
    # instead of pretending the answer is "0 đồng".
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

    # T5.8-fix: resolve which variant to price
    all_product_variants = list(product.get('variants') or [])
    resolved_variant = None
    data_error = False  # set explicitly below for each branch

    if selected_variant is not None:
        # (b) exact variant, price it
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
    # BR-05: Discontinued products keep their list_price but no discount
    # is queried and no total is computed.
    # ------------------------------------------------------------------
    if product.get('status') == 'Discontinued':
        result.discontinued = True
        result.discount_percent = 0.0
        return result

    # T5.7-fix: if the product has no real price anywhere
    if data_error:
        return result

    now = as_of or _utcnow()

    # ------------------------------------------------------------------
    # PriceList lookup
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # PriceList lookup
    # ------------------------------------------------------------------
    pl = await price_list_repo.get_active(product_id=product_id, as_of=now)
    if pl:
        # price_lists may carry their own list_price override; if so, use it.
        pl_price = pl.get("list_price")
        if pl_price is not None:
            try:
                list_price = float(pl_price)
                result.list_price = list_price
            except (TypeError, ValueError):
                pass
        result.price_list_id = str(pl.get("id") or pl.get("_id") or "") or None
        result.price_list_version_no = pl.get("version_no")
        result.raw_price_list = pl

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
