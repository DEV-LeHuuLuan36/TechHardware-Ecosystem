"""Session-scoped catalog query service.

Single source of truth for product-level facts used by both
``api/v1/assistant.py`` (live) and the deterministic helpers in
``services/context_assembly/deterministic.py``. The service is
session-scoped, brand-scoped on demand, and SKUs are flattened so
each variant stands on its own row — that is the row resolution
required for max/min/top-N and for budget/variant-aware filters.

Reused by:
  * ``api.v1.assistant._run_ask_pipeline`` for grouping/ranking
    short-circuits (master context §III.4 + §IV).
  * ``services.context_assembly.deterministic.brand_question`` for
    category-scoped brand listings (master context §III.2).
  * Tests under ``backend/tests/test_catalog_query.py``.

Design rules from master context §IV:
  * The current DOCX session id (NOT knowledge snapshot id) is the
    authoritative scope. Products lacking ``current_session_id`` or
    matching a different session are excluded.
  * Every price reading is the EFFECTIVE price (in-window
    ``price_lists.promo_price`` → ``list_price`` → variant's stored
    price), see :func:`_effective_price_for_variant`.
  * Variant pricing is NEVER lumped together — a SKU with price
    30.000.000đ does not borrow the higher or lower price of a
    sibling SKU sharing the same parent product.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from bson import ObjectId

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------


@dataclass
class FlatVariant:
    """One row of the flattened SKU table.

    The flat row keeps the parent product id/name/brand/category around
    so a deterministic answer can reference the full product without a
    second round-trip to Mongo.
    """
    variant_sku: str
    product_id: str
    product_name: str
    brand: str
    category_id: str
    category_name: str
    storage: Optional[str] = None
    color: Optional[str] = None
    region: Optional[str] = None
    price_effective: Optional[float] = None
    price_source: str = "fallback"
    price_list: Optional[float] = None
    price_promo: Optional[float] = None
    stock_qty: Optional[int] = None
    warranty_months: Optional[int] = None
    specs: Dict[str, Any] = field(default_factory=dict)
    raw_product: Dict[str, Any] = field(default_factory=dict)
    raw_variant: Dict[str, Any] = field(default_factory=dict)

    @property
    def display_label(self) -> str:
        """Human-friendly one-line description of the variant.

        The label includes storage and colour when present so
        callers can answer "iPhone 18 Pro nào, bao nhiêu?" without
        touching the raw dicts.
        """
        bits: List[str] = []
        if self.storage and self.storage != "—":
            bits.append(self.storage)
        if self.color:
            bits.append(self.color)
        head = " · ".join(bits) if bits else "phiên bản tiêu chuẩn"
        return head


@dataclass
class QuerySummary:
    """A compact payload the caller can compose a deterministic answer from.

    ``picked`` is the chosen variant for max/min/top-1 questions;
    ``ranking`` is the full sorted subset (length = ``limit``) for
    top-N. ``product_count``/``sku_count`` describe the population
    the decision was made over.
    """
    intent: str
    criteria: Dict[str, Any] = field(default_factory=dict)
    picked: Optional[FlatVariant] = None
    ranking: List[FlatVariant] = field(default_factory=list)
    product_count: int = 0
    sku_count: int = 0
    scoped_count: int = 0
    explanation: str = ""


# ---------------------------------------------------------------------------
# Session + category helpers (mirrors deterministic layer)
# ---------------------------------------------------------------------------


async def _current_docx_session_id() -> Optional[str]:
    """Return the ObjectId of the DOCX session whose status is Current.

    Returns ``None`` when no current session exists, in which case the
    service refuses to answer categorical questions (master context §I.4).
    """
    try:
        from core.database import get_database
        db = get_database()
        if db is None:
            return None
        row = await db["docx_sessions"].find_one({"status": "Current"})
        if row and row.get("_id"):
            return str(row["_id"])
    except Exception as exc:
        logger.warning("catalog_query._current_docx_session_id: %s", exc)
    return None


async def _category_index() -> Dict[str, str]:
    """Return ``{category_id: name}`` for every category row.

    Cached only by virtue of being tiny (≤ 20 rows). Re-fetched on
    every call so a hot-reload of categories propagates immediately.
    """
    out: Dict[str, str] = {}
    try:
        from core.database import get_database
        db = get_database()
        if db is None:
            return out
        async for c in db["categories"].find():
            name = c.get("name") or ""
            out[str(c.get("_id") or "")] = name
    except Exception as exc:
        logger.warning("catalog_query._category_index: %s", exc)
    return out


# Categories the deterministic layer treats as "phones" — kept in
# sync with ``deterministic._resolve_category_values("phone")``.
_PHONE_CATEGORY_ALIASES = (
    "điện thoại", "dien thoai", "phone",
)

#: Maps the normaliser's canonical category keys onto the names the
#: ``categories`` collection actually stores. Without this the ranking
#: path received ``"phone"``, matched no category row, and reported
#: "không tìm thấy sản phẩm" while the catalogue held 41 phones.
_CATEGORY_NAME_ALIASES: Dict[str, Tuple[str, ...]] = {
    "phone": ("điện thoại", "dien thoai", "phone"),
    "tablet": ("máy tính bảng", "may tinh bang", "tablet"),
    "laptop": ("laptop", "macbook"),
    "watch": ("đồng hồ", "dong ho", "watch"),
    "earphone": ("tai nghe", "earphone", "airpods"),
    "charger": ("sạc & cáp", "sạc", "cáp", "charger"),
    "case": ("ốp lưng", "op lung", "ốp"),
}


def _category_name_candidates(category_name: str) -> Tuple[str, ...]:
    """Return every stored category name that ``category_name`` may mean."""
    key = (category_name or "").strip().lower()
    if key in _CATEGORY_NAME_ALIASES:
        return _CATEGORY_NAME_ALIASES[key]
    return (category_name,)


def _category_is_phone(name: str) -> bool:
    if not name:
        return False
    n = name.strip().lower()
    return any(alias in n for alias in _PHONE_CATEGORY_ALIASES)


def _category_is_accessory_like(name: str) -> bool:
    """True for categories that should NOT match the "điện thoại" filter.

    Accessories under brands like Apple live in "Tai nghe", "Ốp
    lưng", "Sạc & Cáp", "Thiết bị định vị" — never under "Điện
    thoại". Hỏi "Apple có hãng điện thoại nào" must return ONLY
    rows whose category is one of the phone categories.
    """
    if _category_is_phone(name):
        return False
    return True


# ---------------------------------------------------------------------------
# Price index (mirrors deterministic._effective_price_for_variant)
# ---------------------------------------------------------------------------


_PRICE_INDEX: Dict[str, Dict[str, Dict[str, Any]]] = {}
_PRICE_INDEX_SESSION: Optional[str] = None


def _aware(dt: Any) -> Optional[datetime]:
    if dt is None:
        return None
    if isinstance(dt, datetime) and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def _price_index_for_session(sid: str) -> Dict[str, Dict[str, Any]]:
    """Return ``{variant_sku: price_dict}`` for the given DOCX session.

    Mirrors ``services.context_assembly.deterministic._price_index_for_current_session``
    but takes the session id explicitly (the route layer already
    knows it).
    """
    global _PRICE_INDEX_SESSION, _PRICE_INDEX
    if _PRICE_INDEX_SESSION == sid and sid in _PRICE_INDEX:
        return _PRICE_INDEX[sid]
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from core.database import get_database
        db = get_database()
        if db is None:
            return out
        now = datetime.now(timezone.utc)
        async for pl in db["price_lists"].find({
            "session_id": sid,
            "status": "Approved",
        }):
            sku = pl.get("variant_sku")
            if not sku:
                continue
            f = _aware(pl.get("effective_from"))
            t = _aware(pl.get("effective_to"))
            in_window = True
            if f is not None and now < f:
                in_window = False
            if t is not None and now > t:
                in_window = False
            out[sku] = {
                "list_price": pl.get("list_price"),
                "promo_price": pl.get("promo_price"),
                "in_window": in_window,
            }
    except Exception as exc:
        logger.warning("catalog_query._price_index_for_session(%s): %s", sid, exc)
    _PRICE_INDEX_SESSION = sid
    _PRICE_INDEX[sid] = out
    return out


def _effective_price_for_variant(
    variant: Dict[str, Any],
    price_idx: Dict[str, Dict[str, Any]],
) -> Tuple[Optional[float], str, Optional[float], Optional[float]]:
    """Same priority as ``deterministic._effective_price_for_variant``.

    Returns ``(effective_price, source, list_price, promo_price)``.
    """
    sku = variant.get("variant_sku")
    rec = price_idx.get(sku) if sku else None
    raw = variant.get("price")
    try:
        raw_f = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        raw_f = None
    list_p: Optional[float] = None
    promo_p: Optional[float] = None
    if rec and rec.get("in_window"):
        try:
            list_p = float(rec.get("list_price")) if rec.get("list_price") is not None else None
        except (TypeError, ValueError):
            list_p = None
        try:
            promo_p = float(rec.get("promo_price")) if rec.get("promo_price") is not None else None
        except (TypeError, ValueError):
            promo_p = None
        if promo_p is not None and promo_p > 0:
            return promo_p, "promo", list_p, promo_p
        if list_p is not None and list_p > 0:
            return list_p, "list", list_p, promo_p
    if raw_f is not None and raw_f > 0:
        return raw_f, "fallback", raw_f, None
    return None, "fallback", raw_f, None


def invalidate_price_index() -> None:
    """Clear the price cache. Exposed for tests / admin reload."""
    global _PRICE_INDEX_SESSION, _PRICE_INDEX
    _PRICE_INDEX_SESSION = None
    _PRICE_INDEX = {}


# ---------------------------------------------------------------------------
# Flattening: products → FlatVariant rows
# ---------------------------------------------------------------------------


def _name_matches_diacritics(haystack: str, needle: str) -> bool:
    """Diacritics-stripped substring match — used for defensive fallback only.

    Most callers go through ``__fetch_products`` with structured brand
    / category filters; the bare string match is only a safety net for
    the few callers that pass a generic search term.
    """
    def strip(s: str) -> str:
        out = []
        for ch in (s or "").lower():
            if ch in ("đ", "Đ", "𝓭"):
                out.append("d")
            elif 0x1EA0 <= ord(ch) <= 0x1EF9:
                # Combining diacritics U+1EA0 – U+1EF9 map to ASCII base letters.
                # We rewrite only ones we care about below.
                continue
            elif ch in "ạấầậẹếềọốộợụứừ":
                out.append({"ạ": "a", "ấ": "a", "ầ": "a", "ậ": "a",
                             "ẹ": "e", "ế": "e", "ề": "e",
                             "ọ": "o", "ố": "o", "ộ": "o", "ợ": "o",
                             "ụ": "u", "ứ": "u", "ừ": "u"}.get(ch, ch))
            else:
                out.append(ch)
        return "".join(out)
    return strip(needle) in strip(haystack)


async def fetch_products(
    *,
    brand: Optional[str] = None,
    category_name: Optional[str] = None,
    search: Optional[str] = None,
    include_statuses: Sequence[str] = ("Active",),
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Return ``(products, session_id)`` scoped to the current DOCX session.

    ``category_name`` matches by case-insensitive substring on the
    categories collection so the same helper covers "Điện thoại",
    "Tai nghe", "Phụ kiện" etc. Pass ``None`` for no category filter.
    Returns an empty list with the session_id when no current session
    exists so callers can render a polite refusal.
    """
    sid = await _current_docx_session_id()
    if not sid:
        return [], None
    from core.database import get_database
    db = get_database()
    if db is None:
        return [], sid
    cat_index = await _category_index()
    q: Dict[str, Any] = {"current_session_id": sid}
    if include_statuses:
        if len(include_statuses) == 1:
            q["status"] = include_statuses[0]
        else:
            q["status"] = {"$in": list(include_statuses)}
    if brand:
        q["brand"] = {"$regex": f"^{brand}$", "$options": "i"}
    if category_name:
        candidates = _category_name_candidates(category_name)
        wanted_ids = [
            cid for cid, cname in cat_index.items()
            if any(c.lower() in (cname or "").lower() for c in candidates)
        ]
        if not wanted_ids:
            return [], sid
        q["category_id"] = {"$in": wanted_ids}
    cursor = db["products"].find(q)
    products: List[Dict[str, Any]] = []
    async for p in cursor:
        products.append(p)
        p["_category_name"] = cat_index.get(str(p.get("category_id") or ""), "")
    if search:
        # Post-filter by name substring (diacritics-tolerant) so the
        # helper also covers keyword-style searches without forcing
        # callers to use a separate code path.
        needle = search.strip().lower()
        products = [
            p for p in products
            if needle in (p.get("name") or "").lower()
            or _name_matches_diacritics(p.get("name") or "", search)
        ]
    return products, sid


