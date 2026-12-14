"""Single source of truth for "which variant is this turn about".

Both ``POST /assistant/ask`` and ``POST /assistant/ask/stream`` funnel
into ``_run_ask_pipeline``, so resolving the variant here is what keeps
the two call paths on the same business rules.

Rules:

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
from typing import Any, Dict, Iterable, List, Optional

from services.variant_attributes import (
    normalize_attributes,
    normalize_token,
    split_compound_storage,
)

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
    ram, storage = split_compound_storage(value)
    return (ram or "", storage or "")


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
    part, so a tail match counts. A RAM-only token never matches a
    storage label, because RAM and storage are distinct dimensions.
    """
    vs = _norm_storage(variant_storage)
    ts = _norm_storage(target)
    if not vs or not ts:
        return False
    if vs == ts:
        return True
    if "/" in vs:
        parts = [p for p in vs.split("/") if p]
        if ts in parts:
            return True
        # The variant label carries RAM as well; the tail (storage)
        # is the only part a storage token may match.
        return vs.split("/")[-1] == ts
    return vs.endswith(ts) or ts.endswith(vs)


def ram_matches(variant: Optional[Dict[str, Any]], target: Optional[str]) -> bool:
    """True when a user token identifies the variant's RAM.

    The RAM of a variant comes from ``specs.ram`` in the current
    catalogue layout and from the compound ``storage`` label in the
    legacy one, so both are consulted.
    """
    tt = normalize_token(target)
    if not tt:
        return False
    attrs = normalize_attributes(
        storage=(variant or {}).get("storage"),
        specs=(variant or {}).get("specs"),
    )
    if attrs.ram and attrs.ram == tt:
        return True
    # A compound label lists both capacities; the RAM part is the one
    # that is not the storage.
    ram_part, _ = split_compound_storage((variant or {}).get("storage"))
    return bool(ram_part) and ram_part == tt


def _matches_capacity(variant: Dict[str, Any], token: Optional[str]) -> bool:
    """True when ``token`` names the variant's RAM or its storage.

    A turn may name both ("12GB 256GB"), so a token is matched against
    either dimension instead of being assumed to be a storage.
    """
    tt = normalize_token(token)
    if not tt:
        return False
    attrs = normalize_attributes(
        storage=(variant or {}).get("storage"),
        specs=(variant or {}).get("specs"),
    )
    if attrs.storage and attrs.storage == tt:
        return True
    if attrs.ram and attrs.ram == tt:
        return True
    ram_part, storage_part = split_compound_storage((variant or {}).get("storage"))
    if storage_part and storage_part == tt:
        return True
    if ram_part and ram_part == tt:
        return True
    return False


def match_capacities(
    variants: List[Dict[str, Any]],
    tokens: List[str],
) -> List[Dict[str, Any]]:
    """Return the rows that every named capacity points at.

    The tokens are matched against both dimensions, so "12GB 256GB"
    selects the 12 GB / 256 GB row. When no row satisfies every token,
    the storage-like tokens are tried on their own and then the RAM-like
    ones, so one unknown token never empties the pool.
    """
    wanted = [t for t in (tokens or []) if normalize_token(t)]
    if not wanted:
        return list(variants)
    matched = [v for v in variants if all(_matches_capacity(v, t) for t in wanted)]
    if matched:
        return matched
    storage_only = [
        v for v in variants
        if all(
            _matches_capacity(v, t) and normalize_token(t) == _storage_token_of(v)
            for t in wanted
        )
    ]
    if storage_only:
        return storage_only
    ram_only = [
        v for v in variants
        if all(
            _matches_capacity(v, t) and normalize_token(t) == _ram_token_of(v)
            for t in wanted
        )
    ]
    if ram_only:
        return ram_only
    return []


def _storage_token_of(variant: Dict[str, Any]) -> Optional[str]:
    attrs = normalize_attributes(
        storage=(variant or {}).get("storage"),
        specs=(variant or {}).get("specs"),
    )
    return attrs.storage


