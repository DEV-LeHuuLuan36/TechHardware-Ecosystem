"""T2.1b — F-block renderer (PHAN_TICH_THIET_KE_v2.md §7.3 GIAI ĐOẠN 2).

Renders the "sự kiện đã xác minh" text block consumed by CAA downstream.
The output is plain UTF-8 text, short, with explicit version_no of each
source so the §7.4 post-validator can re-trace every number.

Four sub-blocks for the new domain:
  [COMPATIBILITY]  — accessory_fits, charger wattage, band size, cable type, BR-05
  [WARRANTY]      — ChinhHang vs NhapKhau, months, conditions_doc_id
  [STOCK]         — variant stock_qty vs qty, error/warning/info
  [PRICING]       — list_price (variant or product), tier, thành tiền
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from schemas import CompatibilityIssue

from services.rule_engine.compatibility import (
    check_accessory_fits,
    check_band_size,
    check_cable_type,
    check_charger_wattage,
    check_discontinued,
)
from services.rule_engine.pricing import PricingResult, compute_pricing
from services.rule_engine.stock import check_stock_sufficient
from services.rule_engine.warranty import resolve_warranty


PricingLookup = Callable[..., Awaitable[PricingResult]]


@dataclass
class Fact:
    """One verifiable line in the F-block.

    The ``source_version_no`` field is mandatory: the post-validator
    (§7.4) uses it to compare numbers in the LLM reply against this fact.
    """
    text: str
    source_kind: str                          # "product" | "price_list" | "discount_policy"
    source_id: Optional[str] = None
    source_version_no: Optional[int] = None

    @classmethod
    def make(
        cls,
        text: str,
        *,
        source_kind: str,
        source_id: Optional[str] = None,
        source_version_no: Optional[int] = None,
    ) -> "Fact":
        return cls(
            text=text,
            source_kind=source_kind,
            source_id=source_id,
            source_version_no=source_version_no,
        )


@dataclass
class RenderedFacts:
    """Structured output of :func:`render_facts`.

    T5.9-fix — carries BOTH the human-readable F-block text AND the
    structured ``PricingResult`` objects that fed each line. The
    post-validator (BR-07 / BR-09) MUST consume the structured
    fields, not parse the text — see ``answer_validator.validate_answer``.
    Parsing the text broke silently when the renderer started emitting
    per-variant price lines ("Giá 256GB-TITAN-VN/256GB/Titan: 29,990,000đ/sp")
    because the validator's regex-based number extraction picked up the
    WRONG numbers from unrelated products in the same F-block. With
    structured access the validator always knows which numbers belong
    to which product and which discount tier the question was answered
    against.

    Attributes
    ----------
    text : str
        The F-block as it appears in the prompt. Same shape every
        caller used to receive.
    pricing_results : list[PricingResult]
        One entry per priced build_item, in declaration order. Each
        PricingResult carries ``list_price``, ``discount_percent``,
        ``unit_price_after_discount``, ``total_price`` and the
        traceability triple (``price_list_id``, ``discount_policy_id``,
        ``version_no``). The validator uses these as the source of
        truth for VND/% matching.
    """
    text: str
    pricing_results: List[PricingResult] = field(default_factory=list)


def _product_version(product: Dict[str, Any]) -> Optional[int]:
    """Products don't carry a version_no. Use updated_at epoch seconds."""
    updated = product.get("updated_at")
    if isinstance(updated, (int, float)):
        return int(updated)
    return None


def _fmt_money(amount: Optional[float]) -> str:
    if amount is None:
        return "không áp dụng"
    # T5.11 — switch the F-block to the Vietnamese dot-grouped format
    # (``35.000.000đ``) instead of the comma-grouped ``35,000,000đ``.
    # The validator reads numbers from the structured PricingResult list
    # (T5.9-fix), not from this prose, so the format change cannot
    # re-introduce the 2026-09-28 silent-breakage mode where the regex
    # picked up the wrong numbers from unrelated products in the same
    # F-block.
    return f"{amount:,.0f}".replace(",", ".") + "đ"


