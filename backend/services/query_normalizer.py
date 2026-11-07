"""Structured query request normalizer.

Turns a raw Vietnamese assistant query plus the active conversation
state into a ``NormalizedRequest`` dataclass. The normalizer is
deterministic (regex + lexer + lightweight phrase tables); the LLM
is NEVER asked to produce JSON that runs Mongo queries — code only
executes the ops in this module,
and its output is the single source the route layer uses to
decide what deterministic answer to render.

Why a normalizer and not just regexes in the orchestrator:
  * The orchestrator's regex stack (``extractor._detect_*``) was
    keyed to whatever the assistant pipeline happens to need. This
    module deduplicates the rules, adds the budget/sort/top-N
    primitives the assistant used to skip, and serialises the
    output so other services (catalog_query, validator) can read
    it without re-parsing the raw query.
  * No I/O. Pure function. Tested in isolation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from services.assistant_turn.intents import strip_diacritics as _strip_diacritics_full
from services.assistant_turn.intents import _SKU_RE




@dataclass
class NormalizedRequest:
    """The internal representation of a user turn.

    ``intents`` are business-level labels (not the pipeline's
    ``IntentKind`` enum); both layers exist because the two
    taxonomies carry slightly different guarantees — this layer
    is what the deterministic answer needs.
    """
    raw_query: str
    intents: List[str] = field(default_factory=list)

    brand: Optional[str] = None
    product_name: Optional[str] = None
    sku: Optional[str] = None
    model_family: Optional[str] = None

    category_name: Optional[str] = None
    storage: Optional[str] = None
    color: Optional[str] = None
    in_stock_only: bool = False
    exclude_storage: Optional[str] = None
    exclude_color: Optional[str] = None
    exclude_brand: Optional[str] = None

    budget_min: Optional[int] = None
    budget_max: Optional[int] = None
    budget_approx: bool = False

    quantity: Optional[int] = None

    rank_by: Optional[str] = None
    rank_direction: Optional[str] = None
    rank_limit: Optional[int] = None

    references_active: bool = False
    pending_question: Optional[str] = None
    missing_fields: List[str] = field(default_factory=list)
    is_pricing_confirmation: bool = False

    detected_comparison: bool = False




_INTENT_PHRASES: Dict[str, Tuple[str, ...]] = {
    "ranking_max": (
        "mac nhat", "dat nhat", "cao nhat", "lon nhat",
        "cao gia nhat", "gia cao nhat", "nhieu tien nhat",
        "gia dat nhat", "gia mac nhat", "gia lon nhat",
        "nao dat nhat", "nao mac nhat", "nao nhieu tien nhat",
        "highest price", "most expensive", "expensive",
        "price the highest", "cost the most",
    ),
    "best_model": (
        "tot nhat", "manh nhat", "ok nhat", "ngon nhat",
        "nao tot nhat", "nao manh nhat", "nao ok nhat",
        "nao ngon nhat", "nao dang mua nhat",
    ),
    "ranking_min": (
        "re nhat", "thap nhat", "gia thap nhat", "gia re nhat",
        "nho nhat", "thap gia nhat", "re tien nhat",
        "nao re nhat", "nao gia thap nhat",
    ),
    "overview": (
        "co bao nhieu", "tong cong", "tong so", "catalogue co bao nhieu",
        "catalog co bao nhieu", "dang ban bao nhieu", "co may",
        "trong du lieu",
    ),
    "brand_listing": (
        "hang dien thoai", "hang may", "doanh sach hang",
        "co nhung hang", "hang nao", "do anh em nao san xuat",
        "cac hang", "danh sach hang", "thuong hieu",
        "hang dien thoai nao", "hang nao vay",
        "cua hang gi", "hang gi", "ban hang gi", "co ban may gi",
    ),
    "warranty": (
        "bao hanh", "doi tra", "loai", "1 doi 1",
    ),
    "stock": (
        "con hang", "ton kho", "con may", "san co", "giao ngay",
        "con nhieu", "con it",
    ),
    "promo": (
        "khuyen mai", "giam gia", "uu dai", "dang giam", "het han",
        "khuyen mai gi", "chinh sach khuyen mai",
    ),
    "compatibility": (
        "tuong thich", "vua voi", "hop voi", "dung duoc",
        "chay duoc", "sac cho", "sac ip",
    ),
    "accessory": (
        "op", "cap", "sac", "day deo", "adapter", "tai nghe", "bao da",
        "phu kien", "phụ kiện",
    ),
    "consult": (
        "tu van", "goi y", "nen mua", "tot hay khong", "ok nhat",
        "phu hop", "lua chon", "chon may", "chon gi",
    ),
    "combo": (
        "combo", "mua kem", "tang kem", "mua may tang",
    ),
    "comparison": (
        "so sanh", "khac nhau", "tot hon", "manh hon", "nen chon",
        "vs", "hay ",
        "compare", "comparison", "which one",
        "cheaper", "difference",
    ),
    "memory_question": (
        "bao nhieu gb", "may gb", "dung luong bao nhieu",
        "rom bao nhieu", "bo nho bao nhieu", "ram may",
    ),
}

_KNOWN_BRANDS: Dict[str, str] = {
    "apple": "Apple", "iphone": "Apple",
    "samsung": "Samsung", "galaxy": "Samsung",
    "xiaomi": "Xiaomi", "redmi": "Xiaomi", "poco": "Xiaomi",
    "oppo": "OPPO",
    "vivo": "vivo",
    "honor": "HONOR",
    "realme": "Realme",
    "huawei": "Huawei",
}

_BRANDS_RE = re.compile(r"\b(" + "|".join(sorted(_KNOWN_BRANDS, key=len, reverse=True)) + r")\b", re.IGNORECASE)

_CATEGORY_PHRASES: Dict[str, Tuple[str, ...]] = {
    "phone": ("điện thoại", "dien thoai", "smartphone", "phone", "may"),
    "tablet": ("máy tính bảng", "may tinh bang", "tablet", "ipad"),
    "laptop": ("laptop", "macbook"),
    "watch": ("đồng hồ", "dong ho", "watch"),
    "earphone": ("tai nghe", "earphone", "airpods", "buds"),
    "charger": ("sạc", "sac", "cáp", "cap", "adapter"),
    "case": ("ốp", "op", "bao da"),
}

_GENERIC_COUNT_NOUNS: Tuple[str, ...] = (
    "may", "chiec", "san pham", "con", "cai", "mau",
)

_TOP_N_NOUNS: Tuple[str, ...] = tuple(sorted(
    {
        _strip_diacritics_full(p)
        for phrases in _CATEGORY_PHRASES.values()
        for p in phrases
    } | set(_GENERIC_COUNT_NOUNS),
    key=len,
    reverse=True,
))

_TOP_N_RE = re.compile(
    r"(?<![\w])(\d{1,3})\s*(?:"
    + "|".join(re.escape(n) for n in _TOP_N_NOUNS)
    + r")\b"
)




_TRIEU = "triệu"
_TY = "tỷ"
_K = "k"
_DONG = "đồng"
_TRIEU_RE = re.compile(
    r"(?<![\w/])(?P<n>\d+(?:[.,]\d+)?)\s*(?:triệu|trieu|tr)\b",
    re.IGNORECASE,
)
_TY_RE = re.compile(
    r"(?<![\w/])(?P<n>\d+(?:[.,]\d+)?)\s*(?:tỷ|ty)\b",
    re.IGNORECASE,
)
_K_RE = re.compile(
    r"(?<![\w/])(?P<n>\d+(?:[.,]\d+)?)\s*(?:k|nghìn|nghin)\b",
    re.IGNORECASE,
)
_DONG_RE = re.compile(
    r"(?<![\w/])(?P<n>\d+(?:[.,]\d+)?)\s*(?:đ|đồng|dong|vnd|vnđ)\b",
    re.IGNORECASE,
)
_PLAIN_RE = re.compile(r"(?<![\w/])(?P<n>\d+(?:[.,]\d+)?)(?!\w)")

_RANGE_RE = re.compile(
    r"(?:từ\s*)?(?P<a>\d[\d.,]*\s*(?:triệu|trieu|tr|đ|đồng|nghìn|nghin|k|ty|tỷ|vnd|vnđ)?)"
    r"\s*(?:đến|den|–|—|-|~)\s*"
    r"(?P<b>\d[\d.,]*\s*(?:triệu|trieu|tr|đ|đồng|nghìn|nghin|k|ty|tỷ|vnd|vnđ)?)",
    re.IGNORECASE,
)


def _parse_vnd_token(num: str, unit: Optional[str]) -> Optional[int]:
    """Return the VND amount of a (number, unit) pair."""
    if not num:
        return None
    try:
        n = float(str(num).replace(".", "").replace(",", "."))
    except (TypeError, ValueError):
        return None
    u = (unit or "").lower()
    if u in ("triệu", "trieu", "tr", "t"):
        return int(round(n * 1_000_000))
    if u in ("tỷ", "ty", "b", "billion"):
        return int(round(n * 1_000_000_000))
    if u in ("k", "nghìn", "nghin"):
        return int(round(n * 1_000))
    if u in ("đ", "đồng", "dong", "vnd", "vnđ", ""):
        return int(round(n))
    return int(round(n))


def _detect_amount(text: str) -> Optional[int]:
    """Read a single VND amount from a Vietnamese money expression.

    Order: ty → trieu → dong → plain. The first hit wins so we do
    not collapse "10 triệu" into "10 VND". Bare integers below the
    product-price threshold (≥ 200.000) are never treated as money
    — model numbers like "17", "256" don't belong on a money chart.
    """
    for rx, unit in (
        (_TY_RE, "ty"),
        (_TRIEU_RE, "triệu"),
        (_K_RE, "k"),
        (_DONG_RE, "đ"),
    ):
        m = rx.search(text)
        if m:
            v = _parse_vnd_token(m.group("n"), unit)
            if v is not None and v > 0:
                return v
    m = _PLAIN_RE.search(text)
    if m:
        v = _parse_vnd_token(m.group("n"), "đ")
        if v is not None and v >= 200_000:
            return v
    return None


def _detect_range(text: str) -> Tuple[Optional[int], Optional[int], bool]:
    """Return ``(min_vnd, max_vnd, approx)`` from a Vietnamese range expression.

    ``approx`` is True when the range uses the "tầm X" idiom — we
    surface it explicitly in the answer so the user knows whether
    the filter is a hard boundary or a soft +/-10% rule.
    """
    m = _RANGE_RE.search(text)
    if not m:
        return None, None, False
    a_text = m.group("a")
    b_text = m.group("b")
    a = _detect_amount(a_text) or _parse_vnd_token(a_text, None)
    b = _detect_amount(b_text) or _parse_vnd_token(b_text, None)
    if a is None or b is None:
        return None, None, False
    if a > b:
        a, b = b, a
    return a, b, False




def _norm(text: str) -> str:
    """Lowercase + collapse whitespace; no diacritics stripping.

    We keep diacritics in the phrase tables so "Điện thoại" and
    "điện thoại" both match without alias tables.
    """
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.strip().lower())


def _canon_norm(text: str) -> str:
    """Diacritics-stripped + lowercased + whitespace-collapsed.

    Used for phrase-table membership, not for output. Punctuation is
    kept as a separator so "đắt nhất?" still tokenises to
    ``["dat", "nhat"]`` instead of ``["dat", "nhat?"]``.
    """
    if not text:
        return ""
    return re.sub(r"\s+", " ", _strip_diacritics_simple(text or "").lower())


_BUDGET_SCOPE_RE = re.compile(
    r"(?<![a-zả-ỹ])"
    r"(?:khoảng|dưới|trên|tầm|tầm\s*dưới|tầm\s*trên|dưới\s*chỉ|"
    r"max|min|tối\s*đa|tối\s*thiểu|trong\s*vòng)\s+",
    re.IGNORECASE,
)

_UNDER_QUESTION_RE = re.compile(
    r"^(?:dưới|khoảng|tầm|trên|tối\s*đa|tối\s*thiểu)\s+[\d.,]+\s*(?:triệu|trieu|tr|đ|đồng|nghìn|k|ty|tỷ|vnd|vnđ)\s*[\?\.!\u003f\u0021\u3002]*\s*$",
    re.IGNORECASE,
)

_CONFIRM_TAG = r"(?:\?{1,3}|a|à|ạ|hả|đúng(?:\s*không)?|nhi|vậy|vay)\s*[?!.]*"

_CONFIRM_AMOUNT = (
    r"\d[\d.,]*(?:\s*(?:trieu|tr|dong|d|nghin|ty|vnd))"
)

_CONFIRM_PRICE_RE = re.compile(
    r"^(?:gia\s*)?" + _CONFIRM_AMOUNT + r"\s*" + _CONFIRM_TAG + r"$",
    re.IGNORECASE,
)

_CONFIRM_PRICE_REF_RE = re.compile(
    r"^(?:con\s*nay|con\s*ni|cai\s*nay|may\s*nay|san\s*pham\s*nay|"
    r"gia\s+cua\s*con\s*nay|con\s+do|hang\s*nay)\s*"
    r"(?:gia\s*)?" + _CONFIRM_AMOUNT + r"\s*" + _CONFIRM_TAG + r"$",
    re.IGNORECASE,
)

_REJECT_TOKEN_RE = re.compile(
    r"\b(?:không\s*lấy|bỏ|bỏ\s*qua|bỏ\s*đi|trừ|trừ\s*ra|loại\s*trừ|loại\s*ra|không\s*phải)\b",
    re.IGNORECASE,
)


def _strip_diacritics_simple(s: str) -> str:
    """Strip every Vietnamese diacritic for phrase lookups.

    Delegates to the complete table in ``assistant_turn.intents`` —
    the previous local table covered only 15 characters and left
    "ắ"/"ù"/"ũ" intact, so phrases like "mắc nhất" or "thùy" never
    matched their stripped spellings.
    """
    return _strip_diacritics_full(s or "")


_INTENT_PRIORITY: Tuple[str, ...] = (
    "ranking_max",
    "ranking_min",
    "best_model",
    "overview",
    "brand_listing",
    "browse_category",
    "compatibility",
    "warranty",
    "stock",
    "promo",
    "combo",
    "comparison",
    "consult",
    "memory_question",
    "accessory",
    "unknown",
)

#: A head query names a category or a brand and nothing else — "tai
#: nghe", "sạc nhanh", "samsung". Such a turn must be answered from
#: the catalogue, not by free-form generation, because the model
#: otherwise treats the retrieved handbook as a template to complete.
_HEAD_QUERY_MAX_TOKENS = 4
_HEAD_QUERY_FILLERS: Tuple[str, ...] = (
    "shop", "anh", "chi", "em", "ban", "toi", "minh", "co", "khong",
    "gi", "ve", "la", "cho", "xin", "oi", "nhe", "ay", "vay", "nao",
    "giup", "giup", "em", "de", "voi", "hang", "loai", "danh", "sach",
    "xem", "thuong", "hieu", "cac", "nhung", "con", "san", "pham",
    "dang", "co", "ban", "vai", "the",
)


def _tokenize_canon(text: str) -> List[str]:
    """Split canonical text into word tokens, dropping punctuation.

    "đắt nhất?" → ["dat", "nhat"]. Keeping punctuation attached to
    the token made phrase matching fail whenever the customer closed
    the question with "?" or a comma.
    """
    return [t for t in re.split(r"[^\w+]+", _canon_norm(text)) if t]


def _phrase_tokens(phrase: str) -> List[str]:
    return [t for t in re.split(r"[^\w+]+", _canon_norm(phrase)) if t]


def _order_intents(labels: List[str]) -> List[str]:
    """Sort matched labels by precedence, keeping unknown labels last."""
    known = [lb for lb in _INTENT_PRIORITY if lb in labels]
    extra = [lb for lb in labels if lb not in _INTENT_PRIORITY]
    return known + extra or labels


def _has_any_norm(norm: str, phrases: Sequence[str]) -> bool:
    """True when any phrase appears as a whole token run in ``norm``.

    Token-based rather than substring-based so "ốp" does not fire on
    the "op" inside "OPPO". The phrase may span several tokens
    ("phụ kiện"), so single-word and multi-word forms are handled
    separately.
    """
    tokens = _tokenize_canon(norm)
    for p in phrases:
        needle = _phrase_tokens(p)
        if not needle:
            continue
        span = len(needle)
        for i in range(len(tokens) - span + 1):
            if tokens[i:i + span] == needle:
                return True
    return False




def _is_head_query(tokens: List[str]) -> bool:
    """True when the turn names a category/brand and nothing more.

    "tai nghe", "sạc nhanh", "iphone 18" are search-style head
    queries. They carry no price, stock or policy intent, so they are
    answered from the catalogue rather than from free generation.
    """
    if not tokens or len(tokens) > _HEAD_QUERY_MAX_TOKENS:
        return False
    fillers = set(_HEAD_QUERY_FILLERS)
    content = [t for t in tokens if t not in fillers]
    if not content:
        return False
    # A bare number is a variant ("256"), not a head query.
    if all(re.fullmatch(r"\d+", t) for t in content):
        return False
    return True


def normalize(query: str, *, active_state: Optional[Dict[str, Any]] = None) -> NormalizedRequest:
    """Parse a raw Vietnamese query into a ``NormalizedRequest``.

    ``active_state`` is the dict form of :class:`ConversationState`
    so the function stays pure / sync. The deduper does NOT mutate
    it; follow-up resolution lives in ``conversation_state``.

    The query is first rewritten by the colloquial normaliser, so
    "brand đt", "ip18 pro" and "tầm 10 củ" reach the same intent
    tables as their formal spellings.
    """
    from services.colloquial import normalize_colloquial

    raw = normalize_colloquial((query or "").strip())
    req = NormalizedRequest(raw_query=raw)
    if not raw:
        return req
    norm = _norm(raw)
    short = _strip_diacritics_simple(norm)

    brand_match = _BRANDS_RE.search(short)
    if brand_match:
        canonical = _KNOWN_BRANDS.get(brand_match.group(1).lower())
        if canonical:
            req.brand = canonical

    matched_intents = [
        label for label, phrases in _INTENT_PHRASES.items()
        if _has_any_norm(norm, phrases)
    ]
    if not matched_intents:
        matched_intents.append("unknown")
    req.intents = _order_intents(matched_intents)

    category_match: Optional[str] = None
    brand_token_set = set(_tokenize_canon(req.brand or "")) if req.brand else set()
    haystack_tokens = [t for t in _tokenize_canon(raw) if t not in brand_token_set]
    for cat_name, phrases in sorted(
        _CATEGORY_PHRASES.items(),
        key=lambda kv: -max(len(p) for p in kv[1]),
    ):
        matched = False
        for p in phrases:
            needle = _phrase_tokens(p)
            if not needle:
                continue
            span = len(needle)
            if span == 1:
                if needle[0] in haystack_tokens:
                    matched = True
                    break
                continue
            for i in range(len(haystack_tokens) - span + 1):
                if haystack_tokens[i:i + span] == needle:
                    matched = True
                    break
            if matched:
                break
        if matched:
            category_match = cat_name
            break
    req.category_name = category_match

    # A head query ("tai nghe", "sạc nhanh") names a category without
    # asking anything else. It is routed to the catalogue listing so
    # the model never free-generates an answer from the handbook.
    if (
        category_match
        and set(req.intents) <= {"accessory", "unknown"}
        and req.brand is None
        and not req.sku
        and not req.budget_max
        and not req.budget_min
        and _is_head_query(_tokenize_canon(raw))
    ):
        req.intents = _order_intents(["browse_category", "unknown"])

    sku = _SKU_RE.search(raw)
    if sku:
        req.sku = sku.group(0).upper()
    storage_m = re.search(r"\b(\d{1,4})\s*(gb|tb|mb)\b", raw, re.IGNORECASE)
    if storage_m:
        unit = storage_m.group(2).upper()
        if unit == "MB":
            unit = "GB"
        req.storage = f"{storage_m.group(1)}{unit}"
    color_m = re.search(
        r"\b(xám|đen|bạc|vàng|xanh|đỏ|trắng|hồng|tím|titan|starlight|midnight|graphite|silver|gold|rose gold|alpine|blue)\b",
        raw,
        re.IGNORECASE,
    )
    if color_m:
        req.color = color_m.group(0).strip()

    qty_m = re.search(r"\b(\d{1,4})\s*(?:chiếc|bộ|cái|sp|sản\s*phẩm|máy|đôi|đơn|đơn\s*vị)\b", raw, re.IGNORECASE)
    if qty_m:
        try:
            req.quantity = int(qty_m.group(1))
        except ValueError:
            pass

    range_min, range_max, _ = _detect_range(raw)
    if range_min is not None:
        req.budget_min = range_min
        req.budget_max = range_max
    else:
        prefix_match = _BUDGET_SCOPE_RE.search(raw)
        if prefix_match:
            tail = raw[prefix_match.end():]
            amt = _detect_amount(tail)
            if amt is not None:
                scope = prefix_match.group(0).strip().lower()
                if scope.startswith(("dưới", "tầm dưới", "tối đa", "max")):
                    req.budget_max = amt
                    if scope.startswith("tầm"):
                        req.budget_approx = True
                elif scope.startswith(("trên", "tối thiểu", "min")):
                    req.budget_min = amt
                else:
                    req.budget_min = int(amt * 0.9)
                    req.budget_max = int(amt * 1.1)
                    req.budget_approx = True
        else:
            amt = _detect_amount(raw)
            if amt is not None and "ranking" not in req.intents[0]:
                req.budget_max = amt

    _confirm_text = _canon_norm(raw.strip())
    if _CONFIRM_PRICE_RE.match(_confirm_text) or _CONFIRM_PRICE_REF_RE.match(
        _confirm_text
    ):
        req.is_pricing_confirmation = True
        req.missing_fields = []
        req.budget_min = None
        req.budget_max = None

    lowered = norm
    if any(t in lowered for t in (
        "con này", "con ni", "cái này", "sản phẩm này", "máy này",
        "như trên", "vừa nói", "ở trên",
    )):
        req.references_active = True
    if active_state and active_state.get("active_product_id") and (
        re.search(r"\bnhiêu\s*(gb|tb|mb|ram)\b", lowered)
        or re.search(r"\b(màu|dung\s*lượng|còn|ram|gía|giá)\b", lowered)
    ):
        req.references_active = True

    if req.intents and req.intents[0] in ("ranking_max", "ranking_min"):
        req.rank_by = "price"
        req.rank_direction = "desc" if req.intents[0] == "ranking_max" else "asc"
        top_n = _TOP_N_RE.search(_canon_norm(raw))
        if top_n:
            try:
                req.rank_limit = int(top_n.group(1))
            except ValueError:
                pass
        if req.rank_limit is None:
            req.rank_limit = 1

    if "consult" in req.intents or "best_model" in req.intents:
        req.missing_fields.extend(("budget", "need"))
    if req.brand and req.rank_by is None and not req.category_name:
        req.category_name = "phone"

    if _REJECT_TOKEN_RE.search(raw):
        tail = raw.split(_REJECT_TOKEN_RE.search(raw).group(0), 1)[-1]
        reject_storage = re.search(r"\b(\d{1,4})\s*(gb|tb|mb)\b", tail, re.IGNORECASE)
        if reject_storage:
            unit = reject_storage.group(2).upper()
            if unit == "MB":
                unit = "GB"
            req.exclude_storage = f"{reject_storage.group(1)}{unit}"
        reject_color = re.search(
            r"\b(xám|đen|bạc|vàng|xanh|đỏ|trắng|hồng|tím|titan)\b",
            tail,
            re.IGNORECASE,
        )
        if reject_color:
            req.exclude_color = reject_color.group(0).strip()
        reject_brand = _BRANDS_RE.search(_strip_diacritics_simple(tail))
        if reject_brand:
            canonical = _KNOWN_BRANDS.get(reject_brand.group(1).lower())
            if canonical:
                req.exclude_brand = canonical

    if not req.missing_fields and "unknown" in req.intents and not req.brand \
            and not req.category_name and not req.sku and req.rank_by is None \
            and req.budget_min is None and req.budget_max is None \
            and req.quantity is None:
        pass

    return req




def to_dict(req: NormalizedRequest) -> Dict[str, Any]:
    """Serialise a ``NormalizedRequest`` to a plain dict.

    Used by the validator log line and by the JSON rule pack tests.
    """
    return {
        "raw_query": req.raw_query,
        "intents": list(req.intents),
        "brand": req.brand,
        "product_name": req.product_name,
        "sku": req.sku,
        "model_family": req.model_family,
        "category_name": req.category_name,
        "storage": req.storage,
        "color": req.color,
        "in_stock_only": req.in_stock_only,
        "exclude_storage": req.exclude_storage,
        "exclude_color": req.exclude_color,
        "exclude_brand": req.exclude_brand,
        "budget_min": req.budget_min,
        "budget_max": req.budget_max,
        "budget_approx": req.budget_approx,
        "quantity": req.quantity,
        "rank_by": req.rank_by,
        "rank_direction": req.rank_direction,
        "rank_limit": req.rank_limit,
        "references_active": req.references_active,
        "pending_question": req.pending_question,
        "missing_fields": list(req.missing_fields),
        "is_pricing_confirmation": req.is_pricing_confirmation,
        "detected_comparison": req.detected_comparison,
    }