async def flatten_variants(
    products: Iterable[Dict[str, Any]],
    *,
    price_idx: Dict[str, Dict[str, Any]],
) -> List[FlatVariant]:
    """Turn product docs into one FlatVariant per catalogue variant row.

    Variants with no usable price (missing or non-positive) are KEPT
    with ``price_effective=None`` so callers can decide whether to
    surface them or drop them; that is important because
    "Điện thoại có giá cao nhất" must still be answerable on the
    set of variants that DO have a price while a guarded message
    tells the user the universe size.
    """
    out: List[FlatVariant] = []
    for p in products:
        product_id = str(p.get("_id") or p.get("id") or "")
        name = p.get("name") or "?"
        brand = p.get("brand") or "?"
        category_id = str(p.get("category_id") or "")
        category_name = p.get("_category_name") or category_id
        for v in (p.get("variants") or []):
            if not isinstance(v, dict):
                continue
            eff, src, list_p, promo_p = _effective_price_for_variant(v, price_idx)
            warranty = v.get("warranty_months")
            try:
                warranty_i = int(warranty) if warranty is not None else None
            except (TypeError, ValueError):
                warranty_i = None
            try:
                stock_i = int(v.get("stock_qty")) if v.get("stock_qty") is not None else None
            except (TypeError, ValueError):
                stock_i = None
            out.append(FlatVariant(
                variant_sku=str(v.get("variant_sku") or ""),
                product_id=product_id,
                product_name=name,
                brand=brand,
                category_id=category_id,
                category_name=category_name,
                storage=(str(v.get("storage") or "").strip() or None),
                color=(str(v.get("color") or "").strip() or None),
                region=(str(v.get("region") or "").strip() or None),
                price_effective=eff,
                price_source=src,
                price_list=list_p,
                price_promo=promo_p,
                stock_qty=stock_i,
                warranty_months=warranty_i,
                specs=dict(v.get("specs") or {}),
                raw_product=p,
                raw_variant=v,
            ))
    return out


