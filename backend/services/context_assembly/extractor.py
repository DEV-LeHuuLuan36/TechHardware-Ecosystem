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

    #: Color mentions for variant resolution. Empty when the user
    #: did not mention a color.
    colors: List[str] = field(default_factory=list)

    #: Budget constraints in VND. ``budget_min`` and ``budget_max`` are
    #: both None when the query carries no budget signal. The collector
    #: uses these to filter the R-block products and ensure the LLM
    #: cannot pick a product outside the user's stated range.
    #: ``budget_min`` = floor of the lower bound (None = no lower bound).
    #: ``budget_max`` = ceiling of the upper bound (None = no upper bound).
    budget_min: Optional[int] = field(default=None)
    budget_max: Optional[int] = field(default=None)

    #: True when the budget was inferred from a follow-up question like
    #: "Giá 8tr à?" — the user is confirming the price, not setting a
    #: filter. When True the collector must NOT apply the budget filter
    #: (it would exclude the already-confirmed active product from R-block).
    is_followup_budget: bool = field(default=False)

    @property
    def has_budget(self) -> bool:
        return self.budget_min is not None or self.budget_max is not None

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
        # strong enough signal.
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

#: Diacritics map used by ``_strip_diacritics_local`` (exported for
#: ``collector`` and ``conversation_state`` to share the same
#: canonicalisation). Keeping a local table avoids a circular import
#: with the price rule engine.
DIACRITICS_MAP: dict = {
    "ạ": "a", "ấ": "a", "ầ": "a", "ậ": "a", "ẹ": "e", "ế": "e",
    "ề": "e", "ọ": "o", "ố": "o", "ộ": "o", "ợ": "o", "ụ": "u",
    "ứ": "u", "ừ": "u", "Đ": "d", "đ": "d",
}


def _strip_diacritics_local(s: str) -> str:
    """Return ``s`` with the diacritics from ``DIACRITICS_MAP`` removed.

    Intentionally lightweight (no unicodedata round-trip) so the
    collector and conversation-state service can call it on every
    keyword token without a measurable cost. Characters outside the
    map pass through unchanged.
    """
    if not s:
        return ""
    return "".join(DIACRITICS_MAP.get(ch, ch) for ch in s)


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
    # fix: "nhiêu tiền" / "nhiêu xiền" / "bao nhiêu tiền" all indicate
    # pricing intent even when the canonical "giá" / "bao nhiêu" is
    # absent. Conversational Vietnamese often drops the head noun:
    # "iPhone 18 Pro nhiêu tiền?" / "con nhiêu xiền vậy?" must route
    # to PRICING, not UNKNOWN.
    IntentKind.PRICING: ["giá", "bao nhiêu", "chiết khấu", "khuyến mãi", "giảm giá", "báo giá", "thành tiền", "nhiêu tiền", "nhiêu xiền"],
    IntentKind.WARRANTY: ["bảo hành", "đổi trả", "lỗi", "1 đổi 1"],
    # fix: "còn nhiêu hàng" / "còn hàng không" / "còn máy không" all
    # indicate stock intent. "tồn" alone (without "kho") is a stronger
    # signal than "tồn kho" which was the only existing form.
    IntentKind.STOCK: ["còn hàng", "tồn kho", "sẵn", "giao ngay", "còn nhiêu hàng", "còn nhiêu máy", "còn máy không", "còn hàng không", "còn không", "còn xuất"],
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
#: Covers all phone/tablet/watch/accessory brands and the colloquial
#: Vietnamese nouns. Without these, "Galaxy S26 512GB" / "Xiaomi 17"
#: / "OPPO Reno 12" all fall to NO_DATA even though the brand is
#: unambiguous.
#: NOTE — the model-number pattern at the end matches:
#:  * a standalone 1-2 digit number ("17", "16")
#:  * a letter followed by 1-3 digits ("S26", "A55", "X7")
#: It does NOT match "1tr", "500k", "2ty" (Vietnamese money tokens
#: are excluded from the regex via the lookbehind alternative).
_GENERIC_NOUNS = re.compile(
    r"\b(iphone|ipad|macbook|laptop|watch|dong_ho|đồng\s*hồ|tai\s*nghe|"
    r"ốp|sạc|cáp|dây\s*đeo|máy\s*tính|điện\s*thoại|máy\s*tính\s*bảng|"
    r"galaxy|samsung|xiaomi|oppo|vivo|honor|redmi|realme|find|"
    r"apple|airpods|buds|tai\s*nghe\s*không\s*dây|"
    # Model numbers — single token like "17", "16", "S26", "A55",
    # "Reno 12", "Note 14", "V70", "FE", "Ultra", "Pro", "Plus",
    # "Max", "Mini" are the signal that this token is part of a
    # product name (not a price/quantity). The brand regex above
    # also matches "Xiaomi 17 256GB" via "xiaomi", but on its own
    # "17" never matches and the collector then ranks R-block with
    # a wrong product as primary.
    r"ultra|pro|plus|max|mini|fe|"
    r"\d{1,2}(?![a-z])|"
    r"[a-z]\d{1,3})\b",
    re.IGNORECASE,
)


