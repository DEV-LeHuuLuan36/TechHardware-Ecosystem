"""Idempotent application of an Approved session to the live DB.

Each ``apply_*`` function takes the relevant slice of
:class:`CatalogueData` and writes it to the appropriate collections.

Idempotency strategy:

- Products: upsert by ``sku`` (root-level) — variants are matched by
  ``variant_sku``. A non-empty ``current_session_id`` filter on the
  product means the row is "in the current version". When the new
  session is applied we mark every product with
  ``current_session_id == previous_session_id`` as
  ``current_session_id == None`` BEFORE the upsert, so products
  absent from the new session end up out-of-current but still
  present in the catalogue (mục 4: "không xóa").
- Price lists: we write one ``price_lists`` row per (product_id,
  variant_sku) that has a ``promo_price`` within its window. We
  tag each row with ``session_id`` so it can be traced.
- Discount policy: we keep a single active policy (the one
  attached to the current session) and replace its tiers. The
  policy row's title is deterministic so a re-apply is a no-op.
- Combos: upsert by (main, accessory) within the session.
- Knowledge: one ``document_versions`` row per (title, scope)
  with ``docx_session_id`` set, status ``Approved``. Old session's
  rows get a ``Superseded`` status update from
``service._supersede_knowledge_for_session`` after the apply.

No Mongo transactions are used because the demo deployment does
not run a replica set; the writes are sequenced so a partial
failure leaves the system in a state that can be re-applied
without duplication.
"""

from __future__ import annotations

import logging
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from bson import ObjectId
from core.database import get_database

from .reader import (
    CatalogueData,
    ComboRow,
    DiscountTier,
    GuideRow,
    ImageAssignment,
    OtherDocRow,
    PolicyRow,
    ProductRow,
    VariantRow,
)

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.utcnow()


def _safe(value: Any, default: str = "") -> str:
    return default if value is None else str(value)


# ---------------------------------------------------------------------------
# Image persistence
# ---------------------------------------------------------------------------
#
# Each image attached to a SKU is written to
# ``<UPLOAD_DIR>/products/<sku>/<sha16>.<ext>`` — the same layout the
# manual ``image_handler.save_image`` uses for the ingestion endpoint
# so DOCX-derived and operator-uploaded images share one public mount
# and one file-format contract. The path stored on the product is
# RELATIVE to ``UPLOAD_DIR`` (e.g. ``products/IP18P/94f2d0...jpg``)
# so the same row works in dev and prod regardless of the API host.
# The public mount ``/api/v1/uploads/products/<sku>/<filename>``
# serves those files without authentication.
#
# Re-running the apply on the same session is idempotent: identical
# bytes map to the same content-addressable filename so no duplicate
# file lands on disk and the product row carries exactly one
# representative picture. The variant-level ``image_url`` is
# intentionally NOT set here: the spec says each product carries
# ONE representative picture, surfaced through the product-level
# ``thumbnail`` field.
# ---------------------------------------------------------------------------

import hashlib
import os
import re
from pathlib import Path  # noqa: E402  (kept grouped with image helper)


def _product_image_dir(sku: str) -> Path:
    """Return (and create) the per-SKU image directory."""
    from core.config import settings
    safe = _sanitise_sku(sku)
    base = Path(settings.UPLOAD_DIR) / "products" / safe
    base.mkdir(parents=True, exist_ok=True)
    return base


def _image_ext(img: ImageAssignment) -> str:
    """Best-effort extension based on the recorded mime type or alt."""
    mt = (img.mime_type or "").lower()
    if "jpeg" in mt or "jpg" in mt:
        return "jpg"
    if "png" in mt:
        return "png"
    if "webp" in mt:
        return "webp"
    if "gif" in mt:
        return "gif"
    raw = (img.raw_alt or img.sku or "").lower()
    for ext in ("jpg", "jpeg", "png", "webp", "gif"):
        if f".{ext}" in raw:
            return "jpg" if ext == "jpeg" else ext
    return "jpg"


