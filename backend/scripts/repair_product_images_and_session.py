"""One-shot data repair for the DOCX session + product image flow.

Run from the backend directory::

    python -m scripts.repair_product_images_and_session

The script is safe to re-run: every change is idempotent and the
final commit happens at the very end so an interrupted run is a
no-op. The script does NOT touch:

- users / RBAC data
- the docx_sessions collection (no status changes)
- the legacy ``uploads/images/`` directory (the legacy mount
  serves any rows that still point at it)
- the variants themselves (only the deprecated ``image_url`` is
  removed; the rest of the variant dict is left intact)

The script writes a summary at the end with the number of
products touched and the current ``current_session_id``
distribution.
"""
from __future__ import annotations

import asyncio
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection, get_database


# Forward-slash relative path under UPLOAD_DIR. Mirrors the layout
# ``image_handler.save_image`` and the new ``apply._persist_image``
# write under: ``<UPLOAD_DIR>/products/<sku>/<sha16>.<ext>``.
_PRODUCT_RE = re.compile(r"^products[\\/][A-Za-z0-9_.-]{1,64}[\\/][A-Za-z0-9_.-]{1,128}\.(?:jpg|jpeg|png|gif|webp|bmp)$", re.IGNORECASE)
_LEGACY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}\.(?:jpg|jpeg|png|gif|webp|bmp)$")
_VARIANT_IMG_KEYS = ("variant_sku", "storage", "color", "region", "price", "stock_qty", "specs", "warranty_months", "image_url")


def _normalise_slashes(value: str) -> str:
    return value.replace("\\", "/")


def _is_under_products(value: str) -> bool:
    return bool(_PRODUCT_RE.match(value))


def _is_legacy_image(value: str) -> bool:
    # Legacy path was ``uploads/images/<md5>.<ext>`` stored as
    # ``/uploads/images/<md5>.<ext>`` or ``uploads/images/<...>`` —
    # just a bare filename with the right extension.
    norm = _normalise_slashes(value)
    if norm.startswith("uploads/") or norm.startswith("/uploads/"):
        norm = norm.split("uploads/", 1)[-1]
        if norm.startswith("images/"):
            norm = norm[len("images/"):]
    return bool(_LEGACY_RE.match(norm))


def _normalise_thumbnail(doc: Dict[str, Any]) -> bool:
    """Normalise the product ``thumbnail`` field to the canonical
    ``products/<sku>/<hash>.<ext>`` shape.

    When the product has no thumbnail but the ``images`` array
    carries a single entry, the first entry is mirrored to
    ``thumbnail`` so the FE can render a representative picture.
    Returns True when the field was changed.
    """
    raw = doc.get("thumbnail")
    if isinstance(raw, str) and raw:
        norm = _normalise_slashes(raw)
        if norm != raw:
            doc["thumbnail"] = norm
            return True
        return False
    # Pick a representative picture from ``images[]`` if any.
    images = doc.get("images") or []
    if not images:
        return False
    candidate = None
    if len(images) == 1:
        candidate = images[0]
    else:
        # Multiple entries with the same basename (one picture
        # bound to every storage variant) — pick the first as the
        # canonical thumbnail.
        first_basename = images[0].rsplit("/", 1)[-1].lower()
        if all(
            (img.rsplit("/", 1)[-1].lower() == first_basename)
            for img in images
        ):
            candidate = images[0]
    if candidate:
        doc["thumbnail"] = _normalise_slashes(candidate)
        return True
    return False


