"""Normalise the RAM / storage / colour attributes of a variant row.

The catalogue stores these attributes in two shapes:

  * the current DOCX layout — ``storage`` holds the pure capacity
    (``"256GB"``) and ``specs.ram`` holds the memory (``"12 GB"``);
  * the legacy layout — ``storage`` holds a compound string
    (``"12GB/256GB"``) and there is no separate RAM field.

Every consumer must therefore resolve the same triple
``(ram, storage, color)`` from either shape, so the rules live here
instead of being re-implemented per call site.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "VariantAttributes",
    "attribute_label",
    "normalize_attributes",
    "normalize_token",
    "split_compound_storage",
]


_UNIT_NORMALIZE = {
    "gf": "GB",
    "gb": "GB",
    "g": "GB",
    "tf": "TB",
    "tb": "TB",
    "t": "TB",
    "mf": "MB",
    "mb": "MB",
    "m": "MB",
    "kf": "KB",
    "kb": "KB",
    "k": "KB",
}

#: Capacities at or below this value are memory, not storage: no phone
#: ships with 12 GB of internal storage, but many ship with 12 GB of RAM.
_MAX_PLAUSIBLE_STORAGE_GB = 6

_QUANTITY_RE = re.compile(
    r"(\d{1,4})\s*(gf|tf|mf|gb|tb|mb|kb|g|t|m|k)\b",
    re.IGNORECASE,
)

_SEPARATOR_RE = re.compile(r"\s*[/x×]\s*", re.IGNORECASE)


@dataclass(frozen=True)
class VariantAttributes:
    """The three attributes that identify a variant row."""

    ram: Optional[str] = None
    storage: Optional[str] = None
    color: Optional[str] = None

    @property
    def has_ram(self) -> bool:
        return bool(self.ram)

    @property
    def has_storage(self) -> bool:
        return bool(self.storage)

    @property
    def has_color(self) -> bool:
        return bool(self.color)

    def as_dict(self) -> Dict[str, Optional[str]]:
        return {"ram": self.ram, "storage": self.storage, "color": self.color}


def normalize_token(value: Any) -> Optional[str]:
    """Return one capacity token in canonical form (``"12GB"``)."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    m = _QUANTITY_RE.search(text)
    if not m:
        return None
    unit = _UNIT_NORMALIZE.get(m.group(2).lower(), m.group(2).upper())
    return f"{int(m.group(1))}{unit}"


def _to_gb(token: Optional[str]) -> Optional[float]:
    """Return a capacity token in GB so two tokens can be compared."""
    if not token:
        return None
    m = _QUANTITY_RE.search(token)
    if not m:
        return None
    value = int(m.group(1))
    unit = m.group(2).lower()
    if unit in ("tb", "tf", "t"):
        return value * 1024.0
    if unit in ("mb", "mf", "m"):
        return value / 1024.0
    if unit in ("kb", "kf", "k"):
        return value / (1024.0 * 1024.0)
    return float(value)


def split_compound_storage(raw: Any) -> Tuple[Optional[str], Optional[str]]:
    """Split a compound ``"12GB/256GB"`` into ``(ram, storage)``.

    The smaller capacity is the memory, the larger one is the storage —
    a 12 GB phone has 12 GB of RAM and 256 GB of storage, never the
    other way round. A single capacity has no companion, so it is
    returned as ``None`` for RAM unless it is too small to be storage.
    """
    if raw is None:
        return None, None
    text = str(raw).strip()
    if not text:
        return None, None
    parts = [p for p in _SEPARATOR_RE.split(text) if p.strip()]
    tokens: List[str] = []
    for part in parts:
        token = normalize_token(part)
        if token and token not in tokens:
            tokens.append(token)
    if not tokens:
        return None, None
    if len(tokens) == 1:
        only = tokens[0]
        gb = _to_gb(only)
        if gb is not None and gb <= _MAX_PLAUSIBLE_STORAGE_GB:
            return only, None
        return None, only
    sized = sorted(tokens, key=lambda t: (_to_gb(t) or 0.0))
    return sized[0], sized[-1]


def normalize_attributes(
    *,
    storage: Any = None,
    color: Any = None,
    ram: Any = None,
    specs: Optional[Dict[str, Any]] = None,
) -> VariantAttributes:
    """Resolve ``(ram, storage, color)`` from a variant row.

    ``specs.ram`` wins over the compound ``storage`` string because the
    current DOCX layout keeps them apart. The compound form is only
    consulted when no explicit RAM is available.
    """
    spec_ram = (specs or {}).get("ram") if isinstance(specs, dict) else None

    ram_token = normalize_token(ram) or normalize_token(spec_ram)
    compound_ram: Optional[str] = None
    compound_storage: Optional[str] = None
    if storage is not None and str(storage).strip():
        compound_ram, compound_storage = split_compound_storage(storage)

    if ram_token is None:
        ram_token = compound_ram

    storage_token = normalize_token(storage)
    if storage_token is None:
        storage_token = compound_storage

    color_token = str(color).strip() if color is not None and str(color).strip() else None
    return VariantAttributes(ram=ram_token, storage=storage_token, color=color_token)


def attribute_label(*, ram: Optional[str] = None, storage: Optional[str] = None,
                    color: Optional[str] = None) -> str:
    """Return the human label of one attribute set (``"12GB · Đen"``)."""
    bits = [b for b in (ram, storage, color) if b]
    return " · ".join(bits)
