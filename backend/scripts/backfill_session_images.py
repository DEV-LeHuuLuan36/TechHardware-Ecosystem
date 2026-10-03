"""Backfill session images: re-read the original DOCX, write the
per-SKU images, and stamp the ``image_url`` / ``thumbnail`` fields
on the live product + variant rows.

Default is ``--dry-run`` — prints the plan and the number of
products / variants / images that would be touched, writes
nothing. Pass ``--apply`` to actually write to the database; the
script first takes a MongoDB backup of the ``products`` collection
to ``D:\\DoAn\\backup\\fix_images_<yyyyMMdd_HHmm>\\`` so a misfire
can be reverted in seconds.

The script targets the current DOCX session (``docx_sessions`` row
with ``status == "Current"``) by default. Use ``--session-id`` to
target a different row instead. Run twice in a row: the second
run is a no-op (the same bytes overwrite the same path; the same
URL is written to the same field).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# Make ``backend/`` importable when run as ``python scripts/backfill_session_images.py``
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--dry-run", dest="dry_run", action="store_true", default=True,
        help="Print the plan without writing anything (default).",
    )
    p.add_argument(
        "--apply", dest="dry_run", action="store_false",
        help="Actually write to MongoDB. Backs up the products collection first.",
    )
    p.add_argument(
        "--session-id", default=None,
        help="Override the current session (default = docx_sessions row with status=Current).",
    )
    p.add_argument(
        "--backup-dir", default=r"D:\DoAn\backup",
        help="Parent directory for the backup snapshot.",
    )
    return p.parse_args()


def _backup_products(backup_dir: str) -> Path:
    """Dump the products collection to a timestamped subdirectory."""
    from core.database import get_database
    db = get_database()
    if db is None:
        raise SystemExit("MongoDB is not reachable. Refusing to --apply without a DB.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    target = Path(backup_dir) / f"fix_images_{stamp}"
    target.mkdir(parents=True, exist_ok=True)
    docs: List[Dict[str, Any]] = []
    cursor = db["products"].find({})
    # Async iteration needs an event loop; we run the dump synchronously
    # via ``asyncio.run`` so the script's CLI semantics stay simple.
    async def _drain():
        out: List[Dict[str, Any]] = []
        async for d in cursor:
            out.append(d)
        return out
    docs = asyncio.run(_drain())
    import json
    serialisable = []
    for d in docs:
        d2 = dict(d)
        d2["_id"] = str(d2.get("_id"))
        serialisable.append(d2)
    out_file = target / "products.json"
    out_file.write_text(json.dumps(serialisable, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"  backup: {len(docs)} product(s) → {out_file}")
    return target


def _images_dir() -> Path:
    from core.config import settings
    base = Path(settings.UPLOAD_DIR) / "images"
    base.mkdir(parents=True, exist_ok=True)
    return base


async def _run(args: argparse.Namespace) -> int:
    from core.database import get_database
    db = get_database()
    if db is None:
        raise SystemExit("MongoDB is not reachable. Refusing to run.")

    # 1. Find the session we are backfilling.
    session: Optional[Dict[str, Any]] = None
    if args.session_id:
        session = await db["docx_sessions"].find_one({"_id": args.session_id}) \
            or await db["docx_sessions"].find_one({"id": args.session_id})
    if session is None:
        session = await db["docx_sessions"].find_one({"status": "Current"})
    if session is None:
        print("No Current session and no --session-id supplied. Refusing to run.")
        return 2
    print(f"Session: {session.get('id') or session.get('_id')} (status={session.get('status')!r})")

    # 1a. Re-read the original DOCX from disk so we have the image
    # bytes. The session's data.images dict only carries metadata
    # (sku, mime_type, alt) — the bytes themselves are NOT stored on
    # the session row, so we walk back to the uploaded file.
    file_path = session.get("file_path")
    if not file_path or not Path(file_path).exists():
        print(f"Session has no readable file at {file_path!r}. Refusing to run.")
        return 2
    print(f"Source DOCX: {file_path}")

    from services.docx_versions import ReaderDocCatalogue
    reader = ReaderDocCatalogue()
    try:
        result = reader.read(file_path)
    except Exception as exc:
        print(f"Failed to read DOCX: {exc}")
        return 2
    images = result.data.images or []
    if not images:
        print("DOCX has no images to backfill.")
        return 0
    print(f"Images discovered in DOCX: {len(images)}")

    # 2. Walk the in-memory catalogue and map SKU → first image.
    products = data.get("products") or []
    sku_to_image: Dict[str, str] = {}
    sku_to_variant: Dict[str, List[Dict[str, Any]]] = {}
    for p in products:
        variants = p.get("variants") or []
        for v in variants:
            vs = v.get("sku") or ""
            if vs:
                sku_to_variant.setdefault(vs, []).append({"product": p, "variant": v})

    import hashlib
    import re

    def _sanitise(sku: str) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]", "_", sku or "unknown")

    def _ext(img: Dict[str, Any]) -> str:
        mt = (img.get("mime_type") or "").lower()
        if "jpeg" in mt or "jpg" in mt:
            return "jpg"
        if "png" in mt:
            return "png"
        if "webp" in mt:
            return "webp"
        if "gif" in mt:
            return "gif"
        return "jpg"

    image_dir = _images_dir()
    written: List[Dict[str, str]] = []
    skipped: List[Dict[str, str]] = []
    for img in images:
        sku = img.sku or ""
        raw = img.image_bytes or b""
        if not sku or not raw:
            skipped.append({"sku": sku, "reason": "missing sku or bytes"})
            continue
        ext = _ext(img)
        digest = hashlib.md5(raw).hexdigest()[:8]
        fname = f"{_sanitise(sku)}_{digest}.{ext}"
        target = image_dir / fname
        if not args.dry_run:
            target.write_bytes(raw)
        written.append({
            "sku": sku,
            "url": f"/uploads/images/{fname}",
            "bytes": str(len(raw)),
        })
        sku_to_image.setdefault(sku, f"/uploads/images/{fname}")

    print(f"Images resolved: {len(written)} would be written, {len(skipped)} skipped.")

    # 3. Plan the live-DB updates.
    planned: List[Dict[str, Any]] = []
    for sku, url in sku_to_image.items():
        for hit in sku_to_variant.get(sku, []):
            v = hit["variant"]
            p = hit["product"]
            planned.append({
                "product_sku": (p.get("product_code") or v.get("sku") or "") if isinstance(p, dict) else getattr(p, "product_code", "") or "",
                "variant_sku": sku,
                "image_url": url,
                "thumbnail_for_product": url,
            })
    print(f"Planned variant updates: {len(planned)}")
    if not planned:
        print("No variants matched any image. Stopping.")
        return 0

    # 4. Apply (or just print) the updates.
    if args.dry_run:
        print("Dry-run only. Re-run with --apply to write the changes.")
        for p in planned[:5]:
            print("  example:", p)
        return 0

    backup_target = _backup_products(args.backup_dir)
    print(f"Backup saved to {backup_target}")

    updated_products = 0
    for entry in planned:
        prod_sku = entry["product_sku"]
        if not prod_sku:
            continue
        # Each variant row carries the URL; the product's thumbnail
        # is the first image we found for that product.
        result = await db["products"].update_one(
            {"sku": prod_sku},
            {"$set": {
                "thumbnail": entry["thumbnail_for_product"],
                "variants.$[v].image_url": entry["image_url"],
            }},
            array_filters=[{"v.variant_sku": entry["variant_sku"]}],
        )
        if result.matched_count:
            updated_products += 1
    print(f"Products updated: {updated_products}")
    print("Done. Re-run the script — it should now be a no-op.")
    return 0


def main() -> int:
    args = _parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    print("=" * 60)
    print(f"Mode: {'DRY-RUN' if args.dry_run else 'APPLY (will write DB)'}")
    print("=" * 60)
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
