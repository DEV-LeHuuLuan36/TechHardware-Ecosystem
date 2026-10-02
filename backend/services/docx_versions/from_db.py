"""Read-only DB -> CatalogueData converter used by the exporter.

This module never writes - it only loads from the live DB collections
to feed the exporter. Higher-level session code (next turn) will own
the persistence side; this module is just a thin adapter so we can
export the current DB state into a DOCX without going through the
reader's parser.

Loading rules (mục 7):
- products come from ``products``; variants carry promo fields sourced
  from the active ``price_lists`` entry for the same ``variant_sku``.
- knowledge text comes from the APPROVED ``document_versions`` rows;
  each row is classified via the legacy keyword heuristic (see
  ``exporter.classify_legacy_doc``) into guide / policy / other.
- discount tiers come from the embedded ``tiers`` array of the
  currently APPROVED ``discount_policies`` row (the standalone
  ``discount_tiers`` collection is no longer the source of truth).
- combos come from the optional ``combo_rules`` collection.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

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


def _utcnow() -> datetime:
    return datetime.utcnow()


async def _load_active_price_lists() -> Dict[str, Dict[str, Any]]:
    """Return ``{variant_sku: latest_active_price_list_doc}``."""
    from core.database import get_database
    db = get_database()
    now = _utcnow()
    cursor = db["price_lists"].find({
        "status": "Approved",
        "effective_from": {"$lte": now},
        "$or": [
            {"effective_to": None},
            {"effective_to": {"$gt": now}},
        ],
    }).sort("created_at", -1)
    out: Dict[str, Dict[str, Any]] = {}
    async for pl in cursor:
        sku = str(pl.get("variant_sku") or pl.get("product_id") or "")
        if not sku or sku in out:
            continue
        out[sku] = pl
    return out


async def _load_active_discount_policies() -> List[Dict[str, Any]]:
    """Return every APPROVED discount policy within its effective window."""
    from core.database import get_database
    db = get_database()
    now = _utcnow()
    cursor = db["discount_policies"].find({
        "status": "Approved",
        "effective_from": {"$lte": now},
        "$or": [
            {"effective_to": None},
            {"effective_to": {"$gt": now}},
        ],
    }).sort("created_at", -1)
    return [doc async for doc in cursor]


class CatalogueFromDB:
    """Build a :class:`CatalogueData` snapshot from the live DB.

    Read-only; uses repositories.products / repositories.documents /
    repositories.policies to stay consistent with the rest of the codebase.
    """

    async def load(self) -> CatalogueData:
        """Return a fresh snapshot of the data the catalogue uses today."""
        data = CatalogueData()
        data.products = await self._load_products()
        data.guides, data.policies, data.others = await self._load_knowledge()
        data.discount_tiers = await self._load_discount_tiers()
        # Surface the discount policy itself as a virtual PolicyRow so
        # the round-trip exporter can echo the policy header line. The
        # reader's plain-policies filter (``not p.is_discount``) still
        # keeps this row out of the section that lists "Chính sách: ...".
        discount_row = await self._load_discount_policy_row()
        if discount_row is not None:
            data.policies.append(discount_row)
        data.combos = await self._load_combos()
        return data

    # ------------------------------------------------------------------
    # Products -> ProductRow + VariantRow[]
    # ------------------------------------------------------------------
    async def _load_products(self) -> list[ProductRow]:
        from repositories.products import product_repo
        items, _ = await product_repo.search_and_filter(limit=10_000, descending=False)
        price_lists = await _load_active_price_lists()
        products: list[ProductRow] = []
        for item in items:
            code = item.get("sku") or item.get("model_family") or ""
            variants: list[VariantRow] = []
            for v in (item.get("variants") or []):
                if not isinstance(v, dict):
                    continue
                v_sku = v.get("variant_sku") or ""
                promo_price: Optional[float] = None
                promo_from: Any = None
                promo_to: Any = None
                if v_sku and v_sku in price_lists:
                    pl = price_lists[v_sku]
                    raw_price = pl.get("promo_price")
                    if raw_price is None:
                        raw_price = pl.get("list_price")
                    try:
                        promo_price = float(raw_price) if raw_price is not None else None
                    except (TypeError, ValueError):
                        promo_price = None
                    promo_from = pl.get("promo_from") or pl.get("effective_from")
                    promo_to = pl.get("promo_to") or pl.get("effective_to")
                variants.append(VariantRow(
                    sku=v_sku,
                    product_name=item.get("name") or "",
                    brand=item.get("brand") or "",
                    category=item.get("category_id") or "",
                    list_price=float(v.get("price") or 0),
                    product_code=code,
                    series=item.get("model_family") or None,
                    storage=v.get("storage") or None,
                    color=v.get("color") or None,
                    region=v.get("region") or None,
                    promo_price=promo_price,
                    promo_from=promo_from,
                    promo_to=promo_to,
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
    # Knowledge: approved document_versions -> guides / policies / others
    # ------------------------------------------------------------------
    async def _load_knowledge(self):
        from core.database import get_database
        from repositories.documents import document_version_repo

        db = get_database()
        guides: list[GuideRow] = []
        policies: list[PolicyRow] = []
        others: list[OtherDocRow] = []

        from .exporter import classify_legacy_doc

        now = _utcnow()
        # Filter by current session when one exists (mục 6). When no
        # session is current we fall back to the legacy "every Approved
        # version" path so the export keeps working on installations
        # that haven't approved a session yet.
        from core.database import get_database as _get_db
        _db = _get_db()
        session_query: Dict[str, Any] = {"status": "Current"}
        session_doc = await _db["docx_sessions"].find_one(session_query)
        session_filter: Dict[str, Any] = {}
        if session_doc is not None:
            session_filter["docx_session_id"] = str(session_doc["_id"])

        async for v in document_version_repo.collection.find(
            {"status": "Approved", **session_filter}
        ):
            eff_from = v.get("effective_from")
            eff_to = v.get("effective_to")
            if eff_from is not None and eff_from > now:
                continue
            if eff_to is not None and eff_to <= now:
                continue
            doc_id = v.get("document_id")
            if not doc_id:
                continue
            try:
                from bson import ObjectId
                parent = await db["documents"].find_one({"_id": ObjectId(doc_id)})
            except Exception:
                parent = None
            title = (parent or {}).get("title") or "Tài liệu"
            content = v.get("content_text") or ""
            cls = classify_legacy_doc(title, content[:500])
            if cls.classification == "guide":
                guides.append(GuideRow(title=title, scope=title, sections={"body": content}))
            elif cls.classification == "policy":
                policies.append(PolicyRow(title=title, scope="Toàn hệ thống", content=content))
            else:
                others.append(OtherDocRow(title=title, content=content))

        return guides, policies, others

    # ------------------------------------------------------------------
    # Discount tiers: embedded inside ``discount_policies.tiers``
    # ------------------------------------------------------------------
    async def _load_discount_tiers(self) -> list[DiscountTier]:
        policies = await _load_active_discount_policies()
        out: list[DiscountTier] = []
        for p in policies:
            for t in (p.get("tiers") or []):
                if not isinstance(t, dict):
                    continue
                try:
                    mn = int(t.get("min_qty") or 0)
                    pct = float(t.get("percent") or 0.0)
                except (TypeError, ValueError):
                    continue
                mx = t.get("max_qty")
                try:
                    mx_int: Optional[int] = int(mx) if mx is not None else None
                except (TypeError, ValueError):
                    mx_int = None
                if mn <= 0:
                    continue
                out.append(DiscountTier(min_qty=mn, max_qty=mx_int, percent=pct))
        out.sort(key=lambda x: x.min_qty)
        return out

    # ------------------------------------------------------------------
    # Discount policy scope/title: surfaces a virtual PolicyRow so the
    # exporter can echo the discount-policy header line. Kept separate
    # from ``_load_knowledge`` so the policy-text and the tier-table
    # stay independently addressable.
    # ------------------------------------------------------------------
    async def _load_discount_policy_row(self) -> Optional[PolicyRow]:
        policies = await _load_active_discount_policies()
        if not policies:
            return None
        # Use the first non-empty title; fall back to a stable label.
        first = policies[0]
        title = (first.get("title") or "").strip() or "Chiết khấu theo số lượng"
        return PolicyRow(
            title=title,
            scope="Toàn hệ thống",
            is_discount=True,
        )

    # ------------------------------------------------------------------
    # Combos
    # ------------------------------------------------------------------
    async def _load_combos(self) -> list[ComboRow]:
        from core.database import get_database
        db = get_database()
        combos: list[ComboRow] = []
        names = await db.list_collection_names()
        if "combo_rules" not in names:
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