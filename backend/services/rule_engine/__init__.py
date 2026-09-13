"""T2.1 Rule Engine.

Pure deterministic logic for the three checks the LLM is forbidden to do:
  - hardware compatibility (socket, RAM type, form factor)
  - power budget (TDP sum -> recommended PSU)
  - pricing/discount tier selection (BR-04, BR-06, BR-07)

Plus ``facts.py`` which renders the structured F-block consumed by CAA
(see PHAN_TICH_THIET_KE_v2.md §7.3 GIAI ĐOẠN 2).

This package MUST stay import-only: no MongoDB driver, no HTTP, no LLM call.
It is the kernel; the AI layer (services.ai, services.policy_service) wraps
or delegates to it.
"""
from __future__ import annotations

from services.rule_engine import compatibility, facts, power, pricing

__all__ = ["compatibility", "facts", "power", "pricing"]
