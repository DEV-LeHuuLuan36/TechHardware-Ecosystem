"""T2.1b — Warranty resolution (pure function).

Một sản phẩm có thể có 2 kênh phân phối (ChinhHang / NhapKhau) với
chính sách bảo hành khác nhau. Hàm này đọc ``warranty`` từ product
dict và trả về ``WarrantyResult``.

Nếu ``product.warranty`` thiếu, fallback về 12 tháng ChinhHang
(mặc định an toàn, BR-05 ngầm định không đề xuất sp Discontinued).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class WarrantyResult:
    product_id: str
    months: int
    type: str  # "ChinhHang" | "NhapKhau"
    conditions_doc_id: Optional[str] = None
    source_version_no: Optional[int] = None

    def to_fact_text(self, product_name: str) -> str:
        label = {
            "ChinhHang": "chính hãng",
            "NhapKhau": "nhập khẩu",
        }.get(self.type, self.type)
        suffix = ""
        if self.conditions_doc_id:
            suffix = f" (điều kiện v{self.source_version_no or '?'})"
        return f"Bảo hành \"{product_name}\": {self.months} tháng {label}{suffix}."


def _product_version(product: Dict[str, Any]) -> Optional[int]:
    """Same stand-in as facts.py uses for products — updated_at epoch."""
    updated = product.get("updated_at")
    if isinstance(updated, (int, float)):
        return int(updated)
    return None


def resolve_warranty(product: Dict[str, Any]) -> WarrantyResult:
    product_id = str(product.get("id") or product.get("_id") or "")
    w = product.get("warranty") or {}
    months_raw = w.get("months")
    type_raw = w.get("type")
    try:
        months = int(months_raw) if months_raw is not None else 12
    except (TypeError, ValueError):
        months = 12
    if type_raw not in ("ChinhHang", "NhapKhau"):
        type_raw = "ChinhHang"
    return WarrantyResult(
        product_id=product_id,
        months=months,
        type=type_raw,
        conditions_doc_id=w.get("conditions_doc_id"),
        source_version_no=_product_version(product),
    )
