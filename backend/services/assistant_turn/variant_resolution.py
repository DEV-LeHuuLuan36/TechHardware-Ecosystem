"""Single source of truth for "which variant is this turn about".

Both ``POST /assistant/ask`` and ``POST /assistant/ask/stream`` funnel
into ``_run_ask_pipeline``, so resolving the variant here is what keeps
the two call paths on the same business rules.

Rules (master context §4/§5):

* A variant is only pinned when the attributes the user has given
  identify exactly one row. Storage alone is not enough when the
  remaining colours differ in price.
* Never auto-select because of ``is_primary``, list order, brand
  popularity or lowest price. The user confirms, or the answer does
  not quote a variant-specific figure at all.
* Never re-ask an attribute that is already confirmed in the
  conversation state.
* A Marketing turn whose variant is still unknown may be answered
  with product-level content that has a basis; anything that needs a
  variant-specific price must stop and clarify first.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

#: Storage labels are compared with diacritics/case folded.
def _norm_storage(value: Optional[str]) -> str:
    if not value:
        return ""
    s = str(value).strip().upper()
    if not s:
        return ""
    if s.endswith(("GB", "TB", "MB", "KB")):
        return s
    if s.isdigit():
        return f"{s}GB"
    return s


def split_storage_label(value: Optional[str]) -> tuple[str, str]:
    """Split a variant storage label into ``(ram, storage)``.

    The catalogue packs both memory kinds into one field: ``"256GB"``
    (no RAM recorded) or ``"12GB/256GB"`` (RAM first, storage last).
    RAM is never larger than storage, so the label order is taken from
    the data rather than assumed. Returns empty strings for whatever the
    label does not carry.
    """
    s = _norm_storage(value)
    if not s:
        return "", ""
    parts = [p for p in s.split("/") if p]
    if len(parts) == 1:
        return "", parts[0]
    ram = parts[0]
    storage = parts[-1]
    # Guard against a malformed label where the larger value comes first.
    if _capacity_value(ram) > _capacity_value(storage):
        ram, storage = storage, ram
    return ram, storage


def _capacity_value(label: str) -> float:
    """Return the numeric size of ``"512GB"``-style labels, in GB."""
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB)?$", label or "", re.I)
    if not m:
        return 0.0
    value = float(m.group(1))
    scale = {"KB": 1e-6, "MB": 1e-3, "GB": 1.0, "TB": 1024.0}
    return value * scale.get((m.group(2) or "GB").upper(), 1.0)


def storage_matches(variant_storage: Optional[str], target: Optional[str]) -> bool:
    """True when a user token identifies a variant's storage label.

    Variant labels come as pure storage (``"256GB"``) or RAM/storage
    combined (``"12GB/256GB"``); the user usually names the larger
    part, so a tail match counts.
    """
    vs = _norm_storage(variant_storage)
    ts = _norm_storage(target)
    if not vs or not ts:
        return False
    if vs == ts:
        return True
    if "/" in vs and vs.split("/")[-1] == ts:
        return True
    return vs.endswith(ts) or ts.endswith(vs)


def _norm_color(value: Optional[str]) -> str:
    if not value:
        return ""
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", str(value).strip().lower())
    out = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    # "đ" (U+0111) has no canonical decomposition, so NFKD leaves it
    # intact and "den" would never match the catalogue colour "Đen".
    return out.replace("đ", "d")


def color_matches(variant_color: Optional[str], target: Optional[str]) -> bool:
    vc, tc = _norm_color(variant_color), _norm_color(target)
    if not vc or not tc:
        return False
    return vc == tc or vc in tc or tc in vc


def variants_of(product: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalised variant list for a product document or build segment."""
    if not product:
        return []
    out: List[Dict[str, Any]] = []
    for v in product.get("variants") or []:
        if not isinstance(v, dict):
            continue
        out.append({
            "variant_sku": str(v.get("variant_sku") or ""),
            "storage": str(v.get("storage") or "").strip() or None,
            "color": str(v.get("color") or "").strip() or None,
            "region": str(v.get("region") or "").strip() or None,
            "price": v.get("price"),
            "stock_qty": v.get("stock_qty"),
        })
    return out


