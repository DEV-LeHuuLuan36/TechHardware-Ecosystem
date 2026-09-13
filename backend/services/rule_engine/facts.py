"""T2.1 — F-block renderer (PHAN_TICH_THIET_KE_v2.md §7.3 GIAI ĐOẠAN 2).

Renders the "sự kiện đã xác minh" text block consumed by CAA downstream.
The output is plain UTF-8 text, short, with explicit version_no of each
source so the §7.4 post-validator can re-trace every number.

Three sub-blocks:
  [COMPATIBILITY]  — socket, RAM, form factor, BR-05 blockers
  [PRICING]        — list_price, tier, thành tiền (BR-05 products omitted)
  [POWER]          — total TDP, recommended PSU
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from schemas import BuildItem, CompatibilityIssue

from services.rule_engine.compatibility import (
    check_discontinued,
    check_form_factor,
    check_ram_type,
    check_socket,
)
from services.rule_engine.power import (
    BASE_SYSTEM_WATTAGE,
    PSU_HEADROOM,
    recommended_psu,
    total_wattage,
)
from services.rule_engine.pricing import PricingResult, compute_pricing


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
    source_version_no: Optional[int] = None   # None means "no version"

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


def _product_version(product: Dict[str, Any]) -> Optional[int]:
    """Products don't carry a version_no (they're whole-document). The F-block
    uses the *effective snapshot version* of the data layer as a stand-in.
    For T2.1 we use the product's ``updated_at`` epoch seconds, rounded down,
    so the field is always present but never lies about being a real version."""
    updated = product.get("updated_at")
    if isinstance(updated, (int, float)):
        return int(updated)
    return None


def _fmt_money(amount: Optional[float]) -> str:
    if amount is None:
        return "không áp dụng"
    return f"{amount:,.0f}đ"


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
    item: BuildItem,
) -> Optional[Dict[str, Any]]:
    if item.product_id in pool:
        return pool[item.product_id]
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


def _render_compatibility_section(
    *,
    build_items: List[BuildItem],
    products_by_id: Dict[str, Dict[str, Any]],
) -> List[Fact]:
    facts_out: List[Fact] = []
    pool: Dict[str, Dict[str, Any]] = {}
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if prod:
            cat = item.category.lower()
            # First product per category wins (typical PC Builder usage).
            pool.setdefault(cat, prod)
    # BR-05 first — must surface before any compatibility check, so the
    # post-validator sees the blocker before seeing a price line.
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if not prod:
            continue
        issue = check_discontinued(prod)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(prod))
            )

    cpu = pool.get("cpu") or pool.get("processor")
    mb = pool.get("motherboard") or pool.get("mainboard")
    if cpu and mb:
        issue = check_socket(cpu, mb)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(mb))
            )
    if mb:
        for item in build_items:
            prod = _find_one(products_by_id, item)
            if not prod or item.category.lower() not in ("ram", "memory"):
                continue
            issue = check_ram_type(mb, prod)
            if issue:
                facts_out.extend(
                    _render_issue_facts(issue, version_no=_product_version(prod))
                )
    case = pool.get("case") or pool.get("chassis")
    if case and mb:
        issue = check_form_factor(case, mb)
        if issue:
            facts_out.extend(
                _render_issue_facts(issue, version_no=_product_version(case))
            )
    return facts_out


def _render_power_section(
    *,
    build_items: List[BuildItem],
    products_by_id: Dict[str, Dict[str, Any]],
) -> List[Fact]:
    items_data = [p for p in (_find_one(products_by_id, i) for i in build_items) if p]
    total = total_wattage(items_data)
    rec = recommended_psu(total)
    if total <= BASE_SYSTEM_WATTAGE:
        # No components — nothing meaningful to say.
        return []
    return [
        Fact.make(
            f"Tổng TDP ước tính: {total}W (gồm {BASE_SYSTEM_WATTAGE}W nền tảng + linh kiện).",
            source_kind="product",
        ),
        Fact.make(
            f"PSU khuyến nghị: {rec}W (hệ số an toàn ×{PSU_HEADROOM}).",
            source_kind="product",
        ),
    ]


async def _render_pricing_section(
    *,
    build_items: List[BuildItem],
    products_by_id: Dict[str, Dict[str, Any]],
    qty_per_item: int,
    as_of: Optional[Any] = None,
    pricing_lookup: PricingLookup = compute_pricing,
) -> List[Fact]:
    """For each build item emit pricing facts, unless BR-05 forbids it."""
    facts_out: List[Fact] = []
    for item in build_items:
        prod = _find_one(products_by_id, item)
        if not prod:
            continue
        result = await pricing_lookup(
            product=prod,
            qty=qty_per_item,
            category_id=item.category,
            as_of=as_of,
        )
        facts_out.extend(_pricing_result_to_facts(result))
    return facts_out


def _pricing_result_to_facts(result: PricingResult) -> List[Fact]:
    facts_out: List[Fact] = []
    product_fact = Fact.make(
        f"Giá niêm yết: {_fmt_money(result.list_price)}/sp",
        source_kind="product",
        source_id=result.product_id,
    )
    facts_out.append(product_fact)

    # BR-05: a Discontinued product MUST NOT emit a discount or total line.
    if not result.can_emit_price_line:
        return facts_out

    if result.has_discount:
        bounds = f"[{result.tier_min_qty}"
        if result.tier_max_qty is not None:
            bounds += f"–{result.tier_max_qty}"
        bounds += "]"
        policy_label = result.discount_policy_title or result.discount_policy_id or "?"
        facts_out.append(
            Fact.make(
                f"Bậc chiết khấu áp dụng (SL={result.qty}): {result.discount_percent:g}% — "
                f"chính sách \"{policy_label}\" v{result.discount_policy_version_no}, "
                f"bậc {bounds}.",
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
    build_items: List[BuildItem],
    qty: int = 1,
    as_of: Optional[Any] = None,
    snapshot_version: Optional[int] = None,
    pricing_lookup: PricingLookup = compute_pricing,
) -> str:
    """Render the structured F-block for the LLM context.

    The output always begins with a ``[SỰ KIỆN ĐÃ XÁC MINH — nguồn: ...]``
    header that includes ``snapshot_version`` (BR-10) when provided.

    ``pricing_lookup`` can be overridden (in tests) to avoid touching
    MongoDB. Default: :func:`services.rule_engine.pricing.compute_pricing`.
    """
    products_by_id = _product_by_id(products)
    compat_facts = _render_compatibility_section(
        build_items=build_items, products_by_id=products_by_id
    )
    pricing_facts = await _render_pricing_section(
        build_items=build_items,
        products_by_id=products_by_id,
        qty_per_item=qty,
        as_of=as_of,
        pricing_lookup=pricing_lookup,
    )
    power_facts = _render_power_section(
        build_items=build_items, products_by_id=products_by_id
    )

    header = (
        f"[SỰ KIỆN ĐÃ XÁC MINH — nguồn: "
        f"snapshot v{snapshot_version if snapshot_version is not None else '?'}]"
    )
    parts: List[str] = [header]
    if compat_facts:
        parts.append("--- TƯƠNG THÍCH ---")
        parts.extend(f.text for f in compat_facts)
    if pricing_facts:
        parts.append("--- GIÁ & CHIẾT KHẤU ---")
        parts.extend(f.text for f in pricing_facts)
    if power_facts:
        parts.append("--- CÔNG SUẤT ---")
        parts.extend(f.text for f in power_facts)

    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Synchronous public helpers (used by sync callers / tests)
# ---------------------------------------------------------------------------

def collect_compatibility_facts(
    build_items: Sequence[BuildItem],
    products: Optional[Sequence[Dict[str, Any]]] = None,
) -> List[Fact]:
    """Compatibility facts only, no Mongo lookup required if ``products`` is
    passed in. Used by callers that already have the product dicts in hand."""
    pool = list(products) if products is not None else []
    products_by_id = _product_by_id(pool)
    return _render_compatibility_section(
        build_items=list(build_items), products_by_id=products_by_id
    )


def collect_power_facts(
    *,
    products: Sequence[Dict[str, Any]],
    build_items: Sequence[BuildItem],
) -> List[Fact]:
    products_by_id = _product_by_id(products)
    return _render_power_section(
        build_items=list(build_items), products_by_id=products_by_id
    )
