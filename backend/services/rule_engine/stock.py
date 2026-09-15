"""T2.1b — Stock sufficiency check (pure function).

Kiểm tra một (variant_sku, qty) cặp có đủ tồn kho hay không.
Trả về Issue với mức:

  qty > stock_qty                       → error (không đủ)
  stock_qty - qty < 20% của stock_qty  → warning (gần hết, đơn tiếp theo có thể hụt)
  ngược lại                              → info
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from schemas import CompatibilityIssue


def _name_of(product: Optional[Dict[str, Any]]) -> str:
    if not product:
        return ""
    return str(product.get("name") or product.get("id") or "?")


def _variant_or_product(
    product: Dict[str, Any], variant_sku: Optional[str]
) -> Dict[str, Any]:
    if not variant_sku:
        return product
    for v in product.get("variants") or []:
        if isinstance(v, dict) and v.get("variant_sku") == variant_sku:
            return v
    return product


def check_stock_sufficient(
    product: Dict[str, Any],
    qty: int,
    variant_sku: Optional[str] = None,
) -> Optional[CompatibilityIssue]:
    if not product:
        return None
    if qty < 1:
        return None
    target = _variant_or_product(product, variant_sku)
    stock = target.get("stock_qty")
    if stock is None:
        # If we landed on the product-level dict, fall back to its first
        # variant (most products carry stock_qty there).
        if target is product:
            for v in product.get("variants") or []:
                if isinstance(v, dict) and "stock_qty" in v:
                    stock = v.get("stock_qty")
                    break
    if stock is None:
        # Legacy scalar ``stock`` field fallback.
        stock = target.get("stock", 0)
        if stock == 0 and target.get("stock") is None:
            return None  # genuinely no stock info → can't conclude
    try:
        stock = int(stock)
    except (TypeError, ValueError):
        return None
    name = _name_of(product)
    sku_label = f" (variant {variant_sku})" if variant_sku else ""
    if qty > stock:
        return CompatibilityIssue(
            level="error",
            component_a=name,
            component_b="Đơn yêu cầu",
            message=(
                f"Không đủ tồn kho: \"{name}\"{sku_label} còn {stock} máy, "
                f"đơn yêu cầu {qty} máy."
            ),
        )
    if stock > 0 and (stock - qty) < (0.2 * stock):
        return CompatibilityIssue(
            level="warning",
            component_a=name,
            component_b="Tồn kho",
            message=(
                f"Sắp hết: \"{name}\"{sku_label} sau khi trừ {qty} còn "
                f"{stock - qty} máy (< 20% tồn)."
            ),
        )
    return CompatibilityIssue(
        level="info",
        component_a=name,
        component_b="Tồn kho",
        message=(
            f"Đủ tồn kho: \"{name}\"{sku_label} còn {stock} máy, đơn {qty} máy → OK."
        ),
    )
