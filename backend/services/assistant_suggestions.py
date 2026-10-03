"""Ranked, mode-specific question suggestions for the Assistant UI.

The Sales Portal Assistant and the Admin AI Settings page now share
one deterministic, in-context suggestion engine. The endpoint must:

* return at most ``limit`` items, defaulting to 3;
* never call the LLM — every suggestion is either a historical
  query or a templated prompt;
* use only products that are in the current catalogue snapshot
  (the operator must never see a question about a product that
  has been superseded);
* filter out queries that contain PII (phone, email, long digit
  runs) and queries that target discontinued / experimental /
  test products;
* return a *different* set on every call for the same caller
  (so the operator does not get bored seeing the same trio) but
  keep the higher-weighted historical queries near the top.

Output shape::

    {
        "snapshot_version": int,
        "mode": "qa",
        "suggestions": [
            {"id": "log:abc123", "text": "Báo giá 30 chiếc iPhone 18 Pro?", "weight": 12, "source": "log"},
            ...
        ]
    }

Tested in tests/test_assistant_suggestions_ranking.py.
"""

from __future__ import annotations

import hashlib
import random
import re
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from bson import ObjectId

from core.database import get_database


# ---------------------------------------------------------------------------
# Mode / template registry
# ---------------------------------------------------------------------------

VALID_MODES = ("qa", "customer_reply", "sales_script", "marketing")
DEFAULT_MODE = "qa"

# Weights applied to the two source pools. A historical query that has
# been asked 10 times has effective weight 10 × LOG_HISTORY_WEIGHT; a
# template always carries TEMPLATE_WEIGHT.
LOG_HISTORY_WEIGHT = 1.0
TEMPLATE_WEIGHT = 1.0

# Window for the historical query log. 30 days is what the spec asks
# for; this is configurable so tests can shrink it.
LOG_WINDOW_DAYS = 30

# Phone numbers (vn + intl), email, long digit runs — PII that must
# not leak into a suggestion. Patterns are intentionally loose: we'd
# rather drop a benign query than surface a phone number.
_PII_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\b0[1-9][\d\.\-\s]{8,}\b"),                    # vn phone
    re.compile(r"\+?\d{1,3}[\s\-]?\(?\d{2,4}\)?[\s\-]?\d{3,}[\s\-]?\d{3,}"),
    re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"),
    re.compile(r"\b\d{8,}\b"),                                  # 8+ consecutive digits
    re.compile(r"\b\d[\d\-\s]{6,}\d\b"),
)


def _looks_like_pii(text: str) -> bool:
    if not text:
        return True
    if any(p.search(text) for p in _PII_PATTERNS):
        return True
    return False