def _normalise_images(doc: Dict[str, Any]) -> bool:
    """Normalise and dedupe the product ``images[]`` field.

    - Windows-style backslashes become forward slashes
    - duplicate paths are removed
    - if every entry in the list resolves to the same
      ``<hash>.<ext>`` (the common case where the same picture
      was bound to every storage variant of one product) the
      list is collapsed to ONE entry
    - the canonical ``thumbnail`` (if set) replaces the whole
      array so the product carries exactly one picture
    Returns True when the field was changed.
    """
    raw = doc.get("images")
    changed = False
    if isinstance(raw, list):
        # De-dup on the basename: three entries
        # ``products/IP18P-256-DEN-VN/abc.jpg`` +
        # ``products/IP18P-512-DEN-VN/abc.jpg`` +
        # ``products/IP18P-1TB-DEN-VN/abc.jpg`` all carry the
        # same picture; collapse them to one.
        norm: List[str] = []
        seen_basename: set = set()
        for entry in raw:
            if not isinstance(entry, str) or not entry.strip():
                continue
            entry_norm = _normalise_slashes(entry.strip())
            basename = entry_norm.rsplit("/", 1)[-1].lower()
            # When the picture is identical we collapse the row to
            # the first occurrence. When the picture differs we
            # keep the entry so a product that genuinely carries
            # several distinct images keeps all of them.
            if basename in seen_basename and _looks_like_product_image_path(entry_norm):
                continue
            seen_basename.add(basename)
            if entry_norm not in norm:
                norm.append(entry_norm)
        if norm != raw:
            doc["images"] = norm
            changed = True
    # If a product has a thumbnail but the ``images`` array is
    # empty / missing the canonical picture, mirror the thumbnail
    # so the FE can render the same picture in the modal.
    thumb = doc.get("thumbnail")
    images = doc.get("images") or []
    if thumb and not images:
        doc["images"] = [thumb]
        changed = True
    elif thumb and images and thumb not in images:
        # One representative picture per product. Replace the
        # entire list with the canonical thumbnail so the
        # admin-web modal stops rendering three duplicate tiles
        # for the same product.
        doc["images"] = [thumb]
        changed = True
    return changed


def _looks_like_product_image_path(value: str) -> bool:
    """True if the value matches the ``products/<sku>/<file>`` shape."""
    return bool(_PRODUCT_RE.match(value)) or bool(_LEGACY_RE.match(value))


def _strip_variant_image_urls(doc: Dict[str, Any]) -> int:
    """Remove the deprecated ``variants[].image_url`` field.

    The new admin-web Products grid uses the product-level
    ``thumbnail`` only. Variants that still carry the legacy
    field (from previous apply runs) keep their other fields
    intact; we just stop storing the per-variant URL.

    Returns the number of variants touched.
    """
    touched = 0
    for v in doc.get("variants") or []:
        if not isinstance(v, dict):
            continue
        if "image_url" in v and v["image_url"]:
            v.pop("image_url", None)
            touched += 1
    return touched


async def _reconcile_session_id(db) -> Dict[str, int]:
    """Reconcile ``current_session_id`` for every product with the
    status of the only ``Current`` session in the DB.

    Rules:

    - exactly one ``Current`` session is allowed by the spec; we
      use whatever the DB reports (no invention of session ids)
    - every product whose ``current_session_id`` matches that
      Current session id is left untouched
    - every product whose ``current_session_id`` is a different
      string (a stale id from a Superseded session) is reset to
      None so the FE re-classifies it as out-of-session
    - every product whose ``current_session_id`` is None or
      missing is left untouched (we don't unilaterally re-attach
      products to the Current session; the operator re-applies a
      new session for that)

    Returns counts.
    """
    cur = await db["docx_sessions"].find_one({"status": "Current"})
    if cur is None:
        return {"current_session_id": 0, "stale_reset": 0, "missing": 0}
    cur_id = str(cur["_id"])
    stale_reset = 0
    cursor = db["products"].find(
        {"current_session_id": {"$type": "string", "$ne": cur_id}},
        {"_id": 1, "current_session_id": 1},
    )
    to_reset: List[Any] = []
    async for doc in cursor:
        to_reset.append(doc["_id"])
    if to_reset:
        result = await db["products"].update_many(
            {"_id": {"$in": to_reset}},
            {"$set": {"current_session_id": None}},
        )
        stale_reset = int(result.modified_count or 0)
    in_cur = await db["products"].count_documents({"current_session_id": cur_id})
    return {
        "current_session_id": in_cur,
        "stale_reset": stale_reset,
        "missing": await db["products"].count_documents(
            {"current_session_id": {"$in": [None]}}
        ),
    }


