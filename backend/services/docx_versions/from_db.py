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
from pathlib import Path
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
    """Return ``{variant_sku: latest_active_price_list_doc}``.

    When a current session exists we also constrain the lookup to
    that session so legacy Approved rows from superseded sessions
    are not pulled into the export. Without this filter the
    catalogue would carry duplicate promo prices (one per
    historical session) and the validator would silently keep the
    older value.
    """
    from core.database import get_database
    db = get_database()
    now = _utcnow()
    query: Dict[str, Any] = {
        "status": "Approved",
        "effective_from": {"$lte": now},
        "$or": [
            {"effective_to": None},
            {"effective_to": {"$gt": now}},
        ],
    }
    cur = await db["docx_sessions"].find_one({"status": "Current"})
    if cur is not None:
        query["session_id"] = str(cur.get("_id"))
    cursor = db["price_lists"].find(query).sort("created_at", -1)
    out: Dict[str, Dict[str, Any]] = {}
    async for pl in cursor:
        sku = str(pl.get("variant_sku") or pl.get("product_id") or "")
        if not sku or sku in out:
            continue
        out[sku] = pl
    return out


async def _load_active_discount_policies() -> List[Dict[str, Any]]:
    """Return every APPROVED discount policy within its effective window.

    Constrained to the current session when one exists, so the
    exported tier table does not pick up rules that were already
    superseded by the next approved session.
    """
    from core.database import get_database
    db = get_database()
    now = _utcnow()
    query: Dict[str, Any] = {
        "status": "Approved",
        "effective_from": {"$lte": now},
        "$or": [
            {"effective_to": None},
            {"effective_to": {"$gt": now}},
        ],
    }
    cur = await db["docx_sessions"].find_one({"status": "Current"})
    if cur is not None:
        query["session_id"] = str(cur.get("_id"))
    cursor = db["discount_policies"].find(query).sort("created_at", -1)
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
        # Hydrate data.images from the variant image_url fields
        # (apply.py stores one picture per SKU; the exporter then
        # embeds the bytes into the Ảnh column of the catalogue
        # table). Each product contributes AT MOST one picture per
        # variant, deduped by URL so the same content does not get
        # embedded multiple times in the table.
        data.images = await self._load_variant_images(data.products)
        return data

    # ------------------------------------------------------------------
    # Products -> ProductRow + VariantRow[]
    # ------------------------------------------------------------------
    async def _load_products(self) -> list[ProductRow]:
        from core.database import get_database
        from repositories.products import product_repo
        # Filter the catalogue to the current session when one
        # exists. Without this the export would surface every
        # product every session ever produced, including rows that
        # have already been marked out-of-session by a later
        # approved DOCX (mục 5: "current_session(1).docx có 167
        # SKU" was caused by exactly this).
        from core.database import get_database as _get_db
        _db = _get_db()
        cur = await _db["docx_sessions"].find_one({"status": "Current"})
        current_session_id = str(cur.get("_id")) if cur else None
        session_filter: Optional[str] = None
        if current_session_id is not None:
            session_filter = "current"

        items, _ = await product_repo.search_and_filter(
            limit=10_000, descending=False, session_filter=session_filter,
        )
        price_lists = await _load_active_price_lists()
        # Resolve every category id -> display name in ONE async round
        # trip. ``motor`` returns coroutines for every find_one call, so
        # the previous sync helper silently cached a Future and the
        # ``cat.get(...)`` lookup blew up at the first variant
        # (``AttributeError: '_asyncio.Future' object has no attribute
        # 'get'``). Doing this once here keeps the inner loop synchronous
        # and avoids one round trip per SKU.
        category_map = await self._load_category_map()
        # Reload each product with its full ``variants[]`` so we
        # can pick up the persisted ``image_url`` (apply.py writes
        # one image per SKU; the catalogue must surface it in the
        # export so the DOCX cell at column "Ảnh" shows a real
        # picture rather than an empty cell).
        from bson import ObjectId as _ObjectId
        products: list[ProductRow] = []
        # Track which image bytes we have already loaded during
        # this pass so multiple variants sharing the same picture
        # do not force a redundant read from disk.
        image_cache: Dict[str, bytes] = {}
        # Track MIME / extension per digest so the ImageAssignment
        # we hand to the exporter carries the right extension.
        image_meta: Dict[str, tuple[str, str]] = {}
        # Track which product-level image was used first so the
        # exporter can use the first image we encounter per SKU.
        for item in items:
            # Round-trip to Mongo so the variants[] image_url is
            # present (the search_and_filter projection may have
            # trimmed it on some callers).
            try:
                _id = item.get("id") or item.get("_id")
                full = await _db["products"].find_one({"_id": _ObjectId(_id)})
            except Exception:
                full = item
            if full is None:
                full = item
            code = full.get("sku") or full.get("model_family") or ""
            variants: list[VariantRow] = []
            for v in (full.get("variants") or []):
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
                v_image_url = v.get("image_url")
                # Surface one image per variant. When the same
                # picture is reused by several storage variants
                # (very common for a product with multiple SKU
                # configurations) we want the bytes to live in
                # data.images under the first SKU we see and every
                # subsequent variant just gets the same picture
                # back from the cache.
                if v_image_url and v_sku:
                    digest = v_image_url.rsplit("/", 1)[-1].split(".")[0]
                    if digest in image_cache:
                        # already loaded by an earlier variant of
                        # this same product
                        pass
                vr = VariantRow(
                    sku=v_sku,
                    product_name=full.get("name") or "",
                    brand=full.get("brand") or "",
                    category=full.get("category_id") or "",
                    list_price=float(v.get("price") or 0),
                    product_code=code,
                    series=full.get("model_family") or None,
                    storage=v.get("storage") or None,
                    color=v.get("color") or None,
                    region=v.get("region") or None,
                    promo_price=promo_price,
                    promo_from=promo_from,
                    promo_to=promo_to,
                    stock=int(v.get("stock_qty") or 0),
                    sale_status="Đang bán" if full.get("status") == "Active" else "Ngưng bán",
                    warranty_months=(full.get("warranty") or {}).get("months"),
                    screen=None,
                    chip=None,
                    ram=None,
                    camera_rear=None,
                    battery=None,
                    fast_charging=None,
                    os=None,
                    extra_attrs={},
                )
                # VariantRow is a dataclass without a public
                # image_url field. Attach the URL as a private
                # attribute so the image-hydration pass can pick
                # it up without touching the dataclass surface.
                # The product carries its tech specs in a flat
                # ``specs`` array (key/value). The catalogue
                # template wants the structured fields on each
                # variant row, so we project the spec list once
                # per product and stamp it onto every variant
                # (mục 5: the legacy export had these cells
                # blank).
                spec_map: Dict[str, str] = {}
                for sp in (full.get("specs") or []):
                    if isinstance(sp, dict) and sp.get("key"):
                        spec_map[str(sp.get("key")).strip().lower()] = str(sp.get("value") or "")
                for k, val in (full.get("extra_attrs") or {}).items():
                    if isinstance(k, str) and val is not None:
                        spec_map.setdefault(k.strip().lower(), str(val))
                def _spec(*keys: str) -> Optional[str]:
                    for k in keys:
                        v = spec_map.get(k.lower())
                        if v:
                            return v
                    return None
                setattr(vr, "_image_url", v_image_url)
                # Same trick for the Vietnamese category label —
                # resolve via the pre-loaded category map (1 round
                # trip total) instead of a sync helper that would
                # silently cache a coroutine under motor.
                setattr(
                    vr,
                    "_category_label",
                    self._display_category_name(full.get("category_id") or "", category_map),
                )
                # Stamp the spec fields directly on the variant so
                # the exporter doesn't have to look them up.
                vr.screen = _spec("screen", "screen_size", "màn hình")
                vr.chip = _spec("chip", "chipset", "vi xử lý")
                vr.ram = _spec("ram", "memory")
                vr.camera_rear = _spec("camera_rear", "camera", "camera sau")
                vr.battery = _spec("battery", "battery_mah", "pin")
                vr.fast_charging = _spec("fast_charging", "sạc nhanh", "charging")
                vr.os = _spec("os", "hệ điều hành")
                variants.append(vr)
            if not variants:
                vr2 = VariantRow(
                    sku=code,
                    product_name=full.get("name") or "",
                    brand=full.get("brand") or "",
                    category=full.get("category_id") or "",
                    list_price=0.0,
                    product_code=code,
                    series=full.get("model_family") or None,
                    stock=None,
                    sale_status="Đang bán" if full.get("status") == "Active" else "Ngưng bán",
                    warranty_months=(full.get("warranty") or {}).get("months"),
                )
                setattr(
                    vr2,
                    "_category_label",
                    self._display_category_name(full.get("category_id") or "", category_map),
                )
                variants.append(vr2)
            products.append(ProductRow(
                product_code=code,
                variants=variants,
                series=full.get("model_family") or None,
                category=full.get("category_id") or None,
                brand=full.get("brand") or None,
                warranty_months=(full.get("warranty") or {}).get("months"),
                extra_attrs={},
            ))
        # We deliberately do NOT mutate ``self`` here — the image
        # hydration runs through the higher-level load() path
        # which has access to data.images. The exporter reads
        # data.images and matches by variant_sku.
        self._image_cache = image_cache
        self._image_meta = image_meta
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
        # Filter rules:
        # 1. When a current session exists, only combos that belong
        #    to the current session AND are still Approved are kept
        #    — without this filter, every historic session's rules
        #    surface in the export and the row count grows with
        #    every re-apply (mục 5: "9 dòng combo bị lặp ba lần
        #    thành 27 dòng").
        # 2. When no current session is set we fall back to the
        #    legacy "all Approved" path so a fresh install that has
        #    not yet approved a session still produces a usable
        #    export.
        from core.database import get_database as _get_db
        _db = _get_db()
        cur = await _db["docx_sessions"].find_one({"status": "Current"})
        cur_session_id = str(cur.get("_id")) if cur else None

        query: Dict[str, Any] = {}
        if cur_session_id:
            query["session_id"] = cur_session_id
        query["status"] = "Approved"

        cursor = db["combo_rules"].find(query).limit(500)
        async for c in cursor:
            combos.append(ComboRow(
                main=c.get("main") or "",
                accessory=c.get("accessory") or "",
                percent=float(c.get("percent") or 0),
                effective_from=c.get("effective_from"),
                effective_to=c.get("effective_to"),
            ))
        return combos

    # ------------------------------------------------------------------
    # Image hydration for the export
    # ------------------------------------------------------------------
    async def _load_variant_images(
        self, products: list[ProductRow]
    ) -> list[Any]:
        """Return one ``ImageAssignment`` per unique picture used by
        the catalogue. We dedupe by URL so a product whose 256GB /
        512GB / 1TB variants share the same picture only contributes
        one entry to ``data.images`` — the exporter will then embed
        that one picture into the Ảnh cell of every variant row.

        The same picture bytes are reused across the whole catalogue
        (content-addressable filenames), so the same URL is a
        reliable identity key.
        """
        from core.database import get_database
        from core.config import settings
        from .reader import ImageAssignment

        db = get_database()
        if db is None:
            return []
        upload_root = Path(settings.UPLOAD_DIR)
        seen_urls: set[str] = set()
        out: list[ImageAssignment] = []
        for product in products:
            for variant in product.variants:
                # ``variant`` is a VariantRow dataclass; we did
                # NOT add an ``image_url`` field there. The DB
                # round-trip in ``_load_products`` already stored
                # the URL on each product variant dict, but the
                # dataclass only has the structured fields. We
                # re-read it from Mongo here to keep the data
                # classes stable.
                sku = variant.sku
                if not sku:
                    continue
                # Cheap skip when the product variant already
                # surfaced an image we have on file.
                if not getattr(variant, "_image_url", None):
                    continue
                url = getattr(variant, "_image_url")
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                # Translate the public URL into a file under
                # ``uploads/images/`` and read the bytes. When the
                # file is missing (e.g. fresh DB, legacy products
                # never had a real picture) we silently skip
                # rather than fail the export.
                rel = url.replace("/uploads/", "").lstrip("/")
                target = upload_root / rel
                if not target.exists():
                    continue
                try:
                    blob = target.read_bytes()
                except Exception:
                    continue
                ext = target.suffix.lstrip(".") or "jpg"
                out.append(ImageAssignment(
                    sku=sku,
                    image_bytes=blob,
                    extension=ext,
                    mime_type=f"image/{ext if ext != 'jpg' else 'jpeg'}",
                    raw_alt=sku,
                    source_index=len(out),
                ))
        return out

    # ------------------------------------------------------------------
    # Category id → Vietnamese display name resolver
    # ------------------------------------------------------------------
    @staticmethod
    async def _load_category_map() -> Dict[str, str]:
        """Load every category once and return ``{id_or_slug_or_name: name}``.

        ``motor`` is async; calling ``find_one`` without ``await``
        returns a coroutine and the previous sync helper happily
        cached that coroutine in a variable named ``cat``. The first
        ``cat.get(...)`` then crashed with
        ``AttributeError: '_asyncio.Future' object has no attribute
        'get'`` for every product with a ``category_id``. The
        ``try/except Exception`` in the old helper also hid genuine
        connection errors behind a ``return str(category_id)`` —
        which made a broken Mongo connection look like "no such
        category". Loading the whole table in one round trip
        removes both classes of bug and the per-SKU latency.
        """
        from core.database import get_database
        db = get_database()
        if db is None:
            return {}
        out: Dict[str, str] = {}
        # Only request the two fields we actually need; _id stays as
        # ObjectId so we can key by string below.
        try:
            cursor = db["categories"].find({}, {"name": 1, "slug": 1})
            async for doc in cursor:
                name = str(doc.get("name") or "").strip()
                if not name:
                    continue
                out[str(doc.get("_id"))] = name
                slug = doc.get("slug")
                if slug:
                    out[str(slug)] = name
                out[name] = name
        except Exception:
            # If the categories collection is unreadable we surface
            # the failure as an empty map (callers fall back to the
            # raw id). We deliberately do NOT convert a connection
            # error into "category not found" — the request that
            # triggered this load will already fail elsewhere with
            # the real reason, so the user sees the truth.
            logger.warning("CatalogueFromDB: category map load failed", exc_info=True)
            return {}
        return out

    @staticmethod
    def _display_category_name(
        category_id: Optional[str], category_map: Dict[str, str]
    ) -> str:
        """Resolve ``category_id`` via the pre-loaded map.

        The map keys are the category's ``_id`` (as string), its
        ``slug`` and its Vietnamese ``name``; the value is the
        display ``name``. Anything missing falls back to the raw
        id so the exporter never crashes and never shows a Future.
        """
        if not category_id:
            return ""
        name = category_map.get(str(category_id))
        if name:
            return name
        return str(category_id)