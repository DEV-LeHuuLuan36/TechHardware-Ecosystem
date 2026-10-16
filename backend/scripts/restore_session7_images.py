"""Restore product images from the Approved session #7 DOCX.

Run once:
    cd backend
    venv/Scripts/python.exe scripts/restore_session7_images.py

What it does:
1. Reads the DOCX source for the Current session (#7).
2. Walks the image blobs (r:embed relationships).
3. Assigns each blob to its SKU using the catalogue table Anhr column.
4. Persists each image to UPLOAD_DIR/products/<sku>/<sha16>.<ext>.
5. Updates products whose thumbnail still points to a missing file.

What it does NOT do:
- Touch prices, stock, specs, session status, or other data.
- Write duplicate files (content-addressable; idempotent re-run is safe).
- Delete any existing valid files.
- Modify the pending session #8.

Băng chứng trước khi chay:
- 52 unique image paths in DB; 0 files on disk (all missing).
- DOCX source exists: 1791719663224_TechStore_phien_du_lieu_10-2026.docx
- Session #7 has 58 images declared.
"""
import asyncio
import hashlib
import os
import re
import sys
from datetime import datetime
from typing import Dict, List

# Add backend to path.
_backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _backend_dir)

from core.config import settings
from core.database import connect_to_mongo, get_database
from services.docx_versions.reader import ReaderDocCatalogue


def _image_ext(mime_type: str) -> str:
    mt = (mime_type or "").lower()
    if "jpeg" in mt or "jpg" in mt:
        return "jpg"
    if "png" in mt:
        return "png"
    if "webp" in mt:
        return "webp"
    if "gif" in mt:
        return "gif"
    return "jpg"


async def main():
    await connect_to_mongo()
    db = get_database()

    # 1. Find the Current session.
    session_doc = await db["docx_sessions"].find_one({"status": "Current"})
    if not session_doc:
        print("ERROR: No Current session found.")
        return

    session_id = str(session_doc["_id"])
    file_path = session_doc.get("file_path") or ""

    # 2. Resolve DOCX path.
    # file_path stored as "uploads\\docx_sessions\\1791719663224_TechStore_phien_du_lieu_10-2026.docx"
    # (backslash on Windows). Strip "uploads/" prefix and resolve.
    if file_path:
        # Normalise backslashes to forward slashes, strip "uploads/" prefix.
        normalized = file_path.replace("\\", "/")
        PREFIX = "uploads/"
        if normalized.startswith(PREFIX):
            rel = normalized[len(PREFIX):]
        else:
            rel = normalized
        # Resolve from backend root / UPLOAD_DIR.
        backend_root = os.path.dirname(_backend_dir)  # goes up one level from backend dir... wait
        # Actually _backend_dir IS the backend directory. UPLOAD_DIR is inside it.
        # So resolve: <backend_dir>/<UPLOAD_DIR>/<rel>
        file_path = os.path.normpath(os.path.join(_backend_dir, settings.UPLOAD_DIR, rel))
    else:
        print("ERROR: No file_path on Current session.")
        return

    if not os.path.isfile(file_path):
        print(f"ERROR: DOCX file not found: {file_path}")
        return

    print(f"Current session #{session_doc.get('session_no')}: {session_doc.get('session_name')}")
    print(f"DOCX source: {file_path}")

    # 3. Parse DOCX to get catalogue + images.
    reader = ReaderDocCatalogue()
    result = reader.read(file_path)
    print(f"Parsed: {len(result.data.products)} product groups, {len(result.data.images)} images in DOCX")

    if result.errors:
        print(f"Parse errors: {len(result.errors)}")
        for e in result.errors[:5]:
            print(f"  ERROR {e.section}:{e.row} {e.column}: {e.message}")

    # 4. Build SKU -> (image_bytes, mime_type) map from image assignments.
    sku_image_map: Dict[str, tuple] = {}
    for img in result.data.images or []:
        if not img.sku or not img.image_bytes:
            continue
        if img.sku not in sku_image_map:
            sku_image_map[img.sku] = (img.image_bytes, img.mime_type)

    print(f"SKU->image assignments: {len(sku_image_map)}")

    # 5. Collect broken thumbnails from DB.
    product_cursor = db["products"].find(
        {"thumbnail": {"$ne": None, "$ne": ""}},
        {"_id": 1, "sku": 1, "thumbnail": 1, "name": 1},
    )
    broken: List[Dict] = []
    async for doc in product_cursor:
        thumb = (doc.get("thumbnail") or "").strip()
        if not thumb:
            continue
        full = os.path.normpath(os.path.join(_backend_dir, settings.UPLOAD_DIR, thumb.replace("\\", "/")))
        if not os.path.isfile(full):
            broken.append({"_id": doc["_id"], "sku": doc.get("sku"), "name": doc.get("name"), "thumbnail": thumb})

    print(f"Products with broken thumbnails in DB: {len(broken)}")
    for b in broken[:5]:
        print(f"  {b['sku']}: {b['thumbnail']}")

    # 6. Restore images.
    upload_dir = os.path.normpath(os.path.join(_backend_dir, settings.UPLOAD_DIR))
    os.makedirs(os.path.join(upload_dir, "products"), exist_ok=True)

    written = 0
    skipped = 0
    db_updates = 0

    for sku, (img_bytes, mime) in sku_image_map.items():
        ext = _image_ext(mime)
        digest = hashlib.sha256(img_bytes).hexdigest()[:16]
        fname = f"{digest}.{ext}"
        safe_sku = re.sub(r"[^A-Za-z0-9_.-]", "_", sku or "unknown")
        target_dir = os.path.join(upload_dir, "products", safe_sku)
        target = os.path.join(target_dir, fname)
        os.makedirs(target_dir, exist_ok=True)

        expected_rel = f"products/{safe_sku}/{fname}"

        if os.path.exists(target):
            skipped += 1
        else:
            with open(target, "wb") as f:
                f.write(img_bytes)
            written += 1

        # If any broken product has this thumbnail path, fix the DB.
        for b in broken:
            if b.get("thumbnail") == expected_rel:
                await db["products"].update_one(
                    {"_id": b["_id"]},
                    {"$set": {"thumbnail": expected_rel, "updated_at": datetime.utcnow()}},
                )
                db_updates += 1
                print(f"  Fixed: {b['sku']} -> {expected_rel}")

    print()
    print(f"Summary:")
    print(f"  Images written to disk: {written}")
    print(f"  Already existed (idempotent skip): {skipped}")
    print(f"  DB thumbnail paths fixed: {db_updates}")
    print(f"  Remaining broken thumbnails: {len(broken) - db_updates}")

    # 7. Verify: re-check that all product thumbnails now exist on disk.
    still_broken = 0
    check_cursor = db["products"].find(
        {"thumbnail": {"$ne": None, "$ne": ""}},
        {"_id": 1, "sku": 1, "thumbnail": 1},
    )
    async for doc in check_cursor:
        thumb = (doc.get("thumbnail") or "").strip()
        if not thumb:
            continue
        full = os.path.normpath(os.path.join(_backend_dir, settings.UPLOAD_DIR, thumb.replace("\\", "/")))
        if not os.path.isfile(full):
            still_broken += 1
            print(f"  STILL BROKEN: {doc.get('sku')} -> {thumb}")
    print(f"  Verified: {still_broken} still broken after restore")


if __name__ == "__main__":
    asyncio.run(main())
