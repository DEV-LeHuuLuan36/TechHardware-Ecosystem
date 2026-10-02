"""Read-only DB → CatalogueData converter used by the exporter.

This module never writes — it only loads from the live DB collections
to feed the exporter. Higher-level session code (next turn) will own
the persistence side; this module is just a thin adapter so we can
export the current DB state into a DOCX without going through the
reader's parser.
"""

from __future__ import annotations

import logging

from .reader import (
    CatalogueData,
    ComboRow,
    DiscountTier,
    GuideRow,
    OtherDocRow,
    PolicyRow,
    ProductRow,
    VariantRow,
)

logger = logging.getLogger(__name__)


class CatalogueFromDB:
    """Build a :class:`CatalogueData` snapshot from the live DB.

    Read-only; uses repositories.products / repositories.knowledge /
    policies to stay consistent with the rest of the codebase.
    """

    async def load(self) -> CatalogueData:
        """Return a fresh snapshot of the data the catalogue uses today."""
        data = CatalogueData()
        data.products = await self._load_products()
        data.guides, data.policies, data.discount_tiers, data.others = await self._load_knowledge()
        data.combos = await self._load_combos()
        return data

    # ------------------------------------------------------------------
    # Products → ProductRow + VariantRow[]
    # ------------------------------------------------------------------
    async def _load_products(self) -> list[ProductRow]:
        from repositories.products import product_repo
        items, _ = await product_repo.search_and_filter(limit=10_000, descending=False)
        products: list[ProductRow] = []
        for item in items:
            # ``item.code`` falls back to ``sku`` so we always have a key.
            code = item.get("sku") or item.get("model_family") or ""
            variants: list[VariantRow] = []
            for v in (item.get("variants") or []):
                if not isinstance(v, dict):
                    continue
                variants.append(VariantRow(
                    sku=v.get("variant_sku") or "",
                    product_name=item.get("name") or "",
                    brand=item.get("brand") or "",
                    category=item.get("category_id") or "",
                    list_price=float(v.get("price") or 0),
                    product_code=code,
                    series=item.get("model_family") or None,
                    storage=v.get("storage") or None,
                    color=v.get("color") or None,
                    region=v.get("region") or None,
                    promo_price=None,
                    promo_from=None,
                    promo_to=None,
                    stock=int(v.get("stock_qty") or 0),
                    sale_status="Đang bán" if item.get("status") == "Active" else "Ngưng bán",
                    warranty_months=(item.get("warranty") or {}).get("months"),
                    screen=None,
                    chip=None,
                    ram=None,
                    camera_rear=None,
                    battery=None,
                    fast_charging=None,
                    os=None,
                    extra_attrs={},
                ))
            if not variants:
                # Product with no variant — synthesise a placeholder row.
                variants.append(VariantRow(
                    sku=code,
                    product_name=item.get("name") or "",
                    brand=item.get("brand") or "",
                    category=item.get("category_id") or "",
                    list_price=0.0,
                    product_code=code,
                    series=item.get("model_family") or None,
                    stock=None,
                    sale_status="Đang bán" if item.get("status") == "Active" else "Ngưng bán",
                    warranty_months=(item.get("warranty") or {}).get("months"),
                ))
            products.append(ProductRow(
                product_code=code,
                variants=variants,
                series=item.get("model_family") or None,
                category=item.get("category_id") or None,
                brand=item.get("brand") or None,
                warranty_months=(item.get("warranty") or {}).get("months"),
                extra_attrs={},
            ))
        return products

    # ------------------------------------------------------------------
    # Knowledge items → guides / policies / others (legacy heuristic)
    # ------------------------------------------------------------------
    async def _load_knowledge(self):
        from core.database import get_database
        db = get_database()
        # Knowledge items already carry the approved status; the matrix
        # view shows the union of Approved items. Use ``knowledge_items``
        # directly because that's where the answer text lives.
        guides: list[GuideRow] = []
        policies: list[PolicyRow] = []
        discount_tiers: list[DiscountTier] = []
        others: list[OtherDocRow] = []

        # Lazy import to avoid cycles during pytest module discovery.
        from .exporter import classify_legacy_doc

        cursor = db["knowledge_items"].find({"status": "Approved"}).limit(1000)
        async for doc in cursor:
            kind = doc.get("kind")  # may be absent in legacy data
            title = doc.get("document_title") or doc.get("prompt_name") or "Tài liệu"
            answer = doc.get("answer") or ""
            if kind in ("guide", "cẩm nang"):
                guides.append(GuideRow(title=title, scope=title))
            elif kind in ("policy", "chính sách"):
                policies.append(PolicyRow(title=title, scope="Toàn hệ thống", content=answer))
            else:
                cls = classify_legacy_doc(title, answer)
                if cls.classification == "guide":
                    guides.append(GuideRow(title=title, scope=title))
                elif cls.classification == "policy":
                    policies.append(PolicyRow(title=title, scope="Toàn hệ thống", content=answer))
                else:
                    others.append(OtherDocRow(title=title, content=answer))

        # Discount tiers come from the discount policy collection.
        cursor = db["discount_tiers"].find({}).limit(100)
        async for t in cursor:
            discount_tiers.append(DiscountTier(
                min_qty=int(t.get("min_qty") or 0),
                max_qty=t.get("max_qty"),
                percent=float(t.get("percent") or 0),
            ))
        return guides, policies, discount_tiers, others

    # ------------------------------------------------------------------
    # Combos — placeholder until the combo collection lands (mục 3)
    # ------------------------------------------------------------------
    async def _load_combos(self) -> list[ComboRow]:
        from core.database import get_database
        db = get_database()
        combos: list[ComboRow] = []
        if "combo_rules" not in await db.list_collection_names():
            return combos
        cursor = db["combo_rules"].find({}).limit(100)
        async for c in cursor:
            combos.append(ComboRow(
                main=c.get("main") or "",
                accessory=c.get("accessory") or "",
                percent=float(c.get("percent") or 0),
                effective_from=c.get("effective_from"),
                effective_to=c.get("effective_to"),
            ))
        return combos