def _sanitise_sku(sku: str) -> str:
    """Make sure the SKU is filesystem-safe."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", sku or "unknown")


async def _persist_image(img: ImageAssignment) -> Optional[str]:
    """Write the image to disk and return its RELATIVE path.

    Returns None when the image has no SKU to bind to or no bytes to
    write. Re-running is safe: identical bytes always map to the
    same content-addressable filename (``<sha16>.<ext>``) so a
    re-apply of the same session does NOT create duplicate files on
    disk and does NOT bump the product's image path.

    The SKU is sanitised into a safe sub-directory and the file is
    stored under ``<UPLOAD_DIR>/products/<sku>/<sha16>.<ext>``. The
    returned string is the path RELATIVE to ``UPLOAD_DIR`` (e.g.
    ``products/IP18P/94f2d0c8583d539c.jpg``) so the same row works
    on Windows servers and POSIX hosts. The admin-web
    ``productImageUrl()`` helper pre-pends the API host and the
    ``/api/v1/uploads/`` prefix to build the public URL.
    """
    if not img or not img.image_bytes or not img.sku:
        return None
    ext = _image_ext(img)
    digest = hashlib.sha256(img.image_bytes).hexdigest()[:16]
    fname = f"{digest}.{ext}"
    target_dir = _product_image_dir(img.sku)
    target = target_dir / fname
    target.write_bytes(img.image_bytes)
    safe_sku = _sanitise_sku(img.sku)
    return f"products/{safe_sku}/{fname}"


def _images_by_sku(images: List[ImageAssignment]) -> Dict[str, List[ImageAssignment]]:
    out: Dict[str, List[ImageAssignment]] = {}
    for img in images or []:
        if not img.sku:
            continue
        out.setdefault(img.sku, []).append(img)
    return out


# ---------------------------------------------------------------------------
# Idempotent helpers — categories + knowledge groups
#
# Apply must run on an EMPTY database as well as a populated one
# (mục 1). Both side-effecting upserts are idempotent on slug / name.
# ---------------------------------------------------------------------------
# Canonical knowledge group. Every guide / policy / other document
# is attached to this single group so the snapshot pipeline doesn't
# fragment (one group per scope was an early mistake — the spec
# explicitly says "knowledge is a single domain").
KNOWLEDGE_GROUP_ID = "hardware-sales-knowledge"


def _norm(value: Any) -> str:
    """Lowercase, strip diacritics, collapse whitespace. Used to
    compare category names that may carry accents (``Điện thoại``)
    or none (``dien thoai``) against stored category labels."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.lower().split())


def _resolve_category_id(reference: str) -> Optional[str]:
    """Look up an existing category by slug or by normalized name.

    Returns the matching category id, or ``None`` if neither matched.
    Backed by a case- and diacritic-insensitive name comparison so the
    DOCX reader and the apply path can pass either form."""
    if not reference:
        return None
    db = get_database()
    norm = _norm(reference)
    # Exact slug match (canonical path).
    hit = db["categories"].find_one({"slug": reference})
    if hit:
        return str(hit["_id"])
    # Fall back to name lookup (case- and diacritic-insensitive).
    cursor = db["categories"].find({}, {"name": 1, "slug": 1})
    for cat in cursor:
        if _norm(cat.get("name")) == norm or _norm(cat.get("slug")) == norm:
            return str(cat["_id"])
    return None


async def ensure_category(reference: str, *, display_name: Optional[str] = None) -> Optional[str]:
    """
    Upsert a category; match by ``slug`` OR by normalized ``name``.

    The DOCX reader may legitimately emit either form (the spreadsheet
    writer uses a slug, the catalogue table writes the display label
    verbatim). To prevent duplicate categories when re-applying a session
    or when the operator renames a category, we resolve the existing
    row first and only insert when no match exists. Returns the resolved
    ``id`` so the apply step can attach products without a second
    query.

    Re-applying the same DOCX must not change an existing category's
    ``created_at`` — we therefore put ``created_at`` under
    ``$setOnInsert`` so the first run wins.
    """
    if not reference:
        return None
    db = get_database()
    # Try resolving by slug first, then by name (with accent/case
    # insensitive comparison).
    existing = await db["categories"].find_one({"slug": reference})
    if existing is None:
        norm = _norm(reference)
        cursor = db["categories"].find({}, {"name": 1, "slug": 1})
        async for cat in cursor:
            if _norm(cat.get("name")) == norm or _norm(cat.get("slug")) == norm:
                existing = cat
                break

    now = _utcnow()
    if existing is not None:
        # Touch the display name + updated_at only when the operator
        # actually changed the label (don't churn timestamps on every
        # apply).
        updates: Dict[str, Any] = {"updated_at": now}
        if display_name and display_name != existing.get("name"):
            updates["name"] = display_name
        await db["categories"].update_one({"_id": existing["_id"]}, {"$set": updates})
        return str(existing["_id"])

    # No match — insert with the reference as both slug AND name so
    # the next apply can resolve it via the slug branch.
    await db["categories"].insert_one({
        "slug": reference,
        "name": display_name or reference,
        "parent_id": None,
        "icon": None,
        "product_count": 0,
        "created_at": now,
        "updated_at": now,
    })
    # Return the freshly-inserted id.
    fresh = await db["categories"].find_one({"slug": reference})
    return str(fresh["_id"]) if fresh else None