def _ram_token_of(variant: Dict[str, Any]) -> Optional[str]:
    attrs = normalize_attributes(
        storage=(variant or {}).get("storage"),
        specs=(variant or {}).get("specs"),
    )
    return attrs.ram


def _norm_color(value: Optional[str]) -> str:
    if not value:
        return ""
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", str(value).strip().lower())
    out = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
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
        specs = v.get("specs") if isinstance(v.get("specs"), dict) else {}
        attrs = normalize_attributes(
            storage=v.get("storage"),
            color=v.get("color"),
            specs=specs,
        )
        out.append({
            "variant_sku": str(v.get("variant_sku") or ""),
            "storage": str(v.get("storage") or "").strip() or None,
            "color": str(v.get("color") or "").strip() or None,
            "region": str(v.get("region") or "").strip() or None,
            "price": v.get("price"),
            "stock_qty": v.get("stock_qty"),
            # The resolved RAM lets the resolver tell a 8GB row from a
            # 12GB row that share the same storage capacity.
            "ram": attrs.ram,
            "ram_storage": attrs.storage,
            "specs": dict(specs),
        })
    return out


def _price_of(variant: Dict[str, Any]) -> Optional[int]:
    price = variant.get("price")
    if isinstance(price, (int, float)) and float(price) > 0:
        return int(float(price))
    return None



STATUS_RESOLVED = "resolved"
STATUS_NEEDS_STORAGE = "needs_storage"
STATUS_NEEDS_COLOR = "needs_color"
STATUS_NEEDS_RAM = "needs_ram"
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
                               STATUS_NEEDS_RAM, STATUS_NO_MATCH)

    def to_payload(self, clarification_id: str | None = None) -> Dict[str, Any]:
        """Shape the FE expects on ``AssistantAskResponse.needs_clarification``."""
        return {
            "field": self.field_name,
            "reason": self.reason,
            "product_id": self.product_id,
            "product_name": self.product_name,
            "clarification_id": clarification_id or "",
            "candidates": [
                {
                    "option_id": str(c.get("variant_sku") or ""),
                    "variant_sku": str(c.get("variant_sku") or ""),
                    "storage": str(c.get("storage") or ""),
                    "color": str(c.get("color") or ""),
                    "price": c.get("price"),
                    "stock_qty": c.get("stock_qty"),
                }
                for c in self.candidates
            ],
        }



def _label_of(variant: Dict[str, Any]) -> str:
    """Return the storage label of a variant for a human message."""
    storage = (variant.get("storage") or "").strip()
    return storage or "bản này"


def _distinct(values: Iterable[Optional[str]]) -> List[str]:
    out: List[str] = []
    for v in values:
        text = (v or "").strip()
        if text and text != "—" and text not in out:
            out.append(text)
    return out