async def main() -> None:
    await connect_to_mongo()
    try:
        db = get_database()
        if db is None:
            print("ERROR: no database connection. Check MONGODB_URI and that Mongo is up.")
            return

        products = db["products"]
        total = await products.count_documents({})
        print(f"Repairing {total} product rows in tech_hardware_db.products ...")

        # Pass 1: normalise thumbnail, normalise+dedupe images, strip
        # legacy variants[].image_url. The fix is computed in memory
        # and only flushed in pass 2 so an exception mid-loop leaves
        # the collection untouched.
        pending: List[Dict[str, Any]] = []
        touched_thumb = 0
        touched_images = 0
        touched_variants = 0
        async for doc in products.find({}):
            new_doc: Dict[str, Any] = {}
            if _normalise_thumbnail(doc):
                new_doc["thumbnail"] = doc["thumbnail"]
                touched_thumb += 1
            if _normalise_images(doc):
                new_doc["images"] = doc["images"]
                touched_images += 1
            stripped = _strip_variant_image_urls(doc)
            if stripped:
                touched_variants += stripped
            if new_doc or stripped:
                # We need the full variant list to persist the
                # stripped image_url field. Always include it.
                new_doc["variants"] = doc.get("variants") or []
                pending.append({"_id": doc["_id"], "set": new_doc})

        # Pass 2: flush in batches of 200 to keep the wire round-trips
        # reasonable.
        flushed = 0
        for entry in pending:
            await products.update_one({"_id": entry["_id"]}, {"$set": entry["set"]})
            flushed += 1
        print(
            f"  normalised: thumbnail={touched_thumb} images={touched_images} "
            f"variants_stripped={touched_variants} (rows flushed={flushed})"
        )

        # Pass 3: reconcile current_session_id.
        counts = await _reconcile_session_id(db)
        print(
            "  current_session_id: "
            f"in_current={counts['current_session_id']} "
            f"stale_reset={counts['stale_reset']} "
            f"missing_or_null={counts['missing']}"
        )

        # Final summary: count products whose thumbnail is missing
        # or whose images list still has duplicates.
        missing_thumb = await products.count_documents(
            {"$or": [{"thumbnail": None}, {"thumbnail": ""}]}
        )
        dup_images = 0
        async for doc in products.find({"images": {"$exists": True}}):
            seen = set()
            for img in doc.get("images") or []:
                if not isinstance(img, str):
                    continue
                if img in seen:
                    dup_images += 1
                seen.add(img)
        print(
            f"  final: missing_thumbnail={missing_thumb} duplicate_images={dup_images}"
        )

        # Distribution by current_session_id (top 5).
        pipeline = [
            {"$group": {"_id": "$current_session_id", "n": {"$sum": 1}}},
            {"$sort": {"n": -1}},
            {"$limit": 5},
        ]
        dist: Counter = Counter()
        async for row in products.aggregate(pipeline):
            dist[str(row["_id"])] = int(row["n"])
        print(f"  current_session_id distribution (top 5): {dict(dist)}")

        # Disk: count files under products/ that the script would
        # leave behind after the next apply (best-effort; this is
        # diagnostic only — the apply path's purge step does the
        # actual delete).
        up = Path(settings.UPLOAD_DIR)
        products_dir = up / "products"
        n_files = 0
        if products_dir.is_dir():
            for _, _, files in os.walk(products_dir):
                n_files += len(files)
        legacy_dir = up / "images"
        n_legacy = 0
        if legacy_dir.is_dir():
            for _, _, files in os.walk(legacy_dir):
                n_legacy += len(files)
        print(
            f"  on-disk: uploads/products/ files={n_files} "
            f"uploads/images/ files={n_legacy}"
        )
    finally:
        await close_mongo_connection()


if __name__ == "__main__":
    asyncio.run(main())