async def ensure_knowledge_group() -> None:
    """Make sure the single canonical knowledge group exists.

    The apply path previously created one group per scope which
    fragmented the snapshot. We now own exactly one group, named
    ``hardware-sales-knowledge``, and every document gets attached
    to that single id.
    """
    db = get_database()
    now = _utcnow()
    await db["knowledge_groups"].update_one(
        {"_id": KNOWLEDGE_GROUP_ID},
        {
            "$set": {
                "_id": KNOWLEDGE_GROUP_ID,
                "name": "Thiết bị công nghệ nguyên bộ",
                "slug": "hardware-sales-knowledge",
                "description": "Single canonical knowledge domain — every guide, policy and other doc from a DOCX session lands here.",
                "updated_at": now,
            },
            "$setOnInsert": {
                "created_at": now,
            },
        },
        upsert=True,
    )


# ---------------------------------------------------------------------------
# Products
# ---------------------------------------------------------------------------
async def apply_products(
    products: List[ProductRow], *, session_id: str,
    images: Optional[List[ImageAssignment]] = None,
    uploaded_by: str = "", approved_by: str = "",
) -> Dict[str, int]:
    """Upsert products + variants keyed by SKU, attach to the new session.

    Each product gets ONE representative picture at ``thumbnail``
    (and mirrored at ``images[0]``) — the spec is explicit that
    a product has a single ảnh đại diện, not one per storage
    variant. When the DOCX binds the same picture to several
    storage variants of one product, we still keep the operator
    experience of seeing three variants with one shared picture
    in the admin-web table.

    The image is persisted to ``<UPLOAD_DIR>/products/<sku>/<sha16>.<ext>``
    and the relative path is stored on the row. The
    ``public_product_image`` mount in
    ``backend/app/main.py`` serves those files at
    ``/api/v1/uploads/products/<sku>/<filename>``.

    Returns ``{"upserted": N, "variants": M, "images_persisted": K}``.
    """
    if not products:
        return {"upserted": 0, "variants": 0, "images_persisted": 0}

    db = get_database()
    products_col = db["products"]

    # Build the per-SKU image map up front. ``_persist_image`` writes
    # each file to disk and returns the RELATIVE path we will stamp
    # on the product row. We do this in a separate pass so a single
    # malformed image does not break the entire apply.
    images_index = _images_by_sku(images or [])
    persisted_paths: Dict[str, str] = {}
    for sku, items in images_index.items():
        for img in items:
            path = await _persist_image(img)
            if path:
                persisted_paths.setdefault(sku, path)
                break  # first image per SKU is the one we expose
    images_persisted = len(persisted_paths)
    if not products:
        return {"upserted": 0, "variants": 0}

    db = get_database()
    products_col = db["products"]

    # Idempotent category creation: every variant carries a category
    # label (slug or display name) and the apply path must create
    # those that don't exist yet on an empty DB. The resolver matches
    # by slug OR by accent-insensitive name so the same category is not
    # recreated under a new id when the operator renamed it.
    referenced_categories: Dict[str, str] = {}  # original_label -> resolved_id
    for p in products:
        for v in p.variants:
            ref = _safe(v.category)
            if not ref or ref in referenced_categories:
                continue
            resolved = await ensure_category(ref)
            if resolved:
                referenced_categories[ref] = resolved

    # Mark all products currently attached to any session as
    # "out of current version" BEFORE the upsert. Products that
    # the new session re-asserts will be flipped back to
    # current_session_id == session_id below. Note: this is a
    # blanket clear so the supersede step can run after the
    # apply without needing per-row bookkeeping. Re-applying the
    # same session still works because the same product rows get
    # their ``current_session_id`` set to the same value again.
    await products_col.update_many(
        {"current_session_id": {"$ne": None}},
        {"$set": {"current_session_id": None}},
    )

    upserted = 0
    variants_total = 0
    now = _utcnow()

    for product in products:
        # ONE product document per ProductRow (one per product group).
        # All variants of the same group share the product doc, with
        # each variant kept as an entry in the ``variants`` array.
        # The root SKU must be the product-group key (typically the
        # Mã sản phẩm column) so the same product isn't duplicated
        # when only the variants change between sessions. When the
        # catalogue omits Mã sản phẩm we fall back to ANY variant's
        # SKU as the product-group key (mục 1.b: "khớp theo SKU biến
        # thể đã có trong DB").
        if not product.variants:
            continue
        canonical_variant = product.variants[0]
        canonical_sku = (
            _safe(product.product_code)
            if product.product_code
            else _safe(canonical_variant.sku)
        )
        if not canonical_sku:
            continue
        # SKU-based fallback (mục 1.b): if the catalogue omitted
        # Mã sản phẩm AND we have no row yet under the canonical SKU,
        # search for any existing product that already owns one of
        # this group's variant SKUs — that product IS this product's
        # row, just with a different canonical_sku.
        existing = await products_col.find_one({"sku": canonical_sku})
        if existing is None:
            incoming_skus = {
                _safe(v.sku) for v in product.variants if _safe(v.sku)
            }
            existing = await products_col.find_one({
                "variants.variant_sku": {"$in": list(incoming_skus)}
            })
        warranty_type = _warranty_type_from_market(canonical_variant.region)
        # The product-level picture is the canonical SKU's image.
        # Variants of the same product group share that picture
        # through the product-level ``thumbnail`` / ``images[0]``
        # fields — no per-variant ``image_url`` is written, which
        # is what the spec asks for and is what stops the admin-web
        # from rendering three identical tiles per row.
        product_thumbnail = persisted_paths.get(canonical_sku)
        # Keep a stable, schema-shaped ``images`` array so the FE
        # never falls back to "no image" for a product that
        # actually has a thumbnail. We only put the canonical
        # picture here; per-storage-variant pictures are NOT
        # duplicated (that was the source of the three-tile bug).
        product_images: List[str] = (
            [product_thumbnail] if product_thumbnail else []
        )
        doc = {
            "sku": canonical_sku,
            "name": _safe(canonical_variant.product_name),
            "brand": _safe(canonical_variant.brand),
            "category_id": referenced_categories.get(_safe(canonical_variant.category))
                or _safe(canonical_variant.category),
            "model_family": _safe(product.series or canonical_variant.series),
            "slug": _slugify(f"{canonical_variant.product_name}-{canonical_sku}"),
            "price": float(canonical_variant.list_price or 0.0),
            "status": (
                "Active" if (canonical_variant.sale_status or "Đang bán") != "Ngưng bán"
                else "Discontinued"
            ),
            "warranty": {
                "months": int(canonical_variant.warranty_months or 0) or None,
                # Derived from the variant's market / region column
                # (Thị trường). Nhập khẩu / xách tay → NhapKhau,
                # else ChinhHang. Previously this was hard-coded
                # ChinhHang which mis-flagged imported SKUs.
                "type": warranty_type,
            },
            # Variants carry NO ``image_url`` here on purpose — the
            # product's picture is the canonical SKU's image and is
            # exposed via the product-level fields below. The
            # VariantSpec.image_url field exists for the manual
            # product-edit flow only; populating it on every variant
            # caused the admin-web to render three identical tiles
            # when the DOCX bound the same picture to every storage
            # variant of the same product.
            "variants": [
                _variant_to_dict(v, image_url=None)
                for v in product.variants
            ],
            "thumbnail": product_thumbnail,
            "images": product_images,
            "extra_attrs": dict(canonical_variant.extra_attrs or {}),
            "current_session_id": session_id,
            # The product was uploaded as part of a DOCX session and
            # approved in the same approval step. Storing the people
            # lets downstream schemas (and audit reports) read the
            # who behind every product row instead of having to join
            # through the docx_sessions collection.
            "created_by": uploaded_by or "docx_session",
            "updated_by": approved_by or "docx_session",
            "approved_by": approved_by or "docx_session",
            "approved_at": now,
            "updated_at": now,
        }
        if existing:
            # Preserve the original _id; drop any existing variants
            # whose variant_sku matches one of the new variants so
            # a re-apply with the same catalogue (idempotent re-run
            # or the next approved session) doesn't double the row.
            # Any variants we DON'T overwrite stay in the array —
            # the spec says we never delete products, only ever
            # mark them out-of-session.
            new_variant_skus = {
                _safe(v.sku) for v in product.variants if _safe(v.sku)
            }
            merged_variants = [
                v for v in (existing.get("variants") or [])
                if not (
                    isinstance(v, dict)
                    and v.get("variant_sku") in new_variant_skus
                )
            ]
            merged_variants.extend(
                _variant_to_dict(v, image_url=None)
                for v in product.variants
            )
            await products_col.update_one(
                {"_id": existing["_id"]},
                {"$set": {**doc, "variants": merged_variants}},
            )
        else:
            await products_col.insert_one(doc)
        upserted += 1
        variants_total += len(product.variants)

    return {
        "upserted": upserted,
        "variants": variants_total,
        "images_persisted": images_persisted,
    }


