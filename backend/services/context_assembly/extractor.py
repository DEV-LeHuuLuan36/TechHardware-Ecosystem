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
    CAPACITY = "capacity"
    COLOR = "color"
    POLICY = "policy"
    SALES = "sales"
    CONSULT = "consult"
    UNKNOWN = "unknown"


@dataclass
class Entities:
    """Output of GIAI DOAN 1 entity extraction."""

    product_keywords: List[str] = field(default_factory=list)
    sku_mentions: List[str] = field(default_factory=list)
    qty: int = 1
    qty_explicit: bool = field(default=False)
    intents: List[IntentKind] = field(default_factory=lambda: [IntentKind.UNKNOWN])
    raw_query: str = ""

    storage: List[str] = field(default_factory=list)

    ram: List[str] = field(default_factory=list)

    colors: List[str] = field(default_factory=list)

    asks_memory: bool = False

    budget_min: Optional[int] = field(default=None)
    budget_max: Optional[int] = field(default=None)
    budget_approx: bool = field(default=False)
    budget_scope: Optional[str] = field(default=None)
    budget_delta: Optional[int] = field(default=None)
    need_tags: List[str] = field(default_factory=list)
    exclude_brand: Optional[str] = field(default=None)
    exclude_storage: Optional[str] = field(default=None)
    exclude_color: Optional[str] = field(default=None)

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
        if (
            self.budget_min is not None
            or self.budget_max is not None
            or self.budget_delta is not None
        ):
            return True
        if self.storage or self.colors or self.ram:
            return True
        return any(self._is_real_product_keyword(k) for k in self.product_keywords)

    @staticmethod
    def _is_real_product_keyword(keyword: str) -> bool:
        from services.context_assembly.extractor import _GENERIC_NOUNS
        return bool(_GENERIC_NOUNS.fullmatch(keyword.lower()))

    @classmethod
    def empty(cls, raw_query: str = "") -> "Entities":
        return cls(raw_query=raw_query)



_SKU_RE = re.compile(r"\bSKU-[A-Z0-9][A-Z0-9_\-]{2,}\b", re.IGNORECASE)

_SKU_LOOSE_RE = re.compile(
    r"\b(?=[A-Z0-9\-]{5,})(?:[A-Z0-9]+\-)+[A-Z0-9]+\b",
    re.IGNORECASE,
)

DIACRITICS_MAP: dict = {
    "ạ": "a", "ấ": "a", "ầ": "a", "ậ": "a", "ẹ": "e", "ế": "e",
    "ề": "e", "ọ": "o", "ố": "o", "ộ": "o", "ợ": "o", "ụ": "u",
    "ứ": "u", "ừ": "u", "Đ": "d", "đ": "d",
}

_FULL_DIACRITICS_MAP: dict = {
    "á": "a", "à": "a", "ả": "a", "ã": "a", "ạ": "a",
    "ấ": "a", "ầ": "a", "ẩ": "a", "ẫ": "a", "ậ": "a",
    "ắ": "a", "ằ": "a", "ẳ": "a", "ẵ": "a", "ặ": "a",
    "â": "a", "ă": "a",
    "é": "e", "è": "e", "ẻ": "e", "ẽ": "e", "ẹ": "e",
    "ế": "e", "ề": "e", "ể": "e", "ễ": "e", "ệ": "e",
    "ê": "e",
    "í": "i", "ì": "i", "ỉ": "i", "ĩ": "i", "ị": "i",
    "ó": "o", "ò": "o", "ỏ": "o", "õ": "o", "ọ": "o",
    "ố": "o", "ồ": "o", "ổ": "o", "ỗ": "o", "ộ": "o",
    "ớ": "o", "ờ": "o", "ở": "o", "ỡ": "o", "ợ": "o",
    "ô": "o", "ơ": "o",
    "ú": "u", "ù": "u", "ủ": "u", "ũ": "u", "ụ": "u",
    "ứ": "u", "ừ": "u", "ử": "u", "ữ": "u", "ự": "u",
    "ư": "u",
    "ý": "y", "ỳ": "y", "ỷ": "y", "ỹ": "y", "ỵ": "y",
    "đ": "d", "Đ": "d",
}


def _strip_diacritics(s: str) -> str:
    """Return ``s`` with every Vietnamese diacritic removed."""
    if not s:
        return ""
    return "".join(_FULL_DIACRITICS_MAP.get(ch, ch) for ch in s)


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