def _product_by_id(
    products: Sequence[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for p in products:
        pid = str(p.get("id") or p.get("_id") or "")
        if pid:
            out[pid] = p
    return out


def _find_one(
    pool: Dict[str, Dict[str, Any]],
    item: Any,
) -> Optional[Dict[str, Any]]:
    if item is None:
        return None
    if isinstance(item, dict):
        pid = item.get("product_id")
    else:
        pid = getattr(item, "product_id", None)
    if pid and pid in pool:
        return pool[pid]
    return None


def _render_issue_facts(
    issue: CompatibilityIssue,
    *,
    version_no: Optional[int],
) -> List[Fact]:
    text = f"{issue.message}  [{issue.component_a} × {issue.component_b}]"
    return [
        Fact.make(
            text,
            source_kind="product",
            source_id=issue.component_a,
            source_version_no=version_no,
        )
    ]


def _pick_first(products_by_id: Dict[str, Dict[str, Any]], items: List[Any], category: str) -> Optional[Dict[str, Any]]:
    """Pick the first product in ``items`` whose BuildItem.category matches."""
    for item in items:
        if item is None:
            continue
        cat = getattr(item, "category", None) if not isinstance(item, dict) else item.get("category")
        if cat and cat.lower() == category.lower():
            prod = _find_one(products_by_id, item)
            if prod:
                return prod
    return None


def _render_compatibility_section(
    *,
    build_items: List[Any],
    products_by_id: Dict[str, Dict[str, Any]],
) -> List[Fact]:
    facts_out: List[Fact] = []

    # 1) BR-05 first — must surface before any compatibility check
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if not prod:
            continue
        issue = check_discontinued(prod)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(prod))
            )

    # 2) Accessory fits — pick accessory + target device
    accessory = _pick_first(products_by_id, build_items, "accessory") or \
                _pick_first(products_by_id, build_items, "phu_kien")
    device = _pick_first(products_by_id, build_items, "phone") or \
             _pick_first(products_by_id, build_items, "tablet") or \
             _pick_first(products_by_id, build_items, "laptop") or \
             _pick_first(products_by_id, build_items, "watch") or \
             _pick_first(products_by_id, build_items, "earphone") or \
             _pick_first(products_by_id, build_items, "device")
    if accessory and device and accessory is not device:
        issue = check_accessory_fits(accessory, device)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(accessory))
            )

    # Also test the OTHER direction (device → its own family must be in
    # accessory_fits): this is what T2.1b specifically tests with iPhone
    # 18 Pro vs iPhone 18.
    if accessory and device:
        fits = accessory.get("accessory_fits") or []
        device_family = device.get("model_family") or ""
        # Always emit at least one accessory-vs-device fact for the
        # primary pair so the post-validator can re-trace.
        # If accessory_fits is non-empty and includes device_family we already
        # emitted an info via check_accessory_fits; if not, we already emitted
        # an error. Nothing more to do here.
        _ = (fits, device_family)

    # 3) Charger vs device
    charger = _pick_first(products_by_id, build_items, "charger") or \
              _pick_first(products_by_id, build_items, "sac")
    if charger and device:
        issue = check_charger_wattage(charger, device)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(charger))
            )

    # 4) Band vs watch
    band = _pick_first(products_by_id, build_items, "band") or \
           _pick_first(products_by_id, build_items, "day_watch")
    watch = _pick_first(products_by_id, build_items, "watch") or \
            _pick_first(products_by_id, build_items, "dong_ho")
    if band and watch:
        issue = check_band_size(band, watch)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(band))
            )

    # 5) Cable vs device
    cable = _pick_first(products_by_id, build_items, "cable") or \
            _pick_first(products_by_id, build_items, "cap")
    if cable and device:
        issue = check_cable_type(cable, device)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(cable))
            )

    return facts_out


def _render_warranty_section(
    *,
    build_items: List[Any],
    products_by_id: Dict[str, Dict[str, Any]],
) -> List[Fact]:
    facts_out: List[Fact] = []
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if not prod:
            continue
        if prod.get("status") == "Discontinued":
            continue  # BR-05: don't print warranty for Discontinued
        wr = resolve_warranty(prod)
        facts_out.append(
            Fact.make(
                wr.to_fact_text(str(prod.get("name") or prod.get("id") or "?")),
                source_kind="product",
                source_id=wr.product_id,
                source_version_no=wr.source_version_no,
            )
        )
    return facts_out


