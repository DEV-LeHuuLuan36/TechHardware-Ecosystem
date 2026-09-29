"""T5.11 ? tests for variant pinning under diacritic-insensitive matching.

The collector's :func:`_resolve_variant_sku` must:

1. Match colour tokens WITHOUT diacritics (``"bac"`` -> ``B?c``).
2. Prefer storage match over colour match ? a user naming the
   storage and an unknown colour must still resolve to the right
   variant.
3. Not invent a colour match that the user did not ask for
   (a non-existent colour must not invalidate a real storage
   match).
"""
from __future__ import annotations
from services.context_assembly.collector import _resolve_variant_sku
_IP18P_PRODUCT = {
    "id": "iphone-18-pro",
    "name": "iPhone 18 Pro",
    "variants": [
        {"variant_sku": "IP18P-256-XAM-VN", "storage": "256GB", "color": "Xam",  "price": 30000000},
        {"variant_sku": "IP18P-256-DEN-VN", "storage": "256GB", "color": "Den",  "price": 30000000},
        {"variant_sku": "IP18P-512-BAC-VN", "storage": "512GB", "color": "Bac",  "price": 35000000},
    ],
}

def test_resolve_variant_512gb_ascii_no_diacritic_bac():
    sku = _resolve_variant_sku(_IP18P_PRODUCT, storage=["512GB"], colors=["bac"])
    assert sku == "IP18P-512-BAC-VN"

def test_resolve_variant_512gb_with_diacritic_bac():
    sku = _resolve_variant_sku(_IP18P_PRODUCT, storage=["512GB"], colors=["b?c"])
    assert sku == "IP18P-512-BAC-VN"

def test_resolve_variant_unknown_colour_still_pins_by_storage():
    sku = _resolve_variant_sku(_IP18P_PRODUCT, storage=["512GB"], colors=["mau tim"])
    assert sku == "IP18P-512-BAC-VN"

def test_resolve_variant_storage_only_picks_unique_512gb():
    sku = _resolve_variant_sku(_IP18P_PRODUCT, storage=["512GB"], colors=[])
    assert sku == "IP18P-512-BAC-VN"

def test_resolve_variant_256gb_collapses_to_one_when_same_price():
    sku = _resolve_variant_sku(_IP18P_PRODUCT, storage=["256GB"], colors=[])
    assert sku in ("IP18P-256-XAM-VN", "IP18P-256-DEN-VN")

def test_resolve_variant_no_signal_returns_none():
    sku = _resolve_variant_sku(_IP18P_PRODUCT, storage=[], colors=[])
    assert sku is None

def test_resolve_variant_unknown_storage_returns_none():
    sku = _resolve_variant_sku(_IP18P_PRODUCT, storage=["1TB"], colors=["bac"])
    assert sku is None