_QTY_PATTERNS = [
    re.compile(r"(\d{1,5})\s*(chi[eêế]c|b[oôộ]|c[aáa]i|sp|s[aả]n\s*ph[aâẩ]m|m[aáa]y|[đd]ooi|[đd]ôi)\b", re.IGNORECASE),
    re.compile(r"\bs[ốo]?\s*l[ưu][ợo]ng\s*[:=]?\s*(\d{1,5})\b", re.IGNORECASE),
    re.compile(r"\b(lấy|lấy\s*luôn|lay|mua|đặt|dat|chốt|chot)\s*(\d{1,5})\s*(chi[eêế]c|b[oôộ]|c[aáa]i|sp|s[aả]n\s*ph[aâẩ]m|m[aáa]y|[đd]ooi|[đd]ôi)?\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,5})\s*([đd]o[nơ]n|[đd]o[nơ]n\s*v[ịi])\b", re.IGNORECASE),
]

_ZERO_QTY_RE = re.compile(
    r"\b(s[ốo]\s*l[ưu][ợo]ng\s*0|0\s*(chi[eêế]c|b[oôộ]|c[aáa]i|sp|s[aả]n\s*ph[aâẩ]m|m[aáa]y|[đd]ooi|[đd]ôi|[đd]o[nơ]n))\b",
    re.IGNORECASE,
)
_NEG_QTY_RE = re.compile(
    r"-\s*(\d{1,5})\s*(chi[eêế]c|b[oôộ]|c[aáa]i|sp|s[aả]n\s*ph[aâẩ]m|m[aáa]y|[đd]ooi|[đd]ôi|[đd]o[nơ]n)\b"
    r"|\b[aâ]m\s*(\d{1,5})\s*(chi[eêế]c|b[oôộ]|c[aáa]i|sp|s[aả]n\s*ph[aâẩ]m|m[aáa]y|[đd]ooi|[đd]ôi|[đd]o[nơ]n)?\b"
    r"|\bs[ốo]?\s*l[ưu][ợo]ng\s*[:=]?\s*-\s*(\d{1,5})\b",
    re.IGNORECASE,
)
_NEG_BARE_RE = re.compile(r"^\s*-\s*(\d{1,4})\s*[.?!]*\s*$")
_ZERO_BARE_RE = re.compile(r"^\s*0+\s*[.?!]*\s*$")

_INTENT_KEYWORDS: dict = {
    IntentKind.COMPATIBILITY: ["tương thích", "vừa", "hợp", "dùng được", "chạy được"],
    IntentKind.PRICING: ["giá", "bao nhiêu", "chiết khấu", "khuyến mãi", "giảm giá", "báo giá", "thành tiền", "nhiêu tiền", "nhiêu xiền", "tính tiền", "tính giá", "tổng tiền", "tổng cộng"],
    IntentKind.WARRANTY: ["bảo hành", "đổi trả", "lỗi", "1 đổi 1"],
    IntentKind.CONSULT: ["tư vấn", "gợi ý", "nên mua", "chụp", "camera", "selfie", "quay", "chơi game", "cấu hình mạnh", "pin trâu", "pin lâu", "màn hình", "nhẹ", "bền", "dùng lâu", "đa nhiệm", "lưu ảnh", "học online", "dễ dùng", "dung lượng pin", "pin bao nhiêu", "bao nhiêu mah", "mah", "battery", "sạc đầy", "thời gian sạc"],
    IntentKind.STOCK: ["còn hàng", "tồn kho", "sẵn", "giao ngay", "còn nhiêu hàng", "còn nhiêu máy", "còn máy không", "còn hàng không", "còn không", "còn xuất", "còn bao nhiêu", "còn lại", "mỗi màu còn", "còn chiếc"],
    IntentKind.ACCESSORY: ["ốp", "cáp", "sạc", "dây đeo", "adapter", "tai nghe", "bao da"],
}

_KEYWORD_GUARDS = {
    "vừa": re.compile(r"vừa(?!\s*rồi\b)", re.IGNORECASE),
    "hợp": re.compile(
        r"(?<!phù )(?<!trường )(?<!kết )(?<!tổng )(?<!tích )hợp",
        re.IGNORECASE,
    ),
}

#: "bao nhiêu" followed by a unit counter asks for a COUNT of units, not
#: money ("còn bao nhiêu chiếc trong kho"), so it is a stock question.
_COUNT_ASK_RE = re.compile(
    r"bao\s*nhi[eê]u\s+(chi[eêế]c|m[áa]y|c[áa]i|b[ộo]|h[àa]ng|sp\b|"
    r"s[aả]n\s*ph[aâẩ]m|m[àa]u)",
    re.IGNORECASE,
)