def _render_stock_section(
    *,
    build_items: List[Any],
    products_by_id: Dict[str, Dict[str, Any]],
    qty: int,
) -> List[Fact]:
    facts_out: List[Fact] = []
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if not prod:
            continue
        if prod.get("status") == "Discontinued":
            continue
        # If the item has a variant_sku at all, pass it through; pricing
        # uses the product-level stock for now.
        variant_sku = None
        if isinstance(item, dict):
            variant_sku = item.get("variant_sku")
        elif item is not None:
            variant_sku = getattr(item, "variant_sku", None)
        issue = check_stock_sufficient(prod, qty, variant_sku=variant_sku)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(prod))
            )
    return facts_out


async def _render_pricing_section(
    *,
    build_items: List[Any],
    products: Sequence[Dict[str, Any]],
    products_by_id: Dict[str, Dict[str, Any]],
    qty_per_item: int,
    as_of: Optional[Any] = None,
    pricing_lookup: PricingLookup = compute_pricing,
) -> Tuple[List[Fact], List[PricingResult]]:
    """Render pricing facts for each build item.

    T5.8-fix — a build_item may carry a specific ``variant_sku`` resolved
    by the collector from the query (e.g. "iPhone 18 Pro 256GB"). When
    that SKU is known, ``compute_pricing`` prices that exact variant. When
    it is unknown the question did not specify a variant — enumerate all
    of them in the F-block so the LLM can reason about the full range.

    T5.9-fix — also returns the list of :class:`PricingResult` objects
    that fed the F-block, in build_item order. The post-validator
    (BR-07 / BR-09) consumes these directly instead of regex-parsing
    the rendered text — that was the silent failure mode in
    2026-09-28 where the validator picked the wrong discount tier
    because multiple products in the same F-block all printed a
    "Bậc chiết khấu" line.
    """
    facts_out: List[Fact] = []
    results_out: List[PricingResult] = []
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if not prod:
            continue
        selected_variant: Optional[Dict[str, Any]] = None
        no_match_sku: Optional[str] = None
        if isinstance(item, dict) and item.get("variant_sku"):
            wanted_sku = item["variant_sku"]
            # Prefer the raw product dict so we get the full variant list.
            raw_prod = next(
                (p for p in products if str(p.get("id") or p.get("_id") or "") == prod["id"]),
                None,
            )
            if raw_prod:
                for v in (raw_prod.get("variants") or []):
                    if isinstance(v, dict) and v.get("variant_sku") == wanted_sku:
                        selected_variant = v
                        break
            if selected_variant is None:
                # The caller asked for an exact variant that doesn't exist
                # on this product — record it so we can emit a clear
                # no-match line instead of silently falling back to the
                # generic variant enumeration (which would lie about a
                # price that the user never asked for).
                no_match_sku = wanted_sku
        if no_match_sku is not None:
            facts_out.append(
                Fact.make(
                    f"Không tìm thấy biến thể \"{no_match_sku}\" cho sản phẩm này — "
                    f"không thể định giá.",
                    source_kind="product",
                    source_id=prod["id"],
                )
            )
            continue
        result = await pricing_lookup(
            product=prod,
            qty=qty_per_item,
            category_id=None,
            as_of=as_of,
            selected_variant=selected_variant,
        )
        facts_out.extend(_pricing_result_to_facts(result))
        results_out.append(result)
    return facts_out, results_out


def _pricing_result_to_facts(result: PricingResult) -> List[Fact]:
    """Convert a PricingResult to Fact lines.

    T5.8-fix — three cases:

      (a) ``all_variants`` is set → enumerate every variant with its
          price and stock; no single-unit "Giá niêm yết" line is emitted
          because that would imply one representative price when the
          product genuinely has multiple.

    T5.10 — the discount line now reads as a clean Vietnamese
    description (``Chiết khấu 9% (áp dụng cho đơn từ 20 đến 49
    chiếc)``) instead of leaking the internal policy title, version
    number and tier bracket. The validator no longer reads the
    F-block text for VND/% matching (T5.9 — it consumes the
    structured PricingResult list), so this prose rewrite cannot
    re-introduce the 2026-09-28 silent-breakage mode.
    """


