"""Structured query request normalizer (master context §II).

Turns a raw Vietnamese assistant query plus the active conversation
state into a ``NormalizedRequest`` dataclass. The normalizer is
deterministic (regex + lexer + lightweight phrase tables); the LLM
is NEVER asked to produce JSON that runs Mongo queries — per
master context §II, code only executes the ops in this module,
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

# The complete Vietnamese diacritics table. ``services.assistant_turn.intents``
# is a leaf module (re + dataclasses only) and its table covers every
# vowel tone; the local partial table used to live here missed "ắ"
# (as in "mắc nhất"), so "mắc nhất" never matched the "mac nhat"
# ranking phrase.
from services.assistant_turn.intents import strip_diacritics as _strip_diacritics_full
from services.assistant_turn.intents import _SKU_RE


# ---------------------------------------------------------------------------
# Output shape
# ---------------------------------------------------------------------------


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

    # Product / variant identification
    brand: Optional[str] = None
    product_name: Optional[str] = None
    sku: Optional[str] = None
    model_family: Optional[str] = None

    # Filters (None means "not specified")
    category_name: Optional[str] = None
    storage: Optional[str] = None
    color: Optional[str] = None
    in_stock_only: bool = False
    exclude_storage: Optional[str] = None
    exclude_color: Optional[str] = None
    exclude_brand: Optional[str] = None

    # Budget — always VND
    budget_min: Optional[int] = None
    budget_max: Optional[int] = None
    budget_approx: bool = False

    # Quantity / discount
    quantity: Optional[int] = None

    # Ranking
    rank_by: Optional[str] = None      # "price" | "storage" | "ram" | "stock" | "released_at" | "sales"
    rank_direction: Optional[str] = None  # "asc" | "desc"
    rank_limit: Optional[int] = None  # top-N; None means 1 unless expanded

    # Clarity / decision support
    references_active: bool = False
    pending_question: Optional[str] = None
    missing_fields: List[str] = field(default_factory=list)
    is_pricing_confirmation: bool = False

    # Lower-confidence raw signal — kept so callers can choose
    # to fall back to LLM but the normalizer still gave best-effort.
    detected_comparison: bool = False


# ---------------------------------------------------------------------------
# Phrase tables (intentionally small and Vietnamese-canonical)
# ---------------------------------------------------------------------------


_INTENT_PHRASES: Dict[str, Tuple[str, ...]] = {
    # The ranking tables are matched on the diacritics-stripped text, so
    # "mắc nhất" and "mac nhat" are the same entry. The variants below
    # cover the phrasings a customer actually uses; a bare "dat nhat"
    # is enough on its own — the earlier "nao dat nhat" entries missed
    # "con nao dat nhat cua hang" because the trailing "cua hang"
    # never matched the phrase list.
    "ranking_max": (
        "mac nhat", "dat nhat", "cao nhat", "lon nhat",
        "cao gia nhat", "gia cao nhat", "nhieu tien nhat",
        "gia dat nhat", "gia mac nhat", "gia lon nhat",
        # rhetorical "nào đắt/mắc nhất"
        "nao dat nhat", "nao mac nhat", "nao nhieu tien nhat",
    ),
    # "OPPO dòng nào ok nhất" — a superlative that is NOT about price.
    # It must not fall into the price ranking ("tốt nhất" used to be
    # listed there and answered "the most expensive phone").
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
        "cac hang",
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
    ),
    "memory_question": (
        "bao nhieu gb", "may gb", "dung luong bao nhieu",
        "rom bao nhieu", "bo nho bao nhieu", "ram may",
    ),
}

# Brand aliases — only the brands our DB actually carries.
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

#: Nouns that can carry a top-N count: "3 máy", "3 điện thoại",
#: "3 sản phẩm". Built from the category vocabulary (plus the generic
#: count nouns) so a category phrase added above is automatically
#: countable — "3 tai nghe đắt nhất" needs no extra regex.
_TOP_N_NOUNS: Tuple[str, ...] = tuple(sorted(
    {
        _strip_diacritics_full(p)
        for phrases in _CATEGORY_PHRASES.values()
        for p in phrases
    } | {"may", "chiec", "san pham", "con", "cai", "dien thoai"},
    key=len,
    reverse=True,
))

_TOP_N_RE = re.compile(
    r"(?<![\w])(\d{1,3})\s*(?:"
    + "|".join(re.escape(n) for n in _TOP_N_NOUNS)
    + r")\b"
)


# ---------------------------------------------------------------------------
# Number / unit parsing
# ---------------------------------------------------------------------------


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
        # bare number with no unit — disambiguate below.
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
    # Plain: a bare integer/digit — refuse anything below 200_000 VND
    # so a model-number token like "256" or a SKU fragment like "16"
    # never reads as money. A bare "256000" or "256.000" is VND.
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


# ---------------------------------------------------------------------------
# Phrase-level helpers
# ---------------------------------------------------------------------------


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
    r"(?<![a-zả-ỹ])"  # word boundary — keeps "đăng ký" out of the run
    r"(?:khoảng|dưới|trên|tầm|tầm\s*dưới|tầm\s*trên|dưới\s*chỉ|"
    r"max|min|tối\s*đa|tối\s*thiểu|trong\s*vòng)\s+",
    re.IGNORECASE,
)

_UNDER_QUESTION_RE = re.compile(
    r"^(?:dưới|khoảng|tầm|trên|tối\s*đa|tối\s*thiểu)\s+[\d.,]+\s*(?:triệu|trieu|tr|đ|đồng|nghìn|k|ty|tỷ|vnd|vnđ)\s*[\?\.!\u003f\u0021\u3002]*\s*$",
    re.IGNORECASE,
)

#: Trailing tag question. The tag word may be followed by extra
#: punctuation ("8 triệu à?") — without the optional punctuation
#: group the end anchor failed and the confirmation fell through to
#: the budget filter.
_CONFIRM_TAG = r"(?:\?{1,3}|a|à|ạ|hả|đúng(?:\s*không)?|nhi|vậy|vay)\s*[?!.]*"

#: Canonical (diacritics-stripped) amount + unit. Written as one
#: fragment so both confirmation patterns share the same shape.
_CONFIRM_AMOUNT = (
    r"\d[\d.,]*(?:\s*(?:trieu|tr|dong|d|nghin|ty|vnd))"
)

_CONFIRM_PRICE_RE = re.compile(
    # The number and its unit must be adjacent apart from spaces, and the
    # tag characters may only appear after the unit. A greedy
    # ``\d[\d.,\s]*`` used to swallow the space before "triệu" and then
    # backtrack, so the trailing "à?" never lined up.
    r"^(?:gia\s*)?" + _CONFIRM_AMOUNT + r"\s*" + _CONFIRM_TAG + r"$",
    re.IGNORECASE,
)

#: "Con này 8 triệu à?" — an object reference plus an amount and a tag
#: question. The tag characters only appear at the end, which is what
#: separates a confirmation from a budget statement ("dưới 8 triệu").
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


#: Intent precedence for ``intents[0]``. A superlative query ("rẻ
#: nhất") is a ranking request even when it also mentions a category
#: or brand; a price confirmation beats a generic pricing label.
_INTENT_PRIORITY: Tuple[str, ...] = (
    "ranking_max",
    "ranking_min",
    "best_model",
    "overview",
    "brand_listing",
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


# ---------------------------------------------------------------------------
# Public entry
# ---------------------------------------------------------------------------


def normalize(query: str, *, active_state: Optional[Dict[str, Any]] = None) -> NormalizedRequest:
    """Parse a raw Vietnamese query into a ``NormalizedRequest``.

    ``active_state`` is the dict form of :class:`ConversationState`
    so the function stays pure / sync. The deduper does NOT mutate
    it; follow-up resolution lives in ``conversation_state``.
    """
    raw = (query or "").strip()
    req = NormalizedRequest(raw_query=raw)
    if not raw:
        return req
    norm = _norm(raw)
    short = _strip_diacritics_simple(norm)

    # --- brand (run BEFORE intents so brand tokens like "OPPO" don't
    # leak into the accessory phrase table) ---------------------------
    brand_match = _BRANDS_RE.search(short)
    if brand_match:
        canonical = _KNOWN_BRANDS.get(brand_match.group(1).lower())
        if canonical:
            req.brand = canonical

    # --- intents -----------------------------------------------------------
    # Ranking is the decisive signal for "OPPO rẻ nhất" / "điện thoại
    # mắc nhất": those queries carry a superlative and must not be
    # re-interpreted as an accessory or consult request. Collect every
    # label, then order them by precedence so ``intents[0]`` is the one
    # the deterministic answer path acts on.
    matched_intents = [
        label for label, phrases in _INTENT_PHRASES.items()
        if _has_any_norm(norm, phrases)
    ]
    if not matched_intents:
        matched_intents.append("unknown")
    req.intents = _order_intents(matched_intents)

    # --- category ---------------------------------------------------------
    # Brand tokens must never satisfy a category phrase: "OPPO" contains
    # the stripped form of the accessory noun "ốp", so a substring test
    # classified "OPPO rẻ nhất" as an accessory query. Match on whole
    # tokens instead, and drop the brand's own tokens from the haystack.
    category_match: Optional[str] = None
    # Drop only the brand's own tokens from the haystack. "OPPO" must not
    # satisfy the accessory noun "ốp", but the rest of the sentence still
    # counts, so "OPPO có ốp nào" keeps category=case.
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

    # --- storage / colour / SKU -------------------------------------------
    # Reuse the canonical SKU pattern so the normalizer recognises the
    # catalogue's real codes ("IP18P-1TB-DEN-VN"), not only the
    # "SKU-" prefixed spelling the old local regex required.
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

    # --- quantity ----------------------------------------------------------
    qty_m = re.search(r"\b(\d{1,4})\s*(?:chiếc|bộ|cái|sp|sản\s*phẩm|máy|đôi|đơn|đơn\s*vị)\b", raw, re.IGNORECASE)
    if qty_m:
        try:
            req.quantity = int(qty_m.group(1))
        except ValueError:
            pass

    # --- budget ------------------------------------------------------------
    range_min, range_max, _ = _detect_range(raw)
    if range_min is not None:
        req.budget_min = range_min
        req.budget_max = range_max
    else:
        # Single-bound patterns.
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
                    # "khoảng X" / "tầm X" ⇒ soft +/-10%
                    req.budget_min = int(amt * 0.9)
                    req.budget_max = int(amt * 1.1)
                    req.budget_approx = True
        else:
            amt = _detect_amount(raw)
            if amt is not None and "ranking" not in req.intents[0]:
                # X triệu alone without a quantifier is treated as "max
                # X" by Vietnamese sales idiom. Bare "X triệu à?"
                # is confirmed-price below; that path overrides this
                # branch.
                req.budget_max = amt

    # --- pricing-confirmation ("8 triệu à?") ---------------------------------
    # A price confirmation may be phrased as a bare amount with a
    # trailing tag question ("Con này 8 triệu à?"), or as a reference
    # plus a tag ("Con này giá 8 triệu à?"). The bare-amount regex only
    # matched the second form, so the first fell through and turned into
    # a "under 8tr" filter that silently dropped the active product.
    # The patterns are written against the diacritics-stripped text so
    # "con này" matches the canonical "con nay".
    _confirm_text = _canon_norm(raw.strip())
    if _CONFIRM_PRICE_RE.match(_confirm_text) or _CONFIRM_PRICE_REF_RE.match(
        _confirm_text
    ):
        req.is_pricing_confirmation = True
        req.missing_fields = []  # nothing more to ask
        # A confirmation describes one object, not a budget filter.
        req.budget_min = None
        req.budget_max = None

    # --- references to active conversation --------------------------------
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

    # --- ranking -----------------------------------------------------------
    if req.intents and req.intents[0] in ("ranking_max", "ranking_min"):
        req.rank_by = "price"
        req.rank_direction = "desc" if req.intents[0] == "ranking_max" else "asc"
        # Top-N: "3 máy giá cao nhất", "3 điện thoại đắt nhất",
        # "3 sản phẩm rẻ nhất". The counted noun is matched against the
        # category vocabulary instead of a fixed short list, so a new
        # category phrase never needs its own regex here.
        top_n = _TOP_N_RE.search(_canon_norm(raw))
        if top_n:
            try:
                req.rank_limit = int(top_n.group(1))
            except ValueError:
                pass
        if req.rank_limit is None:
            req.rank_limit = 1

    # --- missing fields ----------------------------------------------------
    if "consult" in req.intents or "best_model" in req.intents:
        # "OPPO dòng nào ok nhất?" / "con nào tốt nhất?" without
        # criteria → ask which criteria instead of guessing a model.
        req.missing_fields.extend(("budget", "need"))
    if req.brand and req.rank_by is None and not req.category_name:
        # "hỏi hãng điện thoại lại trả cả phụ kiện"
        req.category_name = "phone"

    # --- exclude -----------------------------------------------------------
    if _REJECT_TOKEN_RE.search(raw):
        # Heuristic: the next noun phrase after "không lấy" / "bỏ"
        # is excluded. We do not know the part-of-speech but the
        # branch is intentionally narrow so it can only suppress
        # the obvious color/storage add-ons.
        tail = raw.split(_REJECT_TOKEN_RE.search(raw).group(0), 1)[-1]
        reject_storage = re.search(r"\b(\d{1,4})\s*(?:gb|tb|mb)\b", tail, re.IGNORECASE)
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
        # Truly empty — keep the intent as "unknown" so the caller
        # can decide between greeting / overview / smalltalk.
        pass

    return req


# ---------------------------------------------------------------------------
# Convenience: pretty-print for tests / logging
# ---------------------------------------------------------------------------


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