_PRODUCT_STOPWORDS = {
    "có", "không", "là", "của", "và", "một", "những", "cái", "chiếc", "bộ",
    "cho", "tôi", "mình", "em", "anh", "chị", "bạn", "khách", "hàng",
    "trong", "ngoài", "trên", "dưới", "với", "để", "khi", "nào", "sao",
    "thì", "là", "sẽ", "đã", "đang", "rất", "quá", "nhé", "ạ", "vậy",
    "ở", "đến", "từ", "nên", "thế", "thêm", "bao", "nhiêu", "gì",
    "which", "what", "whose", "whom", "has", "have", "had", "does",
    "do", "did", "is", "are", "was", "were", "the", "a", "an",
    "in", "of", "for", "with", "current", "catalogue", "catalog",
    "highest", "lowest", "cheapest", "price", "prices",
    "dung", "lượng", "luong", "bộ", "nhớ", "nho", "ram", "rom",
    "memory", "dungluong",
    "con", "cái", "chiếc", "món", "thứ", "này", "nay", "đó", "do",
    "nọ", "no", "kia", "ấy", "ay", "vậy", "trên", "đó",
}

_STOPWORDS_CANON = frozenset(
    _strip_diacritics(w) for w in _PRODUCT_STOPWORDS
)

_GENERIC_NOUNS = re.compile(
    r"\b(iphone|ipad|macbook|laptop|watch|dong_ho|đồng\s*hồ|tai\s*nghe|"
    r"ốp|sạc|cáp|dây\s*đeo|máy\s*tính|điện\s*thoại|máy\s*tính\s*bảng|"
    r"galaxy|samsung|xiaomi|oppo|vivo|honor|redmi|realme|find|"
    r"apple|airpods|buds|tai\s*nghe\s*không\s*dây|phone|"
    r"ultra|pro|plus|max|mini|fe|"
    r"\d{1,2}(?![a-z])|"
    r"[a-z]\d{1,3})\b",
    re.IGNORECASE,
)


_STORAGE_RE = re.compile(
    r"\b(\d{1,4})\s*(gf|tf|mf|gb|tb|mb|kb)\b",
    re.IGNORECASE,
)

#: A capacity written without its unit ("iphone 18 pro 256 đen").
#: Only the values phones actually ship with are accepted, so a model
#: number like "18" never becomes a storage filter.
_BARE_CAPACITY_RE = re.compile(
    r"(?<![\w.\-])(64|128|256|512|1024)(?![\w.\-]|\s*(?:gb|tb|mb))",
    re.IGNORECASE,
)

#: A capacity token that follows the word "RAM" (or its Vietnamese
#: equivalents) names the memory, not the storage.
_RAM_CONTEXT_RE = re.compile(
    r"(?i)\b(ram|b[ôo]\s*nh[ớo]|b[ôo]\s*nh[ớo]\s*trong)\b"
)

_STORAGE_UNIT_NORMALIZE = {
    "gf": "GB",
    "gb": "GB",
    "tf": "TB",
    "tb": "TB",
    "mf": "MB",
    "mb": "MB",
    "kb": "KB",
}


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