def _format_discount_line(result: PricingResult) -> str:
    """Render the discount line for the F-block.

    T5.10 — clean Vietnamese, no internal codes::

        Chiết khấu 9% (áp dụng cho đơn từ 20 đến 49 chiếc)

    No policy title, no ``v1``, no ``[20–49]`` bracket. The
    validator reads numbers from the structured PricingResult list
    (T5.9), not from this prose, so the rewrite cannot break BR-07.
    """
    pct = result.discount_percent
    mn = result.tier_min_qty
    mx = result.tier_max_qty
    if mx is None:
        range_clause = f"từ {mn} chiếc trở lên"
    else:
        range_clause = f"từ {mn} đến {mx} chiếc"
    return f"Chiết khấu {pct:g}% (áp dụng cho đơn {range_clause})"


def _pricing_result_to_facts(result: PricingResult) -> List[Fact]:
    """Convert a PricingResult to Fact lines.

    T5.8-fix — three cases:

      (a) ``all_variants`` is set → enumerate every variant with its
          price and stock; no single-unit "Giá niêm yết" line is emitted
          because that would imply one representative price when the
          product genuinely has multiple.

      (b) ``selected_variant`` is set → emit exactly that variant's price
          in the unit line, scoped to its SKU/color/storage so the
          LLM knows exactly which line applies to the user's question.

      (c) Neither → the question did not narrow to a variant; emit the
          single unit price (the first positive price in the product).
          This is the old behaviour, preserved for generic questions.

    T5.10 — the discount line now reads as a clean Vietnamese
    description (``Chiết khấu 9% (áp dụng cho đơn từ 20 đến 49
    chiếc)``) instead of leaking the internal policy title, version
    number and tier bracket. The validator no longer reads the
    F-block text for VND/% matching (T5.9 — it consumes the
    structured PricingResult list), so this prose rewrite cannot
    re-introduce the 2026-09-28 silent-breakage mode.
    """
    facts_out: List[Fact] = []

    if result.data_error:
        facts_out.append(
            Fact.make(
                "LỖI DỮ LIỆU: giá sản phẩm chưa hợp lệ "
                "(không có giá niêm yết trong cơ sở tri thức).",
                source_kind="product",
                source_id=result.product_id,
            )
        )
        return facts_out

    # (a) Multi-variant: enumerate each variant with its own price.
    # The user spec (T5.8) requires per-variant chiết khấu and
    # thành tiền in this case as well — the discount policy applies
    # to the QUANTITY, not to any specific variant, so we compute
    # ``unit_after = price * (1 - discount/100)`` and
    # ``total_after = unit_after * qty`` for each variant with a
    # positive price.
    all_variants_attr = getattr(result, "all_variants", None) or []
    if all_variants_attr:
        # Per-variant price + (when discount applies) unit-after + total-after.
        rendered: List[Tuple[float, float]] = []  # (price, total_after)
        for v in all_variants_attr:
            v_price = v.get("price")
            v_sku = v.get("variant_sku", "")
            v_storage = v.get("storage", "")
            v_color = v.get("color", "")
            v_stock = v.get("stock_qty")
            if v_price is None:
                continue
            try:
                price_val = float(v_price)
            except (TypeError, ValueError):
                continue
            if price_val <= 0:
                continue
            label_parts = [v_sku] if v_sku else []
            if v_storage:
                label_parts.append(v_storage)
            if v_color:
                label_parts.append(v_color)
            label = " / ".join(label_parts)
            stock_str = f", còn {v_stock} máy" if v_stock is not None else ""
            facts_out.append(
                Fact.make(
                    f"Giá {label}: {_fmt_money(price_val)}/sp{stock_str}",
                    source_kind="product",
                    source_id=result.product_id,
                )
            )
            total_after = (
                round(price_val * result.qty * (1 - result.discount_percent / 100), 2)
                if (result.discount_percent and result.qty)
                else round(price_val * result.qty, 2)
            )
            rendered.append((price_val, total_after))

        if not facts_out:
            facts_out.append(
                Fact.make(
                    "LỖI DỮ LIỆU: không tìm thấy biến thể nào có giá hợp lệ.",
                    source_kind="product",
                    source_id=result.product_id,
                )
            )
            return facts_out

        if not result.can_emit_price_line:
            # BR-05: Discontinued → no price lines after the bare listing.
            return facts_out

        # Discount line for the qty, shared by all variants of this product.
        # T5.10 — natural Vietnamese phrasing, no internal codes (no
        # policy title, no ``vN``, no bracket). The validator reads
        # numbers from the structured PricingResult list, not this prose.
        if result.has_discount:
            facts_out.append(
                Fact.make(
                    _format_discount_line(result),
                    source_kind="discount_policy",
                    source_id=result.discount_policy_id,
                    source_version_no=result.discount_policy_version_no,
                )
            )

        # Per-variant thành tiền (and per-variant đơn giá sau CK when CK>0).
        for price_val, total_after in rendered:
            if result.discount_percent and result.discount_percent > 0:
                unit_after = round(price_val * (1 - result.discount_percent / 100), 2)
                facts_out.append(
                    Fact.make(
                        f"Giá sau chiết khấu: {_fmt_money(unit_after)}/sp",
                        source_kind="discount_policy",
                        source_id=result.discount_policy_id,
                        source_version_no=result.discount_policy_version_no,
                    )
                )
            facts_out.append(
                Fact.make(
                    f"Thành tiền {result.qty} sp: {_fmt_money(total_after)}",
                    source_kind="discount_policy",
                    source_id=result.discount_policy_id,
                    source_version_no=result.discount_policy_version_no,
                )
            )
        return facts_out

    # (b) or (c) — one representative price.
    product_fact = Fact.make(
        f"Giá niêm yết: {_fmt_money(result.list_price)}/sp",
        source_kind="product",
        source_id=result.product_id,
    )
    selected_variant = getattr(result, "selected_variant", None)
    if selected_variant:
        v = selected_variant
        v_sku = v.get("variant_sku", "")
        v_storage = v.get("storage", "")
        v_color = v.get("color", "")
        label_parts = [v_sku] if v_sku else []
        if v_storage:
            label_parts.append(v_storage)
        if v_color:
            label_parts.append(v_color)
        if label_parts:
            product_fact = Fact.make(
                f"Giá niêm yết ({'/'.join(label_parts)}): "
                f"{_fmt_money(result.list_price)}/sp",
                source_kind="product",
                source_id=result.product_id,
            )
    facts_out.append(product_fact)

    if not result.can_emit_price_line:
        return facts_out  # BR-05: Discontinued → no price line

    # T5.10 — same natural Vietnamese phrasing as in the multi-variant
    # branch. ``_format_discount_line`` is the single source of truth
    # so the two branches cannot drift apart.
    if result.has_discount:
        facts_out.append(
            Fact.make(
                _format_discount_line(result),
                source_kind="discount_policy",
                source_id=result.discount_policy_id,
                source_version_no=result.discount_policy_version_no,
            )
        )
        if result.unit_price_after_discount is not None:
            facts_out.append(
                Fact.make(
                    f"Giá sau chiết khấu: {_fmt_money(result.unit_price_after_discount)}/sp",
                    source_kind="discount_policy",
                    source_id=result.discount_policy_id,
                    source_version_no=result.discount_policy_version_no,
                )
            )
    if result.total_price is not None:
        facts_out.append(
            Fact.make(
                f"Thành tiền {result.qty} sp: {_fmt_money(result.total_price)}",
                source_kind="discount_policy",
                source_id=result.discount_policy_id,
                source_version_no=result.discount_policy_version_no,
            )
        )
    return facts_out


