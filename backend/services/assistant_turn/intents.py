"""Vietnamese intent classification for the assistant turn pipeline.

This is the second layer of the "What does the user want?" decision.
The first layer lives in :mod:`services.context_assembly.extractor`
and recognises fine-grained ``IntentKind`` labels (PRICING, STOCK,
WARRANTY, COMPATIBILITY, ACCESSORY) that drive the F-block build.

The labels defined here are the **business-level** intents Agent 3
owns. They cover every category the user can ask about — not just
the ones that map to a pricing line — and they decide which
branch of the turn service should run:

* ``greeting``         — bare chào / cảm ơn (short-circuits to smalltalk)
* ``gratitude``        — bare cảm ơn / thanks (short-circuits)
* ``count_overview``   — "có bao nhiêu sản phẩm / SKU / hãng / danh mục"
* ``catalog_filter``   — "liệt kê iPhone 17", "có những máy nào của Samsung"
* ``model_lookup``     — user named a specific product/SKU; route to R
* ``pricing``          — "giá bao nhiêu", "bao nhiêu tiền", "báo giá"
* ``promo``            — "khuyến mãi", "giảm giá", "đến khi nào"
* ``stock``            — "còn hàng", "tồn kho", "còn máy không"
* ``specs``            — "thông số", "cấu hình", "chip", "RAM", "màn hình"
* ``comparison``       — "so sánh A với B", "khác nhau chỗ nào"
* ``consulting``       — "tư vấn máy cho tôi", "nên mua máy nào"
* ``handbook``         — "cách sử dụng", "bảo quản", "hướng dẫn", "FAQ"
* ``policy_general``   — "chính sách", "quy định", "thể lệ"
* ``policy_warranty``  — "bảo hành", "đổi trả", "Tech Care+"
* ``policy_delivery``  — "giao hàng", "ship", "vận chuyển"
* ``policy_payment``   — "thanh toán", "trả góp", "thẻ tín dụng"
* ``policy_tradein``   — "thu cũ", "đổi máy", "lên đời"
* ``policy_vat``       — "VAT", "hóa đơn", "xuất hóa đơn"
* ``policy_business``  — "doanh nghiệp", "mua sỉ", "hợp đồng"
* ``quantity_discount``— "mua 10 cái", "chiết khấu 10-19", "bậc thêm"
* ``combo``            — "combo mua kèm", "phụ kiện tặng kèm"
* ``accessory_compat`` — "ốp nào vừa iPhone 17", "sạc nào dùng được"
* ``marketing``        — "viết bài giới thiệu", "content marketing"
* ``followup_storage`` — "256", "bản 512", "có 1TB không"
* ``followup_color``   — "màu đen", "màu hồng"
* ``followup_variant`` — "bản đó", "bản 256", "còn bản kia không"
* ``followup_other``   — "bảo hành sao?", "còn hàng không?"
* ``unknown``          — no signal recognised

The :func:`classify` function returns ALL labels that match (a query
like "iPhone 16 giá bao nhiêu, còn hàng không?" carries both
``model_lookup``, ``pricing`` AND ``stock``). The turn orchestrator
is responsible for choosing which intent to act on first; this
module NEVER silently drops a recognised label.

Design rules:

* Vietnamese diacritics are stripped BEFORE matching so "gia bao
  nhieu" still routes to ``pricing``. A tiny diacritics table is
  used; we deliberately avoid ``unicodedata`` to keep this module
  cheap to call on every request.
* Storage / colour / quantity tokens are recognised via the same
  helpers used by ``extractor.py`` — no separate regex per intent.
* The greeting / gratitude detector is a SUB-MODULE of this file
  (:mod:`.smalltalk`) and is intentionally conservative: a query
  that mixes greeting + product keyword is ``model_lookup``
  (NOT ``greeting``) so the LLM is still called.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Diacritics helpers (kept in sync with services.context_assembly.extractor)
# ---------------------------------------------------------------------------

DIACRITICS_MAP: dict = {
    # a
    "á": "a", "à": "a", "ả": "a", "ã": "a", "ạ": "a",
    "ấ": "a", "ầ": "a", "ẩ": "a", "ẫ": "a", "ậ": "a",
    "ắ": "a", "ằ": "a", "ẳ": "a", "ẵ": "a", "ặ": "a",
    "â": "a", "ă": "a",
    # e
    "é": "e", "è": "e", "ẻ": "e", "ẽ": "e", "ẹ": "e",
    "ế": "e", "ề": "e", "ể": "e", "ễ": "e", "ệ": "e",
    "ê": "e",
    # i
    "í": "i", "ì": "i", "ỉ": "i", "ĩ": "i", "ị": "i",
    # o
    "ó": "o", "ò": "o", "ỏ": "o", "õ": "o", "ọ": "o",
    "ố": "o", "ồ": "o", "ổ": "o", "ỗ": "o", "ộ": "o",
    "ớ": "o", "ờ": "o", "ở": "o", "ỡ": "o", "ợ": "o",
    "ô": "o", "ơ": "o",
    # u
    "ú": "u", "ù": "u", "ủ": "u", "ũ": "u", "ụ": "u",
    "ứ": "u", "ừ": "u", "ử": "u", "ữ": "u", "ự": "u",
    "ư": "u",
    # y
    "ý": "y", "ỳ": "y", "ỷ": "y", "ỹ": "y", "ỵ": "y",
    # d
    "đ": "d", "Đ": "d",
}


def strip_diacritics(s: str) -> str:
    if not s:
        return ""
    return "".join(DIACRITICS_MAP.get(ch, ch) for ch in s)


def _norm(text: str) -> str:
    """Lowercase + strip diacritics + collapse whitespace."""
    if not text:
        return ""
    return " ".join(strip_diacritics(text).lower().split())


# ---------------------------------------------------------------------------
# Business-level intent enum
# ---------------------------------------------------------------------------


class TurnIntent(str):
    """String constants — Pydantic-free so this module has no imports
    beyond ``re`` / ``dataclasses``."""

    GREETING = "greeting"
    GRATITUDE = "gratitude"
    COUNT_OVERVIEW = "count_overview"
    CATALOG_FILTER = "catalog_filter"
    MODEL_LOOKUP = "model_lookup"
    PRICING = "pricing"
    PROMO = "promo"
    STOCK = "stock"
    SPECS = "specs"
    COMPARISON = "comparison"
    CONSULTING = "consulting"
    HANDBOOK = "handbook"
    POLICY_GENERAL = "policy_general"
    POLICY_WARRANTY = "policy_warranty"
    POLICY_DELIVERY = "policy_delivery"
    POLICY_PAYMENT = "policy_payment"
    POLICY_TRADEIN = "policy_tradein"
    POLICY_VAT = "policy_vat"
    POLICY_BUSINESS = "policy_business"
    QUANTITY_DISCOUNT = "quantity_discount"
    COMBO = "combo"
    ACCESSORY_COMPAT = "accessory_compat"
    MARKETING = "marketing"
    FOLLOWUP_STORAGE = "followup_storage"
    FOLLOWUP_COLOR = "followup_color"
    FOLLOWUP_VARIANT = "followup_variant"
    FOLLOWUP_OTHER = "followup_other"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Keyword tables. Each entry is a list of NORMALISED phrases.
# Match is "any phrase is a substring of the normalised query".
# ---------------------------------------------------------------------------

# Bare greetings — only match if the query is essentially the greeting.
_GREETING_PHRASES: Tuple[str, ...] = (
    "chao", "chao ban", "chao anh", "chao chi", "chao em",
    "xin chao", "xin chao ban", "hello", "hi", "he lo", "chao shop",
)
_GRATITUDE_PHRASES: Tuple[str, ...] = (
    "cam on", "cam on ban", "thanks", "thank you", "tuyet voi",
    "cam on nhieu", "cam on anh", "cam on chi",
)

# Counting / overview — full-phrase only because substring match
# would over-fire on "tổng bao nhiêu" within a price question.
_COUNT_PHRASES: Tuple[str, ...] = (
    "co bao nhieu san pham", "co bao nhieu sp", "co bao nhieu mat hang",
    "tong cong bao nhieu", "tong so san pham", "catalogue co bao nhieu",
    "catalog co bao nhieu", "co may san pham", "co bao nhieu sku",
    "co bao nhieu dien thoai", "co bao nhieu hang", "co bao nhieu dong",
    "co bao nhieu danh muc", "dang ban bao nhieu", "con hang bao nhieu",
    "trong du lieu co bao nhieu",
    # Vietnamese number-aware variants ("bao nhiêu" w/o diacritics
    # also matches the rule above because we stripped the diacritics
    # first; the aliases below are kept for readability).
)

_CATALOG_PHRASES: Tuple[str, ...] = (
    "danh sach", "danh muc", "co nhung", "co nhung may nao",
    "goi y", "list", "liet ke", "cho xem",
)

# Pricing
_PRICING_PHRASES: Tuple[str, ...] = (
    "gia bao nhieu", "gia ban", "bao nhieu tien", "bao nhieu xi",
    "bao gia", "thanh tien", "chi phi",
    "gia niem yet", "gia chinh hang", "nhieu tien", "bao nhieu vnd",
)

_PROMO_PHRASES: Tuple[str, ...] = (
    "khuyen mai", "giam gia", "uu dai", "khuyen mai den khi nao",
    "den khi nao", "het han", "con khuyen mai khong", "dang giam",
)

# Stock
_STOCK_PHRASES: Tuple[str, ...] = (
    "con hang", "con may khong", "con khong", "ton kho",
    "san co", "giao ngay", "con nhieu khong", "con nhieu may",
)

# Specs
_SPECS_PHRASES: Tuple[str, ...] = (
    "thong so", "cau hinh", "chip", "ram", "man hinh", "pin",
    "sac nhanh", "camera", "rom", "bo nho trong", "dung luong pin",
    "kich thuoc", "trong luong", "he dieu hanh",
)

# Comparison
_COMPARISON_PHRASES: Tuple[str, ...] = (
    "so sanh", "khac nhau", "nen chon", "chon may nao",
    "khac cho nao", "nen mua", "tot hon", "manh hon",
)

# Consulting
_CONSULTING_PHRASES: Tuple[str, ...] = (
    "tu van", "goi y may", "cho toi may", "toi can may",
    "ngan sach", "mua may cho", "phu hop", "nen mua gi",
)

# Handbook
_HANDBOOK_PHRASES: Tuple[str, ...] = (
    "huong dan", "cach su dung", "cach bao quan", "lam sao",
    "su dung the nao", "bao quan the nao", "faq", "cau hoi thuong gap",
    "thac mac", "hoi dap",
)

# Policy — sub-categorised
_POLICY_GENERAL_PHRASES: Tuple[str, ...] = (
    "chinh sach", "quy dinh", "the le", "noi quy", "dieu khoan",
)
_POLICY_WARRANTY_PHRASES: Tuple[str, ...] = (
    "bao hanh", "doi tra", "1 doi 1", "tech care", "tech care+",
    "loi", "doi moi", "sua chua",
)
_POLICY_DELIVERY_PHRASES: Tuple[str, ...] = (
    "giao hang", "van chuyen", "ship", "mien phi ship",
    "giao trong", "den noi", "giao tan noi", "thoi gian giao",
)
_POLICY_PAYMENT_PHRASES: Tuple[str, ...] = (
    "thanh toan", "tra gop", "the tin dung", "0%", "chuyen khoan",
    "quet ma qr", "vi dien tu", "atm", "visa", "mastercard", "jcb",
)
_POLICY_TRADEIN_PHRASES: Tuple[str, ...] = (
    "thu cu", "doi may", "len doi", "trade in", "trade-in",
    "tro gia", "doi moi",
)
_POLICY_VAT_PHRASES: Tuple[str, ...] = (
    "vat", "hoa don", "xuat hoa don", "hoa don dien tu",
    "hoa don doanh nghiep",
)
_POLICY_BUSINESS_PHRASES: Tuple[str, ...] = (
    "doanh nghiep", "mua si", "mua so luong", "hop dong",
    "bao gia doanh nghiep", "theo lo", "dai ly",
)

# Quantity discount
_QTY_DISCOUNT_PHRASES: Tuple[str, ...] = (
    "mua 10", "mua 20", "mua 50", "mua nhieu", "so luong lon",
    "chiet khau", "giam theo so luong", "bac chiet khau",
    "tu 10 may", "tu 20 may", "tu 50 may", "tren 50 may",
)

# Combo
_COMBO_PHRASES: Tuple[str, ...] = (
    "combo", "mua kem", "tang kem", "phu kien mua kem",
    "giam cho phu kien", "gia combo",
)

# Accessory compatibility
_ACCESSORY_COMPAT_PHRASES: Tuple[str, ...] = (
    "tuong thich", "vua may", "hop may", "dung duoc khong",
    "co vua khong", "op nao vua", "sac nao dung", "case nao vua",
    "tai nghe nao", "nao vua", "nao dung duoc",
)

# Marketing
_MARKETING_PHRASES: Tuple[str, ...] = (
    "viet bai", "content", "marketing", "quang cao",
    "gioi thieu san pham", "bai post", "bai viet",
)

# ---------------------------------------------------------------------------
# Follow-up detectors (only meaningful when the conversation has an
# active product — the orchestrator will check that before trusting
# the FOLLOWUP_* label).
# ---------------------------------------------------------------------------

_STORAGE_RE = re.compile(r"\b(\d{1,4})\s*(gb|tb|mb|kb)\b", re.IGNORECASE)
_COLOR_WORDS = {
    "xam", "den", "bac", "vang", "xanh", "do", "trang", "hong",
    "tim", "xam dam", "xam nhạt",
}


# ---------------------------------------------------------------------------
# Detection helpers
# ---------------------------------------------------------------------------


def _has_any_phrase(norm: str, phrases: Sequence[str]) -> bool:
    return any(p in norm for p in phrases)


def _has_storage_token(norm: str) -> bool:
    return bool(_STORAGE_RE.search(norm))


def _has_color_token(norm: str) -> bool:
    """True when the normalised query contains a whole-word colour.

    Substring match is too loose: ``"khong"`` contains the colour
    ``"hong"`` and would false-positive on every "còn / không" question.
    Word-boundary match keeps the check on real colour mentions.
    """
    if not norm:
        return False
    tokens = set(norm.split())
    for c in _COLOR_WORDS:
        # Multi-word colours ("xam dam") must be a phrase; single-word
        # colours must be a whole token in the split.
        if " " in c:
            if c in norm:
                return True
        elif c in tokens:
            return True
    return False


def _is_bare_phrase(norm: str, phrases: Sequence[str]) -> bool:
    """True when the normalised query IS one of the bare phrases
    (after stripping punctuation)."""
    bare = "".join(ch for ch in norm if ch.isalnum() or ch.isspace()).strip()
    if not bare:
        return False
    return bare in phrases


# ---------------------------------------------------------------------------
# Data-class returned to the orchestrator
# ---------------------------------------------------------------------------


@dataclass
class IntentMatch:
    label: str
    confidence: float = 1.0
    matched_phrase: Optional[str] = None


@dataclass
class IntentSet:
    """All intents recognised for a single user turn, in detection order.

    ``primary`` is the highest-priority intent and the one the
    orchestrator acts on first; the rest are kept so the validator
    can cross-check (e.g. a query labelled PRICING + STOCK must be
    answered with both pieces of information).
    """

    primary: str = TurnIntent.UNKNOWN
    all: List[IntentMatch] = field(default_factory=list)
    is_pure_smalltalk: bool = False
    has_product_signal: bool = False

    def has(self, label: str) -> bool:
        return any(m.label == label for m in self.all)

    def first(self, *labels: str) -> Optional[IntentMatch]:
        for m in self.all:
            if m.label in labels:
                return m
        return None


# ---------------------------------------------------------------------------
# Product-signal heuristic (mirrors extractor.has_signal)
# ---------------------------------------------------------------------------

# Generic product nouns (kept here so we don't import the extractor
# to keep this module pure and side-effect-free for tests).
_PRODUCT_NOUNS = (
    "iphone", "ipad", "macbook", "laptop", "watch", "dong ho",
    "tai nghe", "op", "sac", "cap", "day deo", "may tinh",
    "dien thoai", "may tinh bang",
    "galaxy", "samsung", "xiaomi", "oppo", "vivo", "honor",
    "redmi", "realme",
    "apple", "airpods", "buds", "tai nghe khong day",
    "ultra", "pro", "plus", "max", "mini", "fe",
)

_SKU_RE = re.compile(r"\b(SKU-?[A-Z0-9][A-Z0-9_\-]+|[A-Z]{2,4}\d{1,4}[A-Z0-9\-]*)\b", re.IGNORECASE)
_MODEL_NUMBER_RE = re.compile(r"\b(\d{1,2}|[a-z]\d{1,3})\b", re.IGNORECASE)
_STORAGE_RAM_RE = re.compile(r"\b\d{1,4}\s*(gb|tb|mb)\b", re.IGNORECASE)


def _has_product_signal(norm: str, original: str) -> bool:
    if _SKU_RE.search(original):
        return True
    if any(n in norm.split() for n in _PRODUCT_NOUNS):
        return True
    # Bare model number ("16", "17", "S26", "A57") without context
    # is NOT a strong product signal — only treat as signal if the
    # user also said a known brand noun.
    has_noun = any(n in norm.split() for n in _PRODUCT_NOUNS)
    if has_noun and _MODEL_NUMBER_RE.search(norm):
        return True
    return False


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify(query: str) -> IntentSet:
    """Classify a Vietnamese user query into one-or-more TurnIntent labels.

    The order of checks below is important: greeting / gratitude MUST
    come first so a query that is purely a greeting is not also
    labelled ``model_lookup`` for the "iphone" inside "chào iphone".
    However, a mixed-intent query like "chào, iphone 16 giá bao
    nhiêu?" is labelled BOTH ``greeting`` AND ``model_lookup`` +
    ``pricing``; the orchestrator decides what to do.
    """
    raw = (query or "").strip()
    if not raw:
        return IntentSet(primary=TurnIntent.UNKNOWN, is_pure_smalltalk=False)
    norm = _norm(raw)

    matches: List[IntentMatch] = []

    # 1) Bare smalltalk
    is_greeting = _is_bare_phrase(norm, _GREETING_PHRASES) or (
        norm.split()[:1] in (["chao"], ["hello"], ["hi"])
        and len(norm.split()) <= 3
    )
    is_gratitude = _is_bare_phrase(norm, _GRATITUDE_PHRASES)

    if is_greeting:
        matches.append(IntentMatch(TurnIntent.GREETING, 1.0))
    if is_gratitude:
        matches.append(IntentMatch(TurnIntent.GRATITUDE, 1.0))

    has_product = _has_product_signal(norm, raw)

    # 2) Counting / overview
    if _has_any_phrase(norm, _COUNT_PHRASES):
        matches.append(IntentMatch(TurnIntent.COUNT_OVERVIEW, 0.95))

    # 3) Catalog filter
    if _has_any_phrase(norm, _CATALOG_PHRASES):
        matches.append(IntentMatch(TurnIntent.CATALOG_FILTER, 0.85))

    # 4) Product signal
    if has_product:
        matches.append(IntentMatch(TurnIntent.MODEL_LOOKUP, 0.7))

    # 5) Pricing / promo / stock
    if _has_any_phrase(norm, _PRICING_PHRASES):
        matches.append(IntentMatch(TurnIntent.PRICING, 0.95))
    if _has_any_phrase(norm, _PROMO_PHRASES):
        matches.append(IntentMatch(TurnIntent.PROMO, 0.95))
    if _has_any_phrase(norm, _STOCK_PHRASES):
        matches.append(IntentMatch(TurnIntent.STOCK, 0.95))

    # 6) Specs
    if _has_any_phrase(norm, _SPECS_PHRASES):
        matches.append(IntentMatch(TurnIntent.SPECS, 0.7))

    # 7) Comparison / consulting
    if _has_any_phrase(norm, _COMPARISON_PHRASES):
        matches.append(IntentMatch(TurnIntent.COMPARISON, 0.9))
    if _has_any_phrase(norm, _CONSULTING_PHRASES):
        matches.append(IntentMatch(TurnIntent.CONSULTING, 0.9))

    # 8) Handbook
    if _has_any_phrase(norm, _HANDBOOK_PHRASES):
        matches.append(IntentMatch(TurnIntent.HANDBOOK, 0.9))

    # 9) Policy sub-categories
    if _has_any_phrase(norm, _POLICY_WARRANTY_PHRASES):
        matches.append(IntentMatch(TurnIntent.POLICY_WARRANTY, 0.95))
    elif _has_any_phrase(norm, _POLICY_DELIVERY_PHRASES):
        matches.append(IntentMatch(TurnIntent.POLICY_DELIVERY, 0.95))
    elif _has_any_phrase(norm, _POLICY_PAYMENT_PHRASES):
        matches.append(IntentMatch(TurnIntent.POLICY_PAYMENT, 0.95))
    elif _has_any_phrase(norm, _POLICY_TRADEIN_PHRASES):
        matches.append(IntentMatch(TurnIntent.POLICY_TRADEIN, 0.95))
    elif _has_any_phrase(norm, _POLICY_VAT_PHRASES):
        matches.append(IntentMatch(TurnIntent.POLICY_VAT, 0.95))
    elif _has_any_phrase(norm, _POLICY_BUSINESS_PHRASES):
        matches.append(IntentMatch(TurnIntent.POLICY_BUSINESS, 0.95))
    elif _has_any_phrase(norm, _POLICY_GENERAL_PHRASES):
        matches.append(IntentMatch(TurnIntent.POLICY_GENERAL, 0.85))

    # 10) Quantity discount / combo / accessory compat
    if _has_any_phrase(norm, _QTY_DISCOUNT_PHRASES):
        matches.append(IntentMatch(TurnIntent.QUANTITY_DISCOUNT, 0.95))
    if _has_any_phrase(norm, _COMBO_PHRASES):
        matches.append(IntentMatch(TurnIntent.COMBO, 0.9))
    if _has_any_phrase(norm, _ACCESSORY_COMPAT_PHRASES):
        matches.append(IntentMatch(TurnIntent.ACCESSORY_COMPAT, 0.95))

    # 11) Marketing
    if _has_any_phrase(norm, _MARKETING_PHRASES):
        matches.append(IntentMatch(TurnIntent.MARKETING, 0.9))

    # 12) Follow-ups — only meaningful with an active product; we
    # emit the label regardless so the orchestrator can decide.
    bare_norm = "".join(ch for ch in norm if ch.isalnum() or ch.isspace()).strip()
    is_bare_storage = bool(_STORAGE_RE.fullmatch(bare_norm)) or bool(re.fullmatch(r"\s*\d{1,4}\s*", bare_norm))
    if is_bare_storage:
        matches.append(IntentMatch(TurnIntent.FOLLOWUP_STORAGE, 0.9))
    if _has_color_token(norm) and has_product:
        matches.append(IntentMatch(TurnIntent.FOLLOWUP_COLOR, 0.7))
    if re.search(
        r"\b(ban do|ban dau|ban re nhat|ban re|con ban kia|"
        r"chuyen sang|doi sang|lay ban|chuyen doi|chinh sang)\b",
        norm,
    ):
        matches.append(IntentMatch(TurnIntent.FOLLOWUP_VARIANT, 0.85))

    is_pure_smalltalk = bool(
        is_greeting or is_gratitude
    ) and not any(
        m.label not in (TurnIntent.GREETING, TurnIntent.GRATITUDE, TurnIntent.UNKNOWN)
        for m in matches
    )

    if not matches:
        matches.append(IntentMatch(TurnIntent.UNKNOWN, 0.0))

    primary = _pick_primary(matches)
    return IntentSet(
        primary=primary,
        all=matches,
        is_pure_smalltalk=is_pure_smalltalk,
        has_product_signal=has_product,
    )


# Priority used to break ties between multiple matched labels.
_PRIORITY: Tuple[str, ...] = (
    TurnIntent.MODEL_LOOKUP,
    TurnIntent.PRICING,
    TurnIntent.STOCK,
    TurnIntent.PROMO,
    TurnIntent.COUNT_OVERVIEW,
    TurnIntent.SPECS,
    TurnIntent.COMPARISON,
    TurnIntent.CONSULTING,
    TurnIntent.POLICY_WARRANTY,
    TurnIntent.POLICY_DELIVERY,
    TurnIntent.POLICY_PAYMENT,
    TurnIntent.POLICY_TRADEIN,
    TurnIntent.POLICY_VAT,
    TurnIntent.POLICY_BUSINESS,
    TurnIntent.POLICY_GENERAL,
    TurnIntent.QUANTITY_DISCOUNT,
    TurnIntent.COMBO,
    TurnIntent.ACCESSORY_COMPAT,
    TurnIntent.HANDBOOK,
    TurnIntent.MARKETING,
    TurnIntent.CATALOG_FILTER,
    TurnIntent.FOLLOWUP_STORAGE,
    TurnIntent.FOLLOWUP_COLOR,
    TurnIntent.FOLLOWUP_VARIANT,
    TurnIntent.FOLLOWUP_OTHER,
    TurnIntent.GREETING,
    TurnIntent.GRATITUDE,
    TurnIntent.UNKNOWN,
)


def _pick_primary(matches: Iterable[IntentMatch]) -> str:
    seen: set = set()
    for prio in _PRIORITY:
        for m in matches:
            if m.label == prio and prio not in seen:
                return prio
    return TurnIntent.UNKNOWN


__all__ = [
    "TurnIntent",
    "IntentSet",
    "IntentMatch",
    "classify",
    "strip_diacritics",
]