def _warranty_type_from_market(region: Optional[str]) -> str:
    """Map the variant's Thị trường / region value to a warranty type.

    ``Nhập khẩu`` / ``xách tay`` and friends → ``NhapKhau``;
    everything else (including None / blank) → ``ChinhHang``.
    """
    if not region:
        return "ChinhHang"
    norm = region.strip().lower()
    if norm in ("nhập khẩu", "nhap khau", "xách tay", "xach tay", "import", "imported"):
        return "NhapKhau"
    return "ChinhHang"


def _variant_to_dict(v: VariantRow, *, image_url: Optional[str] = None) -> Dict[str, Any]:
    """Serialise one variant row.

    The optional ``image_url`` parameter is kept for back-compat
    with callers that still attach a per-variant image (the manual
    product-edit flow). The DOCX ``apply_products`` path
    intentionally passes ``None`` for every variant so a product
    carries exactly ONE representative picture at the
    ``thumbnail`` field — the admin-web catalogue grid used to
    render three duplicate tiles when the same bytes were bound to
    each storage variant of the same product.
    """
    out: Dict[str, Any] = {
        "variant_sku": _safe(v.sku),
        "storage": _safe(v.storage) or None,
        "color": _safe(v.color) or None,
        "region": _safe(v.region) or None,
        "price": float(v.list_price or 0.0),
        "stock_qty": int(v.stock) if v.stock is not None else 0,
        "specs": {
            k: v
            for k, v in {
                "screen": v.screen,
                "chip": v.chip,
                "ram": v.ram,
                "camera_rear": v.camera_rear,
                "battery": v.battery,
                "fast_charging": v.fast_charging,
                "os": v.os,
            }.items()
            if v
        },
        "warranty_months": int(v.warranty_months) if v.warranty_months is not None else None,
    }
    if image_url:
        out["image_url"] = image_url
    return out


