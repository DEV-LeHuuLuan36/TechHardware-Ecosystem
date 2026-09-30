


from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


class IntentKind(str, Enum):
    """Why is the user asking? Drives which facts the F-block needs."""

    COMPATIBILITY = "compatibility"                       
    PRICING = "pricing"                                                 
    WARRANTY = "warranty"                                    
    STOCK = "stock"                                          
    ACCESSORY = "accessory"                                          
    UNKNOWN = "unknown"


@dataclass
class Entities:
    """Output of GIAI DOAN 1 entity extraction."""

    product_keywords: List[str] = field(default_factory=list)
    sku_mentions: List[str] = field(default_factory=list)
    qty: int = 1
    intents: List[IntentKind] = field(default_factory=lambda: [IntentKind.UNKNOWN])
    raw_query: str = ""
                                                                  
    #: (e.g. "256GB", "512GB", "1TB"). The collector uses these to
    #: narrow a build_item to the matching variant_sku so the F-block
    #: prices the EXACT variant instead of the first positive one.
    storage: List[str] = field(default_factory=list)
                                                               
                                                                        
    #: resolution. Empty when the user did not mention a color.
    colors: List[str] = field(default_factory=list)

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
                                                                  
        return any(self._is_real_product_keyword(k) for k in self.product_keywords)

    @staticmethod
    def _is_real_product_keyword(keyword: str) -> bool:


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

                                                               
#: Match the same set of units the variant catalog uses (GB, TB).
#: We tolerate optional whitespace between value and unit so "1 TB"
#: and "1TB" both match.
_STORAGE_RE = re.compile(
    r"\b(\d{1,4})\s*(GB|TB|MB)\b",
    re.IGNORECASE,
)

                                                             
#: We keep the set small and Vietnamese-canonical: the variants catalog
#: uses these spellings. New colours can be added here without touching
#: the rest of the pipeline.
_COLOR_RE = re.compile(
    r"\b("
    r"xám|den|đen|bạc|bac|vàng|vang|xanh|đỏ|do|trắng|trang|hồng|hong|tím|tim|"
    r"xám\s*đậm|xám\s*nhạt|"
    r"space\s*grey|space\s*gray|midnight|starlight|silver|gold|rose\s*gold|"
    r"graphite|sierra\s*blue|alpine\s*green|titanium|natural|blue\s*titanium|"
    r"black\s*titanium|white\s*titanium"
    r")\b",
    re.IGNORECASE,
)


def _detect_storage(text: str) -> List[str]:


    out: List[str] = []
    for m in _STORAGE_RE.finditer(text):
        val = m.group(1)
        unit = m.group(2).upper()
        out.append(f"{val}{unit}")
    # De-duplicate while preserving order.
    seen: set = set()
    return [s for s in out if not (s in seen or seen.add(s))]


def _detect_colors(text: str) -> List[str]:


    out: List[str] = []
    seen: set = set()
    for m in _COLOR_RE.finditer(text):
        tok = m.group(1).strip().lower()
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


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
    storage = _detect_storage(raw)
    colors = _detect_colors(raw)

    ent = Entities(
        product_keywords=keywords,
        sku_mentions=skus,
        qty=qty,
        intents=intents,
        raw_query=raw,
        storage=storage,
        colors=colors,
    )
    if not ent.has_signal:
        return Entities.empty(raw_query=raw)
    return ent
