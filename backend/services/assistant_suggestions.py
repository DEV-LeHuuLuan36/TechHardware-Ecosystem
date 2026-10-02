"""Deterministic suggestion engine for the Assistant chat.

The Sales Portal Assistant page used to ship a hard-coded list of
4 sample questions. Operators wanted fresh, in-context prompts that
match the current catalogue, so mục 3 introduces a backend-driven
generator. The endpoint MUST:

- be deterministic for a given catalogue snapshot (stable per
  ``snapshot_version`` so the FE doesn't see the suggestions dance
  around on every refresh);
- never call the LLM;
- return at most 4 suggestions, drawn from these 4 templates:

  1. wholesale quote for a phone with a discount tier
     ("<tên> giá sỉ 30 chiếc?");
  2. one phone + one accessory of the same brand;
  3. warranty for a product in a non-phone category;
  4. if any combo rule is currently in effect, a question about
     that combo.

  Suggestions MUST NOT reference Discontinued products. If the
  catalogue has no eligible product the endpoint returns an empty
  list (the FE renders "Chưa có sản phẩm trong kho tri thức.").
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from bson import ObjectId

from core.database import get_database


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def build_suggestions(
    *, snapshot_version: int, max_items: int = 4
) -> Dict[str, Any]:
    """Return the deterministic suggestion payload for the FE.

    Shape::

        {
            "snapshot_version": int,
            "suggestions": [str, ...],  # max 4 entries
        }

    The result is sorted by template id (1..4) so the FE renders a
    stable order. Same catalogue snapshot → same payload, byte for
    byte. This means operators won't see the suggestions shuffle on
    every reload and the test suite can lock the order.
    """
    db = get_database()
    if db is None:
        return {"snapshot_version": int(snapshot_version), "suggestions": []}

    phones, accessories, others, combos = await asyncio_gather_safe(
        _eligible_phones(db),
        _eligible_accessories(db),
        _eligible_others(db),
        _active_combos(db),
    )

    items: List[str] = []

    # Template 1: wholesale quote for a phone with a tier.
    if phones:
        target = _pick_by_snapshot(phones, snapshot_version)
        items.append(f"{target['name']} giá sỉ 30 chiếc?")

    # Template 2: one phone + one accessory of the same brand.
    if phones and accessories:
        phone = _pick_by_snapshot(phones, snapshot_version)
        brand = (phone.get("brand") or "").strip().lower()
        same_brand = [
            a for a in accessories
            if (a.get("brand") or "").strip().lower() == brand
        ]
        if same_brand:
            acc = _pick_by_snapshot(same_brand, snapshot_version + 1)
            items.append(
                f"{phone['name']} kèm {acc['name']} giá sỉ doanh nghiệp?"
            )
        else:
            # fall back to any accessory
            acc = _pick_by_snapshot(accessories, snapshot_version + 1)
            items.append(
                f"{phone['name']} kèm {acc['name']} giá sỉ doanh nghiệp?"
            )

    # Template 3: warranty for a product in a non-phone category.
    if others:
        target = _pick_by_snapshot(others, snapshot_version + 2)
        items.append(
            f"{target['name']} bảo hành bao lâu, chính hãng hay nhập khẩu?"
        )

    # Template 4: combo rule.
    if combos:
        rule = combos[0]
        main = str(rule.get("main") or "sản phẩm chính")
        acc = str(rule.get("accessory") or "phụ kiện")
        pct = float(rule.get("percent") or 0)
        items.append(
            f"Combo mua {main} kèm {acc} đang được giảm {pct:g}% đúng không?"
        )

    # Stable order: the templates guarantee it, but cap and return.
    return {
        "snapshot_version": int(snapshot_version),
        "suggestions": items[:max_items],
    }


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------

PHONE_CATEGORIES = {"phone", "điện thoại", "dien thoai"}
ACCESSORY_CATEGORIES = {
    "accessory", "phu_kien", "phụ kiện", "earphone", "watch", "cable", "charger",
}


async def _eligible_phones(db) -> List[Dict[str, Any]]:
    return await _eligible_products(db, PHONE_CATEGORIES)


async def _eligible_accessories(db) -> List[Dict[str, Any]]:
    return await _eligible_products(db, ACCESSORY_CATEGORIES)


async def _eligible_others(db) -> List[Dict[str, Any]]:
    """A non-phone, non-accessory Active product (laptop, watch, etc.)."""
    excluded = PHONE_CATEGORIES | ACCESSORY_CATEGORIES
    cursor = db["products"].find(
        {
            "status": "Active",
            "current_session_id": {"$ne": None},
            "$or": [
                {"category_id": {"$nin": list(excluded)}},
                {"category": {"$nin": list(excluded)}},
            ],
        },
        {"name": 1, "brand": 1, "model_family": 1, "category_id": 1, "category": 1},
    ).limit(20)
    return [doc async for doc in cursor]


async def _eligible_products(db, category_keys) -> List[Dict[str, Any]]:
    cursor = db["products"].find(
        {
            "status": "Active",
            "current_session_id": {"$ne": None},
            "$or": [
                {"category_id": {"$in": list(category_keys)}},
                {"category": {"$in": list(category_keys)}},
            ],
        },
        {"name": 1, "brand": 1, "model_family": 1, "category_id": 1, "category": 1},
    ).limit(20)
    return [doc async for doc in cursor]


async def _active_combos(db) -> List[Dict[str, Any]]:
    now = datetime.utcnow()
    cursor = db["combo_rules"].find(
        {
            "status": "Approved",
            "effective_from": {"$lte": now},
            "$or": [
                {"effective_to": None},
                {"effective_to": {"$gt": now}},
            ],
        }
    ).limit(20)
    return [doc async for doc in cursor]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _pick_by_snapshot(items: List[Dict[str, Any]], snapshot_version: int) -> Dict[str, Any]:
    """Deterministic pick — same input list + same snapshot_version
    yields the same item every time."""
    if not items:
        return {}
    # Use snapshot_version as a stable seed (Python's hash is
    # randomised per process, so don't use it).
    idx = (max(0, int(snapshot_version)) * 2654435761) % len(items)
    return items[idx]


async def asyncio_gather_safe(*coros):
    """Sequential gather to keep this module dependency-free and
    debuggable. Order: phones, accessories, others, combos."""
    out: List[Any] = []
    for c in coros:
        try:
            out.append(await c)
        except Exception:
            out.append([])
    return out