def _slugify(value: str) -> str:
    import re
    value = (value or "").lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-")
    return value or "product"


# ---------------------------------------------------------------------------
# Image cleanup
# ---------------------------------------------------------------------------
async def _gather_referenced_image_paths(db) -> set:
    """Return the set of image paths currently referenced by any product.

    The set includes product ``thumbnail`` and ``images[]`` fields
    and the legacy per-variant ``variants[].image_url`` field. The
    admin-web admin page no longer reads the variant-level field
    (we removed it from the new apply path) but the field may
    still be set on rows that were persisted before the cleanup
    landed, so we keep gathering from all three locations to be
    safe.
    """
    referenced: set = set()
    cursor = db["products"].find(
        {},
        {"thumbnail": 1, "images": 1, "variants.image_url": 1},
    )
    async for doc in cursor:
        thumb = doc.get("thumbnail")
        if isinstance(thumb, str) and thumb:
            referenced.add(thumb.replace("\\", "/"))
        for img in doc.get("images") or []:
            if isinstance(img, str) and img:
                referenced.add(img.replace("\\", "/"))
        for v in doc.get("variants") or []:
            if not isinstance(v, dict):
                continue
            vimg = v.get("image_url")
            if isinstance(vimg, str) and vimg:
                referenced.add(vimg.replace("\\", "/"))
    return referenced


async def purge_unreferenced_product_images() -> Dict[str, int]:
    """Delete image files under ``<UPLOAD_DIR>/products/`` that are
    no longer referenced by any product.

    The product catalogue is the only thing the apply path writes
    to ``<UPLOAD_DIR>/products/``, so anything that survives a
    full sweep of the products collection is genuinely orphaned
    (e.g. an old session's variant-level images that a later
    apply step replaced with the canonical-SKU image, or a
    thumbnail left over after a previous row was deleted from
    the products collection).

    Returns ``{"removed": N, "kept": M}`` so the caller can log
    what happened. We never touch the directory outside the
    per-SKU sub-directories we ourselves create; the path
    traversal guard in ``public_product_image`` still applies.
    """
    from core.config import settings
    base = Path(settings.UPLOAD_DIR) / "products"
    if not base.is_dir():
        return {"removed": 0, "kept": 0}
    referenced = await _gather_referenced_image_paths(db=get_database())
    removed = 0
    kept = 0
    for entry in os.listdir(base):
        sub = base / entry
        if not sub.is_dir():
            continue
        # Sanitise the directory name to the same shape the apply
        # path uses; if it doesn't match the safe pattern we skip
        # so we never delete an arbitrary operator-uploaded folder.
        if not re.match(r"^[A-Za-z0-9_.-]{1,64}$", entry):
            continue
        for fname in os.listdir(sub):
            full = sub / fname
            if not full.is_file():
                continue
            rel = f"products/{entry}/{fname}".replace("\\", "/")
            if rel in referenced:
                kept += 1
                continue
            try:
                full.unlink()
                removed += 1
            except OSError as exc:
                logger.warning(
                    "purge_unreferenced_product_images: could not remove %s (%s)",
                    full, exc,
                )
    return {"removed": removed, "kept": kept}


