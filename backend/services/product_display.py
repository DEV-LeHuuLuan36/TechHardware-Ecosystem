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

_STORAGE_TAIL_RE = re.compile(
    r"[\s,;:\-–]*"
    r"(?:\d{1,4}\s*(?:GB|TB)\s*(?:[/,]\s*|\s+)?)?"
    r"\d{1,4}\s*(?:GB|TB)\s*$",
    re.IGNORECASE,
)

_RAM_TOKEN_RE = re.compile(r"\b\d{1,4}\s*(?:GB|TB)\b", re.IGNORECASE)


def base_product_name(name: Optional[str]) -> str:
    """Return the product name without its trailing capacity tokens.

    The trailing capacity may be a plain storage ("256GB"), a compound
    RAM/storage label ("12GB/256GB") or a RAM followed by a storage
    ("8GB 256GB"), because the catalogue name is built from the
    representative variant.
    """
    text = str(name or "").strip()
    if not text:
        return ""
    stripped = _STORAGE_TAIL_RE.sub("", text).strip()
    return stripped or text


def _variant_ram(variant: Optional[Dict[str, Any]]) -> Optional[str]:
    """Return the RAM of a variant row, if the row records one."""
    if not variant:
        return None
    raw = variant.get("ram")
    if raw:
        text = str(raw).strip()
        if text:
            return text
    specs = variant.get("specs")
    if isinstance(specs, dict) and specs.get("ram"):
        text = str(specs.get("ram")).strip()
        if text:
            return text
    return None


def variant_label(variant: Optional[Dict[str, Any]]) -> str:
    """Return the "<ram> · <storage> · <colour>" part of a variant label."""
    bits = []
    ram = _variant_ram(variant)
    if ram and ram != "—":
        bits.append(ram)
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
    """Return "<product> — <ram> · <storage> · <colour>" for one variant row.

    The product part drops the capacity tokens baked into the catalogue
    name, so a 1TB SKU is never announced as "… 256GB" and a 12GB RAM
    row never inherits the 8GB of the name.
    """
    name = str((product or {}).get("name") or "").strip()
    base = base_product_name(name) or name
    ram = _variant_ram(variant)
    if ram:
        # The RAM now lives in the label, so it must not appear twice.
        base = _RAM_TOKEN_RE.sub(" ", base).strip(" ,;:-–")
    label = variant_label(variant)
    if not label:
        return base or name
    if not base:
        return label
    return f"{base} — {label}"


__all__ = [
    "base_product_name",
    "variant_display_name",
    "variant_label",
]