_BUDGET_PATTERNS = [
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa|tầm\s*dưới|hết\s*cỡ|hết\s*mức|không\s*hơn|không\s*vượt\s*quá)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "max_vnd", 1_000_000),
    (re.compile(r"(?:trên|ít\s*nhất|tầm\s*trên|từ)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "min_vnd", 1_000_000),
    (re.compile(r"từ\s*(\d+(?:[.,]\d+)?)\s*(?:đến|->|=)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "range_vnd", 1_000_000),
    (re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:đến|->|=)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "range_vnd", 1_000_000),
    (re.compile(r"(?:khoảng|tầm|rồi)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)\b", re.IGNORECASE), "approx_vnd", 1_000_000),
    (re.compile(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*(?:triệu|tr)(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1_000_000),
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa)\s*(\d+(?:[.,]\d+)?)\s*củ\b", re.IGNORECASE), "max_vnd", 1_000_000),
    (re.compile(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*củ(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1_000_000),
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa)\s*(\d+(?:[.,]\d+)?)\s*(?:triệu|triệu\s*đồng)\b", re.IGNORECASE), "max_vnd", 1_000_000),
    (re.compile(r"(?:^|\s)(\d+(?:[.,]\d+)?)\s*triệu\s*đồng(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1_000_000),
    (re.compile(r"(?:dưới|không\s*quá|tối\s*đa)\s*(\d[\d.,]*)\s*đ(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1),
    (re.compile(r"(?:^|\s)(\d[\d.,]*)\s*đ(?:\s|$|\W)", re.IGNORECASE), "max_vnd", 1),
]


def _parse_number(s: str) -> Optional[float]:
    """Parse a Vietnamese-formatted number string to float."""
    if not s:
        return None
    cleaned = s.strip().replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


#: The span a money amount occupies, so the amount can be kept out of
#: the product keyword list. It matches the units the budget patterns
#: above understand.
_BUDGET_SPAN_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:triệu|tr|trieu|nghìn|nghin|củ|c[uủ]|k|đ|đồng)\b",
    re.IGNORECASE,
)


_VN_WORD_NUM = (
    (re.compile(r"\bmười\s*(một|hai|ba|bốn|bôn|năm|năm|saú|sáu|bảy|tám|chín)?\b", re.IGNORECASE), 10),
    (re.compile(r"\bchục\b", re.IGNORECASE), 10),
)

_VN_WORD_NUM_TAIL = {
    "một": 1, "mot": 1, "hai": 2, "ba": 3, "bốn": 4, "bon": 4,
    "năm": 5, "nam": 5, "sáu": 6, "sau": 6, "bảy": 7, "bay": 7,
    "tám": 8, "tam": 8, "chín": 9, "chin": 9,
}


def _normalize_budget_words(text: str) -> str:
    """Rewrite spoken/shorthand money tokens into numeric form.

    "9tr5" → "9.5tr" (half-million shorthand); "mười triệu" /
    "chục triệu" → "10 triệu" so the budget patterns below match.
    Pure function on the search copy only; the raw query is kept.
    """
    if not text:
        return text
    out = re.sub(
        r"(\d)\s*tr\s*(\d)\b", r"\1.\2tr", text, flags=re.IGNORECASE,
    )
    out = re.sub(
        r"(\d)\s*củ\s*(\d)\b", r"\1.\2 củ", out, flags=re.IGNORECASE,
    )

    def _muoi(m: "re.Match") -> str:
        tail = (m.group(1) or "").strip().lower()
        return str(10 + _VN_WORD_NUM_TAIL.get(tail, 0))

    out = _VN_WORD_NUM[0][0].sub(_muoi, out)
    out = _VN_WORD_NUM[1][0].sub(str(_VN_WORD_NUM[1][1]), out)
    return out


_APPROX_MARKER_RE = re.compile(
    r"(tầm|khoảng|gia\s*mềm|giá\s*mềm|mem|re\s*thoi|đừng\s*đắt)",
    re.IGNORECASE,
)
_HARD_CEIL_RE = re.compile(
    r"(tối\s*đa|không\s*quá|het\s*co|hết\s*cỡ|không\s*hơn|"
    r"không\s*vượt\s*quá|khong\s*qua|dưới)",
    re.IGNORECASE,
)


def _is_budget_approx(text: str) -> bool:
    """True when the budget reads as a soft target, not a hard ceiling."""
    if not text:
        return False
    if _HARD_CEIL_RE.search(text):
        return False
    return bool(_APPROX_MARKER_RE.search(text))


def _detect_budget(text: str) -> tuple[Optional[int], Optional[int]]:
    """Detect budget range from a Vietnamese query text.

    Returns (budget_min, budget_max) in VND.
    ``budget_min`` is None when there is no lower bound.
    ``budget_max`` is None when there is no upper bound.

    Interpretation conventions:
    - "dưới X triệu" / "không quá X triệu" / "tối đa X triệu" → max
    - "trên X triệu" → min
    - "từ X đến Y triệu" / "X đến Y triệu" → min and max
    - "tầm X triệu" / "khoảng X triệu" → soft ceiling at X
      (no auto ±10% band; the approx flag tells the prompt
      to prefer under the mark and ask before exceeding)
    - bare "X triệu" → upper bound only (most common usage)
    """
    budget_min: Optional[int] = None
    budget_max: Optional[int] = None
    approx_center: Optional[int] = None

    for pattern, kind, multiplier in _BUDGET_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue

        if kind == "max_vnd":
            num = _parse_number(m.group(1))
            if num is not None:
                candidate_max = int(num * multiplier)
                if approx_center is not None and candidate_max == approx_center:
                    continue
                if budget_max is None or candidate_max < budget_max:
                    budget_max = candidate_max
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
                approx_center = center
                if budget_max is None or center < budget_max:
                    budget_max = center

    return budget_min, budget_max




def _capacity_tokens(text: str) -> List[str]:
    """Return every capacity token of ``text`` in canonical form."""
    out: List[str] = []
    for m in _STORAGE_RE.finditer(text or ""):
        val = m.group(1)
        unit_raw = m.group(2).lower()
        unit = _STORAGE_UNIT_NORMALIZE.get(unit_raw, unit_raw.upper())
        out.append(f"{val}{unit}")
    seen: set = set()
    return [s for s in out if not (s in seen or seen.add(s))]


def _detect_ram(text: str) -> List[str]:
    """Return the RAM sizes named in ``text``.

    Only a token that sits in a RAM context counts ("RAM 12GB", "bộ nhớ
    12 GB"). A bare capacity is a storage token, because a phone's
    internal storage is what a customer names by default.
    """
    if not text or not _RAM_CONTEXT_RE.search(text):
        return []
    out: List[str] = []
    for m in re.finditer(
        r"(?i)\b(?:ram|b[ôo]\s*nh[ớo](?:\s*trong)?)\b\s*[:\-]?\s*(\d{1,4})\s*"
        r"(gf|tf|mf|gb|tb|mb|kb)\b",
        text,
    ):
        unit = _STORAGE_UNIT_NORMALIZE.get(m.group(2).lower(), m.group(2).upper())
        out.append(f"{int(m.group(1))}{unit}")
    seen: set = set()
    return [s for s in out if not (s in seen or seen.add(s))]


def _detect_storage(text: str) -> List[str]:
    """Return the storage capacities named in ``text``.

    A token that belongs to a RAM context is left out, so "RAM 12GB"
    never becomes a storage filter. A bare capacity ("256") counts
    when it matches a real phone capacity and no unit follows it.
    """
    ram_tokens = set(_detect_ram(text))
    out: List[str] = []
    for m in _STORAGE_RE.finditer(text or ""):
        val = m.group(1)
        unit_raw = m.group(2).lower()
        unit = _STORAGE_UNIT_NORMALIZE.get(unit_raw, unit_raw.upper())
        token = f"{val}{unit}"
        if token in ram_tokens:
            continue
        out.append(token)
    seen: set = set()
    out = [s for s in out if not (s in seen or seen.add(s))]
    if out:
        return out
    for m in _BARE_CAPACITY_RE.finditer(text or ""):
        token = f"{m.group(1)}GB"
        if token not in ram_tokens:
            out.append(token)
    return out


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


def _qty_is_explicit(text: str) -> bool:
    """True when the query states a quantity (including 0/negative)."""
    if not text:
        return False
    if _NEG_QTY_RE.search(text) or _NEG_BARE_RE.match(text):
        return True
    if _ZERO_BARE_RE.match(text) or _ZERO_QTY_RE.search(text):
        return True
    if re.fullmatch(r"\s*\d{1,5}\s*[.?!]*\s*", text or ""):
        return True
    return any(pat.search(text) for pat in _QTY_PATTERNS)


def _detect_qty(text: str) -> int:
    """Return qty in ``text``; 0/negative stay invalid, default 1."""
    if not text:
        return 1
    m_neg = _NEG_QTY_RE.search(text)
    if m_neg:
        for grp in m_neg.groups():
            try:
                n = int(grp)
                return 0 if n == 0 else -abs(n)
            except (TypeError, ValueError):
                continue
        return -1
    m_bare_neg = _NEG_BARE_RE.match(text)
    if m_bare_neg:
        try:
            return -abs(int(m_bare_neg.group(1)))
        except (TypeError, ValueError):
            return -1
    if _ZERO_BARE_RE.match(text):
        return 0
    if _ZERO_QTY_RE.search(text):
        return 0
    for pat in _QTY_PATTERNS:
        for m in pat.finditer(text):
            for grp in m.groups():
                try:
                    n = int(grp)
                except (TypeError, ValueError):
                    continue
                if n >= 1:
                    return n
    return 1


def _detect_skus(text: str) -> List[str]:
    """Return SKU-like tokens as written by the user (upper-cased).

    Strict "SKU-..." codes plus loose dashed codes
    ("KHONG-TON-TAI-TEST-999", "IP18P-1TB-DEN-VN") so a fake SKU is
    still reported as a mention and never fuzzy-matched.
    """
    out: List[str] = []
    seen: set = set()
    for m in _SKU_RE.finditer(text):
        tok = m.group(0).upper()
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    for m in _SKU_LOOSE_RE.finditer(text or ""):
        tok = m.group(0).upper()
        if not re.search(r"\d", tok):
            continue
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


_POLICY_KEYWORDS = (
    "tra gop", "gop", "installment",
    "thanh toan", "payment",
    "tin dung", "cong ty tai chinh",
    "doi tra",
)

_SALES_RANK_RE = re.compile(
    r"(ban\s*chay|best\s*seller|ban\s*nhieu\s*nhat|ban\s*chay\s*nhat)",
    re.IGNORECASE,
)


def _detect_intents(text: str) -> List[IntentKind]:
    """Return all intents whose Vietnamese keyword appears in ``text``.

    fix: a question like "bao nhiêu GB?" / "256GB hay 512GB?" is
    asking about CAPACITY, not price. The bare keyword scan would
    match "bao nhiêu" in PRICING and route the question to the price
    branch. We special-case the GB / TB / MB units to suppress the
    pricing intent whenever the user explicitly asks about capacity.

    A storage token that merely names a variant ("iPhone 18 Pro
    512GB bản Đen giá bao nhiêu?") is a product attribute, not a
    capacity question, so it must NOT suppress the pricing intent.

    "RAM bao nhiêu?" is the same shape: "bao nhiêu" alone means
    money, but after a memory word it means memory size. The memory
    words are matched as whole tokens so "ram" never fires inside
    another word.
    """
    lowered = text.lower()
    wants_capacity = bool(
        re.search(
            r"(bao\s*nhi[eê]u\s*(gb|tb|mb|kb)|dung\s*l[uượ]ong\s*(l[uư]u\s*tr[uữ]|b[oộ]\s*nh[oớ])?|"
            r"b[oộ]\s*nh[oơ]|m[aấ]y\s*gb|gb\s*n[aà]o|(?<!\d)(?<!\d\s)gb\s*bao"
            r"|\b(ram|rom)\b|memory)",
            lowered,
        )
    )
    wants_battery = bool(
        re.search(
            r"(dung\s*l[uượ]ong\s*pin|pin\s*bao\s*nhi[eê]u|bao\s*nhi[eê]u\s*mah|"
            r"\bmah\b|\bpin\b|battery)",
            lowered,
        )
    )
    found: List[IntentKind] = []
    canon = _strip_diacritics(lowered)
    asks_count = bool(_COUNT_ASK_RE.search(lowered))
    for intent, kws in _INTENT_KEYWORDS.items():
        for kw in kws:
            guard = _KEYWORD_GUARDS.get(kw)
            if guard is not None and not guard.search(lowered):
                continue
            kw_canon = _strip_diacritics(kw)
            if kw in lowered or (
                kw_canon
                and re.search(rf"(?<!\w){re.escape(kw_canon)}(?!\w)", canon)
            ):
                if intent == IntentKind.PRICING and (wants_capacity or wants_battery) and not _asks_price(lowered):
                    continue
                if (
                    intent == IntentKind.PRICING
                    and asks_count
                    and not _asks_price(lowered)
                ):
                    continue
                found.append(intent)
                break
    if wants_capacity:
        found.append(IntentKind.CAPACITY)
    if wants_battery and IntentKind.CONSULT not in found:
        found.append(IntentKind.CONSULT)
    if _asks_color(lowered):
        found.append(IntentKind.COLOR)
    if _strip_diacritics(lowered) and any(
        kw in canon for kw in _POLICY_KEYWORDS
    ):
        found.append(IntentKind.POLICY)
    if _SALES_RANK_RE.search(canon):
        found.append(IntentKind.SALES)
    return found or [IntentKind.UNKNOWN]


def _asks_memory(text: str) -> bool:
    """True when the question names RAM / ROM rather than storage.

    The catalogue packs both memory kinds into one storage label
    (``"12GB/256GB"``), so the answer must know which half to report.
    """
    return bool(re.search(r"\b(ram|rom)\b|memory", text.lower()))


_COLOR_QUESTION_RE = re.compile(
    r"(m[àa]u\s*(g[ìi]|n[àa]o|n[àa]o\s+h[âa]t|rao|th[ếe]\s+n[àa]o)|"
    r"c[óo]\s*m[àa]u\s*n[àa]o|"
    r"m[àa]u\s*n[àa]o\s+c[óo]\s+kh[ôo]ng|"
    r"nh[ưu]ng\s+m[àa]u\s*n[àa]o)",
    re.IGNORECASE,
)


def _asks_color(text: str) -> bool:
    """True when the question asks which colour a product comes in.

    A user naming a colour ("màu đen") is choosing a variant, so this
    returns False for that: the colour token is already captured by
    ``_detect_colors`` and the two must not be confused.
    """
    return bool(_COLOR_QUESTION_RE.search(text or ""))


def _asks_price(lowered: str) -> bool:
    """True when the sentence asks for money as well as a capacity.

    "512GB giá bao nhiêu?" must stay a pricing question; "dung lượng bao
    nhiêu?" must not. Only the money-bearing phrasings count.
    """
    return bool(
        re.search(
            r"(giá|tiền|nhiêu\s*tiền|nhiêu\s*xiền|chiết\s*khấu|"
            r"khuyến\s*mãi|giảm\s*giá|báo\s*giá|thành\s*tiền|tính\s*tiền|tổng\s*tiền)",
            lowered,
        )
    )


def _extract_product_keywords(
    text: str,
    *,
    exclude: Optional[List[str]] = None,
    drop_budget_spans: bool = False,
) -> List[str]:
    keywords: List[str] = []
    seen: set = set()
    exclude = set(s.lower() for s in (exclude or []))
    # A budget amount is a constraint, not a product word. Left in the
    # keyword list it becomes the search term, so a query like "máy nào
    # dưới 5 triệu" only ever matches products with a "5" in the name.
    budget_spans: List[tuple[int, int]] = []
    if drop_budget_spans:
        for m in _BUDGET_SPAN_RE.finditer(text):
            budget_spans.append((m.start(), m.end()))

    def _inside_budget_span(start: int, end: int) -> bool:
        return any(s <= start and end <= e for s, e in budget_spans)

    for sku in _detect_skus(text):
        if sku.lower() not in seen and sku.lower() not in exclude:
            keywords.append(sku)
            seen.add(sku.lower())

    # A generic noun may be several words ("tai nghe", "điện thoại"), so
    # the spans it covers are remembered: the bare tail of such a phrase
    # ("nghe", "thoại") is not a product name of its own.
    generic_spans: List[tuple[int, int]] = []
    for m in _GENERIC_NOUNS.finditer(text):
        if _inside_budget_span(m.start(), m.end()):
            continue
        generic_spans.append((m.start(), m.end()))
        kw = m.group(0).lower()
        if kw not in seen and kw not in exclude:
            keywords.append(kw)
            seen.add(kw)

    def _inside_generic_span(start: int, end: int) -> bool:
        return any(
            s <= start and end <= e for s, e in generic_spans
        )

    for m in re.finditer(r"\b[A-Za-z0-9]{4,}\b", text):
        token = m.group(0)
        t = token.lower()
        if t in _PRODUCT_STOPWORDS or _strip_diacritics(t) in _STOPWORDS_CANON:
            continue
        if t in seen or t in exclude:
            continue
        if _inside_generic_span(m.start(), m.end()):
            continue
        if _inside_budget_span(m.start(), m.end()):
            continue
        keywords.append(token)
        seen.add(t)

    return keywords


def _detect_budget_full(text: str) -> tuple[Optional[int], Optional[int], bool, Optional[str], Optional[int]]:
    """Return (min, max, approx, scope, delta) for a sales query.

    Scope is "per_unit" (mỗi máy), "total" (tổng/cả giỏ) or None.
    Delta is a relative change ("thêm 2 triệu") in VND or None.
    """
    src = _normalize_budget_words(text or "")
    delta: Optional[int] = None
    m = re.search(
        r"(thêm|cố\s*thêm|tăng\s*(lên\s*)?|bớt|giảm\s*(xuống\s*)?|hạ\s*xuống)\s*"
        r"(\d+(?:[.,]\d+)?)\s*(triệu|tr|củ|k|nghìn|nghin|đ|đồng)?\b",
        src.lower(),
    )
    if m:
        # Groups: 1=verb, 2=(lên)?, 3=(xuống)?, 4=number, 5=unit.
        # A trailing "%" means a percent discount, not a VND delta.
        tail_after = src[m.end():].lstrip()[:1]
        num_raw = m.group(4)
        if tail_after != "%" and num_raw is not None:
            try:
                num = float(num_raw.replace(",", "."))
            except ValueError:
                num = None
            if num is not None:
                unit = (m.group(5) or "triệu").lower()
                mult = 1_000_000
                if unit in ("k", "nghìn", "nghin"):
                    mult = 1_000
                elif unit in ("đ", "đồng", "dong"):
                    mult = 1
                delta = int(round(num * mult))
                if re.search(r"^(bớt|giảm|hạ)", m.group(1).strip()):
                    delta = -delta
                src = (src[: m.start()] + " " + src[m.end():]).strip()
    budget_min, budget_max = _detect_budget(src)
    approx = _is_budget_approx(src)
    scope: Optional[str] = None
    low = src.lower()
    if re.search(r"(mỗi\s*(máy|chiếc|cái|sp)|/máy|/chiếc|một\s*máy)", low):
        scope = "per_unit"
    elif re.search(r"(tổng|cả\s*giỏ|tổng\s*cộng|tất\s*cả)", low):
        scope = "total"
    return budget_min, budget_max, approx, scope, delta


_NEED_TAG_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("camera", ("chụp", "camera", "selfie", "chân dung", "chan dung", "quay", "video", "livestream", "ban hang", "bán hàng")),
    ("game", ("chơi game", "choi game", "liên quân", "lien quan", "genshin", "fps", "nóng máy", "nong may", "lag", "max setting")),
    ("pin", ("pin", "pin trâu", "sạc", "sac", "mah", "w", "chai pin")),
    ("man_hinh", ("màn hình", "man hinh", "xem phim", "amoled", "ra nắng", "nắng")),
    ("nhe", ("nhẹ", "nhe", "gọn", "gon", "tay nhỏ")),
    ("ben", ("bền", "ben", "dùng lâu", "dung lau", "bốn năm", "cap nhat", "cập nhật")),
    ("bo_nho", ("lưu ảnh", "luu anh", "128gb", "256gb", "dung lượng", "dung luong", "bộ nhớ", "bo nho")),
    ("da_nhiem", ("đa nhiệm", "da nhiem", "mở nhiều app", "mo nhieu", "gọi video", "lam viec", "làm việc")),
    ("de_dung", ("dễ dùng", "de dung", "mua cho", "ba mẹ", "cho mẹ", "học online", "hoc online")),
)


def _detect_need_tags(text: str) -> List[str]:
    """Return generic consult need tags present in the query."""
    if not text:
        return []
    canon = _strip_diacritics(text.lower())
    out: List[str] = []
    for tag, phrases in _NEED_TAG_PHRASES:
        for p in phrases:
            key = _strip_diacritics(p.lower())
            if key not in canon and p.lower() not in text.lower():
                continue
            if _is_negated_need(canon, key):
                continue
            out.append(tag)
            break
    return out


_NEGATION_RE = re.compile(
    r"\b(khong|khong\s+choi|khong\s+can|khong\s+quan\s+tam|"
    r"it\s+choi|khong\s+hay\s+choi|khong\s+choi\s+may|"
    r"khong\s+may\s+choi)\b",
    re.IGNORECASE,
)


def _is_negated_need(canon: str, phrase_canon: str) -> bool:
    """True when a need phrase is explicitly negated nearby."""
    idx = canon.find(phrase_canon)
    if idx < 0:
        return False
    window = canon[max(0, idx - 24):idx]
    return bool(re.search(
        r"\b(khong|ko|it|chang|cha|khong\s+hay|khong\s+choi)\b",
        window,
    ))


_EXCLUDE_BRANDS = {
    "apple": "Apple", "iphone": "Apple", "samsung": "Samsung",
    "xiaomi": "Xiaomi", "oppo": "OPPO", "vivo": "vivo",
    "honor": "HONOR", "realme": "Realme", "huawei": "Huawei",
}


def _detect_excludes(text: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (brand, storage, color) the user explicitly excludes."""
    if not text:
        return None, None, None
    m = re.search(
        r"\b(không|ko|không\s*lấy|bỏ(\s*qua|\s*đi)?|trừ(\s*ra)?|loại(\s*trừ|\s*ra)?)\b",
        text, re.IGNORECASE,
    )
    if not m:
        return None, None, None
    tail = text[m.end():]
    brand = storage = color = None
    bm = re.search(r"\b(apple|iphone|samsung|xiaomi|oppo|vivo|honor|realme|huawei)\b", tail, re.IGNORECASE)
    if bm:
        brand = _EXCLUDE_BRANDS.get(bm.group(1).lower())
    sm = re.search(r"\b(\d{1,4})\s*(gb|tb|mb)\b", tail, re.IGNORECASE)
    if sm:
        unit = sm.group(2).upper()
        storage = f"{sm.group(1)}{'GB' if unit == 'MB' else unit}"
    cm = re.search(r"\b(xám|đen|bạc|vàng|xanh|đỏ|trắng|hồng|tím|titan)\b", tail, re.IGNORECASE)
    if cm:
        color = cm.group(0).strip()
    return brand, storage, color


def extract(query: str) -> Entities:
    """Public entry: extract entities from a Vietnamese sales query.

    Pure function. Safe to call from sync code.
    """
    if not query or not query.strip():
        return Entities.empty(raw_query=query or "")

    from services.colloquial import normalize_colloquial
    from services.context_assembly.product_resolver import strip_dropped_topics

    raw = strip_dropped_topics(query.strip())
    # Typo normalization before any entity detection so a misspelling
    # never becomes a product keyword or a missed brand signal.
    raw = re.sub(r"\biphonne\b", "iphone", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\biphome\b", "iphone", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\biphon\b(?![a-zA-Z])", "iphone", raw)
    # Colloquial rewrite ("3 cay", "ip18", "10 củ", "brand dt") runs
    # after the typos so it sees the canonical product spelling.
    raw = normalize_colloquial(raw)
    skus = _detect_skus(raw)
    keywords = _extract_product_keywords(raw, exclude=skus, drop_budget_spans=True)
    intents = _detect_intents(raw)
    qty = _detect_qty(raw)
    qty_explicit = _qty_is_explicit(raw)
    storage = _detect_storage(raw)
    ram = _detect_ram(raw)
    colors = _detect_colors(raw)
    budget_full = _detect_budget_full(raw)
    excludes = _detect_excludes(raw)


    ent = Entities(
        product_keywords=keywords,
        sku_mentions=skus,
        qty=qty,
        qty_explicit=qty_explicit,
        intents=intents,
        raw_query=raw,
        storage=storage,
        ram=ram,
        colors=colors,
        asks_memory=_asks_memory(raw),
        budget_min=budget_full[0],
        budget_max=budget_full[1],
        budget_approx=budget_full[2],
        budget_scope=budget_full[3],
        budget_delta=budget_full[4],
        need_tags=_detect_need_tags(raw),
        exclude_brand=excludes[0],
        exclude_storage=excludes[1],
        exclude_color=excludes[2],
        is_followup_budget=False,
    )
    if not ent.has_signal:
        return Entities.empty(raw_query=raw)
    return ent