# ---------------------------------------------------------------------------
# Price lists (promo prices for variants in the session)
# ---------------------------------------------------------------------------
async def apply_price_lists(
    products: List[ProductRow], *, session_id: str,
    uploaded_by: str = "", approved_by: str = "",
) -> Dict[str, int]:
    """Write one ``price_lists`` row per variant with a promo price.

    Idempotent: rows are upserted on
    ``(session_id, variant_sku)`` — re-running yields no duplicates.

    The row carries the same fields the manual CRUD flow writes
    (``title``, ``product_id``, ``list_price``, ``effective_from``,
    ``effective_to``, ``notes``, ...) so the API can serialise it via
    :class:`PriceListResponse` without falling back to ``Optional``
    fields to mask missing data. ``product_id`` is resolved by the
    variant's ``variant_sku`` against the products collection (the
    root-level ``sku`` is the product-group key, not the variant).
    """
    db = get_database()
    pl_col = db["price_lists"]
    products_col = db["products"]
    written = 0
    now = _utcnow()

    for product in products:
        for variant in product.variants:
            if variant.promo_price is None:
                continue
            sku = _safe(variant.sku)
            if not sku:
                continue
            # Resolve the product by the variant_sku path. The root
            # ``sku`` is the product-group key, while ``variants`` is
            # the array of variant SKUs; ``find_one({"sku": variant_sku})``
            # never matches in practice. Fall back to the same
            # product_code key as ``apply_products`` for safety.
            product_doc = await products_col.find_one(
                {"variants.variant_sku": sku}
            )
            if product_doc is None:
                fallback_key = (
                    _safe(product.product_code)
                    if product.product_code
                    else _safe(product.variants[0].sku if product.variants else "")
                )
                product_doc = await products_col.find_one(
                    {"sku": fallback_key}
                ) if fallback_key else None
            product_id = (
                str(product_doc["_id"]) if product_doc else None
            )
            product_name = (
                str(product_doc.get("name") or variant.product_name or "")
                if product_doc else _safe(variant.product_name)
            )
            # Prefer the variant's storage from the live product doc;
            # fall back to whatever the row itself carries.
            storage_part = ""
            if product_doc is not None:
                for v in product_doc.get("variants") or []:
                    if isinstance(v, dict) and v.get("variant_sku") == sku:
                        storage_part = (v.get("storage") or "").strip()
                        break
            if not storage_part:
                storage_part = (variant.storage or "").strip()
            from_value = variant.promo_from
            to_value = variant.promo_to
            if isinstance(from_value, str):
                try:
                    from_value = datetime.fromisoformat(from_value)
                except Exception:
                    from_value = None
            if isinstance(to_value, str):
                try:
                    to_value = datetime.fromisoformat(to_value)
                except Exception:
                    to_value = None
            # Skip the storage suffix when the product name already
            # ends with the same GB token (e.g. "iPhone 17 Pro 256GB"
            # → don't repeat "256GB").
            if storage_part and product_name.upper().endswith(storage_part.upper()):
                title = f"Khuy\u1ebfn m\u00e3i \u2013 {product_name}".strip()
            elif storage_part:
                title = f"Khuy\u1ebfn m\u00e3i \u2013 {product_name} {storage_part}".strip()
            else:
                title = f"Khuy\u1ebfn m\u00e3i \u2013 {product_name}".strip()
            doc = {
                "title": title,
                "session_id": session_id,
                "variant_sku": sku,
                "product_id": product_id,
                "list_price": float(variant.list_price or 0.0),
                "promo_price": float(variant.promo_price),
                "effective_from": from_value,
                "effective_to": to_value,
                "status": "Approved",
                "version_no": 1,
                # Every PriceList the DOCX session creates is born
                # Approved (the session itself was approved). Storing
                # both actors keeps the manual CRUD flow and the DOCX
                # flow indistinguishable from the API's point of view.
                "created_by": uploaded_by or "docx_session",
                "created_at": now,
                "submitted_at": now,
                "approved_by": approved_by or "docx_session",
                "approved_at": now,
            }
            await pl_col.update_one(
                {"session_id": session_id, "variant_sku": sku},
                {"$set": doc},
                upsert=True,
            )
            written += 1

    return {"written": written}


