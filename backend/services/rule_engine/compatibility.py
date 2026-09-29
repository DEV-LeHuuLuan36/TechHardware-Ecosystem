"""T2.1b — Compatibility checks for finished consumer electronics (pure functions).

Four checks, each with one public function returning ``Issue | None``:

  - ``check_accessory_fits``  — phụ kiện (ốp, dây đồng hồ) có vừa model không
  - ``check_charger_wattage`` — củ sạc có đủ công suất cho thiết bị
  - ``check_band_size``       — dây đồng hồ có khớp kích thước vỏ
  - ``check_cable_type``      — cáp có khớp cổng thiết bị

Also keeps ``check_discontinued`` (BR-05) from T2.1 — unchanged.

Issue levels:
  "error"   — incompatibility, the sale must NOT proceed
  "warning" — physical / electrical limit, proceed with care
  "info"    — neutral confirmation
  "blocker" — BR-05; product is Discontinued, must not be suggested
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from schemas import CompatibilityIssue

BLOCKER = "blocker"


# ---------------------------------------------------------------------------
# Field helpers
# ---------------------------------------------------------------------------

def _accessory_fits_of(product: Optional[Dict[str, Any]]) -> List[str]:
    if not product:
        return []
    raw = product.get("accessory_fits") or []
    return [str(x).strip() for x in raw if x]


def _model_family_of(product: Optional[Dict[str, Any]]) -> str:
    if not product:
        return ""
    return str(product.get("model_family") or "").strip()


def _name_of(product: Optional[Dict[str, Any]]) -> str:
    if not product:
        return ""
    return str(product.get("name") or product.get("id") or "?")


def _spec_value(product: Optional[Dict[str, Any]], key: str) -> Optional[str]:
    """Look up a spec by key from the structured ``specs[]`` array."""
    if not product:
        return None
    for s in product.get("specs") or []:
        if isinstance(s, dict) and s.get("key") == key:
            v = s.get("value")
            if v is not None:
                return str(v).strip()
    # Tolerate the old free-form ``specifications`` dict too.
    legacy = product.get("specifications") or {}
    v = legacy.get(key)
    if v is not None:
        return str(v).strip()
    return None


def _parse_watt(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    s = value.replace("W", "").replace("w", "").strip()
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Public checks
# ---------------------------------------------------------------------------

def check_discontinued(
    product: Optional[Dict[str, Any]],
) -> Optional[CompatibilityIssue]:
    """Emit a blocker fact for Discontinued products so the Rule Engine
    suppresses pricing facts and the post-validator cannot quote them."""
    if not product:
        return None
    status = product.get("status")
    if status == "Discontinued":
        name = _name_of(product)
        return CompatibilityIssue(
            level=BLOCKER,
            component_a=name,
            component_b="—",
            message=(
                f"Sản phẩm {name} đã ngừng kinh doanh, "
                "không đề xuất cho đơn mới."
            ),
        )
    return None


def check_accessory_fits(
    accessory: Optional[Dict[str, Any]],
    target_product: Optional[Dict[str, Any]],
) -> Optional[CompatibilityIssue]:
    """Ốp / dây đồng hồ / phụ kiện: trả về Issue nếu không vừa model.

    Cả hai sản phẩm có thể cùng là accessory, hoặc accessory + thiết bị.
    Nếu sản phẩm không có trường ``accessory_fits``, coi như không phải
    phụ kiện tương thích — không phát hành issue (tránh false-positive).
    """
    if not accessory or not target_product:
        return None
    fits = _accessory_fits_of(accessory)
    if not fits:
        return None
    target_family = _model_family_of(target_product)
    if not target_family:
        return None
    if target_family in fits:
        return CompatibilityIssue(
            level="info",
            component_a=_name_of(accessory),
            component_b=_name_of(target_product),
            message=(
                f"Phụ kiện vừa model: \"{_name_of(accessory)}\" tương thích "
                f"với model_family \"{target_family}\"."
            ),
        )
    return CompatibilityIssue(
        level="error",
        component_a=_name_of(accessory),
        component_b=_name_of(target_product),
        message=(
            f"Không tương thích: \"{_name_of(accessory)}\" không vừa "
            f"model \"{target_family}\" (vừa: {', '.join(fits)})."
        ),
    )


def check_charger_wattage(
    charger: Optional[Dict[str, Any]],
    device: Optional[Dict[str, Any]],
) -> Optional[CompatibilityIssue]:
    """Củ sạc phải có công suất >= công suất sạc tối đa của thiết bị.

    Mức cảnh báo:
      charger_w < device_max_w  → error (sạc chậm / không đủ)
      charger_w > device_max_w   → warning (nóng / sạc quá mức)
      đủ                         → info
    """
    if not charger or not device:
        return None
    charger_w = _parse_watt(_spec_value(charger, "wattage") or _spec_value(charger, "power"))
    device_max = _parse_watt(_spec_value(device, "max_charging_wattage") or _spec_value(device, "charging_wattage"))
    if charger_w is None or device_max is None:
        return None
    charger_name = _name_of(charger)
    device_name = _name_of(device)
    if charger_w < device_max:
        return CompatibilityIssue(
            level="error",
            component_a=charger_name,
            component_b=device_name,
            message=(
                f"Củ sạc không đủ: {charger_name} cho {charger_w}W, "
                f"thiết bị {device_name} cần tối đa {device_max}W."
            ),
        )
    if charger_w > device_max * 2:
        return CompatibilityIssue(
            level="warning",
            component_a=charger_name,
            component_b=device_name,
            message=(
                f"Vượt công suất: củ sạc {charger_name} {charger_w}W gấp hơn 2× "
                f"khả năng {device_name} ({device_max}W); nóng & sạc quá mức."
            ),
        )
    return CompatibilityIssue(
        level="info",
        component_a=charger_name,
        component_b=device_name,
        message=(
            f"Sạc phù hợp: {charger_name} {charger_w}W đáp ứng "
            f"khả năng {device_name} ({device_max}W)."
        ),
    )


def check_band_size(
    band: Optional[Dict[str, Any]],
    watch: Optional[Dict[str, Any]],
) -> Optional[CompatibilityIssue]:
    """Dây đồng hồ có kích thước bằng cổ tay / vỏ đồng hồ hay không."""
    if not band or not watch:
        return None
    band_size = _parse_watt(_spec_value(band, "band_size_mm"))
    case_size = _parse_watt(_spec_value(watch, "case_size_mm") or _spec_value(watch, "case_mm"))
    if band_size is None or case_size is None:
        return None
    band_name = _name_of(band)
    watch_name = _name_of(watch)
    if band_size == case_size:
        return CompatibilityIssue(
            level="info",
            component_a=band_name,
            component_b=watch_name,
            message=f"Dây khớp: {band_size}mm vừa vỏ {watch_name} {case_size}mm.",
        )
    return CompatibilityIssue(
        level="error",
        component_a=band_name,
        component_b=watch_name,
        message=(
            f"Dây lệch cỡ: {band_name} {band_size}mm không khớp "
            f"vỏ {watch_name} {case_size}mm."
        ),
    )


def check_cable_type(
    cable: Optional[Dict[str, Any]],
    device: Optional[Dict[str, Any]],
) -> Optional[CompatibilityIssue]:
    """Cáp USB-C, Lightning, MagSafe — so khớp với cổng thiết bị."""
    if not cable or not device:
        return None
    cable_type = _spec_value(cable, "connector") or _spec_value(cable, "type")
    device_port = _spec_value(device, "port") or _spec_value(device, "charging_port")
    if not cable_type or not device_port:
        return None
    cable_name = _name_of(cable)
    device_name = _name_of(device)
    if cable_type.upper() == device_port.upper():
        return CompatibilityIssue(
            level="info",
            component_a=cable_name,
            component_b=device_name,
            message=f"Cáp khớp cổng: {cable_type} ↔ {device_name}.",
        )
    return CompatibilityIssue(
        level="error",
        component_a=cable_name,
        component_b=device_name,
        message=(
            f"Cáp không khớp cổng: {cable_name} ({cable_type}) ↔ "
            f"{device_name} ({device_port})."
        ),
    )