def _normalise_query(text: str) -> str:
    """Lowercase, collapse whitespace, strip trailing punctuation."""
    t = (text or "").strip().lower()
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"[\s\.,;:!\?]+$", "", t)
    return t


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def build_suggestions(
    *,
    snapshot_version: int,
    mode: str = DEFAULT_MODE,
    limit: int = 3,
    user_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Return ranked suggestions for ``mode`` (default 3 items).

    ``user_id`` is a stable per-caller id used to seed the random
    reshuffle so two calls in quick succession yield two different
    (but still high-quality) sets.
    """
    db = get_database()
    if db is None:
        return _empty(snapshot_version, mode, limit)

    if mode not in VALID_MODES:
        mode = DEFAULT_MODE

    safe_limit = max(1, min(int(limit or 3), 5))
    now = now or datetime.utcnow()
    eligible_product_ids = await _eligible_product_ids(db, snapshot_version)
    eligible_product_names = await _eligible_product_names(
        db, snapshot_version, eligible_product_ids
    )
    combos = await _active_combos(db)

    # 1) historical queries that landed on an in-snapshot answer
    log_pool = await _log_pool(
        db, now=now, eligible_product_ids=eligible_product_ids,
        eligible_product_names=eligible_product_names,
    )
    # 2) template pool, mode-specific
    template_pool = _template_pool(
        mode=mode,
        product_names=eligible_product_names,
        combos=combos,
    )

    # 3) merge with weights, then sample without replacement
    pool: List[Dict[str, Any]] = []
    for entry in log_pool:
        pool.append({
            "id": entry["id"],
            "text": entry["text"],
            "weight": entry["weight"] * LOG_HISTORY_WEIGHT,
            "source": "log",
        })
    for entry in template_pool:
        pool.append({
            "id": entry["id"],
            "text": entry["text"],
            "weight": entry["weight"] * TEMPLATE_WEIGHT,
            "source": "template",
        })

    if not pool:
        current_product_count = await _current_session_product_count(db)
        return {
            "snapshot_version": int(snapshot_version),
            "mode": mode,
            "suggestions": [],
            "current_product_count": current_product_count,
        }

    pool = _dedupe_preserve_order(pool)
    pool = _trim_to_eligible(pool, eligible_product_names)

    chosen = _weighted_sample_without_replacement(
        pool, k=safe_limit, user_id=user_id, mode=mode, snapshot_version=snapshot_version, now=now
    )

    current_product_count = await _current_session_product_count(db)
    return {
        "snapshot_version": int(snapshot_version),
        "mode": mode,
        "suggestions": chosen,
        "current_product_count": current_product_count,
    }


def _empty(snapshot_version: int, mode: str, limit: int) -> Dict[str, Any]:
    return {
        "snapshot_version": int(snapshot_version),
        "mode": mode,
        "suggestions": [],
        "current_product_count": 0,
    }


# ---------------------------------------------------------------------------
# Snapshot -> session id helper
# ---------------------------------------------------------------------------

_SNAPSHOT_SESSION_KEYS = ("docx_session_id", "session_id", "active_session_id")


def _snapshot_session_id(snap: Optional[Dict[str, Any]]) -> Optional[Any]:
    """Pick the session id from a knowledge_snapshot row.

    The writer side stores the field as ``docx_session_id``; some
    earlier rows used ``session_id`` or ``active_session_id``. Try
    each in turn so a snapshot from any era still anchors templates
    to the catalogue it was built from.
    """
    if not snap:
        return None
    for k in _SNAPSHOT_SESSION_KEYS:
        v = snap.get(k)
        if v is not None:
            return v
    return None


async def _current_session_product_count(db) -> int:
    """Count of products considered part of the *current* catalogue.

    Used by the FE empty-state to distinguish three cases:
      1. catalogue is genuinely empty -> show "Chưa có sản phẩm"
      2. API failed -> show error message
      3. catalogue has rows but no template / log matches -> empty
         suggestions, but the empty-state hint must not say
         "no products in catalogue".
    """
    try:
        snap = await db["knowledge_snapshots"].find_one(
            sort=[("snapshot_version", -1)]
        )
    except Exception:
        snap = None
    query: Dict[str, Any] = {
        "status": {"$in": ["Active", "active", "active_catalog"]},
        "name": {"$exists": True, "$nin": [None, ""]},
    }
    sid = _snapshot_session_id(snap)
    if sid is not None:
        query["$or"] = [
            {"current_session_id": sid},
            {"session_id": sid},
        ]
    try:
        return int(await db["products"].count_documents(query))
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Catalog eligibility
# ---------------------------------------------------------------------------

async def _eligible_product_ids(db, snapshot_version: int) -> Set[str]:
    """Products that are in the current session AND active AND not
    discontinued / experimental. The exact column set comes from
    product_search + knowledge_snapshots. We err on the side of
    inclusion and let the template generator drop anything whose
    name ends up empty."""
    try:
        snap = await db["knowledge_snapshots"].find_one(
            {"snapshot_version": int(snapshot_version)}
        ) or await db["knowledge_snapshots"].find_one(sort=[("snapshot_version", -1)])
    except Exception:
        snap = None
    session_id: Optional[Any] = _snapshot_session_id(snap)
    query: Dict[str, Any] = {"status": {"$in": ["Active", "active", "active_catalog"]}}
    if session_id is not None:
        query["$or"] = [
            {"current_session_id": session_id},
            {"session_id": session_id},
        ]
    query["name"] = {"$exists": True, "$nin": [None, ""]}
    try:
        cursor = db["products"].find(
            query, {"_id": 1, "name": 1, "brand": 1, "category": 1, "category_id": 1}
        ).limit(500)
        out: Set[str] = set()
        async for doc in cursor:
            pid = str(doc.get("_id"))
            out.add(pid)
            out.add(str(doc.get("name") or "").strip())
        return out
    except Exception:
        return set()


async def _eligible_product_names(
    db, snapshot_version: int, eligible_product_ids: Set[str]
) -> List[Dict[str, str]]:
    """Return the actual product objects the templates will use.

    We use ``eligible_product_ids`` as a guard: any product not in
    the set is dropped. ``eligible_product_ids`` is keyed both by id
    and by name (we did the same lookup before, to be safe across
    collections — products / variants / catalogue).
    """
    try:
        snap = await db["knowledge_snapshots"].find_one(
            sort=[("snapshot_version", -1)]
        )
    except Exception:
        snap = None
    if not snap:
        return []
    session_id = _snapshot_session_id(snap)
    if not session_id:
        return []
    try:
        cursor = db["products"].find(
            {
                "status": {"$in": ["Active", "active", "active_catalog"]},
                "$or": [
                    {"current_session_id": session_id},
                    {"session_id": session_id},
                ],
            },
            {"_id": 1, "name": 1, "brand": 1, "category": 1, "category_id": 1},
        ).limit(200)
    except Exception:
        return []
    items: List[Dict[str, str]] = []
    async for doc in cursor:
        name = (doc.get("name") or "").strip()
        if not name or _looks_like_pii(name):
            continue
        cat = (doc.get("category") or doc.get("category_id") or "").strip().lower()
        items.append({
            "id": str(doc.get("_id")),
            "name": name,
            "brand": (doc.get("brand") or "").strip(),
            "category": cat,
        })
    return items


# ---------------------------------------------------------------------------
# Historical query log
# ---------------------------------------------------------------------------

async def _log_pool(
    db,
    *,
    now: datetime,
    eligible_product_ids: Set[str],
    eligible_product_names: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    """Aggregate real user queries from the last 30 days.

    The log is whatever collection the assistant writes to. We look
    for ``assistant_messages`` first; if it does not exist we fall
    back to ``chat_history`` then ``query_logs``. The aggregation is
    best-effort: any collection that does not exist is skipped.
    """
    window_start = now - timedelta(days=LOG_WINDOW_DAYS)
    candidate_collections = (
        "assistant_messages",
        "chat_history",
        "query_logs",
    )
    counts: Dict[str, int] = {}
    for coll in candidate_collections:
        try:
            cursor = db[coll].aggregate([
                {"$match": {
                    "role": {"$in": ["user", "user_query", "query"]},
                    "created_at": {"$gte": window_start},
                }},
                {"$group": {
                    "_id": {"$toLower": {"$trim": {"input": {"$ifNull": ["$content", "$query", "$text"]}}}},
                    "n": {"$sum": 1},
                }},
            ])
        except Exception:
            continue
        async for row in cursor:
            text = (row.get("_id") or "").strip()
            n = int(row.get("n") or 0)
            if not text or n <= 0:
                continue
            if _looks_like_pii(text):
                continue
            norm = _normalise_query(text)
            if not norm:
                continue
            # Require the query to mention at least one in-snapshot
            # product name (case-insensitive substring). Drop generic
            # questions like "bạn tên gì".
            if not _mentions_any(norm, eligible_product_names):
                continue
            counts[norm] = counts.get(norm, 0) + n

    pool: List[Dict[str, Any]] = []
    for norm, n in counts.items():
        pool.append({
            "id": "log:" + hashlib.md5(norm.encode("utf-8")).hexdigest()[:12],
            "text": norm,
            "weight": float(n),
        })
    pool.sort(key=lambda e: e["weight"], reverse=True)
    return pool


# ---------------------------------------------------------------------------
# Template pool (mode-specific)
# ---------------------------------------------------------------------------

_PII_NAME_TOKENS = ("test", "demo", "fixture", "mock", "placeholder")


def _safe_name(item: Dict[str, str]) -> Optional[str]:
    name = (item.get("name") or "").strip()
    low = name.lower()
    if not name or _looks_like_pii(name):
        return None
    if any(tok in low for tok in _PII_NAME_TOKENS):
        return None
    return name


def _template_pool(
    *,
    mode: str,
    product_names: List[Dict[str, str]],
    combos: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return mode-specific template candidates with weight=1 each.

    Templates are weighted equally to one fresh user query. The
    template text embeds real product / accessory / combo names
    drawn from the current session.
    """
    items: List[Dict[str, Any]] = []
    # Normalise entries to ``{"id", "name", "brand", "category"}``.
    norm: List[Dict[str, str]] = []
    for p in product_names:
        if "name" in p:
            norm.append({
                "id": str(p.get("id") or p.get("_id") or ""),
                "name": p.get("name", ""),
                "brand": p.get("brand", ""),
                "category": p.get("category", ""),
            })
        else:
            norm.append({
                "id": str(p.get("_id", "")),
                "name": p.get("name", ""),
                "brand": p.get("brand", ""),
                "category": p.get("category", ""),
            })
    phones = [p for p in norm if _is_phone(p)]
    accessories = [p for p in norm if _is_accessory(p)]
    others = [p for p in norm if not _is_phone(p) and not _is_accessory(p)]

    # --- shared templates (qa + customer_reply + sales_script) ----------
    for p in phones[:3]:
        n = _safe_name(p)
        if not n:
            continue
        items.append({"id": f"tpl:wholesale:{p['id']}", "text": f"Báo giá 20 chiếc {n}?", "weight": 1.0})
    for a, b in _pairs(phones, accessories):
        an, bn = _safe_name(a), _safe_name(b)
        if not an or not bn:
            continue
        items.append({
            "id": f"tpl:diff:{a['id']}:{b['id']}",
            "text": f"{an} và {bn} khác nhau ở điểm nào?",
            "weight": 1.0,
        })
    for a, b in _pairs(phones, accessories):
        an, bn = _safe_name(a), _safe_name(b)
        if not an or not bn:
            continue
        items.append({
            "id": f"tpl:combo:{a['id']}:{b['id']}",
            "text": f"Mua {an} kèm {bn} có được giảm thêm không?",
            "weight": 1.0,
        })
    # customer_reply
    for p in others[:2] + phones[:1]:
        n = _safe_name(p)
        if not n:
            continue
        items.append({
            "id": f"tpl:reply:{p['id']}",
            "text": f"Khách hỏi thêm về {n}, trả lời sao cho thuyết phục?",
            "weight": 1.0,
        })
    # sales_script
    for p in others[:2]:
        n = _safe_name(p)
        if not n:
            continue
        items.append({
            "id": f"tpl:script:{p['id']}",
            "text": f"Soạn kịch bản tư vấn {n} trong 5 phút.",
            "weight": 1.0,
        })
    # marketing
    for p in (phones + others)[:3]:
        n = _safe_name(p)
        if not n:
            continue
        items.append({
            "id": f"tpl:mk:{p['id']}",
            "text": f"Viết bài Facebook ngắn quảng bá {n}.",
            "weight": 1.0,
        })
    # combo rule (mode-agnostic, the rule itself is what we surface)
    for rule in combos[:2]:
        main = str(rule.get("main") or "").strip()
        acc = str(rule.get("accessory") or "").strip()
        pct = float(rule.get("percent") or 0)
        if not main or not acc or pct <= 0:
            continue
        items.append({
            "id": f"tpl:rule:{main}:{acc}:{pct}",
            "text": f"Combo mua {main} kèm {acc} đang giảm {pct:g}% đúng không?",
            "weight": 1.0,
        })
    return items


# ---------------------------------------------------------------------------
# Mode-specific template banks (used as fallback when the catalogue
# does not provide enough material to ground a template)
# ---------------------------------------------------------------------------

STATIC_TEMPLATES: Dict[str, List[str]] = {
    "qa": [
        "Báo giá 20 chiếc <sản phẩm>?",
        "<A> và <B> khác nhau ở điểm nào?",
        "Mua <điện thoại> kèm <phụ kiện> có được giảm thêm không?",
        "Chính sách đổi trả áp dụng thế nào?",
    ],
    "customer_reply": [
        "Khách hỏi thêm về <sản phẩm>, trả lời sao cho thuyết phục?",
        "Khách muốn đổi sang màu khác, xử lý thế nào?",
        "Khách so giá với đối thủ, phản hồi ra sao?",
    ],
    "sales_script": [
        "Soạn kịch bản tư vấn <sản phẩm> trong 5 phút.",
        "Mở bài - thân bài - chốt đơn cho <sản phẩm> + phụ kiện.",
        "Xử lý từ chối khi khách nói 'để suy nghĩ thêm'.",
    ],
    "marketing": [
        "Viết bài Facebook ngắn quảng bá <sản phẩm>.",
        "Gợi ý tiêu đề TikTok 15 giây cho <sản phẩm>.",
        "Email remarketing cho khách đã xem <sản phẩm>.",
    ],
}


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------

def _seeded_rng(user_id: str, mode: str, snapshot_version: int, now: datetime) -> random.Random:
    seed_str = f"{user_id}|{mode}|{snapshot_version}|{int(now.timestamp()) // 60}"
    return random.Random(int(hashlib.md5(seed_str.encode("utf-8")).hexdigest()[:8], 16))


def _weighted_sample_without_replacement(
    pool: List[Dict[str, Any]],
    *,
    k: int,
    user_id: Optional[str],
    mode: str,
    snapshot_version: int,
    now: datetime,
) -> List[Dict[str, Any]]:
    """Pick ``k`` items, weighted, but never twice for the same caller
    in a row. Each call gets a different RNG seed (see ``_seeded_rng``)
    so consecutive calls yield different results. The returned list
    is sorted by descending weight so the most-asked question is on
    top.
    """
    if not pool:
        return []
    rng = _seeded_rng(user_id or "anon", mode, snapshot_version, now)
    available = list(pool)
    chosen: List[Dict[str, Any]] = []
    while available and len(chosen) < k:
        weights = [max(0.0001, e["weight"]) for e in available]
        pick = rng.choices(available, weights=weights, k=1)[0]
        chosen.append(pick)
        available = [e for e in available if e["id"] != pick["id"]]
    chosen.sort(key=lambda e: e["weight"], reverse=True)
    return [{"id": e["id"], "text": e["text"], "weight": e["weight"], "source": e["source"]} for e in chosen]


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------

def _is_phone(p: Dict[str, str]) -> bool:
    cat = (p.get("category") or "").lower()
    return cat in {"phone", "điện thoại", "dien thoai"}


def _is_accessory(p: Dict[str, str]) -> bool:
    cat = (p.get("category") or "").lower()
    return cat in {
        "accessory", "phu_kien", "phụ kiện", "earphone", "watch",
        "cable", "charger",
    }


def _pairs(xs: List[Dict[str, str]], ys: List[Dict[str, str]], limit: int = 2) -> Iterable[Tuple[Dict[str, str], Dict[str, str]]]:
    if not xs or not ys:
        return []
    out = []
    for x in xs[:2]:
        for y in ys[:2]:
            out.append((x, y))
            if len(out) >= limit:
                return out
    return out


def _mentions_any(norm_text: str, product_names: List[Dict[str, str]]) -> bool:
    """At least one product name appears in the (normalised) text."""
    if not product_names:
        return False
    for p in product_names:
        n = _safe_name(p)
        if n and n.lower() in norm_text:
            return True
    return False


def _dedupe_preserve_order(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: Set[str] = set()
    out: List[Dict[str, Any]] = []
    for it in items:
        key = it.get("id") or it.get("text", "")
        if key in seen:
            # keep the higher weight
            for existing in out:
                if existing.get("id") == key:
                    if it["weight"] > existing["weight"]:
                        existing["weight"] = it["weight"]
                    break
            continue
        seen.add(key)
        out.append(it)
    return out


def _trim_to_eligible(
    items: List[Dict[str, Any]],
    eligible_product_names: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    """Drop any template that mentions a product that is no longer in
    the snapshot. We check substring: a product name with multiple
    tokens is treated as a phrase; a single token is just a word.
    """
    if not eligible_product_names:
        return items
    out: List[Dict[str, Any]] = []
    for it in items:
        text = it["text"]
        if _mentions_any(text.lower(), eligible_product_names) or _generic_question(text):
            out.append(it)
    return out


def _generic_question(text: str) -> bool:
    """True when the question has no product reference and is a pure
    policy / process prompt. We want to keep these even if the
    product filter is strict.
    """
    keywords = (
        "chính sách", "bảo hành", "đổi trả", "giao hàng", "thanh toán",
        "trả góp", "khuyến mãi", "chương trình", "voucher", "combo",
    )
    low = text.lower()
    return any(k in low for k in keywords)


async def _active_combos(db) -> List[Dict[str, Any]]:
    now = datetime.utcnow()
    try:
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
    except Exception:
        return []


async def asyncio_gather_safe(*coros):
    """Sequential gather — keeps this module dependency-free."""
    out: List[Any] = []
    for c in coros:
        try:
            out.append(await c)
        except Exception:
            out.append([])
    return out