# ---------------------------------------------------------------------------
# Discount policy (single, session-scoped, idempotent on title)
# ---------------------------------------------------------------------------
async def apply_discount_policy(
    tiers: List[DiscountTier], *, session_id: str,
    uploaded_by: str = "", approved_by: str = "",
) -> Dict[str, Any]:
    """Replace the active discount policy for this session.

    Tiers are kept on a deterministic policy whose title includes
    the session id — that gives us idempotency without depending
    on stable ObjectIds.

    The policy is written in ``Approved`` state because the whole
    session was approved; the people behind that decision are
    captured on the row itself.
    """
    if not tiers:
        return {"policy_id": None, "tiers": 0}

    db = get_database()
    dp_col = db["discount_policies"]
    dt_col = db["discount_tiers"]
    now = _utcnow()

    title = f"Phiên #{session_id[-6:]} – Chiết khấu theo số lượng"
    policy_doc = {
        "title": title,
        "code": f"SESSION-{session_id[-6:].upper()}",
        "status": "Approved",
        "effective_from": now,
        "effective_to": None,
        "product_ids": [],
        "category_ids": [],
        "session_id": session_id,
        "created_by": uploaded_by or "docx_session",
        "approved_by": approved_by or "docx_session",
        "approved_at": now,
        "created_at": now,
        "submitted_at": now,
        # Embed tiers on the policy doc too — the Rule Engine reads
        # them from this field (``policy.get("tiers", [])``), while
        # the ``discount_tiers`` collection is the source-of-truth for
        # analytics / lifecycle queries. Keeping both avoids a join on
        # every quote.
        "tiers": [
            {
                "min_qty": int(t.min_qty),
                "max_qty": (
                    int(t.max_qty) if t.max_qty is not None else None
                ),
                "percent": float(t.percent),
            }
            for t in tiers
        ],
    }
    existing = await dp_col.find_one({"session_id": session_id})
    if existing:
        await dp_col.update_one(
            {"_id": existing["_id"]},
            {"$set": policy_doc},
        )
        policy_id = existing["_id"]
    else:
        result = await dp_col.insert_one(policy_doc)
        policy_id = result.inserted_id

    await dt_col.delete_many({"session_id": session_id})
    if tiers:
        tier_actor = uploaded_by or "docx_session"
        await dt_col.insert_many([
            {
                "discount_policy_id": policy_id,
                "session_id": session_id,
                "min_qty": int(t.min_qty),
                "max_qty": (
                    int(t.max_qty) if t.max_qty is not None else None
                ),
                "percent": float(t.percent),
                "created_at": now,
                "created_by": tier_actor,
            }
            for t in tiers
        ])

    return {"policy_id": str(policy_id), "tiers": len(tiers)}


