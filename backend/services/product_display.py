"""Canonical display names for catalogue products and their variants.

A product document's ``name`` carries the storage of its representative
variant ("iPhone 18 Pro 256GB"), so quoting that name for another
variant ("IP18P-1TB-DEN-VN") would contradict the SKU. These helpers
derive the label from the row that is actually being quoted, so the
name, storage, colour, price and stock always belong to the same SKU.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

#: Trailing storage token of a product name (" 256GB", " 12GB/256GB").
#: Only a trailing GB/TB token is stripped, so model numbers such as
#: "Reno16 F 5G" or "Galaxy S25 Ultra" stay intact.
_STORAGE_TAIL_RE = re.compile(
    r"[\s,;:\-–]*\d+\s*(?:GB|TB)(?:\s*/\s*\d+\s*(?:GB|TB))?\s*$",
    re.IGNORECASE,
)


def base_product_name(name: Optional[str]) -> str:
    """Return the product name without its trailing storage token."""
    text = str(name or "").strip()
    if not text:
        return ""
    stripped = _STORAGE_TAIL_RE.sub("", text).strip()
    return stripped or text


def variant_label(variant: Optional[Dict[str, Any]]) -> str:
    """Return the "<storage> · <colour>" part of a variant label."""
    bits = []
    storage = str((variant or {}).get("storage") or "").strip()
    color = str((variant or {}).get("color") or "").strip()
    if storage and storage != "—":
        bits.append(storage)
    if color:
        bits.append(color)
    return " · ".join(bits)


def variant_display_name(
    product: Optional[Dict[str, Any]],
    variant: Optional[Dict[str, Any]],
) -> str:
    """Return "<product> — <storage> · <colour>" for one variant row.

    The product part drops the storage token baked into the catalogue
    name, so a 1TB SKU is never announced as "… 256GB".
    """
    name = str((product or {}).get("name") or "").strip()
    base = base_product_name(name) or name
    label = variant_label(variant)
    if not label:
        return base
    return f"{base} — {label}"


__all__ = [
    "base_product_name",
    "variant_display_name",
    "variant_label",
]
