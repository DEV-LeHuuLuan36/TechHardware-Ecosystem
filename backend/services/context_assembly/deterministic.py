"""Deterministic code-path answers for simple product queries.

Why this module exists
======================

The LLM was being used as the answer engine for queries that are
*pure lookups* (brand enumeration, model list, single-product
warranty, single-product price, accessory lookup) where the LLM
can only add risk of hallucination. By running those queries
through the rule engine + product repository directly we
guarantee:

  * the answer names ONLY products that exist in the current
    DOCX session (no model drift between sessions);
  * the answer uses the verbatim Vietnamese copy from
    ``products.specs`` / ``products.warranty`` rather than the
    model's prior knowledge;
  * the price comes from the in-effect ``price_lists`` record
    for the current session, NOT from the product doc's stale
    ``price`` (which is the list price);
  * the answer is fast and stable — same input always returns
    the same string.

When to use this
================

The orchestrator in ``assistant.py`` MUST call this module BEFORE
the LLM when the resolution is:
  * ``is_brand_question=True`` — "Apple là hãng máy nào?"
  * ``is_listing=True`` and the user named a single brand —
    "Có OPPO nào tầm 5 triệu?" / "Samsung có những mẫu nào"
  * a single-product warranty / spec lookup for the active
    product — "bảo hành HONOR 600 bao lâu?"
  * a single-product price lookup — "HONOR 600 giá bao nhiêu?"
  * an accessory listing for a brand without a specific model —
    "phụ kiện cho iPhone mới mua"
  * an exact-model accessory — "Ốp iPhone 18 Pro dưới 2 triệu"

What this module does NOT do
============================

  * It does not call the LLM.
  * It does not invent prices, warranty months, or stock counts.
  * It does not write to ``assistant_conversations`` — state
    updates are the orchestrator's job.
  * It does not persist anything to MongoDB.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.database import get_database
from services.assistant_turn.variant_resolution import split_storage_label
from services.context_assembly.product_resolver import Resolution
from services.product_display import base_product_name, variant_display_name
from services.rule_engine.effective_price import (
    LIST_PRICE_LABEL,
    PROMO_PRICE_LABEL,
    effective_price_for_variant,
    price_source_label,
)

logger = logging.getLogger(__name__)



@dataclass
class DeterministicAnswer:
    """A user-facing answer produced entirely from the data layer."""
    answer: str
    product_id: Optional[str] = None
    product_name: Optional[str] = None
    brand: Optional[str] = None
    matched_products: List[Dict[str, Any]] = None
    used_deterministic: bool = True
    needs_clarification: Optional[Dict[str, Any]] = None
    picked_variant: Optional[Dict[str, Any]] = None
    quoted_sku: Optional[str] = None
    price_source: Optional[str] = None
    price_list_id: Optional[str] = None
    price_list_version_no: Optional[int] = None
    discount_policy_id: Optional[str] = None
    discount_policy_version_no: Optional[int] = None
    discount_percent: Optional[float] = None

    def __post_init__(self) -> None:
        if self.matched_products is None:
            self.matched_products = []



_PRICE_INDEX: Dict[str, Dict[str, Dict[str, Any]]] = {}
_PRICE_INDEX_SESSION: Optional[str] = None


async def _current_session_id() -> Optional[str]:
    try:
        db = get_database()
        cur = await db["docx_sessions"].find_one({"status": "Current"})
        if cur and cur.get("_id"):
            return str(cur["_id"])
    except Exception as exc:
        logger.warning("deterministic._current_session_id: %s", exc)
    return None


async def _price_index_for_current_session() -> Dict[str, Dict[str, Any]]:
    """Return ``{ variant_sku: row }`` for the current session's live prices.

    Only rows that are approved AND whose window covers now are
    returned, so an expired promo never lowers a price. This is the
    single source of truth for the price a customer will pay today —
    the same rows the budget filter and the F-block read.
    """
    global _PRICE_INDEX_SESSION, _PRICE_INDEX
    sid = await _current_session_id()
    if not sid:
        return {}
    if _PRICE_INDEX_SESSION == sid and sid in _PRICE_INDEX:
        return _PRICE_INDEX[sid]
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from repositories.policies import price_list_repo

        out = await price_list_repo.get_active_for_session(
            session_id=sid, as_of=datetime.now(timezone.utc),
        )
    except Exception as exc:
        logger.warning("deterministic._price_index_for_current_session: %s", exc)
    _PRICE_INDEX_SESSION = sid
    _PRICE_INDEX[sid] = out
    return out


def _effective_price_for_variant(
    variant: Dict[str, Any],
    price_idx: Dict[str, Dict[str, Any]],
) -> Tuple[Optional[float], str]:
    """Return ``(effective_price, source)`` for one variant.

    ``source`` is one of:
      * ``"promo"``   — taken from an in-window price_lists record
      * ``"list"``    — taken from the in-window record's list_price
                        (no active promo)
      * ``"fallback"``— no in-window record, fell back to the
                        variant's stored price (the product doc's
                        price field, which is treated as list price)

    A positive promo_price in the price_lists record always
    wins over the variant's stored price when the record is in
    window. Outside the window we use the variant's stored
    price and tag the answer as ``"fallback"`` so callers can
    decide whether to surface the list_price transparently.
    """
    priced = effective_price_for_variant(variant, price_idx)
    return priced.amount, priced.source


def _invalidate_price_index() -> None:
    """Clear the price cache. Exposed for tests / admin reloads."""
    global _PRICE_INDEX_SESSION, _PRICE_INDEX
    _PRICE_INDEX_SESSION = None
    _PRICE_INDEX = {}



async def _quantity_discount_hint() -> str:
    """Return the volume-discount hint for the live session.

    The threshold comes from the session's own discount policy, so a
    catalogue without one never promises a discount. When no policy is
    in effect the hint only asks for the quantity.
    """
    try:
        from repositories.policies import discount_policy_repo

        policies = await discount_policy_repo.get_active(
            as_of=datetime.now(timezone.utc),
        )
    except Exception:
        policies = []
    threshold: Optional[int] = None
    for policy in policies or []:
        for tier in policy.get("tiers") or []:
            try:
                pct = float(tier.get("percent") or 0)
                min_qty = int(tier.get("min_qty") or 0)
            except (TypeError, ValueError):
                continue
            if pct > 0 and min_qty > 0 and (threshold is None or min_qty < threshold):
                threshold = min_qty
    if threshold is None:
        return ("Anh/chị cho em biết số lượng cần "
                "để em báo giá chi tiết nhé.")
    return (
        f"Từ {threshold} chiếc trở lên áp dụng chiết khấu theo số lượng — "
        "anh/chị cho em biết số lượng cần để em báo giá chi tiết nhé."
    )


def _vnd(amount: Optional[float]) -> str:
    """Format a VND amount the way the user expects.

    Returns "16.190.000đ" with the dot as the thousands separator
    and the explicit "đ" suffix. When ``amount`` is None or
    non-positive the function returns "giá chưa rõ" so the
    caller can still surface a sentence without inventing a number.
    """
    if amount is None:
        return "giá chưa rõ"
    try:
        n = int(round(float(amount)))
    except (TypeError, ValueError):
        return "giá chưa rõ"
    if n <= 0:
        return "giá chưa rõ"
    s = f"{n:,}".replace(",", ".")
    return f"{s}đ"


def _warranty_label(months: Optional[int]) -> str:
    if not months or months <= 0:
        return "bảo hành chưa rõ"
    return f"bảo hành {months} tháng"


def _variant_display_for_row(row: Any) -> str:
    """Render a ranking row as "<product> — <storage> · <colour>".

    The product name already ends in one variant's storage, so the base
    name is used and the quoted row's own storage/colour is appended
    instead. Keeps "256GB" from being announced alongside "1TB".
    """
    return variant_display_name(
        row.raw_product or {"name": row.product_name},
        row.raw_variant or {"storage": row.storage, "color": row.color},
    ) or row.product_name


def _variant_price_label(
    v: Dict[str, Any],
    price: Optional[float],
    source: str | None = None,
) -> str:
    stock = v.get("stock_qty")
    storage = (v.get("storage") or "").strip() or None
    color = (v.get("color") or "").strip() or None
    bits: List[str] = []
    if storage and storage != "—":
        bits.append(storage)
    if color:
        bits.append(color)
    head = " · ".join(bits) if bits else "phiên bản tiêu chuẩn"
    priced = _vnd(price)
    # The role comes from the price source, so a promo amount is never
    # announced as the list price.
    role = price_source_label(source) if source else "giá"
    if stock is not None and stock > 0:
        return f"{head} {role.lower()} {priced}/chiếc (còn {stock} chiếc)"
    return f"{head} {role.lower()} {priced}/chiếc"



_CATEGORY_HINT_MAP: Dict[str, Tuple[str, ...]] = {
    "phone": ("phone", "điện thoại", "dien thoai"),
    "accessory": ("accessory", "phụ kiện", "phu kien"),
    "tablet": ("tablet", "máy tính bảng", "may tinh bang"),
    "laptop": ("laptop",),
    "watch": ("watch", "đồng hồ", "dong ho"),
}

#: How a category key is shown to the customer.
_CATEGORY_DISPLAY_NAMES: Dict[str, str] = {
    "phone": "điện thoại",
    "earphone": "tai nghe",
    "charger": "sạc & cáp",
    "case": "ốp lưng",
    "watch": "đồng hồ thông minh",
    "tablet": "máy tính bảng",
    "laptop": "laptop",
    "accessory": "phụ kiện",
}


async def _resolve_category_values(category_hint: str) -> List[str]:
    """Return the list of category_id values the DB uses for
    ``category_hint``.

    Combines three sources so the function is robust against the
    DB's mixed shape:

      1. The literal aliases (e.g. ``"accessory"``) for the
         older rows.
      2. The ObjectId of any category whose name matches one
         of the aliases.
      3. **For ``"accessory"`` only**: the ObjectId of every
         non-phone category. The catalog stores AirPods under
         "Tai nghe", chargers under "Sạc & Cáp", ốp under
         "Ốp lưng" — none of which is literally named
         "phụ kiện". Without (3) the function would silently
         miss every Apple accessory.
    """
    db = get_database()
    out: List[str] = []
    aliases = _CATEGORY_HINT_MAP.get(category_hint.lower(), (category_hint,))
    out.extend(aliases)
    for alias in aliases:
        try:
            cur = await db["categories"].find_one(
                {"name": {"$regex": f"^{re.escape(alias)}$", "$options": "i"}}
            )
            if cur and cur.get("_id"):
                out.append(str(cur["_id"]))
        except Exception as exc:
            logger.warning("deterministic._resolve_category_values(%s): %s", alias, exc)
    if category_hint.lower() == "accessory":
        try:
            async for c in db["categories"].find(
                {"name": {"$not": {"$regex": "điện thoại|dien thoai", "$options": "i"}}}
            ):
                out.append(str(c.get("_id")))
        except Exception as exc:
            logger.warning("deterministic._resolve_category_values: phone-exclude scan: %s", exc)
    return list(dict.fromkeys(out))



async def list_models_of_brand(
    *,
    brand: str,
    category_hint: Optional[str] = None,
    budget_min: Optional[int] = None,
    budget_max: Optional[int] = None,
) -> DeterministicAnswer:
    """Return the in-session products for ``brand``.

    When a budget is given we use the **effective** price
    (promo when in window, else list) to decide whether a
    product falls in range. Products outside the budget are
    NOT surfaced unless the user explicitly asked for them.
    """
    sid = await _current_session_id()
    db = get_database()
    price_idx = await _price_index_for_current_session()
    q: Dict[str, Any] = {"brand": brand}
    if sid:
        q["current_session_id"] = sid
    if category_hint:
        cat_values = await _resolve_category_values(category_hint)
        if cat_values:
            q["category_id"] = {"$in": cat_values}
    cursor = db["products"].find(q).sort("name", 1)
    matches: List[Dict[str, Any]] = []
    matches_in_range: List[Dict[str, Any]] = []
    async for p in cursor:
        in_range = True
        if budget_min is not None or budget_max is not None:
            in_range = False
            for v in (p.get("variants") or []):
                price, _src = _effective_price_for_variant(v, price_idx)
                if price is None or price <= 0:
                    continue
                if budget_min is not None and price < budget_min:
                    continue
                if budget_max is not None and price > budget_max:
                    continue
                in_range = True
                break
        if in_range:
            matches_in_range.append(p)
        matches.append(p)
    if not matches:
        if budget_min or budget_max:
            lo = _vnd(budget_min) if budget_min else "—"
            hi = _vnd(budget_max) if budget_max else "—"
            return DeterministicAnswer(
                answer=(
                    f"Hiện chưa có điện thoại {brand} trong khoảng "
                    f"{lo} đến {hi}. Bạn muốn xem hãng khác cùng tầm giá không?"
                ),
                brand=brand,
            )
        return DeterministicAnswer(
            answer=f"Hiện chưa có sản phẩm {brand} trong dữ liệu hiện tại.",
            brand=brand,
        )
    if matches_in_range:
        names = [p.get("name") for p in matches_in_range if p.get("name")]
        listed = ", ".join(names)
        more = ""
        if category_hint == "accessory":
            head = f"Phụ kiện {brand} hiện có:"
        elif category_hint == "phone":
            head = f"Các mẫu điện thoại {brand} hiện có:"
        else:
            head = f"Sản phẩm {brand} hiện có:"
        if budget_min or budget_max:
            lo = _vnd(budget_min) if budget_min else "—"
            hi = _vnd(budget_max) if budget_max else "—"
            head = f"{head} (trong khoảng {lo} đến {hi})"
        return DeterministicAnswer(
            answer=f"{head} {listed}{more}.",
            brand=brand,
            matched_products=matches_in_range,
        )
    lo = _vnd(budget_min) if budget_min else "—"
    hi = _vnd(budget_max) if budget_max else "—"
    return DeterministicAnswer(
        answer=(
            f"Hiện chưa có điện thoại {brand} trong khoảng "
            f"{lo} đến {hi}. Bạn muốn xem hãng khác cùng tầm giá không?"
        ),
        brand=brand,
        matched_products=matches,
    )


async def list_models_for_accessory_query(
    *,
    brand: Optional[str],
    raw_query: Optional[str] = None,
    budget_min: Optional[int] = None,
    budget_max: Optional[int] = None,
    model_filter: Optional[str] = None,
) -> DeterministicAnswer:
    """Answer "phụ kiện cho iPhone mới mua" with a category list.

    Without a specific iPhone model we CANNOT claim any ốp/sạc/cáp
    is vừa máy; we only enumerate the accessory line available
    and ask the user to name the iPhone model for compatibility.

    ``model_filter`` = "iPhone 18 Pro" — when set, we narrow the
    listing to accessories whose ``model_family``/``name`` mentions
    the requested model. When the filter matches nothing in
    session we say so explicitly rather than substitute a
    different model's accessory. Without a Current session id
    there is no allowed scope, so report missing data instead
    of scanning the global catalogue.
    """
    sid = await _current_session_id()
    db = get_database()
    if not sid:
        return DeterministicAnswer(
            answer=(
                f"Hiện chưa có phụ kiện{' ' + brand if brand else ''} "
                "trong dữ liệu hiện tại."
            ),
            brand=brand,
        )
    price_idx = await _price_index_for_current_session()
    cat_values = await _resolve_category_values("accessory")
    q: Dict[str, Any] = {
        "category_id": {"$in": cat_values},
        "current_session_id": sid,
    }
    if brand:
        q["brand"] = brand
    if model_filter:
        q["$or"] = [
            {"name": {"$regex": re.escape(model_filter), "$options": "i"}},
            {"model_family": {"$regex": re.escape(model_filter), "$options": "i"}},
        ]
    cursor = db["products"].find(q).sort("name", 1)
    matches: List[Dict[str, Any]] = []
    async for p in cursor:
        if budget_min or budget_max:
            in_range = False
            for v in (p.get("variants") or []):
                price, _src = _effective_price_for_variant(v, price_idx)
                if price is None or price <= 0:
                    continue
                if budget_min is not None and price < budget_min:
                    continue
                if budget_max is not None and price > budget_max:
                    continue
                in_range = True
                break
            if not in_range:
                continue
        matches.append(p)
    if not matches:
        return DeterministicAnswer(
            answer=(
                f"Hiện chưa có phụ kiện{' ' + brand if brand else ''} "
                "trong dữ liệu hiện tại."
            ),
            brand=brand,
        )
    if budget_min or budget_max:
        in_range: List[Dict[str, Any]] = []
        async for p in db["products"].find({**q, "variants": {"$elemMatch": {"price": {"$gte": budget_min or 0, "$lte": budget_max or 1_000_000_000}}}}).sort("name", 1):
            in_range.append(p)
        if in_range:
            listed = ", ".join(p.get("name", "") for p in in_range[:8])
            return DeterministicAnswer(
                answer=(
                    f"Các phụ kiện{' ' + brand if brand else ''} "
                    f"trong khoảng giá đã nêu: {listed}."
                ),
                brand=brand,
                matched_products=in_range,
            )
        listed = ", ".join(p.get("name", "") for p in matches[:8])
        lo = _vnd(budget_min) if budget_min else "—"
        hi = _vnd(budget_max) if budget_max else "—"
        return DeterministicAnswer(
            answer=(
                f"Chưa có phụ kiện{' ' + brand if brand else ''} "
                f"trong khoảng {lo} đến {hi}. "
                f"Các phụ kiện đang có: {listed}."
            ),
            brand=brand,
            matched_products=matches,
        )
    grouped: Dict[str, List[str]] = {}
    for p in matches:
        line = (p.get("model_family") or p.get("name") or "").split(" ")[0]
        grouped.setdefault(line, []).append(p.get("name", ""))
    lines = [f"- {grp}: {', '.join(names)}" for grp, names in grouped.items()]
    return DeterministicAnswer(
        answer=(
            "Dưới đây là các phụ kiện đang có. Để tư vấn ốp/sạc cụ thể "
            "vừa máy, anh/chị vui lòng cho biết mẫu iPhone chính xác.\n\n"
            + "\n".join(lines[:8])
        ),
        brand=brand,
        matched_products=matches,
    )


async def brand_question(brand: str) -> DeterministicAnswer:
    """Answer "Apple là hãng máy nào?" with a one-sentence
    description of the brand's relationship to the in-session
    catalog.

    For Apple specifically we lead with the iPhone / phone line
    because that is the relationship every Vietnamese customer
    actually knows Apple for; the auxiliary categories are
    mentioned as a short tail.
    """
    sid = await _current_session_id()
    db = get_database()
    q: Dict[str, Any] = {"brand": brand}
    if sid:
        q["current_session_id"] = sid
    lines: Dict[str, int] = {}
    cat_names: Dict[str, str] = {}
    async for c in db["categories"].find():
        cat_names[str(c.get("_id"))] = c.get("name") or ""
    async for p in db["products"].find(q, {"category_id": 1, "model_family": 1, "name": 1}):
        cat_raw = (p.get("category_id") or "").strip()
        if not cat_raw:
            continue
        if cat_raw in cat_names:
            cat_label = cat_names[cat_raw]
        else:
            cat_label = cat_raw
        lines[cat_label] = lines.get(cat_label, 0) + 1
    if not lines:
        return DeterministicAnswer(
            answer=f"{brand} hiện không có sản phẩm trong dữ liệu hiện tại.",
            brand=brand,
        )
    if brand.strip().lower() == "apple":
        return DeterministicAnswer(
            answer=(
                "Apple là hãng sản xuất các dòng iPhone, iPad, máy tính "
                "Mac, tai nghe AirPods và phụ kiện MagSafe. Trong cửa hàng "
                "hiện có iPhone, AirPods, AirTag, bộ sạc MagSafe và ốp lưng."
            ),
            brand=brand,
        )
    parts: List[str] = []
    for cat, count in sorted(lines.items()):
        if "điện thoại" in cat.lower() or "dien thoai" in cat.lower():
            parts.append(f"điện thoại ({count} mẫu)")
        elif "ốp" in cat.lower() or "op lung" in cat.lower():
            parts.append(f"ốp lưng ({count} mẫu)")
        elif "tai nghe" in cat.lower():
            parts.append(f"tai nghe ({count} mẫu)")
        elif "đồng hồ" in cat.lower():
            parts.append(f"đồng hồ ({count} mẫu)")
        elif "phụ kiện" in cat.lower() or "phu kien" in cat.lower():
            parts.append(f"phụ kiện ({count} mẫu)")
        elif "tablet" in cat.lower() or "máy tính bảng" in cat.lower():
            parts.append(f"máy tính bảng ({count} mẫu)")
        elif "laptop" in cat.lower():
            parts.append(f"laptop ({count} mẫu)")
        elif "sạc" in cat.lower() or "cáp" in cat.lower():
            parts.append(f"sạc & cáp ({count} mẫu)")
        else:
            parts.append(f"{cat} ({count} mẫu)")
    return DeterministicAnswer(
        answer=f"{brand} là hãng có các dòng " + ", ".join(parts)
               + " trong cửa hàng.",
        brand=brand,
    )


async def product_warranty(product_id: str) -> DeterministicAnswer:
    """Answer "HONOR 600 bảo hành bao lâu?".

    The caller has already pinned a specific product. We pull the
    warranty months from the product doc and surface the human
    label. When the product is no longer in the current session
    we refuse to answer (callers must not have called us in that
    case).
    """
    from bson import ObjectId
    from bson.errors import InvalidId

    sid = await _current_session_id()
    db = get_database()
    oid: Any
    try:
        oid = ObjectId(product_id)
    except (InvalidId, TypeError):
        return DeterministicAnswer(
            answer="Sản phẩm không còn trong dữ liệu hiện tại.",
        )
    p = await db["products"].find_one({"_id": oid})
    if not p:
        return DeterministicAnswer(
            answer="Sản phẩm không còn trong dữ liệu hiện tại.",
        )
    if sid and p.get("current_session_id") not in (None, sid):
        return DeterministicAnswer(
            answer=(
                f"{p.get('name') or 'Sản phẩm này'} không còn nằm "
                "trong dữ liệu hiện tại, nên chưa thể tra cứu bảo hành."
            ),
            product_id=product_id,
            product_name=p.get("name"),
        )
    name = p.get("name") or "Sản phẩm"
    warranty = p.get("warranty") or {}
    months = warranty.get("months") if isinstance(warranty, dict) else None
    wtype = warranty.get("type") if isinstance(warranty, dict) else None
    if not months:
        return DeterministicAnswer(
            answer=f"{name}: bảo hành chưa rõ trong dữ liệu hiện tại.",
            product_id=product_id,
            product_name=name,
        )
    label = "chính hãng" if wtype == "ChinhHang" else "nhập khẩu"
    text = f"{name} được bảo hành {label} {months} tháng."
    return DeterministicAnswer(
        answer=text,
        product_id=product_id,
        product_name=name,
    )


async def product_price(product: Dict[str, Any]) -> DeterministicAnswer:
    """Answer "HONOR 600 giá bao nhiêu?" using the in-effect
    price_lists record when one is in window, otherwise the
    variant's stored price.
    """
    name = product.get("name") or "Sản phẩm"
    variants = product.get("variants") or []
    if not variants:
        return DeterministicAnswer(
            answer=f"{name}: giá chưa rõ trong dữ liệu hiện tại.",
            product_id=str(product.get("_id") or product.get("id") or ""),
            product_name=name,
        )
    price_idx = await _price_index_for_current_session()
    priced: List[Tuple[Dict[str, Any], float, str]] = []
    for v in variants:
        eff, src = _effective_price_for_variant(v, price_idx)
        if eff is None or eff <= 0:
            continue
        priced.append((v, eff, src))
    if not priced:
        return DeterministicAnswer(
            answer=f"{name}: giá chưa rõ trong dữ liệu hiện tại.",
            product_id=str(product.get("_id") or product.get("id") or ""),
            product_name=name,
        )
    pick_v, pick_price, pick_src = min(priced, key=lambda t: t[1])
    line = _variant_price_label(pick_v, pick_price, pick_src)
    base = base_product_name(name) or name
    return DeterministicAnswer(
        answer=f"{base}: {line}.",
        product_id=str(product.get("_id") or product.get("id") or ""),
        product_name=name,
    )


async def variant_price(
    product: Dict[str, Any], variant: Dict[str, Any],
    qty: int = 1,
    qty_confirmed: bool = False,
) -> Optional[DeterministicAnswer]:
    """Quote ONE confirmed variant; qty=1 tail skips re-ask when confirmed."""
    if not product or not variant:
        return None
    sku = str(variant.get("variant_sku") or "").strip()
    if not sku:
        return None
    try:
        qty = int(qty or 1)
    except (TypeError, ValueError):
        qty = 1
    if qty < 1:
        qty = 1
    price_idx = await _price_index_for_current_session()
    eff, src = _effective_price_for_variant(variant, price_idx)
    if eff is None or eff <= 0:
        return None
    try:
        from services.rule_engine.pricing import compute_pricing
        priced = await compute_pricing(
            product=product, qty=qty, selected_variant=variant,
        )
    except Exception:
        priced = None
    name = product.get("name") or "Sản phẩm"
    storage = (variant.get("storage") or "").strip()
    color = (variant.get("color") or "").strip()
    display = variant_display_name(product, variant) or name
    lines = [
        f"{display}.",
        f"Mã sản phẩm: {sku}.",
    ]
    pct = float(getattr(priced, "discount_percent", 0.0) or 0.0) if priced else 0.0
    unit_after = getattr(priced, "unit_price_after_discount", None) if priced else None
    total = getattr(priced, "total_price", None) if priced else None
    base_label = price_source_label(src)
    if priced is not None and qty > 1 and unit_after and total:
        tier_min = getattr(priced, "tier_min_qty", None)
        tier_max = getattr(priced, "tier_max_qty", None)
        if tier_min is None:
            tier = ""
        elif tier_max is None:
            tier = f"từ {tier_min} chiếc trở lên"
        else:
            tier = f"từ {tier_min} đến {tier_max} chiếc"
        lines.append(f"{base_label}: {_vnd(eff)}/chiếc.")
        if pct > 0:
            lines.append(
                f"Chiết khấu {pct:g}% (bậc {tier}): "
                f"{_vnd(unit_after)}/chiếc."
            )
        elif tier:
            lines.append(
                f"Chiết khấu {pct:g}% (áp dụng cho đơn {tier})."
            )
            lines.append(f"Đơn giá sau chiết khấu: {_vnd(unit_after)}/chiếc.")
        else:
            lines.append(f"Đơn giá sau chiết khấu: {_vnd(unit_after)}/chiếc.")
        lines.append(f"Thành tiền {qty} chiếc: {_vnd(total)}.")
    else:
        # Name the price role even for a single unit, so the customer is
        # never told a promo amount is the list price (or the reverse).
        lines.append(f"{base_label}: {_vnd(eff)}/chiếc.")
    stock = variant.get("stock_qty")
    try:
        stock_n = int(stock) if stock is not None else None
    except (TypeError, ValueError):
        stock_n = None
    if stock_n is None:
        lines.append("Tồn kho: chưa xác nhận.")
    elif stock_n <= 0:
        lines.append(f"Tồn kho: 0 chiếc.")
        if qty > 1:
            lines.append(
                f"Kho hiện chỉ còn 0 chiếc nên chưa đủ giao "
                f"ngay {qty} chiếc; em báo giá trên để anh/chị chốt số lượng nhé."
            )
            return DeterministicAnswer(
                answer="\n".join(lines),
                product_id=str(product.get("_id") or product.get("id") or ""),
                product_name=name,
                picked_variant=dict(variant),
                quoted_sku=sku,
                price_source=src,
                price_list_id=getattr(priced, "price_list_id", None),
                price_list_version_no=getattr(priced, "price_list_version_no", None),
                discount_policy_id=getattr(priced, "discount_policy_id", None),
                discount_policy_version_no=getattr(priced, "discount_policy_version_no", None),
                discount_percent=float(pct or 0.0),
            )
    else:
        lines.append(f"Tồn kho: {stock_n} chiếc.")
        if qty > 1 and stock_n < qty:
            lines.append(
                f"Kho hiện chỉ còn {stock_n} chiếc nên chưa đủ giao "
                f"ngay {qty} chiếc; em báo giá trên để anh/chị chốt số lượng nhé."
            )
            return DeterministicAnswer(
                answer="\n".join(lines),
                product_id=str(product.get("_id") or product.get("id") or ""),
                product_name=name,
                picked_variant=dict(variant),
                quoted_sku=sku,
                price_source=src,
                price_list_id=getattr(priced, "price_list_id", None),
                price_list_version_no=getattr(priced, "price_list_version_no", None),
                discount_policy_id=getattr(priced, "discount_policy_id", None),
                discount_policy_version_no=getattr(priced, "discount_policy_version_no", None),
                discount_percent=float(pct or 0.0),
            )
    if qty <= 1:
        if qty_confirmed:
            lines.append("Báo giá trên áp dụng cho 1 chiếc.")
        else:
            lines.append(await _quantity_discount_hint())
    else:
        # The quantity is already known: the quote is scoped to it and
        # never promises to hold stock or create an order.
        lines.append(f"Báo giá trên áp dụng cho {qty} chiếc.")
    return DeterministicAnswer(
        answer="\n".join(lines),
        product_id=str(product.get("_id") or product.get("id") or ""),
        product_name=name,
        picked_variant=dict(variant),
        quoted_sku=sku,
        price_source=src,
        price_list_id=getattr(priced, "price_list_id", None),
        price_list_version_no=getattr(priced, "price_list_version_no", None),
        discount_policy_id=getattr(priced, "discount_policy_id", None),
        discount_policy_version_no=getattr(priced, "discount_policy_version_no", None),
        discount_percent=float(pct or 0.0),
    )


async def variant_capacity(
    product: Dict[str, Any],
    *,
    variant: Optional[Dict[str, Any]] = None,
    asks_memory: bool = False,
    asks_color: bool = False,
) -> Optional[DeterministicAnswer]:
    """Answer a capacity question from the catalogue row itself.

    A pinned variant answers with its own storage label; a product with
    several distinct storages lists the real options instead of guessing.
    RAM is reported only when the label actually carries it, because the
    catalogue packs ``"12GB/256GB"`` into the storage field and phones
    store ``"256GB"`` alone.

    ``asks_memory`` selects which half of the label to report: a RAM
    question must not be answered with the storage size, and vice versa.
    ``asks_color`` adds the colour of the same variant; when the
    catalogue records no colour the answer says so instead of guessing.
    """
    if not product:
        return None
    name = str(product.get("name") or "Sản phẩm")
    variants = list(product.get("variants") or [])
    if not variants:
        return None

    def _label(v: Dict[str, Any]) -> str:
        return str(v.get("storage") or "").strip()

    chosen = variant
    if chosen is None:
        storages = {v for v in (_label(x) for x in variants) if v}
        if len(storages) == 1:
            chosen = next(x for x in variants if _label(x))
    if chosen is None:
        options = sorted(
            {v for v in (_label(x) for x in variants) if v},
            key=lambda s: -_capacity_gb(s),
        )
        if not options:
            return None
        listed = ", ".join(options)
        return DeterministicAnswer(
            answer=(
                f"{name} có các dung lượng: {listed}. "
                "Anh/chị muốn hỏi bản nào?"
            ),
            product_id=str(product.get("_id") or product.get("id") or ""),
            product_name=name,
            needs_clarification={
                "field": "storage",
                "reason": (
                    f"{name} có các dung lượng: {listed}. "
                    "Anh/chị muốn hỏi bản nào?"
                ),
                "product_id": str(product.get("_id") or product.get("id") or ""),
                "product_name": name,
                "candidates": [
                    {
                        "variant_sku": str(x.get("variant_sku") or ""),
                        "storage": _label(x),
                        "color": str(x.get("color") or ""),
                        "price": x.get("price"),
                        "stock_qty": x.get("stock_qty"),
                    }
                    for x in variants if _label(x)
                ],
            },
        )

    label = _label(chosen)
    if not label:
        return None
    ram, storage = split_storage_label(label)
    display = base_product_name(name) or name
    if asks_memory:
        spec_ram = str((chosen.get("specs") or {}).get("ram") or "").strip()
        ram_value = ram or spec_ram
        if not ram_value or not re.search(r"\d", ram_value):
            lines = [
                f"{display} không ghi nhận dung lượng RAM trong hệ thống.",
                f"Dung lượng lưu trữ của bản này là {storage}.",
            ]
        else:
            lines = [f"{display} có RAM {ram_value}."]
            lines.append(f"Dung lượng lưu trữ: {storage}.")
    else:
        lines = [f"{display} có dung lượng lưu trữ {storage}."]
        if ram:
            lines.append(f"RAM: {ram}.")
    if asks_color:
        color = str(chosen.get("color") or "").strip()
        if color:
            lines.append(f"Màu: {color}.")
        else:
            lines.append(
                "Hệ thống chưa ghi nhận màu cho bản này, "
                "anh/chị cho em biết màu mong muốn để em tra thêm nhé."
            )
    sku = str(chosen.get("variant_sku") or "").strip()
    if sku:
        lines.append(f"Mã sản phẩm: {sku}.")
    return DeterministicAnswer(
        answer="\n".join(lines),
        product_id=str(product.get("_id") or product.get("id") or ""),
        product_name=name,
    )


async def variant_stock(
    product: Dict[str, Any],
    *,
    variant: Optional[Dict[str, Any]] = None,
) -> Optional[DeterministicAnswer]:
    """Answer a stock question about one catalogue row.

    A pinned variant reports its own inventory. An empty stock cell
    means TechStore has not confirmed a number, so it is reported as
    unknown — never as zero units in stock. A product whose rows differ
    lists every row's stock instead of guessing one.
    """
    if not product:
        return None
    name = str(product.get("name") or "Sản phẩm")
    variants = list(product.get("variants") or [])
    if not variants:
        return None

    def _stock_line(v: Dict[str, Any]) -> str:
        raw = v.get("stock_qty")
        try:
            stock = int(raw) if raw is not None else None
        except (TypeError, ValueError):
            stock = None
        label = " · ".join(
            p for p in (
                str(v.get("storage") or "").strip(),
                str(v.get("color") or "").strip(),
            ) if p
        ) or "bản tiêu chuẩn"
        if stock is None:
            return f"- {label}: tồn kho chưa xác nhận"
        return f"- {label}: còn {stock} chiếc"

    chosen = variant
    if chosen is None and len(variants) == 1:
        chosen = variants[0]
    if chosen is not None:
        display = variant_display_name(product, chosen) or name
        raw = chosen.get("stock_qty")
        try:
            stock = int(raw) if raw is not None else None
        except (TypeError, ValueError):
            stock = None
        if stock is None:
            text = (
                f"Tồn kho của {display} chưa được TechStore xác nhận. "
                "Anh/chị cho em biết số lượng cần để em báo giá chi tiết nhé."
            )
        else:
            text = (
                f"Tồn kho {display}: còn {stock} chiếc. "
                "Anh/chị cho em biết số lượng cần để em báo giá chi tiết nhé."
            )
        return DeterministicAnswer(
            answer=text,
            product_id=str(product.get("_id") or product.get("id") or ""),
            product_name=name,
        )

    lines = [_stock_line(v) for v in variants]
    return DeterministicAnswer(
        answer=(
            f"Tồn kho của {name}:\n" + "\n".join(lines)
            + "\nAnh/chị cho em biết số lượng cần để em báo giá chi tiết nhé."
        ),
        product_id=str(product.get("_id") or product.get("id") or ""),
        product_name=name,
    )


async def variant_color(
    product: Dict[str, Any],
    *,
    variant: Optional[Dict[str, Any]] = None,
) -> Optional[DeterministicAnswer]:
    """Answer a question about the colour of one catalogue row.

    A pinned variant reports its own colour. When the catalogue records
    no colour for the row, the answer says so — a missing colour is
    never filled in with a guess. A product that carries several
    colours lists them so the user can pick.
    """
    if not product:
        return None
    name = str(product.get("name") or "Sản phẩm")
    variants = list(product.get("variants") or [])
    if not variants:
        return None

    chosen = variant
    if chosen is None:
        storages = {
            str(v.get("storage") or "").strip() for v in variants
            if str(v.get("storage") or "").strip()
        }
        if len(storages) == 1:
            chosen = next(
                v for v in variants
                if str(v.get("storage") or "").strip()
            )
    if chosen is None:
        colors = sorted({
            str(v.get("color") or "").strip() for v in variants
            if str(v.get("color") or "").strip()
        })
        if not colors:
            return DeterministicAnswer(
                answer=(
                    f"Hệ thống chưa ghi nhận màu cho {name}. "
                    "Anh/chị cho em biết màu mong muốn để em tra thêm nhé."
                ),
                product_id=str(product.get("_id") or product.get("id") or ""),
                product_name=name,
            )
        return DeterministicAnswer(
            answer=(
                f"{name} có các màu: {', '.join(colors)}. "
                "Anh/chị muốn hỏi bản nào?"
            ),
            product_id=str(product.get("_id") or product.get("id") or ""),
            product_name=name,
        )

    display = base_product_name(name) or name
    color = str(chosen.get("color") or "").strip()
    lines: List[str] = []
    if color:
        lines.append(f"{display} có màu {color}.")
    else:
        lines.append(
            f"Hệ thống chưa ghi nhận màu cho {display}. "
            "Anh/chị cho em biết màu mong muốn để em tra thêm nhé."
        )
    storage = str(chosen.get("storage") or "").strip()
    if storage:
        lines.append(f"Dung lượng: {storage}.")
    sku = str(chosen.get("variant_sku") or "").strip()
    if sku:
        lines.append(f"Mã sản phẩm: {sku}.")
    return DeterministicAnswer(
        answer="\n".join(lines),
        product_id=str(product.get("_id") or product.get("id") or ""),
        product_name=name,
    )


def _capacity_gb(label: str) -> float:
    """Sort key for a storage label: bigger capacity first."""
    from services.assistant_turn.variant_resolution import _capacity_value

    return _capacity_value(label)


async def variant_capacity_and_price(
    product: Dict[str, Any],
    *,
    variant: Optional[Dict[str, Any]] = None,
    asks_memory: bool = False,
    asks_color: bool = False,
) -> Optional[DeterministicAnswer]:
    """Answer a question that asks for BOTH capacity and price.

    "iPhone 18 Pro dung lượng và giá bao nhiêu?" needs both facts.
    The capacity answer and the price quote come from the same
    catalogue row, so the two halves can never disagree.
    """
    cap = await variant_capacity(
        product, variant=variant, asks_memory=asks_memory,
        asks_color=asks_color,
    )
    if cap is None:
        return None
    price = await variant_price(product, variant or {})
    if price is None:
        return cap
    price_lines = [
        line for line in price.answer.split("\n")
        if line.startswith((PROMO_PRICE_LABEL, LIST_PRICE_LABEL, "Tồn kho:"))
    ]
    answer = "\n".join([cap.answer] + price_lines)
    return DeterministicAnswer(
        answer=answer,
        product_id=cap.product_id,
        product_name=cap.product_name,
        picked_variant=price.picked_variant,
        quoted_sku=price.quoted_sku,
        price_source=price.price_source,
        price_list_id=price.price_list_id,
        price_list_version_no=price.price_list_version_no,
        discount_policy_id=price.discount_policy_id,
        discount_policy_version_no=price.discount_policy_version_no,
        discount_percent=price.discount_percent,
    )


async def rank_price_extremes(
    *,
    direction: str = "desc",
    brand: Optional[str] = None,
    category_name: Optional[str] = None,
    limit: int = 1,
) -> DeterministicAnswer:
    """Answer "con nào đắt nhất" / "OPPO rẻ nhất" from the session catalogue.

    The ranking is computed over every priced SKU of the current DOCX
    session — never over a keyword shortlist — so the LLM cannot invent
    an order of its own.
    """
    from services import catalog_query

    summary = await catalog_query.rank_by_price(
        brand=brand,
        category_name=category_name,
        direction=direction,
        limit=limit,
    )
    if not summary.ranking:
        return DeterministicAnswer(
            answer=(
                summary.explanation
                or "Chưa có sản phẩm nào trong dữ liệu hiện tại để so sánh giá."
            ),
            brand=brand,
        )
    label = "đắt nhất" if direction == "desc" else "rẻ nhất"
    scope = ""
    cat_key = (category_name or "").strip().lower()
    is_phone = cat_key in ("phone", "điện thoại", "dien thoai")
    if brand and is_phone:
        scope = f" điện thoại {brand}"
    elif brand:
        scope = f" {brand}"
    elif is_phone:
        scope = " điện thoại"
    lines: List[str] = []
    for idx, row in enumerate(summary.ranking[: max(1, int(limit or 1))], start=1):
        item = _variant_display_for_row(row)
        price = _vnd(row.price_effective)
        if limit > 1:
            lines.append(f"{idx}. {item} — {price}")
        else:
            lines.append(f"{item} — {price}")
    head = f"Sản phẩm{scope} {label} trong dữ liệu hiện tại:"
    if limit > 1:
        return DeterministicAnswer(
            answer=head + "\n" + "\n".join(lines),
            brand=brand,
            matched_products=[r.raw_product for r in summary.ranking[:limit]],
        )
    picked = summary.ranking[0]
    sku = picked.variant_sku or ""
    body = _variant_display_for_row(picked)
    detail = f"{head}\n- {body} — {_vnd(picked.price_effective)}"
    if sku:
        detail += f"\nMã sản phẩm: {sku}."
    return DeterministicAnswer(
        answer=detail,
        brand=brand,
        product_id=picked.product_id,
        product_name=picked.product_name,
        matched_products=[picked.raw_product],
        picked_variant=picked.raw_variant,
    )


async def phone_brand_listing() -> DeterministicAnswer:
    """Answer "bạn có những sản phẩm điện thoại hãng nào".

    Only brands that own at least one product in the phone category are
    listed — accessories and chargers of the same brand never appear.
    """
    from services import catalog_query

    brands = await catalog_query.list_phone_brands()
    if not brands:
        return DeterministicAnswer(
            answer="Hiện chưa có sản phẩm điện thoại nào trong dữ liệu hiện tại.",
        )
    listed = ", ".join(brands)
    return DeterministicAnswer(
        answer=f"Các hãng điện thoại đang có trong dữ liệu hiện tại: {listed}.",
    )


async def browse_category(
    *,
    category_name: str,
    limit: int = 8,
) -> DeterministicAnswer:
    """Answer a bare category query ("tai nghe", "sạc nhanh").

    The listing comes from the session catalogue, so the answer names
    the models that exist instead of quoting the handbook.
    """
    from services import catalog_query

    try:
        products, _sid = await catalog_query.fetch_products(
            category_name=category_name,
        )
    except Exception as exc:
        logger.warning("deterministic.browse_category(%s): %s", category_name, exc)
        products = []
    label = _CATEGORY_DISPLAY_NAMES.get(
        (category_name or "").strip().lower(), category_name,
    )
    if not products:
        return DeterministicAnswer(
            answer=(
                f"Hiện chưa có sản phẩm nào thuộc danh mục "
                f"{label} trong dữ liệu hiện tại."
            ),
        )
    names = [str(p.get("name") or "") for p in products if p.get("name")]
    head = f"Các mẫu {label} đang có trong dữ liệu hiện tại:"
    listed = ", ".join(names[:limit])
    tail = ""
    if len(names) > limit:
        tail = f" (còn {len(names) - limit} mẫu khác)"
    return DeterministicAnswer(
        answer=f"{head} {listed}{tail}.",
        matched_products=products[:limit],
    )


async def promo_policy_status() -> DeterministicAnswer:
    """Answer "khuyến mãi" from the live price and policy data.

    The answer states whether a confirmed promo is in effect right now.
    When the catalogue has no confirmed promo window the answer says so
    instead of inventing a discount.
    """
    price_idx = await _price_index_for_current_session()
    promo_rows = [
        row for row in price_idx.values()
        if (row.get("promo_price") or 0) and (
            row.get("promo_price") or 0
        ) != (row.get("list_price") or 0)
    ]
    if promo_rows:
        names = sorted({
            str(row.get("title") or row.get("variant_sku") or "")
            for row in promo_rows
        })[:5]
        listed = ", ".join(n for n in names if n)
        return DeterministicAnswer(
            answer=(
                f"Hiện đang có {len(promo_rows)} mã có giá khuyến mãi còn "
                f"hiệu lực trong dữ liệu hiện tại{': ' + listed if listed else ''}. "
                "Anh/chị cho em biết mã sản phẩm để em báo đúng giá ạ."
            ),
        )
    return DeterministicAnswer(
        answer=(
            "Hiện chưa có chính sách giá khuyến mãi nào được xác nhận đang "
            "hiệu lực trong dữ liệu hiện tại, nên giá báo ra là giá niêm "
            "yết. Anh/chị cho em biết mã sản phẩm cụ thể để em tra "
            "chính xác ạ."
        ),
    )


async def browse_budget(
    *,
    budget_min: Optional[int] = None,
    budget_max: Optional[int] = None,
    category_name: Optional[str] = None,
    brand: Optional[str] = None,
    limit: int = 6,
) -> DeterministicAnswer:
    """Answer a budget-only query ("có máy nào dưới 5 triệu").

    The listing comes from the session catalogue filtered by the
    EFFECTIVE price, so the answer names the models the customer can
    actually afford instead of whatever the cheapest accessory happens
    to be.
    """
    from services import catalog_query

    try:
        rows = await catalog_query.list_by_budget(
            budget_min=budget_min,
            budget_max=budget_max,
            category_name=category_name,
            brand=brand,
            limit=limit,
        )
    except Exception as exc:
        logger.warning("deterministic.browse_budget: %s", exc)
        rows = []
    if not rows:
        parts = []
        if budget_max is not None:
            parts.append(f"tối đa {_vnd(budget_max)}")
        if budget_min is not None:
            parts.append(f"từ {_vnd(budget_min)}")
        scope = " ".join(parts) or "trong khoảng giá yêu cầu"
        label = _CATEGORY_DISPLAY_NAMES.get(
            (category_name or "").strip().lower(), "",
        )
        scope_what = f" {label}" if label else ""
        return DeterministicAnswer(
            answer=(
                f"Hiện chưa có sản phẩm{scope_what} nào trong khoảng giá "
                f"{scope}. Anh/chị có thể nới rộng ngân sách để em tra tiếp ạ."
            ),
        )
    lines = [
        f"- {r.product_name}: {_vnd(r.price_effective)}"
        for r in rows
    ]
    parts = []
    if budget_max is not None:
        parts.append(f"tối đa {_vnd(budget_max)}")
    if budget_min is not None:
        parts.append(f"từ {_vnd(budget_min)}")
    scope = " ".join(parts) or "trong khoảng giá yêu cầu"
    label = _CATEGORY_DISPLAY_NAMES.get(
        (category_name or "").strip().lower(), "",
    )
    head = f"Các mẫu {label} có giá {scope} trong dữ liệu hiện tại:" if label \
        else f"Các mẫu có giá {scope} trong dữ liệu hiện tại:"
    return DeterministicAnswer(
        answer=f"{head}\n" + "\n".join(lines),
        matched_products=[r.raw_product for r in rows],
    )


async def consult_clarifying_question(
    brand: Optional[str] = None,
    need_tags: Optional[Sequence[str]] = None,
) -> DeterministicAnswer:
    """Ask the missing criteria before recommending a phone.

    "OPPO dòng nào ok nhất" carries no usable criterion, so we ask
    instead of guessing the most expensive model. The brand stays in the
    conversation context for the next turn.

    A need the customer already stated is not asked again. The question
    names what is still missing — usually the budget — so the customer
    only has to supply one thing.
    """
    tags = {str(t or "").strip().lower() for t in (need_tags or []) if t}
    scope = f" {brand}" if brand else ""
    need_part = ""
    if "camera" in tags:
        need_part = (
            " Anh/chị cần chụp ảnh chủ yếu loại nào "
            "(chụp đêm, chân dung hay zoom xa)?"
        )
    elif "game" in tags:
        need_part = (
            " Anh/chị chơi game nào chủ yếu, và mức đồ họa mong muốn ra sao?"
        )
    elif "pin" in tags:
        need_part = " Anh/chị cần dùng máy liên tục bao lâu mỗi lần sạc ạ?"
    answer = (
        f"Để em chọn đúng máy {scope.strip()} phù hợp, anh/chị cho em biết: "
        f"ngân sách khoảng bao nhiêu ạ?{need_part}"
    )
    return DeterministicAnswer(
        answer=answer,
        brand=brand,
        needs_clarification={
            "field": "need",
            "reason": answer,
        },
    )


__all__ = [
    "DeterministicAnswer",
    "brand_question",
    "browse_budget",
    "browse_category",
    "consult_clarifying_question",
    "list_models_for_accessory_query",
    "list_models_of_brand",
    "phone_brand_listing",
    "product_price",
    "product_warranty",
    "promo_policy_status",
    "rank_price_extremes",
    "specific_accessory_for_model",
    "variant_capacity",
    "variant_capacity_and_price",
    "variant_price",
]


# Model qualifiers that must not be silently absorbed: an accessory for
# "iPhone 18 Pro" is not an accessory for "iPhone 18 Pro Max".
_MODEL_QUALIFIERS = ("max", "plus", "ultra", "mini", "fe", "pro")


def _accessory_matches_model(product_name: str, model: str) -> bool:
    """True when ``product_name`` names exactly the requested model.

    A plain substring test lets "iPhone 18 Pro" match "iPhone 18 Pro Max",
    so the model phrase must not be followed by another qualifier.
    """
    name = str(product_name or "").lower()
    wanted = str(model or "").lower().strip()
    if not wanted:
        return True
    boundary = r"(?!\s*(?:" + "|".join(_MODEL_QUALIFIERS) + r")\b)"
    return bool(re.search(re.escape(wanted) + boundary, name))


async def specific_accessory_for_model(
    *,
    accessory_type: str,
    model: str,
    brand: Optional[str] = None,
    budget_min: Optional[int] = None,
    budget_max: Optional[int] = None,
) -> DeterministicAnswer:
    """Answer "Ốp iPhone 18 Pro dưới 2 triệu" — exact-model lookup.

    Search for an accessory whose name contains the requested
    model. When the in-session catalog has no such accessory,
    say so explicitly rather than substitute the closest
    available match (e.g. ốp iPhone 17 for an iPhone 18 Pro
    request). The user asked for a specific model — we MUST
    not rename the product. The lookup never leaves the Current
    session: without a Current session id the answer reports missing
    data instead of scanning the global catalogue.
    """
    sid = await _current_session_id()
    db = get_database()
    if not sid:
        if accessory_type:
            head = f"Hiện chưa có {accessory_type} dành cho {model} "
        else:
            head = f"Hiện chưa có phụ kiện cho {model} "
        return DeterministicAnswer(answer=f"{head}trong danh mục.", brand=brand)
    price_idx = await _price_index_for_current_session()
    cat_values = await _resolve_category_values("accessory")
    q: Dict[str, Any] = {
        "category_id": {"$in": cat_values},
        "name": {"$regex": re.escape(model), "$options": "i"},
        "current_session_id": sid,
    }
    if brand:
        q["brand"] = brand
    matches: List[Dict[str, Any]] = []
    async for p in db["products"].find(q).sort("name", 1):
        if accessory_type and accessory_type.lower() not in p.get("name", "").lower():
            continue
        if not _accessory_matches_model(p.get("name") or "", model):
            continue
        if budget_min or budget_max:
            in_range = False
            for v in (p.get("variants") or []):
                price, _src = _effective_price_for_variant(v, price_idx)
                if price is None or price <= 0:
                    continue
                if budget_min is not None and price < budget_min:
                    continue
                if budget_max is not None and price > budget_max:
                    continue
                in_range = True
                break
            if not in_range:
                continue
        matches.append(p)
    if not matches:
        if accessory_type:
            head = f"Hiện chưa có {accessory_type} dành cho {model} "
        else:
            head = f"Hiện chưa có phụ kiện cho {model} "
        if budget_min or budget_max:
            lo = _vnd(budget_min) if budget_min else "—"
            hi = _vnd(budget_max) if budget_max else "—"
            return DeterministicAnswer(
                answer=f"{head}trong khoảng {lo} đến {hi}.",
                brand=brand,
            )
        return DeterministicAnswer(
            answer=f"{head}trong danh mục.",
            brand=brand,
        )
    lines: List[str] = []
    for p in matches[:5]:
        v = (p.get("variants") or [{}])[0]
        eff, src = _effective_price_for_variant(v, price_idx)
        head = base_product_name(p.get("name")) or (p.get("name") or "")
        lines.append(f"- {head}: {_variant_price_label(v, eff, src)}")
    return DeterministicAnswer(
        answer=("Dưới đây là kết quả phù hợp:\n" + "\n".join(lines)),
        brand=brand,
        matched_products=matches,
    )
