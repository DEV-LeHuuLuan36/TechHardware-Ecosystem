"""Pre-pricing variant clarification for the assistant turn pipeline.

Master context §4 (Hội thoại và hỏi làm rõ) and §5 (Giá phải tính
bằng code) require the assistant to:

* Ask for confirmation BEFORE quoting a price when the user did
  not name a storage. The spec example is iPhone 16 Pro Max:
  the catalogue only has the 256GB variant, but the bot must
  still confirm "Bạn muốn hỏi giá bản 256GB đang có?" rather than
  silently inventing a 512GB SKU.
* Not re-ask when the user has already confirmed a variant in
  the current conversation.
* Only ask for the attribute the answer truly needs. A question
  about the warranty policy must NOT prompt the user to pick a
  storage.
* Carry clarification state across turns (see
  :mod:`services.conversation_state`). When the user replies with
  "256" / "bản đó" / "bản 256" the next turn's pipeline resolves
  the follow-up before re-running the LLM.
* Honour the catalogue: if the user names a storage that does not
  exist on the product, return a NO_MATCH clarification instead
  of silently picking the first variant.

This module is the single source of truth for clarification logic.
:func:`decide` is the entry point; the turn orchestrator calls
it AFTER the follow-up resolver and BEFORE the LLM, then short-
circuits to the FE when the decision is "needs clarification".
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from services.conversation_state import (
    ClarificationNeed,
    needs_pricing_clarification as _legacy_needs_pricing_clarification,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _norm_storage(s: Optional[str]) -> str:
    if not s:
        return ""
    s = str(s).strip().upper()
    if s.endswith(("GB", "TB", "MB", "KB")):
        return s
    if s.isdigit():
        return f"{s}GB"
    return s


def _variants_of_product(product: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not product:
        return []
    out: List[Dict[str, Any]] = []
    for v in product.get("variants") or []:
        if isinstance(v, dict):
            out.append({
                "variant_sku": str(v.get("variant_sku") or ""),
                "storage": str(v.get("storage") or "").strip() or None,
                "color": str(v.get("color") or "").strip() or None,
                "region": str(v.get("region") or "").strip() or None,
                "price": v.get("price"),
                "stock_qty": v.get("stock_qty"),
            })
    return out


def _storage_variants_match(variant_storage: Optional[str], target: Optional[str]) -> bool:
    """Match a user's storage token against a variant's storage label.

    Variant labels come in two shapes:
      * pure storage: ``"256GB"``, ``"1TB"``
      * RAM/storage combined: ``"12GB/256GB"``

    The user, on the other hand, may say:
      * ``"256"`` (bare) → norm → ``"256GB"``
      * ``"256GB"`` (with unit)
      * ``"512"`` (bare) → norm → ``"512GB"`` — must match the
        ``12GB/512GB`` variant even though the string isn't equal
    """
    if not variant_storage or not target:
        return False
    vs = str(variant_storage).strip().upper()
    ts = str(target).strip().upper()
    if not vs or not ts:
        return False
    if vs == ts:
        return True
    if "/" in vs:
        tail = vs.split("/")[-1]
        if tail == ts:
            return True
    if ts.endswith(vs) or vs.endswith(ts):
        return True
    return False


# ---------------------------------------------------------------------------
# Decision data-class
# ---------------------------------------------------------------------------


@dataclass
class ClarificationDecision:
    needs_clarification: bool = False
    product_id: str = ""
    product_name: str = ""
    field_name: str = ""                  # "storage" | "color" | "ram" | "variant"
    reason: str = ""
    candidates: List[Dict[str, Any]] = field(default_factory=list)
    # True when the user named a storage that does NOT exist on the
    # product. The orchestrator can render the candidates list to
    # let the user re-pick without the bot having invented a SKU.
    is_no_match: bool = False

    def to_legacy(self) -> ClarificationNeed:
        """Return the legacy :class:`ClarificationNeed` used by the
        existing conversation_state module so the rest of the
        pipeline keeps working unchanged.
        """
        return ClarificationNeed(
            needs_clarification=self.needs_clarification,
            product_id=self.product_id,
            product_name=self.product_name,
            field=self.field_name,
            reason=self.reason,
            candidates=list(self.candidates),
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def decide(
    *,
    product: Optional[Dict[str, Any]],
    storage: Optional[List[str]],
    color: Optional[List[str]],
    intent_pricing: bool,
    confirmed_storage: Optional[str] = None,
    confirmed_color: Optional[str] = None,
    needs_attribute_for_answer: bool = True,
) -> ClarificationDecision:
    """Decide whether the current turn must short-circuit to a
    clarification prompt.

    Parameters
    ----------
    product : dict | None
        The pinned product (from R-block or from conversation
        state). May be ``None`` for purely meta-questions.
    storage : list[str] | None
        The storage tokens the user mentioned in the current turn
        (already upper-cased, e.g. ``["256GB"]``).
    color : list[str] | None
        The colour tokens the user mentioned in the current turn.
    intent_pricing : bool
        True when the intent classifier labelled the turn as a
        pricing question. Non-pricing turns are never asked for
        clarification.
    confirmed_storage : str | None
        The variant storage that was confirmed in a previous turn
        of the same conversation. When set, we DO NOT re-ask.
    confirmed_color : str | None
        Same idea for colour.
    needs_attribute_for_answer : bool
        When False, the orchestrator already determined the answer
        does not need a specific variant attribute (e.g. a generic
        "có bán iPhone không?" question). We skip clarification
        entirely.

    Returns
    -------
    ClarificationDecision
        ``needs_clarification=True`` means the orchestrator must
        NOT call the LLM with a price intent; it must return the
        clarification payload to the FE so the user can pick a
        variant.
    """
    if not intent_pricing or not product or not needs_attribute_for_answer:
        return ClarificationDecision()

    variants = _variants_of_product(product)
    if not variants:
        return ClarificationDecision()

    # 0) Already-confirmed attributes short-circuit the question.
    storage_set = [s for s in (storage or []) if s]
    if not storage_set and confirmed_storage:
        storage_set = [confirmed_storage]
    color_set = [c for c in (color or []) if c]
    if not color_set and confirmed_color:
        color_set = [confirmed_color]

    product_id = str(product.get("id") or product.get("_id") or "")
    product_name = str(product.get("name") or "")

    storages = sorted({
        (v.get("storage") or "").upper()
        for v in variants
        if v.get("storage") and v.get("storage") != "—"
    })

    # 1) Only one storage in the catalogue AND the user did not
    #    name any other attribute → confirm the single variant.
    #    Master context §4 example: iPhone 16 Pro Max has only the
    #    256GB variant; we MUST still ask "Bạn muốn hỏi giá bản
    #    256GB đang có?" instead of silently quoting it.
    if len(storages) <= 1 and not color_set and not storage_set:
        return ClarificationDecision(
            needs_clarification=True,
            product_id=product_id,
            product_name=product_name,
            field_name="storage",
            reason=(
                f"{product_name} hiện chỉ có bản {storages[0] if storages else 'duy nhất'}. "
                "Bạn muốn hỏi giá bản này không?"
            ),
            candidates=variants,
        )

    # 2) User named a storage → validate it exists.
    if storage_set:
        wanted_norm = {_norm_storage(s) for s in storage_set}
        wanted_norm = {w for w in wanted_norm if w}
        known = set(storages)
        if not (wanted_norm & known):
            return ClarificationDecision(
                needs_clarification=True,
                product_id=product_id,
                product_name=product_name,
                field_name="variant",
                reason=(
                    f"{product_name} không có biến thể "
                    f"{', '.join(sorted(wanted_norm))}. "
                    f"Các dung lượng hiện có: {', '.join(storages) or '(không có)'}."
                ),
                candidates=variants,
                is_no_match=True,
            )

        chosen = next(iter(wanted_norm))
        same_storage = [
            v for v in variants
            if _storage_variants_match(v.get("storage"), chosen)
        ]
        if not same_storage:
            return ClarificationDecision(
                needs_clarification=True,
                product_id=product_id,
                product_name=product_name,
                field_name="variant",
                reason=(
                    f"{product_name} không có biến thể {chosen}."
                ),
                candidates=variants,
                is_no_match=True,
            )

        # Multiple prices / colours remain → ask the remaining one.
        same_prices = {
            float(v.get("price"))
            for v in same_storage
            if isinstance(v.get("price"), (int, float))
            and float(v.get("price")) > 0
        }
        if len(same_storage) > 1 and len(same_prices) > 1:
            return ClarificationDecision(
                needs_clarification=True,
                product_id=product_id,
                product_name=product_name,
                field_name="variant",
                reason=(
                    f"Có {len(same_storage)} biến thể {chosen} với giá khác "
                    "nhau. Anh/chị cho em biết thêm đặc điểm để chọn đúng "
                    "phiên bản."
                ),
                candidates=same_storage,
            )
        if len(same_storage) > 1 and not color_set:
            colors_present = {
                (v.get("color") or "").strip()
                for v in same_storage
                if v.get("color")
            }
            if len(colors_present) > 1:
                return ClarificationDecision(
                    needs_clarification=True,
                    product_id=product_id,
                    product_name=product_name,
                    field_name="color",
                    reason=(
                        f"Có {len(same_storage)} biến thể {chosen} với màu sắc "
                        f"khác nhau ({', '.join(sorted(colors_present))}). "
                        "Anh/chị chọn màu nào?"
                    ),
                    candidates=same_storage,
                )
        return ClarificationDecision()

    # 3) No storage mentioned AND the catalogue has multiple
    #    distinct storages → ask.
    return ClarificationDecision(
        needs_clarification=True,
        product_id=product_id,
        product_name=product_name,
        field_name="storage",
        reason=(
            f"{product_name} có {len(storages)} dung lượng: "
            f"{', '.join(storages)}. Anh/chị muốn hỏi giá bản nào?"
        ),
        candidates=variants,
    )


def needs_only_one_variant(
    product: Optional[Dict[str, Any]],
) -> bool:
    """Return True when the catalogue has exactly one variant for
    the product. Used by the orchestrator to decide whether a
    single-variant confirmation prompt is required before quoting.
    """
    if not product:
        return False
    variants = _variants_of_product(product)
    return len(variants) == 1


def legacy_decide(
    *,
    product: Optional[Dict[str, Any]],
    storage: Optional[List[str]],
    color: Optional[List[str]],
    intent_pricing: bool,
) -> ClarificationNeed:
    """Bridge to the legacy :func:`needs_pricing_clarification` so
    the existing conversation_state module keeps working. New code
    should use :func:`decide` instead.
    """
    return _legacy_needs_pricing_clarification(
        product=product,
        storage=storage or [],
        color=color or [],
        intent_pricing=intent_pricing,
    )


__all__ = [
    "ClarificationDecision",
    "decide",
    "needs_only_one_variant",
    "legacy_decide",
]