# ---------------------------------------------------------------------------
# Public ranking / listing helpers
# ---------------------------------------------------------------------------


async def rank_by_price(
    *,
    brand: Optional[str] = None,
    category_name: Optional[str] = None,
    direction: str = "desc",
    limit: int = 1,
    in_stock_only: bool = False,
    group_by: str = "model",
) -> QuerySummary:
    """Return the top-N (or bottom-N) priced variants in the session.

    Used for master context §IV: ranking must consider the WHOLE set
    of eligible variants, not a keyword-search shortlist. ``limit=1``
    means "mắc nhất / rẻ nhất"; ``limit=3`` means "3 máy giá cao nhất".

    ``direction`` is "desc" for max ("mắc", "đắt", "cao nhất") and
    "asc" for min ("rẻ", "thấp nhất").

    ``group_by`` decides what one "row" of the ranking is:

    * ``"model"`` — one row per catalogue product (its best-priced
      variant). "3 mẫu điện thoại" must yield three DIFFERENT models,
      not three SKUs of the same phone.
    * ``"sku"`` — one row per variant. Used when the customer asks
      for SKUs / configurations explicitly.

    Variants without a usable price are KEPT in the totals but
    EXCLUDED from the comparison set so we don't accidentally pick
    a "no price" row as the answer.
    """
    sid = await _current_docx_session_id()
    summary = QuerySummary(
        intent=f"rank_price_{direction}",
        criteria={"brand": brand, "category_name": category_name,
                  "limit": limit, "in_stock_only": in_stock_only,
                  "group_by": group_by},
        product_count=0, sku_count=0, scoped_count=0,
    )
    if not sid:
        summary.explanation = (
            "Chưa có phiên DOCX 'Current' nào được duyệt — "
            "không thể xếp hạng sản phẩm."
        )
        return summary
    products, _ = await fetch_products(
        brand=brand, category_name=category_name,
    )
    price_idx = await _price_index_for_session(sid)
    rows = await flatten_variants(products, price_idx=price_idx)
    summary.product_count = len({r.product_id for r in rows})
    summary.sku_count = len(rows)
    if in_stock_only:
        rows = [r for r in rows if (r.stock_qty or 0) > 0]
    priced = [r for r in rows if r.price_effective is not None and r.price_effective > 0]
    summary.scoped_count = len(rows)
    if not priced:
        summary.explanation = (
            "Không tìm thấy sản phẩm nào có thông tin giá trong tập "
            "đang xét — không thể xếp hạng."
        )
        return summary
    priced.sort(
        key=lambda r: (-r.price_effective if direction == "desc" else r.price_effective,
                       r.product_name, r.variant_sku),
    )
    if group_by == "model":
        priced = _group_by_model(priced, direction=direction)
    summary.ranking = priced[:max(1, int(limit or 1))]
    summary.picked = summary.ranking[0] if summary.ranking else None
    return summary


