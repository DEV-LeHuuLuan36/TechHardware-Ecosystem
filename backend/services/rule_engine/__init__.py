"""T2.1b Rule Engine.

Pure deterministic logic for the four checks the LLM is forbidden to do
plus two quantity checks. All checks operate on finished consumer
electronics (phones, tablets, laptops, watches, earphones, accessories).

  compatibility.accessory_fits / charger_wattage / band_size / cable_type
  warranty                         — ChinhHang vs NhapKhau months
  stock                            — variant stock_qty vs qty
  pricing                          — BR-04/BR-06/BR-07 tier selection
  facts                            — F-block renderer (CAA interface)

Plus ``facts.py`` which renders the structured F-block consumed by CAA
(see PHAN_TICH_THIET_KE_v2.md §7.3 GIAI ĐOẠN 2). Pricing engine is
preserved from T2.1 unchanged (BR-04/BR-06 do not depend on domain).

This package MUST stay import-only: no MongoDB driver, no HTTP, no LLM call.
It is the kernel; the AI layer (services.ai, services.policy_service) wraps
or delegates to it.
"""
from __future__ import annotations

from services.rule_engine import compatibility, facts, pricing, stock, warranty

__all__ = ["compatibility", "facts", "pricing", "stock", "warranty"]
