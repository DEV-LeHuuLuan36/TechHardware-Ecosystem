"""T3.1 — GIAI ĐOẠN 1: ExtractEntities(q).

Pure, sync, deterministic. Given a Vietnamese sales query, extract:

    product_keywords  — short tokens likely to be product mentions
    sku_mentions      — literal SKU strings
    qty               — quantity if the user wrote a number
    intents           — what the user wants to know

If nothing useful can be extracted, returns :meth:`Entities.empty`
so the caller (BR-08) can short-circuit with ``NO_DATA`` and skip the
LLM call entirely.

Design note
-----------
PHAN_TICH_THIET_KE_v2.md §7.3 GIAI ĐOẠN 1 is intentionally vague: it
says "luật + LLM". We go pure-rule here (no LLM extraction) for two
reasons:

1. The LLM extractor would be a second LLM call before the main one,
   doubling latency — and NFR-01 demands TTFT p95 ≤ 8s.
2. The Rule Engine below is the ground truth for the answer; if the
   extractor misses a product keyword, the F-block still has it
   (because the F-block renders facts for every BuildItem, and we
   fall back to keyword-less "all-products" mode when no keywords
   are extracted).

When the rule-based extractor proves insufficient in production we
can layer an LLM extractor on top; the public ``Entities`` shape is
stable so the swap is cheap.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class IntentKind(str, Enum):
    """Why is the user asking? Drives which facts the F-block needs."""

    COMPATIBILITY = "compatibility"   # "X có vừa Y không"
    PRICING = "pricing"               # "giá", "bao nhiêu", "chiết khấu"
    WARRANTY = "warranty"             # "bảo hành", "đổi trả"
    STOCK = "stock"                   # "còn hàng", "tồn kho"
    ACCESSORY = "accessory"           # "ốp", "cáp", "sạc", "dây đeo"
    UNKNOWN = "unknown"


@dataclass
class Entities:
    """Output of GIAI ĐOẠN 1.

    A ``Entities`` with every field empty/zero/``[UNKNOWN]`` represents
    a query the system cannot route — callers MUST treat this as
    ``NO_DATA`` and not invoke the LLM (BR-08).
    """

    product_keywords: List[str] = field(default_factory=list)
    sku_mentions: List[str] = field(default_factory=list)
    qty: int = 1
    intents: List[IntentKind] = field(default_factory=lambda: [IntentKind.UNKNOWN])
    raw_query: str = ""

    @property
    def has_signal(self) -> bool:
        """True when the extractor can route the query.

        Strong signals (SKU, real IntentKind, or known product keyword)
        are required. Bare long tokens without an explicit intent — e.g.
        user typing random English fragments — do NOT count as signal;
        they would force the CAA pipeline down a futile path and waste
        a snapshot round-trip.
        """
        if self.sku_mentions:
            return True
        if any(i != IntentKind.UNKNOWN for i in self.intents):
            return True
        # A product keyword recognised by our generic-noun regex is
        # also a reliable signal (it matches a real product type).
        return any(self._is_real_product_keyword(k) for k in self.product_keywords)

    @staticmethod
    def _is_real_product_keyword(keyword: str) -> bool:
        """A keyword is real if it's a known product noun (from the
        extractor's _GENERIC_NOUNS regex), not just any 4+ char token.

        We detect that by checking the keyword against the same regex
        used during extraction — kept in sync by living in the same
        module.
        """
        from services.context_assembly.extractor import _GENERIC_NOUNS
        return bool(_GENERIC_NOUNS.fullmatch(keyword.lower()))

    @classmethod
    def empty(cls, raw_query: str = "") -> "Entities":
        return cls(raw_query=raw_query)


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

#: SKU literals — e.g. SKU-IP18-256-BLK-VN, SKU-AC-OP-MAG-IP18
_SKU_RE = re.compile(r"\bSKU-[A-Z0-9][A-Z0-9_\-]{2,}\b", re.IGNORECASE)

#: Quantity phrased in Vietnamese sales style.
_QTY_PATTERNS = [
    re.compile(r"\b(\d{1,5})\s*(chiếc|bộ|cái|sp|sản\s*phẩm|máy|đôi)\b", re.IGNORECASE),
    re.compile(r"\bs[ốo]?\s*l[ưu][ợo]ng\s*[:=]?\s*(\d{1,5})\b", re.IGNORECASE),
    re.compile(r"\bmua\s*(\d{1,5})\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,5})\s*(đơn|đơn\s*vị)\b", re.IGNORECASE),
]

#: Intent keywords — Vietnamese surface forms.
_INTENT_KEYWORDS: dict = {
    IntentKind.COMPATIBILITY: ["tương thích", "vừa", "hợp", "dùng được", "chạy được"],
    IntentKind.PRICING: ["giá", "bao nhiêu", "chiết khấu", "khuyến mãi", "giảm giá", "báo giá", "thành tiền"],
    IntentKind.WARRANTY: ["bảo hành", "đổi trả", "lỗi", "1 đổi 1"],
    IntentKind.STOCK: ["còn hàng", "tồn kho", "sẵn", "giao ngay"],
    IntentKind.ACCESSORY: ["ốp", "cáp", "sạc", "dây đeo", "adapter", "tai nghe", "bao da"],
}

#: Generic product word filter — drop stopwords so we don't index "của"/"có".
_PRODUCT_STOPWORDS = {
    "có", "không", "là", "của", "và", "một", "những", "cái", "chiếc", "bộ",
    "cho", "tôi", "mình", "em", "anh", "chị", "bạn", "khách", "hàng",
    "trong", "ngoài", "trên", "dưới", "với", "để", "khi", "nào", "sao",
    "thì", "là", "sẽ", "đã", "đang", "rất", "quá", "nhé", "ạ", "vậy",
    "ở", "đến", "từ", "nên", "thế", "thêm", "bao", "nhiêu", "gì",
}

#: Generic product nouns — useful as fall-back keywords when no SKU is present.
_GENERIC_NOUNS = re.compile(
    r"\b(iphone|ipad|macbook|laptop|watch|dong_ho|đồng\s*hồ|tai\s*nghe|"
    r"ốp|sạc|cáp|dây\s*đeo|máy\s*tính|điện\s*thoại|máy\s*tính\s*bảng)\b",
    re.IGNORECASE,
)


def _detect_qty(text: str) -> int:
    """Return the first positive integer quantity mentioned in ``text``."""
    for pat in _QTY_PATTERNS:
        m = pat.search(text)
        if m:
            try:
                n = int(m.group(1))
                if n >= 1:
                    return n
            except (ValueError, IndexError):
                continue
    return 1


def _detect_skus(text: str) -> List[str]:
    """Return SKU literals as written by the user (upper-cased for matching)."""
    return [m.group(0).upper() for m in _SKU_RE.finditer(text)]


def _detect_intents(text: str) -> List[IntentKind]:
    """Return all intents whose Vietnamese keyword appears in ``text``."""
    found: List[IntentKind] = []
    lowered = text.lower()
    for intent, kws in _INTENT_KEYWORDS.items():
        for kw in kws:
            if kw in lowered:
                found.append(intent)
                break
    return found or [IntentKind.UNKNOWN]


def _extract_product_keywords(text: str, *, exclude: Optional[List[str]] = None) -> List[str]:
    """Return a de-duplicated list of product-related keywords.

    Strategy:
        1. Pull SKU literals first (they are exact matches).
        2. Pull generic nouns (iphone, ốp, ...).
        3. Pull long tokens (length >= 4) that aren't stopwords.
    """
    keywords: List[str] = []
    seen: set = set()
    exclude = set(s.lower() for s in (exclude or []))

    # 1. SKUs always come along.
    for sku in _detect_skus(text):
        if sku.lower() not in seen and sku.lower() not in exclude:
            keywords.append(sku)
            seen.add(sku.lower())

    # 2. Generic nouns.
    for m in _GENERIC_NOUNS.finditer(text):
        kw = m.group(0).lower()
        if kw not in seen and kw not in exclude:
            keywords.append(kw)
            seen.add(kw)

    # 3. Long tokens (model numbers, brand names).
    for token in re.findall(r"\b[A-Za-z0-9]{4,}\b", text):
        t = token.lower()
        if t in _PRODUCT_STOPWORDS:
            continue
        if t in seen or t in exclude:
            continue
        keywords.append(token)
        seen.add(t)

    return keywords


def extract(query: str) -> Entities:
    """Public entry: extract entities from a Vietnamese sales query.

    Pure function. Safe to call from sync code.
    """
    if not query or not query.strip():
        return Entities.empty(raw_query=query or "")

    raw = query.strip()
    skus = _detect_skus(raw)
    # Exclude SKUs from the keyword filter (they are already captured).
    keywords = _extract_product_keywords(raw, exclude=skus)
    intents = _detect_intents(raw)
    qty = _detect_qty(raw)

    ent = Entities(
        product_keywords=keywords,
        sku_mentions=skus,
        qty=qty,
        intents=intents,
        raw_query=raw,
    )
    if not ent.has_signal:
        return Entities.empty(raw_query=raw)
    return ent
