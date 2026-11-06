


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
    """One verifiable line in the F-block."""

    text: str
    source_kind: str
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
    """Structured output of render_facts."""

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

                                                                  
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if not prod:
            continue
        issue = check_discontinued(prod)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(prod))
            )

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

                                                                        
    if accessory and device:
        fits = accessory.get("accessory_fits") or []
        device_family = device.get("model_family") or ""
        _ = (fits, device_family)

    charger = _pick_first(products_by_id, build_items, "charger") or \
              _pick_first(products_by_id, build_items, "sac")
    if charger and device:
        issue = check_charger_wattage(charger, device)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(charger))
            )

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
            continue                                                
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
            continue
        # The catalogue carries no inventory number, so the fact block
        # must say so — otherwise the model fills the gap with an
        # invented stock count.
        if _stock_is_unknown(prod, variant_sku=variant_sku):
            facts_out.append(
                Fact.make(
                    "Tồn kho: chưa xác nhận.",
                    source_kind="product",
                    source_id=str(prod.get("id") or prod.get("_id") or ""),
                    source_version_no=_product_version(prod),
                )
            )
    return facts_out


def _stock_is_unknown(product: Dict[str, Any], *, variant_sku: Optional[str]) -> bool:
    """True when the catalogue has no inventory number for this row.

    A missing ``stock_qty`` is not zero: the source document simply did
    not publish one, so the fact block must report "chưa xác nhận"
    rather than let the model guess a count.
    """
    target: Dict[str, Any] = product
    if variant_sku:
        for v in product.get("variants") or []:
            if isinstance(v, dict) and v.get("variant_sku") == variant_sku:
                target = v
                break
    stock = target.get("stock_qty")
    if stock is None and target is product:
        for v in product.get("variants") or []:
            if isinstance(v, dict) and v.get("stock_qty") is not None:
                return False
    if stock is None:
        return True
    try:
        int(stock)
    except (TypeError, ValueError):
        return True
    return False


async def _render_pricing_section(
    *,
    build_items: List[Any],
    products: Sequence[Dict[str, Any]],
    products_by_id: Dict[str, Dict[str, Any]],
    qty_per_item: int,
    as_of: Optional[Any] = None,
    pricing_lookup: PricingLookup = compute_pricing,
) -> Tuple[List[Fact], List[PricingResult]]:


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
        if not getattr(result, "product_name", None):
            try:
                result.product_name = str(prod.get("name") or "") or None
            except Exception:
                pass
        facts_out.extend(_pricing_result_to_facts(result))
        results_out.append(result)
    return facts_out, results_out


def _format_discount_line(result: PricingResult) -> str:


    pct = result.discount_percent
    mn = result.tier_min_qty
    mx = result.tier_max_qty
    if mx is None:
        range_clause = f"từ {mn} chiếc trở lên"
    else:
        range_clause = f"từ {mn} đến {mx} chiếc"
    return f"Chiết khấu {pct:g}% (áp dụng cho đơn {range_clause})"


def _quoted_product_name(result: PricingResult) -> str:
    """Quote the canonical product name of a pricing result.

    A price line must name its product, otherwise the reader cannot tell
    which number belongs to which model.
    """
    name = str(getattr(result, "product_name", None) or "").strip()
    return f'"{name}"' if name else ""


def _pricing_result_to_facts(result: PricingResult) -> List[Fact]:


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

                                                              
                                                                   
    all_variants_attr = getattr(result, "all_variants", None) or []
    if all_variants_attr:
        rendered: List[Tuple[float, float]] = []
        for v in all_variants_attr:
            v_price = v.get("effective_price")
            is_promo = bool(v.get("effective_price_is_promo"))
            if v_price is None:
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
            price_kind = " (khuyến mãi)" if is_promo else ""
            quoted_name = _quoted_product_name(result)
            name_part = f"{quoted_name} " if quoted_name else ""
            facts_out.append(
                Fact.make(
                    f"Giá {name_part}{label}{price_kind}: "
                    f"{_fmt_money(price_val)}/sp{stock_str}",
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
            return facts_out

        if result.has_discount:
            facts_out.append(
                Fact.make(
                    _format_discount_line(result),
                    source_kind="discount_policy",
                    source_id=result.discount_policy_id,
                    source_version_no=result.discount_policy_version_no,
                )
            )

                                                                            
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

    price_label = "Giá khuyến mãi" if result.price_list_promo else "Giá niêm yết"
    quoted_name = _quoted_product_name(result)
    name_part = f"{quoted_name} " if quoted_name else ""
    product_fact = Fact.make(
        f"{price_label} {name_part}: {_fmt_money(result.list_price)}/sp",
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
                f"{price_label} {name_part}({'/'.join(label_parts)}): "
                f"{_fmt_money(result.list_price)}/sp",
                source_kind="product",
                source_id=result.product_id,
            )
    facts_out.append(product_fact)

    if not result.can_emit_price_line:
        return facts_out                                       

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
    """Render the structured F-block text for the LLM context."""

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
    """Render the F-block and return the structured pricing data."""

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
