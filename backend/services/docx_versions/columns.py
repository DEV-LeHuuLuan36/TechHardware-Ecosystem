"""Header alias map and product-table column definitions.

Header matching follows the same convention as ``policy_importer``:
case-insensitive, accent-insensitive, lookup in :data:`ALIASES`,
fall back to the normalised source header as-is. The reader never
relies on column order: every column is looked up by name.

Aliases come from mục 2 of ``docs/MASTER_CONTEXT_docx_version_kb_v1.md``.
The full table — including required and optional columns — lives in
:data:`CATALOGUE_REQUIRED_COLUMNS` / :data:`CATALOGUE_OPTIONAL_COLUMNS`.
"""

from __future__ import annotations

import unicodedata

# ---------------------------------------------------------------------------
# Alias dictionary. Maps the raw header (already lowercased + accent-stripped)
# to the canonical column name used everywhere else in this module.
# ---------------------------------------------------------------------------

ALIASES: dict[str, str] = {
    # Catalogue
    "sku": "sku",
    "ma sku": "sku",
    "variant_sku": "sku",
    "ten san pham": "product_name",
    "ten": "product_name",
    "name": "product_name",
    "product_name": "product_name",
    "hang": "brand",
    "brand": "brand",
    "danh muc": "category",
    "category": "category",
    "gia niem yet": "list_price",
    "gia niem yet (vnd)": "list_price",
    "list_price": "list_price",
    "ma san pham": "product_code",
    "product_code": "product_code",
    "series": "series",
    "dung luong": "storage",
    "storage": "storage",
    "mau": "color",
    "color": "color",
    "thi truong": "region",
    "region": "region",
    "gia khuyen mai": "promo_price",
    "gia khuyen mai (vnd)": "promo_price",
    "promo_price": "promo_price",
    "km tu ngay": "promo_from",
    "tu ngay": "promo_from",
    "hieu luc tu": "promo_from",
    "promo_from": "promo_from",
    "from": "promo_from",
    "km den ngay": "promo_to",
    "den ngay": "promo_to",
    "hieu luc den": "promo_to",
    "promo_to": "promo_to",
    "to": "promo_to",
    "ton kho": "stock",
    "stock": "stock",
    "trang thai ban": "sale_status",
    "sale_status": "sale_status",
    "bao hanh": "warranty_months",
    "bao hanh (thang)": "warranty_months",
    "warranty_months": "warranty_months",
    "man hinh": "screen",
    "screen": "screen",
    "chip": "chip",
    "ram": "ram",
    "camera sau": "camera_rear",
    "camera_rear": "camera_rear",
    "pin": "battery",
    "battery": "battery",
    "sac nhanh": "fast_charging",
    "fast_charging": "fast_charging",
    "he dieu hanh": "os",
    "os": "os",
    # Image column (mục 2 image table). Optional; images placed inside
    # the "Ảnh" cell of a row are bound to that row's SKU.
    "anh": "image",
    "hinh anh": "image",
    "hinh": "image",
    "image": "image",
    "images": "image",
    # Discount tiers (in the policies section)
    "tu (sl)": "tier_min",
    "tu sl": "tier_min",
    "tu (so luong)": "tier_min",
    "tu": "tier_min",
    "min": "tier_min",
    "min_qty": "tier_min",
    # Vietnamese "Đến" → "den" after accent strip.
    "den (sl)": "tier_max",
    "den sl": "tier_max",
    "den (so luong)": "tier_max",
    "den": "tier_max",
    "max": "tier_max",
    "max_qty": "tier_max",
    "chiet khau (%)": "tier_percent",
    "chiet khau": "tier_percent",
    "percent": "tier_percent",
    # Combo
    "san pham chinh (hang/series/sku)": "combo_main",
    "san pham mua kem (sku hoac danh muc)": "combo_accessory",
    "giam cho san pham mua kem (%)": "combo_percent",
    # Combo section name is reused — the discount-tier ``hieu luc tu`` key
    # above already maps to ``promo_from``. The combo's effective window
    # uses the same Vietnamese label; both end up in the combo_eff_*
    # family via the reader's date coercion.
    "hieu luc tu": "combo_eff_from",
    "hieu luc den": "combo_eff_to",
}

# ---------------------------------------------------------------------------
# Required / optional column sets (catalogue table only).
# ---------------------------------------------------------------------------

CATALOGUE_REQUIRED_COLUMNS: set[str] = {
    "sku",
    "product_name",
    "brand",
    "category",
    "list_price",
}

CATALOGUE_OPTIONAL_COLUMNS: set[str] = {
    "product_code",
    "series",
    "storage",
    "color",
    "region",
    "promo_price",
    "promo_from",
    "promo_to",
    "stock",
    "sale_status",
    "warranty_months",
    "screen",
    "chip",
    "ram",
    "camera_rear",
    "battery",
    "fast_charging",
    "os",
    "image",
}


def normalise_header(raw: str) -> str:
    """Lower-case, strip accents, collapse whitespace, return canonical name.

    Vietnamese ``đ`` does not decompose via ``unicodedata.combining``,
    so we map it to ``d`` by hand. ``Đ`` lowercases to ``đ`` first.
    """
    if raw is None:
        return ""
    s = str(raw).strip().lower()
    # Manual Vietnamese đ → d before NFKD so the lookups stay simple.
    s = s.replace("đ", "d")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = " ".join(s.split())
    return ALIASES.get(s, s)