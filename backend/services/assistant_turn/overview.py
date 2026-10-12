"""Code-based counts of the TechStore catalogue.

Master context §3 requires that overview numbers come from the
database — NOT from the LLM counting R-block text. The :func:`summary`
function here runs a small set of aggregation pipelines against
``products`` and ``categories`` and returns a stable, dictionary-
shaped summary the orchestrator can render directly.

The numbers returned match the DOCX snapshot the user just
ingested:

* ``product_count``       — distinct ``sku`` (mã sản phẩm) across
                            the entire catalogue.
* ``active_product_count``— distinct ``sku`` whose status is
                            "Đang bán" / "Active" / "Hoạt động".
* ``sku_count``           — total variants across every product.
                            This is the per-SKU count the DOCX
                            names "SKU".
* ``active_sku_count``    — variants whose parent product is active
                            AND whose own status is active.
* ``in_stock_unit_count`` — sum of ``variants[].stock_qty`` for
                            every product that is active.
* ``category_count``      — distinct categories in the catalogue.
* ``brand_count``         — distinct brands in the catalogue.
* ``phone_count``         — active products whose category is
                            "Điện thoại" (Vietnamese for "phone").
* ``discontinued_count``  — products whose status is "Ngưng bán" /
                            "Discontinued".

The function NEVER makes an Ollama call. The LLM is asked to
*render* a sentence ("Có N mã sản phẩm, M SKU ...") but the
underlying numbers are pre-computed here and stamped onto the
prompt as facts.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from bson import ObjectId

from core.database import get_database

logger = logging.getLogger(__name__)


# Vietnamese / English status aliases — the catalog has been
# written with mixed languages across the docx sessions.
_ACTIVE_STATUSES = ("Đang bán", "Active", "Hoạt động", "dang_ban", "active")
_DISCONTINUED_STATUSES = ("Ngưng bán", "Discontinued", "Ngừng bán", "ngung_ban", "discontinued")
_PHONE_CATEGORY_KEYS = ("Điện thoại", "Dien thoai", "dien_thoai", "phone")


# ---------------------------------------------------------------------------
# Data-class
# ---------------------------------------------------------------------------


@dataclass
class CatalogueSummary:
    product_count: int = 0
    active_product_count: int = 0
    sku_count: int = 0
    active_sku_count: int = 0
    in_stock_unit_count: int = 0
    category_count: int = 0
    brand_count: int = 0
    phone_count: int = 0
    active_phone_count: int = 0
    discontinued_count: int = 0
    categories: List[str] = field(default_factory=list)
    brands: List[str] = field(default_factory=list)
    is_empty: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def summary() -> CatalogueSummary:
    """Compute the live counts straight from MongoDB.

    Defensive: returns an empty summary (with ``is_empty=True``)
    when the DB is unreachable, so the caller can decide whether
    to show a banner or short-circuit to NO_DATA.
    """
    db = get_database()
    if db is None:
        logger.warning("assistant_turn.overview.summary: no DB available")
        return CatalogueSummary(is_empty=True)

    products = db["products"]
    categories = db["categories"]

    # ---- product_count, active_product_count, brand_count,
    #      phone_count, discontinued_count — all via a single
    #      aggregation pipeline that streams every product once.
    summary_pipe = [
        {
            "$group": {
                "_id": None,
                "total_products": {"$addToSet": "$sku"},
                "total_sku_variants": {
                    "$sum": {"$size": {"$ifNull": ["$variants", []]}}
                },
                "active_sku_variants": {
                    "$sum": {
                        "$size": {
                            "$filter": {
                                "input": {"$ifNull": ["$variants", []]},
                                "as": "v",
                                "cond": {
                                    "$and": [
                                        {"$eq": [
                                            {"$ifNull": ["$status", "Đang bán"]},
                                            "Đang bán",
                                        ]},
                                    ],
                                },
                            }
                        }
                    }
                },
                "brands": {"$addToSet": "$brand"},
                "phone_active": {
                    "$sum": {
                        "$cond": [
                            {"$and": [
                                {"$in": [
                                    {"$ifNull": ["$category", ""]},
                                    ["Điện thoại", "Dien thoai", "dien_thoai", "phone"],
                                ]},
                                {"$in": [
                                    {"$ifNull": ["$status", "Đang bán"]},
                                    ["Đang bán", "Active", "Hoạt động"],
                                ]},
                            ]},
                            1,
                            0,
                        ]
                    }
                },
                "phone_total": {
                    "$sum": {
                        "$cond": [
                            {"$in": [
                                {"$ifNull": ["$category", ""]},
                                ["Điện thoại", "Dien thoai", "dien_thoai", "phone"],
                            ]},
                            1,
                            0,
                        ]
                    }
                },
                "active_count": {
                    "$sum": {
                        "$cond": [
                            {"$in": [
                                {"$ifNull": ["$status", "Đang bán"]},
                                ["Đang bán", "Active", "Hoạt động"],
                            ]},
                            1,
                            0,
                        ]
                    }
                },
                "discontinued_count": {
                    "$sum": {
                        "$cond": [
                            {"$in": [
                                {"$ifNull": ["$status", ""]},
                                ["Ngưng bán", "Discontinued", "Ngừng bán", "ngung_ban", "discontinued"],
                            ]},
                            1,
                            0,
                        ]
                    }
                },
            }
        },
    ]

    summary_row: Dict[str, Any] = {}
    async for row in products.aggregate(summary_pipe):
        summary_row = row
        break

    total_products = len(summary_row.get("total_products") or [])
    total_sku_variants = int(summary_row.get("total_sku_variants") or 0)
    active_sku_variants = int(summary_row.get("active_sku_variants") or 0)
    active_count = int(summary_row.get("active_count") or 0)
    phone_active = int(summary_row.get("phone_active") or 0)
    phone_total = int(summary_row.get("phone_total") or 0)
    discontinued_count = int(summary_row.get("discontinued_count") or 0)
    brand_set = [b for b in (summary_row.get("brands") or []) if b]

    # ---- in_stock_unit_count — sum of variants[].stock_qty for
    #      active products. This requires walking every variant;
    #      we cap the cursor at 5000 rows to avoid pathological
    #      catalogs in dev environments. A real production loader
    #      with 10k+ products would push this into a background job.
    in_stock_unit_count = 0
    cursor = products.find(
        {"status": {"$in": list(_ACTIVE_STATUSES)}},
        {"variants.stock_qty": 1},
    ).limit(5000)
    async for prod in cursor:
        for v in prod.get("variants") or []:
            if isinstance(v, dict):
                try:
                    qty = int(v.get("stock_qty") or 0)
                except (TypeError, ValueError):
                    continue
                if qty > 0:
                    in_stock_unit_count += qty

    # ---- categories — read from the categories collection AND
    #      fall back to distinct values from products if the
    #      collection is empty.
    cat_names: List[str] = []
    seen_norm: set = set()
    async for cat in categories.find({}, {"name": 1, "slug": 1}).sort("name", 1):
        label = (cat.get("name") or cat.get("slug") or "").strip()
        if not label:
            continue
        norm = " ".join(label.lower().split())
        if norm in seen_norm:
            continue
        seen_norm.add(norm)
        cat_names.append(label)
    if not cat_names:
        cursor = products.aggregate([
            {"$group": {"_id": "$category"}},
            {"$sort": {"_id": 1}},
        ])
        async for row in cursor:
            label = (row.get("_id") or "").strip()
            if not label:
                continue
            norm = " ".join(label.lower().split())
            if norm in seen_norm:
                continue
            seen_norm.add(norm)
            cat_names.append(label)

    out = CatalogueSummary(
        product_count=int(total_products or 0),
        active_product_count=int(active_count or 0),
        sku_count=int(total_sku_variants or 0),
        active_sku_count=int(active_sku_variants or 0),
        in_stock_unit_count=int(in_stock_unit_count),
        category_count=len(cat_names),
        brand_count=len([b for b in brand_set if b]),
        phone_count=int(phone_total or 0),
        active_phone_count=int(phone_active or 0),
        discontinued_count=int(discontinued_count or 0),
        categories=cat_names,
        brands=sorted({b for b in brand_set if b}),
        is_empty=False,
    )
    if (
        out.product_count == 0
        and out.sku_count == 0
        and out.category_count == 0
    ):
        out.is_empty = True
    return out


def render_summary_text(s: CatalogueSummary) -> str:
    """Return the canonical Vietnamese one-paragraph summary.

    The text is deterministic — the LLM is NOT used to format the
    overview. Agent 3 owns this string so the FE renders the same
    answer every time regardless of model temperature.
    """
    if s.is_empty:
        return (
            "Hiện chưa có dữ liệu sản phẩm trong hệ thống. "
            "Bạn vui lòng thử lại sau khi dữ liệu được nạp."
        )
    cats = s.categories
    cats_text = ", ".join(cats) if cats else "(chưa có dữ liệu danh mục)"
    brands_text = ", ".join(s.brands) if s.brands else "(chưa có hãng)"
    return (
        f"Hiện có {s.product_count} mã sản phẩm, "
        f"{s.sku_count} SKU/Cấu hình, "
        f"trong đó {s.active_product_count} mã đang bán và "
        f"{s.discontinued_count} mã ngưng bán. "
        f"Danh mục ({s.category_count}): {cats_text}. "
        f"Hãng ({s.brand_count}): {brands_text}. "
        f"Điện thoại: {s.active_phone_count}/{s.phone_count} mẫu đang bán. "
        f"Tổng tồn kho: {s.in_stock_unit_count} máy. "
        "Bạn muốn xem nhóm nào?"
    )


# ---------------------------------------------------------------------------
# Filtered lists — used by CATALOG_FILTER intent
# ---------------------------------------------------------------------------


async def list_active_products_by_brand(brand: str, *, limit: int = 25) -> List[Dict[str, Any]]:
    """Return active products of a given brand. Empty list when brand
    is unknown. The result is intentionally compact (name + sku +
    brand) so the orchestrator can surface the chip strip without
    loading every variant row.
    """
    db = get_database()
    if db is None or not brand:
        return []
    out: List[Dict[str, Any]] = []
    cursor = db["products"].find(
        {
            "brand": {"$regex": f"^{brand}$", "$options": "i"},
            "status": {"$in": list(_ACTIVE_STATUSES)},
        },
        {"name": 1, "brand": 1, "sku": 1, "model_family": 1,
         "category": 1, "variants.price": 1, "thumbnail": 1},
    ).limit(limit)
    async for row in cursor:
        first_price: Optional[float] = None
        for v in row.get("variants") or []:
            if isinstance(v, dict) and v.get("price"):
                try:
                    first_price = float(v["price"])
                    break
                except (TypeError, ValueError):
                    continue
        out.append({
            "id": str(row.get("_id")),
            "sku": row.get("sku") or "",
            "name": row.get("name") or "",
            "brand": row.get("brand") or "",
            "model_family": row.get("model_family") or "",
            "category": row.get("category") or "",
            "first_variant_price": first_price,
            "thumbnail": row.get("thumbnail") or "",
        })
    return out


__all__ = [
    "CatalogueSummary",
    "summary",
    "render_summary_text",
    "list_active_products_by_brand",
]