def _group_by_model(
    rows: List[FlatVariant],
    *,
    direction: str,
) -> List[FlatVariant]:
    """Keep one row per catalogue product (the extreme-priced variant).

    "3 mẫu điện thoại đắt nhất" must return three DIFFERENT models, so
    the variants of one product are collapsed into that product's
    extreme row before the top-N cut is taken. The grouping key is the
    product id — a schema field, not a string split of the name.
    """
    best: Dict[str, FlatVariant] = {}
    for r in rows:
        current = best.get(r.product_id)
        if current is None:
            best[r.product_id] = r
            continue
        better = (
            r.price_effective > current.price_effective
            if direction == "desc"
            else r.price_effective < current.price_effective
        )
        if better:
            best[r.product_id] = r
    grouped = list(best.values())
    grouped.sort(
        key=lambda r: (-r.price_effective if direction == "desc" else r.price_effective,
                       r.product_name, r.variant_sku),
    )
    return grouped


async def list_phone_brands() -> List[str]:
    """Distinct brand names for products that live in the phone category.

    Used for §III.2 "có hãng điện thoại nào" — accessories and
    chargers under the same brand label must NOT bleed into the
    answer.
    """
    out: List[str] = []
    products, _ = await fetch_products(category_name="điện thoại")
    seen: set[str] = set()
    for p in products:
        brand = str(p.get("brand") or "").strip()
        if not brand or brand.lower() in seen:
            continue
        seen.add(brand.lower())
        out.append(brand)
    return out


async def list_products_for_brand(
    *,
    brand: str,
    category_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return in-session products of ``brand`` optionally narrowed by category.

    Used by Stage 4's brand listing when the user asked
    "Samsung có điện thoại nào?" — the same product collection must
    be returned rather than letting the LLM guess from a snapshot.
    """
    products, _ = await fetch_products(
        brand=brand, category_name=category_name,
    )
    return products