#: Match the same set of units the variant catalog uses (GB, TB).
#: We tolerate optional whitespace between value and unit so "1 TB"
#: and "1TB" both match. We also accept the common typo "256gf"
#: (a swapped-keyboard user input) so a bare "256gf" is still
#: recognised as a storage token and the conversation resolver
#: can promote it to the right variant. ``group(2)`` carries the
#: canonical unit (GB / TB / MB) so the rest of the pipeline
#: (collector, F-block, conversation state) sees a normalised
#: label like ``"256GB"`` regardless of how the user typed it.
_STORAGE_RE = re.compile(
    r"\b(\d{1,4})\s*(gf|tf|mf|gb|tb|mb|kb)\b",
    re.IGNORECASE,
)

#: Map typo unit spellings to their canonical form. Keys are
#: lowercased so the lookup is case-insensitive regardless of
#: whether ``_STORAGE_RE`` is matched with IGNORECASE.
_STORAGE_UNIT_NORMALIZE = {
    "gf": "GB",
    "gb": "GB",
    "tf": "TB",
    "tb": "TB",
    "mf": "MB",
    "mb": "MB",
    "kb": "KB",
}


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


# ---------------------------------------------------------------------------
# Budget detection
# ---------------------------------------------------------------------------

#: Patterns for Vietnamese budget expressions.
#: Order matters: try the most specific patterns first so the
#: "tầm X" → ±10% approx pattern fires BEFORE the bare "X triệu"
#: → upper-bound pattern. The "tầm dưới" combination is treated as
#: "upper bound" (it means "around, but no more than") so the
#: "dưới X triệu" pattern is allowed to win when both apply.
_BUDGET_PATTERNS = [
    # "dưới X triệu" / "không quá X triệu" / "tối đa X triệu" → max = X*1e6
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa|tầm\s*dưới)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "max_vnd", 1_000_000),
    # "trên X triệu" / "ít nhất X triệu" → min = X*1e6
    (re.compile(r"(?:trên|ít\s*nhất|tầm\s*trên)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "min_vnd", 1_000_000),
    # "từ X đến Y triệu" → min = X*1e6, max = Y*1e6
    (re.compile(r"từ\s*(\d+(?:[.,]\d+)?)\s*(?:đến|->|=)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "range_vnd", 1_000_000),
    # "X đến Y triệu" (no "từ")
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:đến|->|=)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "range_vnd", 1_000_000),
    # "khoảng X triệu" / "tầm X triệu" / "rồi" → ±10% range:
    # min = X*0.9*1e6, max = X*1.1*1e6
    (re.compile(r"(?:khoảng|tầm|rồi)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "approx_vnd", 1_000_000),
    # "X triệu" / "Xtr" bare — interpret as upper bound (most common usage)
    (re.compile(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1_000_000),
    # "dưới X củ" / "không quá X củ" → max = X*1e6
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa)\s*(\d+(?:[.,]\d+)?)\s*củ\b", re.IGNORECASE), "max_vnd", 1_000_000),
    # "X củ" bare → upper bound
    (re.compile(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*củ(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1_000_000),
    # "dưới X triệu đồng" / "không quá X triệu đồng"
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|triệu\s*đồng)\b", re.IGNORECASE), "max_vnd", 1_000_000),
    # "X triệu đồng" bare
    (re.compile(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*triệu\s*đồng(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1_000_000),
    # "dưới X.000.000đ" / "không quá X.000.000đ"
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa)\s*(\d[\d.,]*)\s*đ(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1),
    # "X.000.000đ" bare
    (re.compile(r"(?:^|\s)(\d[\d.,]*)\s*đ(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1),
]


def _parse_number(s: str) -> Optional[float]:
    """Parse a Vietnamese-formatted number string to float."""
    if not s:
        return None
    # Vietnamese decimal uses comma as thousands separator
    cleaned = s.strip().replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def _detect_budget(text: str) -> tuple[Optional[int], Optional[int]]:
    """Detect budget range from a Vietnamese query text.

    Returns (budget_min, budget_max) in VND.
    ``budget_min`` is None when there is no lower bound.
    ``budget_max`` is None when there is no upper bound.

    Interpretation conventions:
    - "dưới X triệu" / "không quá X triệu" / "tối đa X triệu" → max
    - "trên X triệu" → min
    - "từ X đến Y triệu" / "X đến Y triệu" → min and max
    - "tầm X triệu" / "khoảng X triệu" → ±10% range
    - bare "X triệu" → upper bound only (most common usage)
    """
    budget_min: Optional[int] = None
    budget_max: Optional[int] = None
    # Set when an approx pattern fires so bare "X triệu" does not
    # re-tighten the max to just the centre value.
    approx_center: Optional[int] = None

    # Walk patterns in order; keep the most specific result.
    for pattern, kind, multiplier in _BUDGET_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue

        if kind == "max_vnd":
            num = _parse_number(m.group(1))
            if num is not None:
                candidate_max = int(num * multiplier)
                # Keep the tighter bound.
                # Skip if this candidate is the same as the approx centre.
                if approx_center is not None and candidate_max == approx_center:
                    continue
                if budget_max is None or candidate_max < budget_max:
                    budget_max = candidate_max
                    # For "dưới/tối đa" patterns, reset min to None.
                    # For bare patterns, keep any existing min.
                    if "dưới" in m.group(0) or "không quá" in m.group(0) or "tối đa" in m.group(0):
                        budget_min = None

        elif kind == "min_vnd":
            num = _parse_number(m.group(1))
            if num is not None:
                candidate_min = int(num * multiplier)
                if budget_min is None or candidate_min > budget_min:
                    budget_min = candidate_min

        elif kind == "range_vnd":
            num_lo = _parse_number(m.group(1))
            num_hi = _parse_number(m.group(2))
            if num_lo is not None and num_hi is not None:
                lo = int(num_lo * multiplier)
                hi = int(num_hi * multiplier)
                if budget_min is None or lo > budget_min:
                    budget_min = lo
                if budget_max is None or hi < budget_max:
                    budget_max = hi

        elif kind == "approx_vnd":
            num = _parse_number(m.group(1))
            if num is not None:
                center = int(num * multiplier)
                lo = int(center * 0.9)
                hi = int(center * 1.1)
                # Approx patterns set both bounds firmly; mark that a
                # tight centre-value range has been set so the bare
                # "X triệu" pattern does not accidentally tighten the
                # upper bound back to just the centre (e.g. when
                # "tầm 5 triệu" → 5.5M but bare "5 triệu" then wrongly
                # overrides to 5M).  The bare pattern may still tighten
                # max when its candidate is meaningfully smaller than hi.
                approx_center = center
                if budget_min is None or lo > budget_min:
                    budget_min = lo
                if budget_max is None or hi < budget_max:
                    budget_max = hi

    return budget_min, budget_max


# ---------------------------------------------------------------------------
# Core detection helpers
# ---------------------------------------------------------------------------


def _detect_storage(text: str) -> List[str]:
    out: List[str] = []
    for m in _STORAGE_RE.finditer(text):
        val = m.group(1)
        unit_raw = m.group(2).lower()
        unit = _STORAGE_UNIT_NORMALIZE.get(unit_raw, unit_raw.upper())
        out.append(f"{val}{unit}")
    # De-duplicate while preserving order.
    seen: set = set()
    return [s for s in out if not (s in seen or seen.add(s))]


def _detect_storage_candidates(text: str) -> List[str]:
    if not text:
        return []
    out: List[str] = []
    for m in re.finditer(r"\b(\d{2,4})\b", text):
        v = m.group(1)
        if v and v not in out:
            out.append(v)
    return out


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
    """Return all intents whose Vietnamese keyword appears in ``text``.

    fix: a question like "bao nhiêu GB?" / "256GB hay 512GB?" is
    asking about CAPACITY, not price. The bare keyword scan would
    match "bao nhiêu" in PRICING and route the question to the price
    branch. We special-case the GB / TB / MB units to suppress the
    pricing intent whenever a capacity unit co-occurs with the
    price-y keyword.
    """
    lowered = text.lower()
    capacity_unit = re.search(r"\b\d{1,4}\s*(gb|tb|mb|kb)\b", lowered)
    wants_capacity = bool(
        re.search(
            r"(bao\s*nhiêu\s*(gb|tb|mb|kb)|dung\s*lượng|bộ\s*nhớ|mấy\s*gb|gb\s*nào|gb\s*bao)",
            lowered,
        )
    )
    found: List[IntentKind] = []
    for intent, kws in _INTENT_KEYWORDS.items():
        for kw in kws:
            if kw in lowered:
                # Suppress the PRICING intent when the user is
                # clearly asking about capacity instead of money.
                if intent == IntentKind.PRICING and (
                    capacity_unit or wants_capacity
                ) and (
                    "gb" in lowered
                    or "tb" in lowered
                    or "mb" in lowered
                ):
                    continue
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
    budget_min, budget_max = _detect_budget(raw)

    # NOTE: the budget follow-up decision is intentionally NOT made
    # in the pure extractor. The heuristic depends on the conversation
    # state (active product, snapshot version) which the extractor
    # does not have access to. The assistant orchestrator computes
    # ``is_followup_budget`` after loading the state, by checking
    # whether the current query's budget pattern is consistent with
    # "confirm the price of the active product" (followed by ?) vs
    # "search by budget" (preceded by "dưới", "tìm máy", etc.).
    # Setting it here from query text alone produced two false
    # positives:
    #   * "Có iPhone nào dưới 8tr?" was misread as follow-up
    #     confirmation of an unseen product
    #   * "Vậy tìm máy khác dưới 8tr" was misread as follow-up
    #     confirmation of the previously rejected active product
    # See assistant._apply_followup_budget_decision for the actual
    # decision logic.

    ent = Entities(
        product_keywords=keywords,
        sku_mentions=skus,
        qty=qty,
        intents=intents,
        raw_query=raw,
        storage=storage,
        colors=colors,
        budget_min=budget_min,
        budget_max=budget_max,
        is_followup_budget=False,
    )
    if not ent.has_signal:
        return Entities.empty(raw_query=raw)
    return ent