async def render_facts(
    *,
    products: Sequence[Dict[str, Any]],
    build_items: List[Any],
    qty: int = 1,
    as_of: Optional[Any] = None,
    snapshot_version: Optional[int] = None,
    pricing_lookup: PricingLookup = compute_pricing,
) -> str:
    """Render the structured F-block text for the LLM context.

    Returns the F-block as a plain ``str``. The text always begins
    with a ``[SỰ KIỆN ĐÃ XÁC MINH — nguồn: ...]`` header that
    includes ``snapshot_version`` (BR-10) when provided.

    T5.9-fix — for callers that need the structured ``PricingResult``
    objects that fed each line, use :func:`render_facts_structured`
    instead. The post-validator (BR-07 / BR-09) MUST consume the
    structured data — see ``answer_validator.validate_answer``.
    """
    rendered = await render_facts_structured(
        products=products,
        build_items=build_items,
        qty=qty,
        as_of=as_of,
        snapshot_version=snapshot_version,
        pricing_lookup=pricing_lookup,
    )
    return rendered.text


async def render_facts_structured(
    *,
    products: Sequence[Dict[str, Any]],
    build_items: List[Any],
    qty: int = 1,
    as_of: Optional[Any] = None,
    snapshot_version: Optional[int] = None,
    pricing_lookup: PricingLookup = compute_pricing,
) -> RenderedFacts:
    """Render the F-block AND return the structured pricing data.

    T5.9-fix — the post-validator needs both the rendered text (for
    the FE prompt) AND the structured ``PricingResult`` list (for
    VND/% matching that is robust against format changes in the
    rendered text). See ``RenderedFacts``.
    """
    products_by_id = _product_by_id(products)
    compat_facts = _render_compatibility_section(
        build_items=build_items, products_by_id=products_by_id
    )
    warranty_facts = _render_warranty_section(
        build_items=build_items, products_by_id=products_by_id
    )
    stock_facts = _render_stock_section(
        build_items=build_items, products_by_id=products_by_id, qty=qty
    )
    pricing_facts, pricing_results = await _render_pricing_section(
        build_items=build_items,
        products=products,
        products_by_id=products_by_id,
        qty_per_item=qty,
        as_of=as_of,
        pricing_lookup=pricing_lookup,
    )

    header = (
        f"[SỰ KIỆN ĐÃ XÁC MINH — nguồn: "
        f"snapshot v{snapshot_version if snapshot_version is not None else '?'}]"
    )
    parts: List[str] = [header]
    if compat_facts:
        parts.append("--- TƯƠNG THÍCH ---")
        parts.extend(f.text for f in compat_facts)
    if warranty_facts:
        parts.append("--- BẢO HÀNH ---")
        parts.extend(f.text for f in warranty_facts)
    if stock_facts:
        parts.append("--- TỒN KHO ---")
        parts.extend(f.text for f in stock_facts)
    if pricing_facts:
        parts.append("--- GIÁ & CHIẾT KHẤU ---")
        parts.extend(f.text for f in pricing_facts)

    return RenderedFacts(
        text="\n".join(parts),
        pricing_results=pricing_results,
    )


# ---------------------------------------------------------------------------
# Synchronous public helpers (used by sync callers / tests)
# ---------------------------------------------------------------------------

def collect_compatibility_facts(
    build_items: Sequence[Any],
    products: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Fact]:
    pool = list(products) if products is not None else []
    products_by_id = _product_by_id(pool)
    return _render_compatibility_section(
        build_items=list(build_items), products_by_id=products_by_id
    )


def collect_warranty_facts(
    *,
    products: Sequence[Dict[str, Any]],
    build_items: Sequence[Any],
) -> List[Fact]:
    products_by_id = _product_by_id(products)
    return _render_warranty_section(
        build_items=list(build_items), products_by_id=products_by_id
    )


def collect_stock_facts(
    *,
    products: Sequence[Dict[str, Any]],
    build_items: Sequence[Any],
    qty: int = 1,
) -> List[Fact]:
    products_by_id = _product_by_id(products)
    return _render_stock_section(
        build_items=list(build_items), products_by_id=products_by_id, qty=qty
    )


__all__ = [
    "Fact",
    "RenderedFacts",
    "render_facts",
    "render_facts_structured",
    "collect_compatibility_facts",
    "collect_warranty_facts",
    "collect_stock_facts",
]