def _price_of(variant: Dict[str, Any]) -> Optional[int]:
    price = variant.get("price")
    if isinstance(price, (int, float)) and float(price) > 0:
        return int(float(price))
    return None


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

#: ``resolved`` — exactly one variant is identified.
#: ``needs_storage`` / ``needs_color`` — the user must confirm before we quote.
#: ``no_match`` — the user named an attribute the catalogue does not carry.
#: ``open`` — the product has no variants; product-level answers are fine.
STATUS_RESOLVED = "resolved"
STATUS_NEEDS_STORAGE = "needs_storage"
STATUS_NEEDS_COLOR = "needs_color"
STATUS_NO_MATCH = "no_match"
STATUS_OPEN = "open"


@dataclass
class VariantResolution:
    status: str
    product_id: str = ""
    product_name: str = ""
    field_name: str = ""
    reason: str = ""
    variant: Optional[Dict[str, Any]] = None
    candidates: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def resolved(self) -> bool:
        return self.status == STATUS_RESOLVED

    @property
    def needs_clarification(self) -> bool:
        return self.status in (STATUS_NEEDS_STORAGE, STATUS_NEEDS_COLOR,
                               STATUS_NO_MATCH)

    def to_payload(self) -> Dict[str, Any]:
        """Shape the FE expects on ``AssistantAskResponse.needs_clarification``."""
        return {
            "field": self.field_name,
            "reason": self.reason,
            "product_id": self.product_id,
            "product_name": self.product_name,
            "candidates": [
                {
                    "variant_sku": str(c.get("variant_sku") or ""),
                    "storage": str(c.get("storage") or ""),
                    "color": str(c.get("color") or ""),
                    "price": c.get("price"),
                    "stock_qty": c.get("stock_qty"),
                }
                for c in self.candidates
            ],
        }


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def resolve_variant(
    *,
    product: Optional[Dict[str, Any]],
    storage_tokens: Optional[List[str]] = None,
    color_tokens: Optional[List[str]] = None,
    confirmed_storage: Optional[str] = None,
    confirmed_color: Optional[str] = None,
    needs_variant_facts: bool = True,
) -> VariantResolution:
    """Identify the variant this turn is about.

    ``needs_variant_facts`` mirrors "the answer needs a variant-specific
    figure". When False (e.g. a Marketing post that does not quote a
    price) an ambiguous variant yields ``STATUS_OPEN`` so the caller can
    still produce product-level content that has a basis.
    """
    product_id = str(product.get("id") or product.get("_id") or "") if product else ""
    product_name = str(product.get("name") or "") if product else ""
    if not product:
        return VariantResolution(status=STATUS_OPEN)

    variants = variants_of(product)
    if not variants:
        return VariantResolution(
            status=STATUS_OPEN, product_id=product_id, product_name=product_name,
        )

    # Confirmed attributes come from the conversation; the turn's own
    # tokens win because they are the more recent signal.
    storages = [s for s in (storage_tokens or []) if s] or (
        [confirmed_storage] if confirmed_storage else []
    )
    colors = [c for c in (color_tokens or []) if c] or (
        [confirmed_color] if confirmed_color else []
    )

    # 1) Narrow by the storage the user named (turn token or confirmed).
    if storages:
        wanted = _norm_storage(storages[0])
        matched = [v for v in variants if storage_matches(v.get("storage"), wanted)]
        if not matched:
            available = sorted({
                _norm_storage(v.get("storage")) for v in variants
                if v.get("storage") and v.get("storage") != "—"
            })
            return VariantResolution(
                status=STATUS_NO_MATCH,
                product_id=product_id,
                product_name=product_name,
                field_name="variant",
                reason=(
                    f"{product_name} không có biến thể {wanted}. "
                    f"Các dung lượng hiện có: {', '.join(available) or '(chưa có)'}."
                ),
                candidates=variants,
            )
        pool = matched
    else:
        pool = variants

    # 2) Narrow by the colour the user named.
    if colors:
        wanted_color = colors[0]
        narrowed = [v for v in pool if color_matches(v.get("color"), wanted_color)]
        if narrowed:
            pool = narrowed

    # 3) Enough information? Exactly one row identifies the variant.
    if len(pool) == 1:
        return VariantResolution(
            status=STATUS_RESOLVED,
            product_id=product_id,
            product_name=product_name,
            variant=pool[0],
            candidates=pool,
        )

    # 4) Still ambiguous. Decide whether the answer needs a variant
    #    fact at all — Marketing prose that omits price/specs does not.
    if not needs_variant_facts:
        return VariantResolution(
            status=STATUS_OPEN,
            product_id=product_id,
            product_name=product_name,
            candidates=pool,
        )

    # 5) No storage named and several exist → ask for storage first.
    if not storages:
        available = sorted({
            _norm_storage(v.get("storage")) for v in variants
            if v.get("storage") and v.get("storage") != "—"
        })
        if len(available) <= 1:
            # A single storage: ask once so the user confirms instead of
            # us choosing a colour on their behalf.
            return VariantResolution(
                status=STATUS_NEEDS_COLOR,
                product_id=product_id,
                product_name=product_name,
                field_name="color",
                reason=(
                    f"{product_name} hiện có bản "
                    f"{', '.join(available) or 'duy nhất'}. "
                    "Anh/chị xác nhận giúp bản này nhé?"
                ),
                candidates=pool,
            )
        return VariantResolution(
            status=STATUS_NEEDS_STORAGE,
            product_id=product_id,
            product_name=product_name,
            field_name="storage",
            reason=(
                f"{product_name} có {len(available)} dung lượng: "
                f"{', '.join(available)}. Anh/chị muốn hỏi giá bản nào?"
            ),
            candidates=variants,
        )

    # 6) Storage is settled. If the remaining rows share one price the
    #    colour no longer changes the figure, so the cheapest/first
    #    pick would still change nothing — but we still do not guess:
    #    ask for the colour so the SKU is exact.
    remaining_colors = sorted({
        (v.get("color") or "").strip() for v in pool if v.get("color")
    })
    prices = {_price_of(v) for v in pool}
    prices.discard(None)
    if len(remaining_colors) > 1:
        detail = (
            f" và giá khác nhau" if len(prices) > 1 else ""
        )
        return VariantResolution(
            status=STATUS_NEEDS_COLOR,
            product_id=product_id,
            product_name=product_name,
            field_name="color",
            reason=(
                f"{product_name} bản {_norm_storage(storages[0])} có "
                f"{len(remaining_colors)} màu"
                f"{detail}: {', '.join(remaining_colors)}. Anh/chị chọn màu nào?"
            ),
            candidates=pool,
        )

    # Same colour, different price → the rows differ in something we do
    # not surface as a chip; ask rather than pick the cheapest.
    return VariantResolution(
        status=STATUS_NEEDS_COLOR,
        product_id=product_id,
        product_name=product_name,
        field_name="color",
        reason=(
            f"Còn {len(pool)} biến thể {_norm_storage(storages[0])} với giá khác nhau. "
            "Anh/chị cho em biết thêm đặc điểm để chọn đúng phiên bản."
        ),
        candidates=pool,
    )


def price_needs_confirmation(answer: str, resolution: VariantResolution) -> bool:
    """True when the answer quotes money but the variant is still open.

    Used to stop a draft from carrying a variant-specific figure that the
    user never confirmed.
    """
    if resolution.resolved or not answer:
        return False
    return bool(re.search(r"(?<![\w])\d[\d.,]*\s*(?:đ|đồng|vnd|vnđ)", answer,
                          re.IGNORECASE))


__all__ = [
    "STATUS_RESOLVED",
    "STATUS_NEEDS_STORAGE",
    "STATUS_NEEDS_COLOR",
    "STATUS_NO_MATCH",
    "STATUS_OPEN",
    "VariantResolution",
    "color_matches",
    "price_needs_confirmation",
    "resolve_variant",
    "storage_matches",
    "variants_of",
]