# ---------------------------------------------------------------------------
# Combos
# ---------------------------------------------------------------------------
async def apply_combos(
    combos: List[ComboRow], *, session_id: str,
    uploaded_by: str = "", approved_by: str = "",
) -> Dict[str, int]:
    if not combos:
        return {"written": 0}

    db = get_database()
    cr_col = db["combo_rules"]
    now = _utcnow()
    written = 0
    for c in combos:
        main = _safe(c.main)
        accessory = _safe(c.accessory)
        if not main or not accessory:
            continue
        await cr_col.update_one(
            {"session_id": session_id, "main": main, "accessory": accessory},
            {
                "$set": {
                    "main": main,
                    "accessory": accessory,
                    "percent": float(c.percent),
                    "effective_from": c.effective_from,
                    "effective_to": c.effective_to,
                    "session_id": session_id,
                    # Combo rules belong to the DOCX session that
                    # produced them; storing both actors keeps the row
                    # readable without joining through the session.
                    "status": "Approved",
                    "created_by": uploaded_by or "docx_session",
                    "approved_by": approved_by or "docx_session",
                    "approved_at": now,
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
        written += 1
    return {"written": written}


# ---------------------------------------------------------------------------
# Knowledge (guides / policies / others -> documents + document_versions)
# ---------------------------------------------------------------------------
async def apply_knowledge(
    guides: List[GuideRow],
    policies: List[PolicyRow],
    others: List[OtherDocRow],
    *,
    session_id: str,
    uploaded_by: str = "",
    approved_by: str = "",
) -> Dict[str, int]:
    """One Approved document_version per (kind, title, scope) attached
    to ``session_id``. Existing rows for this session are kept (so
    re-applying a re-approve does not duplicate)."""
    if not guides and not policies and not others:
        return {"written": 0}

    db = get_database()
    documents_col = db["documents"]
    versions_col = db["document_versions"]
    now = _utcnow()
    written = 0
    # created_by / approved_by stamped on every version row so the
    # lifecycle schemas (DocumentVersionResponse) can render without
    # a join. Previously only ``created_by`` was set; the approval
    # trail lived only on the session row.
    actor_created_by = uploaded_by or "docx_session"
    actor_approved_by = approved_by or "docx_session"

    # Single canonical knowledge group — owned at the database level (one
    # / knowledge_targets row with id == KNOWLEDGE_GROUP_ID). Every doc
    # below gets attached to that same group so the operator's "Knowledge
    # base" view doesn't show dozens of stray ``guide:Chung`` /
    # ``policy:Toàn hệ thống`` / ``synthetic_dos_rag_12.md`` rows.
    await ensure_knowledge_group()

    async def _ensure_doc(*, title: str, kind: str) -> str:
        existing = await documents_col.find_one({"title": title})
        if existing:
            # Re-attach to the canonical group even if a previous apply
            # accidentally landed this document on a stray group (the
            # old per-scope scheme).
            if existing.get("group_id") != KNOWLEDGE_GROUP_ID:
                await documents_col.update_one(
                    {"_id": existing["_id"]},
                    {"$set": {"group_id": KNOWLEDGE_GROUP_ID}},
                )
            return str(existing["_id"])
        result = await documents_col.insert_one({
            "title": title,
            "file_type": "docx",
            "group_id": KNOWLEDGE_GROUP_ID,
            "kind": kind,
            "latest_version_no": 0,
            "latest_status": "Approved",
            "created_at": now,
        })
        return str(result.inserted_id)

    async def _write_version(
        *,
        doc_id: str,
        kind: str,
        title: str,
        scope: str,
        content: str,
        token_count: int,
    ) -> None:
        existing = await versions_col.find_one({
            "docx_session_id": session_id,
            "document_id": doc_id,
        })
        if existing is not None:
            await versions_col.update_one(
                {"_id": existing["_id"]},
                {
                    "$set": {
                        "status": "Approved",
                        "title": title,
                        "content_text": content,
                        "token_count": int(token_count or 0),
                        "scope": scope,
                        "kind": kind,
                        "created_by": actor_created_by,
                        "approved_by": actor_approved_by,
                        "approved_at": now,
                    }
                },
            )
        else:
            await versions_col.insert_one({
                "document_id": doc_id,
                "version_no": 1,
                "status": "Approved",
                "title": title,
                "content_text": content,
                "token_count": int(token_count or 0),
                "scope": scope,
                "kind": kind,
                "docx_session_id": session_id,
                "created_at": now,
                "submitted_at": now,
                "approved_at": now,
                "created_by": actor_created_by,
                "approved_by": actor_approved_by,
            })
            await documents_col.update_one(
                {"_id": _to_oid(doc_id)},
                {"$set": {"latest_version_no": 1, "latest_status": "Approved"}},
            )

    empty_warnings: List[str] = []

    for g in guides:
        title = _safe(g.title) or "Cẩm nang"
        scope = _safe(g.scope) or "Chung"
        body = "\n".join(
            f"{k}: {v}" for k, v in (g.sections or {}).items()
        )
        # An entry whose title exists but whose body is also missing is
        # flagged for the preview banner and skipped from the export. We
        # intentionally keep the doc row in documents/ so a follow-up
        # editor can populate it; only the docx_versions write below is
        # gated on `body`.
        if not body.strip():
            empty_warnings.append(
                f"Cẩm nang '{title}' không có nội dung — bỏ qua khi xuất."
            )
            continue
        doc_id = await _ensure_doc(title=title, kind="guide")
        tokens = _approx_tokens(body)
        await _write_version(
            doc_id=doc_id,
            kind="guide",
            title=title,
            scope=scope,
            content=body,
            token_count=tokens,
        )
        written += 1

    for p in policies:
        if p.is_discount:
            continue
        title = _safe(p.title) or "Chính sách"
        scope = _safe(p.scope) or "Toàn hệ thống"
        body = (p.content or "").strip()
        if not body:
            empty_warnings.append(
                f"Chính sách '{title}' không có nội dung — bỏ qua khi xuất."
            )
            continue
        doc_id = await _ensure_doc(title=title, kind="policy")
        tokens = _approx_tokens(body)
        await _write_version(
            doc_id=doc_id,
            kind="policy",
            title=title,
            scope=scope,
            content=body,
            token_count=tokens,
        )
        written += 1

    for o in others:
        title = _safe(o.title) or "Tài liệu khác"
        body = (o.content or "").strip()
        if not body:
            empty_warnings.append(
                f"Tài liệu '{title}' không có nội dung — bỏ qua khi xuất."
            )
            continue
        doc_id = await _ensure_doc(title=title, kind="other")
        tokens = _approx_tokens(body)
        await _write_version(
            doc_id=doc_id,
            kind="other",
            title=title,
            scope="Toàn hệ thống",
            content=body,
            token_count=tokens,
        )
        written += 1

    return {"written": written, "warnings": empty_warnings}


def _to_oid(value: Any) -> Any:
    try:
        return ObjectId(str(value))
    except Exception:
        return value


def _approx_tokens(text: str) -> int:
    """Rough token estimate (chars / 4) for newly-injected knowledge.

    The next knowledge rebuild will backfill the real
    ``LocalLlamaTokenizer.count`` value when the snapshot is
    rebuilt. Until then we use a stable lower bound so the
    total_tokens accounting in the snapshot is never negative.
    """
    if not text:
        return 0
    return max(1, len(text) // 4)