def resolve_variant(
    *,
    product: Optional[Dict[str, Any]],
    storage_tokens: Optional[List[str]] = None,
    color_tokens: Optional[List[str]] = None,
    ram_tokens: Optional[List[str]] = None,
    confirmed_storage: Optional[str] = None,
    confirmed_color: Optional[str] = None,
    confirmed_ram: Optional[str] = None,
    needs_variant_facts: bool = True,
) -> VariantResolution:
    """Identify the variant this turn is about.

    RAM, storage and colour are three independent dimensions. A turn
    that names a dimension narrows the pool on that dimension only, so
    a model family whose rows share the storage but differ in RAM (or
    in colour) still resolves to exactly one row.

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

    storages = [s for s in (storage_tokens or []) if s] or (
        [confirmed_storage] if confirmed_storage else []
    )
    colors = [c for c in (color_tokens or []) if c] or (
        [confirmed_color] if confirmed_color else []
    )
    rams = [r for r in (ram_tokens or []) if r] or (
        [confirmed_ram] if confirmed_ram else []
    )

    # A token that names a capacity is a storage token, unless the
    # caller separated it into the RAM dimension already.
    if rams and storages:
        rams = [r for r in rams if r not in storages]

    pool = variants
    # A turn may name several capacities ("12GB 256GB"), so every token
    # is matched against both dimensions at once instead of assuming
    # the first one is the storage.
    capacity_tokens = [*storages, *rams]
    if capacity_tokens:
        matched = match_capacities(pool, capacity_tokens)
        if not matched:
            available = _distinct(
                _norm_storage(v.get("storage")) for v in variants
            )
            rams_available = _distinct(v.get("ram") for v in variants)
            hint = ", ".join(available) or "(chưa có)"
            if rams_available:
                hint += f"; RAM: {', '.join(rams_available)}"
            return VariantResolution(
                status=STATUS_NO_MATCH,
                product_id=product_id,
                product_name=product_name,
                field_name="variant",
                reason=(
                    f"{product_name} không có biến thể "
                    f"{', '.join(capacity_tokens)}. "
                    f"Các dung lượng hiện có: {hint}."
                ),
                candidates=variants,
            )
        pool = matched

    if colors:
        wanted_color = colors[0]
        narrowed = [v for v in pool if color_matches(v.get("color"), wanted_color)]
        if narrowed:
            pool = narrowed

    if len(pool) == 1:
        return VariantResolution(
            status=STATUS_RESOLVED,
            product_id=product_id,
            product_name=product_name,
            variant=pool[0],
            candidates=pool,
        )

    if not needs_variant_facts:
        return VariantResolution(
            status=STATUS_OPEN,
            product_id=product_id,
            product_name=product_name,
            candidates=pool,
        )

    # The pool still holds several rows: ask for the dimension that
    # actually separates them, so the question names a real choice.
    remaining_storages = _distinct(v.get("storage") for v in pool)
    remaining_rams = _distinct(v.get("ram") for v in pool)
    remaining_colors = _distinct(v.get("color") for v in pool)

    if len(remaining_storages) > 1:
        return VariantResolution(
            status=STATUS_NEEDS_STORAGE,
            product_id=product_id,
            product_name=product_name,
            field_name="storage",
            reason=(
                f"{product_name} có {len(remaining_storages)} dung lượng: "
                f"{', '.join(remaining_storages)}. Anh/chị muốn hỏi giá bản nào?"
            ),
            candidates=pool,
        )

    if len(remaining_rams) > 1:
        prices = {_price_of(v) for v in pool}
        prices.discard(None)
        detail = " và giá khác nhau" if len(prices) > 1 else ""
        return VariantResolution(
            status=STATUS_NEEDS_RAM,
            product_id=product_id,
            product_name=product_name,
            field_name="ram",
            reason=(
                f"{product_name} bản {_label_of(pool[0])} có "
                f"{len(remaining_rams)} mức RAM{detail}: "
                f"{', '.join(remaining_rams)}. Anh/chị chọn mức RAM nào?"
            ),
            candidates=pool,
        )

    if len(remaining_colors) > 1:
        prices = {_price_of(v) for v in pool}
        prices.discard(None)
        detail = " và giá khác nhau" if len(prices) > 1 else ""
        return VariantResolution(
            status=STATUS_NEEDS_COLOR,
            product_id=product_id,
            product_name=product_name,
            field_name="color",
            reason=(
                f"{product_name} bản {_label_of(pool[0])} có "
                f"{len(remaining_colors)} màu"
                f"{detail}: {', '.join(remaining_colors)}. Anh/chị chọn màu nào?"
            ),
            candidates=pool,
        )

    if len(pool) <= 1:
        return VariantResolution(
            status=STATUS_RESOLVED,
            product_id=product_id,
            product_name=product_name,
            variant=pool[0],
            candidates=pool,
        )

    return VariantResolution(
        status=STATUS_NEEDS_COLOR,
        product_id=product_id,
        product_name=product_name,
        field_name="color",
        reason=(
            f"Còn {len(pool)} biến thể {_label_of(pool[0])} với giá khác nhau. "
            "Anh/chị cho em biết thêm đặc điểm để chọn đúng phiên bản."
        ),
        candidates=pool,
    )


@dataclass
class TurnAttributes:
    """The attributes of a turn that were validated against the catalogue.

    ``storage``/``color``/``ram`` are only set when the product actually
    has a matching variant; an attribute the catalogue does not know is
    reported in ``rejected`` so the caller can ask about it instead of
    storing a value that can never be quoted.
    """

    storage: Optional[str] = None
    color: Optional[str] = None
    ram: Optional[str] = None
    variant_sku: Optional[str] = None
    variant: Optional[Dict[str, Any]] = None
    rejected: List[str] = field(default_factory=list)

    @property
    def has_values(self) -> bool:
        return bool(self.storage or self.color or self.ram or self.variant_sku)


def resolve_turn_attributes(
    *,
    product: Optional[Dict[str, Any]],
    storage_tokens: Optional[List[str]] = None,
    color_tokens: Optional[List[str]] = None,
    ram_tokens: Optional[List[str]] = None,
    confirmed_storage: Optional[str] = None,
    confirmed_color: Optional[str] = None,
    confirmed_ram: Optional[str] = None,
) -> TurnAttributes:
    """Validate the attributes of a turn against the product variants.

    A turn may only carry forward a storage, a RAM size, a colour or a
    variant SKU that exists for the product. An unknown value is dropped
    and listed in ``rejected`` rather than written to the conversation
    state.
    """
    attrs = TurnAttributes()
    if not product:
        return attrs
    variants = variants_of(product)
    if not variants:
        return attrs

    storage = next((s for s in (storage_tokens or []) if s), None)
    if storage is None and confirmed_storage:
        storage = confirmed_storage
    color = next((c for c in (color_tokens or []) if c), None)
    if color is None and confirmed_color:
        color = confirmed_color
    ram = next((r for r in (ram_tokens or []) if r), None)
    if ram is None and confirmed_ram:
        ram = confirmed_ram

    pool = list(variants)
    storage_rejected = False
    color_rejected = False
    ram_rejected = False
    capacity_tokens = [x for x in (storage, ram) if x]
    if capacity_tokens:
        matched = match_capacities(pool, capacity_tokens)
        if not matched:
            attrs.rejected.extend(capacity_tokens)
            storage = None
            ram = None
            storage_rejected = True
            ram_rejected = True
        else:
            pool = matched
            attrs.storage = _storage_token_of(pool[0]) or (
                _norm_storage(storage) if storage else None
            )
            attrs.ram = _ram_token_of(pool[0]) or (
                normalize_token(ram) if ram else None
            )

    if color:
        narrowed = [v for v in pool if color_matches(v.get("color"), color)]
        if not narrowed:
            attrs.rejected.append(color)
            color_rejected = True
        else:
            pool = narrowed
            attrs.color = color

    if len(pool) == 1 and not (storage_rejected or color_rejected or ram_rejected):
        variant = pool[0]
        attrs.variant = variant
        attrs.variant_sku = str(variant.get("variant_sku") or "") or None
        # A rejected dimension is never quietly replaced by another
        # value: the caller must ask the customer again.
        if attrs.storage is None and variant.get("storage"):
            attrs.storage = _norm_storage(variant.get("storage"))
        if attrs.ram is None and variant.get("ram"):
            attrs.ram = str(variant.get("ram"))
        if attrs.color is None and variant.get("color"):
            attrs.color = str(variant.get("color"))
    return attrs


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
    "STATUS_NEEDS_RAM",
    "STATUS_NO_MATCH",
    "STATUS_OPEN",
    "VariantResolution",
    "color_matches",
    "price_needs_confirmation",
    "ram_matches",
    "resolve_turn_attributes",
    "resolve_variant",
    "split_storage_label",
    "storage_matches",
    "variants_of",
]