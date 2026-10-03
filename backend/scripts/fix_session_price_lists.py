"""Fix price_lists written by DOCX sessions that pre-date the
PriceListResponse schema.

Behaviour:
  - default mode is dry-run (prints what would change, writes nothing);
  - ``--apply`` first writes a JSON backup of every matching row under
    ``D:\\DoAn\\backup\\fix_price_lists_<yyyyMMdd_HHmm>\\``;
  - then iterates over rows that miss ``title`` OR have ``product_id``
    set to ``None`` and fills the gaps;
  - re-running yields zero changes (idempotent).

Usage:
    python fix_session_price_lists.py --apply
    python fix_session_price_lists.py                # dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

# Make ``core.*`` and ``services.*`` importable when running as a script.
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from core.database import connect_to_mongo, get_database, close_mongo_connection  # noqa: E402


BACKUP_ROOT = r"D:\DoAn\backup"


def _now() -> datetime:
    return datetime.utcnow()


def _safe(value: Any, default: str = "") -> str:
    return default if value is None else str(value)


async def _resolve_product(
    db, variant_sku: str, product_code: str, fallback_sku: str
) -> Optional[Dict[str, Any]]:
    """Look up the product doc for a variant.

    Prefer the canonical ``variants.variant_sku`` match; fall back to
    the product-code key so the script still works on sessions that
    omitted the ``Mã sản phẩm`` column.
    """
    doc = await db["products"].find_one({"variants.variant_sku": variant_sku})
    if doc is not None:
        return doc
    key = _safe(product_code) or _safe(fallback_sku)
    if not key:
        return None
    return await db["products"].find_one({"sku": key})


def _build_title(product_doc: Optional[Dict[str, Any]], variant_sku: str, fallback_storage: str = "") -> str:
    name = ""
    storage = (fallback_storage or "").strip()
    if product_doc is not None:
        name = _safe(product_doc.get("name"))
        for v in product_doc.get("variants") or []:
            if isinstance(v, dict) and v.get("variant_sku") == variant_sku:
                storage = (v.get("storage") or storage).strip()
                break
    if not storage:
        import re
        m = re.search(r"-(\d+)(GB|TB)\b", variant_sku, flags=re.IGNORECASE)
        if m:
            storage = f"{m.group(1)}{m.group(2).upper()}"
    # Skip the storage suffix when the product name already ends with
    # the same GB token (e.g. "iPhone 17 Pro 256GB" → don't repeat
    # "256GB"). The match is anchored to the tail and case- to keep
    # titles predictable.
    base = name or variant_sku
    if storage:
        tail = storage.upper()
        if base.upper().endswith(tail):
            return f"Khuyến mãi – {base}".strip()
    if storage:
        return f"Khuyến mãi – {base} {storage}".strip()
    return f"Khuyến mãi – {base}".strip()


async def _backup_rows(rows: List[Dict[str, Any]], dest_dir: str) -> str:
    os.makedirs(dest_dir, exist_ok=True)
    out_path = os.path.join(dest_dir, "price_lists_before.json")
    # ObjectIds aren't JSON serializable; convert via str.
    serializable = []
    for r in rows:
        sr = dict(r)
        if "_id" in sr:
            sr["_id"] = str(sr["_id"])
        for ts in ("created_at", "submitted_at", "approved_at",
                   "effective_from", "effective_to", "expires_at"):
            v = sr.get(ts)
            if isinstance(v, datetime):
                sr[ts] = v.isoformat()
        serializable.append(sr)
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(serializable, fh, ensure_ascii=False, indent=2)
    return out_path


async def fix_price_lists(*, apply_changes: bool) -> Dict[str, int]:
    await connect_to_mongo()
    db = get_database()
    pl_col = db["price_lists"]
    # Snapshot all rows that need fixing.
    missing_title_cursor = pl_col.find({"title": {"$exists": False}})
    missing_pid_cursor = pl_col.find({"$or": [
        {"product_id": None},
        {"product_id": {"$exists": False}},
    ]})
    seen: Dict[str, Dict[str, Any]] = {}
    async for r in missing_title_cursor:
        seen[str(r["_id"])] = r
    async for r in missing_pid_cursor:
        seen[str(r["_id"])] = r
    rows = list(seen.values())
    print(f"[scan] price_lists rows needing fix: {len(rows)}", flush=True)

    if not apply_changes:
        for r in rows:
            sku = _safe(r.get("variant_sku"))
            doc = await _resolve_product(
                db,
                sku,
                _safe(r.get("product_code") or ""),
                sku,
            )
            proposed = _build_title(doc, sku, fallback_storage=_safe(r.get("storage") or ""))
            print(
                f"  [dry-run] {sku}  title='{proposed}'  "
                f"product_id={str(doc['_id']) if doc else 'NOT FOUND'}",
                flush=True,
            )
        await close_mongo_connection()
        return {"to_fix": len(rows), "applied": 0, "missing_product": 0}

    # Apply path.
    stamp = _now().strftime("%Y%m%d_%H%M")
    dest_dir = os.path.join(BACKUP_ROOT, f"fix_price_lists_{stamp}")
    backup_path = await _backup_rows(rows, dest_dir)
    print(f"[backup] {backup_path}", flush=True)

    fixed = 0
    missing_product = 0
    for r in rows:
        sku = _safe(r.get("variant_sku"))
        if not sku:
            continue
        doc = await _resolve_product(
            db,
            sku,
            _safe(r.get("product_code") or ""),
            sku,
        )
        if doc is None:
            missing_product += 1
        update: Dict[str, Any] = {}
        if "title" not in r or not r.get("title"):
            update["title"] = _build_title(doc, sku, fallback_storage=_safe(r.get("storage") or ""))
        if r.get("product_id") is None or "product_id" not in r:
            update["product_id"] = str(doc["_id"]) if doc else None
        if not update:
            continue
        await pl_col.update_one({"_id": r["_id"]}, {"$set": update})
        fixed += 1
    print(f"[apply] updated: {fixed}, missing_product: {missing_product}", flush=True)
    await close_mongo_connection()
    return {"to_fix": len(rows), "applied": fixed, "missing_product": missing_product}


async def _main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually write changes (default: dry-run).",
    )
    args = parser.parse_args()
    summary = await fix_price_lists(apply_changes=args.apply)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(_main())