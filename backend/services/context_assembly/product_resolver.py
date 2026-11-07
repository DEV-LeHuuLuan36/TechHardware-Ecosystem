"""Vietnamese brand + product alias resolver.

Centralised so the extractor, conversation_state, and orchestrator all
agree on what the user actually meant. Lives next to extractor.py
so it can be imported from anywhere in services.context_assembly.

DESIGN PRINCIPLES
  1. Brand resolution runs BEFORE keyword extraction: a typo like
     "sam sung" is rewritten to "samsung" so the downstream
     _GENERIC_NOUNS regex and the R-block brand filter both see
     the canonical form.
  2. Product model matching is ORDER-PRESERVING: the first specific
     model the user named wins. A query like "honor 600 giá nhiêu"
     extracts ONE product: HONOR 600, never "honor" + "600".
  3. The resolver must NEVER advertise a model that is not present
     in the current snapshot. The orchestrator applies the
     current_session_id filter and removes any product not bound
     to it; this layer only normalises names.
  4. Reject question words ("những", "loại", "may", "neo") as
     PRODUCT keywords. The output ``product_keywords`` list is
     used to drive collector R-block filtering; emitting a
     question word there would land garbage products in the
     answer.

The module is intentionally a pure-Python data + regex set so the
hot path (every assistant turn) stays O(n_tokens) and never hits
the network.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple



_BRAND_ALIASES: list[tuple[str, str]] = [
    ("sam sung", "Samsung"),
    ("samsung", "Samsung"),
    ("sam sung galaxy", "Samsung"),
    ("ap ple", "Apple"),
    ("apple", "Apple"),
    ("iphone", "Apple"),
    ("ipad", "Apple"),
    ("honor", "HONOR"),
    ("honour", "HONOR"),
    ("oppo", "OPPO"),
    ("xiaomi", "Xiaomi"),
    ("redmi", "Redmi"),
    ("poco", "POCO"),
    ("vivo", "vivo"),
    ("huawei", "Huawei"),
    ("pixel", "Google"),
    ("realme", "realme"),
    ("garmin", "Garmin"),
    ("amazfit", "Amazfit"),
]


def _strip_diacritics(s: str) -> str:
    if not s:
        return ""
    out = []
    for ch in s:
        out.append({
            "ạ": "a", "ấ": "a", "ầ": "a", "ậ": "a", "ẵ": "a", "ẳ": "a",
            "ằ": "a", "ắ": "a", "ă": "a", "â": "a", "á": "a", "à": "a",
            "ả": "a", "ã": "a",
            "ẹ": "e", "ế": "e", "ề": "e", "ệ": "e", "ê": "e", "é": "e",
            "è": "e", "ẻ": "e", "ẽ": "e",
            "ị": "i", "í": "i", "ì": "i", "ỉ": "i", "ĩ": "i",
            "ọ": "o", "ố": "o", "ồ": "o", "ộ": "o", "ổ": "o", "ỗ": "o",
            "ơ": "o", "ờ": "o", "ớ": "o", "ở": "o", "ỡ": "o", "ợ": "o",
            "ô": "o", "ó": "o", "ò": "o", "ỏ": "o", "õ": "o",
            "ụ": "u", "ứ": "u", "ừ": "u", "ự": "u", "ử": "u", "ữ": "u",
            "ư": "u", "ú": "u", "ù": "u", "ủ": "u", "ũ": "u",
            "ỵ": "y", "ý": "y", "ỳ": "y", "ỷ": "y", "ỹ": "y",
            "Đ": "d", "đ": "d",
        }.get(ch, ch))
    return "".join(out)


def _brand_alias_regex() -> re.Pattern[str]:
    """Build a single regex matching the longest alias first.

    Order matters: "sam sung galaxy" must be tried before
    "sam sung" so the longer match wins and the galaxy-line
    tokens stay together.

    The patterns are diacritics-stripped: ``norm`` (already
    stripped) is the search target, so the regex itself must
    not contain Vietnamese diacritics.
    """
    sorted_aliases = sorted(_BRAND_ALIASES, key=lambda x: -len(x[0]))
    parts = []
    for alias, _ in sorted_aliases:
        alias_norm = _strip_diacritics(alias.lower())
        tokens = [re.escape(t) for t in alias_norm.split()]
        parts.append(r"\s+".join(tokens))
    return re.compile(r"(?<!\w)(" + "|".join(parts) + r")(?!\w)", re.IGNORECASE)


_BRAND_RE = _brand_alias_regex()



_MODEL_TAIL_RE = re.compile(
    r"""
    (?P<model>
        # X9d / X7 / S26 / A55 — letter-then-digits or digits-then-`d`
        [A-Za-z]?\d{1,3}d?
        |
        # Plain number: 17, 18, 16, 600, 6000 — used for "iPhone 18"
        # or "HONOR 600". Two-or-three digit runs only so we don't
        # accidentally swallow a budget token like "5 triệu".
        \d{2,3}
    )
    (?P<suffix>
        (?:\s+(?:Pro|Pro\s+Max|Ultra|Plus|Max|Mini|FE|Magic)){0,3}
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


_SUFFIX_ONLY_RE = re.compile(
    r"(?P<line>(?:Magic\s+V\d|Find\s+X\d+(?:\s+Ultra)?|Find\s+N\d+|"
    r"Galaxy\s+(?:S|A|Z|Watch|Buds)|"
    r"AirPods(?:\s+Pro)?(?:\s+\d)?|"
    r"Galaxy\s+Buds\d*(?:\s+Pro)?|"
    r"Redmi\s+Note\s+\d+(?:\s+Pro)?|"
    r"Reno\s*\d+(?:\s+Pro)?|"
    r"Watch(?:\s+\d+)?|"
    r"Buds\d*(?:\s+Pro)?))",
    re.IGNORECASE,
)

_GALAXY_MODEL_RE = re.compile(
    r"(?P<line>Galaxy\s+(?:S|A|Z)\d{1,2}"
    r"(?:\s+(?:Ultra|Plus|FE|Fe))?)",
    re.IGNORECASE,
)

# A model line the user types without its brand ("Galaxy S26 Ultra",
# "AirPods Pro", "iPhone 18 Pro"). The line alone identifies the
# product, so the resolver must recognise it even when no brand token
# appears in the query.
_BRANDLESS_LINE_RE = re.compile(
    r"(?P<line>"
    r"iPhone\s+\d{1,2}(?:\s+(?:Pro\s+Max|Pro|Max|Plus|Air|e))?"
    r"|iPad\s+(?:Pro|Air|\d{1,2})?"
    r"|Galaxy\s+(?:S|A|Z)\d{1,2}(?:\s+(?:Ultra|Plus|FE))?"
    r"|Galaxy\s+Watch\s+\d{1,2}"
    r"|Galaxy\s+Buds\d*(?:\s+Pro)?"
    r"|AirPods(?:\s+Pro)?(?:\s+\d)?"
    r"|Redmi\s+Note\s+\d+(?:\s+Pro\s+Plus|\s+Pro)?"
    r"|Reno\s*\d+(?:\s+Pro)?"
    r"|Magic\s+V\d"
    r"|Find\s+X\d+(?:\s+Ultra)?"
    r"|Find\s+N\d+"
    r"|Watch\s+\d{1,2}"
    r"|Buds\d*(?:\s+Pro)?"
    r")",
    re.IGNORECASE,
)



_QUESTION_TAIL_RE = re.compile(
    r"(nhung\s+loai|"
    r"loai\s+nao|"
    r"may\s+nao|"
    r"co\s+(?:nhung|may)\s+"
    r"(?:loai|mau)|"
    r"la\s+hang\s+may|"
    r"co\s*hang\s+nao|"
    r"la\s+hang\s+nao|"
    r"hang\s+nao|"
    r"thuong\s+hieu\s+nao|"
    r"co\s*nhung\s*gi|"
    r"hang\s+dien\s+thoai|"
    r"dien\s+thoai\s+nao|"
    r"bao\s+nhieu\s+(?:phien\s*ban|bien\s*the|dong|mau|loai)|"
    r"co\s+bao\s+nhieu\s+(?:phien\s*ban|bien\s*the|dong|mau)|"
    r"may\s+phien\s*ban|"
    r"co\s+[^?\n.]{0,30}?\s+nao|"
    r"co\s+laoi\s+nao|"
    r"co\s+loai\s+nao)",
    re.IGNORECASE,
)


_PRODUCT_CLASS_NOUNS = re.compile(
    r"\b(iphone|ipad|macbook|laptop|watch|tai\s*nghe|"
    r"ốp|c[áa]p|s[ạa]c|d[âa]y\s*đeo|m[áa]y\s*t[íi]nh|"
    r"đi[ệe]n\s*tho[ạa]i|m[áa]y\s*t[íi]nh\s*b[ảa]ng|"
    r"airpods|buds|adapter|c[ủu]\s*s[ạa]c|"
    r"đ[ồo]ng\s*h[ồo])\b",
    re.IGNORECASE,
)


_DROPPED_TOPIC_RE = re.compile(
    r"\b(?:không|ko|khỏi|thôi|bỏ|đừng|hủy)\s+(?:cần\s+|muốn\s+)?"
    r"(?:(?:tìm|lấy|mua|hỏi|xem)\s+)?"
    r"(?:ốp(?:\s*lưng)?|dán|cáp|củ\s*sạc|sạc|tai\s*nghe|airpods|buds|"
    r"bao\s*da|adapter|dây\s*đeo|phụ\s*kiện)"
    r"(?:\s+\S+){0,2}?\s+nữa\b[\s.,;!]*",
    re.IGNORECASE,
)


# Accessory category nouns carry no product identity: they must leave the
# query before the model is extracted, otherwise "ốp lưng iPhone 18 Pro"
# yields the model "lung iphone 18 pro".
_ACCESSORY_CATEGORY_RE = re.compile(
    r"\b(?:op\s*lung|op|lu?ng|dan\s*cuong\s*luc|dan\s*man\s*hinh|dan|"
    r"pin\s*du\s*phong|phu\s*kien|tai\s*nghe|cu\s*sac|sac|cap|"
    r"bao\s*da|day\s*deo|adapter)\b",
    re.IGNORECASE,
)

# The question tail carries no product identity either.
_ACCESSORY_QUESTION_TAIL_RE = re.compile(
    r"\b(?:gia\s*bao\s*nhieu|bao\s*nhieu|nhieu|gia)\b.*$"
    r"|\bcon\s*hang(?:\s*khong)?\b.*$"
    r"|\b(?:kho|trong)\s*kho\b.*$",
    re.IGNORECASE,
)


def _clean_accessory_query(norm: str) -> str:
    """Strip the accessory category nouns and the question tail."""
    text = _ACCESSORY_QUESTION_TAIL_RE.sub(" ", norm or "")
    text = _ACCESSORY_CATEGORY_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def _brand_head(res: Resolution) -> str:
    """Return the display head of the brand the user named.

    An accessory for "iPhone 18 Pro" must be looked up under "iPhone", not
    under the generic "Apple" the alias table resolves to.
    """
    alias = (res.raw_brand_token or "").strip().lower()
    if alias == "iphone":
        return "iPhone"
    if alias == "ipad":
        return "iPad"
    return res.brand or ""


# Model qualifiers are proper names and must keep their usual spelling
# even though the query was lowercased and stripped of diacritics.
_MODEL_QUALIFIER_CASE = {
    "pro": "Pro",
    "max": "Max",
    "ultra": "Ultra",
    "plus": "Plus",
    "mini": "Mini",
    "fe": "FE",
    "magic": "Magic",
}

# Model lines that are proper names and must keep their usual spelling
# even when the query was lowercased and stripped of diacritics.
_MODEL_LINE_CASE = {
    "iphone": "iPhone",
    "ipad": "iPad",
    "galaxy": "Galaxy",
    "airpods": "AirPods",
    "buds": "Buds",
    "redmi": "Redmi",
    "note": "Note",
    "reno": "Reno",
    "find": "Find",
    "watch": "Watch",
    "magic": "Magic",
    "pro": "Pro",
    "max": "Max",
    "ultra": "Ultra",
    "plus": "Plus",
    "mini": "Mini",
    "fe": "FE",
    "air": "Air",
    "e": "e",
}


def _title_model_phrase(phrase: str) -> str:
    """Restore the conventional spelling of a model qualifier."""
    parts = str(phrase or "").split()
    return " ".join(_MODEL_QUALIFIER_CASE.get(p.lower(), p) for p in parts)


def _model_line_phrase(phrase: str) -> str:
    """Restore the conventional spelling of a whole model line."""
    parts = str(phrase or "").split()
    return " ".join(_MODEL_LINE_CASE.get(p.lower(), p) for p in parts)


def strip_dropped_topics(query: str) -> str:
    """Remove accessory topics the user explicitly cancels ("không tìm sạc nữa").

    Returns the original text when nothing is cancelled or nothing would remain.
    """
    text = (query or "").strip()
    stripped = _DROPPED_TOPIC_RE.sub(" ", text).strip()
    return stripped if stripped and stripped != text else text


@dataclass
class Resolution:
    """Result of :func:`resolve_query`."""
    brand: Optional[str] = None
    product: Optional[str] = None
    model: Optional[str] = None
    storage: List[str] = None
    is_listing: bool = False
    is_brand_question: bool = False
    raw_brand_token: Optional[str] = None
    original_query: str = ""

    def __post_init__(self) -> None:
        if self.storage is None:
            self.storage = []



def resolve_query(query: str) -> Resolution:
    """Resolve a Vietnamese sales query into a structured product intent.

    The function is safe to call on any non-empty string and never
    raises. It returns a ``Resolution`` with at least ``original_query``
    set; other fields are None when the query does not name a brand
    or model.
    """
    q = (query or "").strip()
    res = Resolution(original_query=q)
    if not q:
        return res
    # Colloquial wording ("ip18", "3 cay", "brand dt") is rewritten so
    # the brand and model tables see the canonical spellings.
    from services.colloquial import normalize_colloquial

    q = normalize_colloquial(q)
    _src = strip_dropped_topics(q).lower()
    _src = re.sub(r"\biphonne\b", "iphone", _src)
    _src = re.sub(r"\biphome\b", "iphone", _src)
    _src = re.sub(r"\biphon\b(?![a-z])", "iphone", _src)
    norm = _strip_diacritics(_src)

    bm = _BRAND_RE.search(norm)
    if bm:
        alias_text = bm.group(0).strip().lower()
        all_aliases = [m.group(0).strip().lower() for m in _BRAND_RE.finditer(norm)]
        if len(all_aliases) > 1:
            verb = re.search(
                r"\b(?:tim|gia|chon)\s+(?P<brand>\S+)", norm
            )
            if verb and _strip_diacritics(verb.group("brand")) in (
                _strip_diacritics(a) for a in all_aliases
            ):
                alias_text = verb.group("brand").lower()
        canonical = None
        for a, c in _BRAND_ALIASES:
            if a == alias_text or _strip_diacritics(a.lower()) == alias_text:
                canonical = c
                break
        if canonical is None:
            canonical = alias_text.title()
        res.brand = canonical
        res.raw_brand_token = alias_text

    if _QUESTION_TAIL_RE.search(norm):
        _has_storage = bool(re.search(r"\b\d{1,4}\s*(gb|tb|mb)\b", norm))
        _asks_colour = bool(re.search(r"\bmau\b", norm))
        if not (_has_storage and _asks_colour and res.brand):
            if re.search(
                r"(?:la\s+hang|la\s+gi|"
                r"hang\s+may\s+nao|"
                r"thuong\s+hieu)",
                norm,
            ):
                res.is_brand_question = True
            else:
                res.is_listing = True
            return res

    if res.brand:
        is_accessory = bool(re.search(
            r"\b(op|dan|cap|sac|adapter|"
            r"tai\s*nghe|airpods|buds|bao\s*da|"
            r"day\s*deo|cu\s*sac|"
            r"dong\s*ho|phu\s*kien)\b",
            norm,
        ))
        bm2 = _BRAND_RE.search(norm)
        if bm2 and not is_accessory:
            tail_start = bm2.end()
            tail_text = norm[tail_start:].strip()
            tail_text = re.sub(r"^\s+", "", tail_text)
            _head = _brand_head(res)
            sm = _SUFFIX_ONLY_RE.search(tail_text)
            gm = _GALAXY_MODEL_RE.search(tail_text)
            mm = _MODEL_TAIL_RE.match(tail_text)
            if gm and (not sm or gm.group("line").lower() != sm.group("line").lower()):
                model_phrase = _title_model_phrase(gm.group("line").strip())
                res.model = model_phrase
                res.product = f"{_head} {model_phrase}".strip()
            elif sm:
                model_phrase = _title_model_phrase(sm.group("line").strip())
                res.model = model_phrase
                res.product = f"{_head} {model_phrase}".strip()
            elif mm:
                model_phrase = _title_model_phrase(
                    (mm.group("model") + mm.group("suffix")).strip()
                )
                res.model = model_phrase
                res.product = f"{_head} {model_phrase}".strip()
            else:
                res.product = res.brand
                res.model = None

        if is_accessory and res.brand and not res.model:
            bm3 = _BRAND_RE.search(norm)
            tail = norm[bm3.end():] if bm3 else norm
            tail = tail.strip()
            tail = re.sub(
                r"\b(d[ưu][ớo]i|tr[êe]n|kh[oô]ng\s*qu[áa]|t[ốo]i\s*đ[ạa]a|"
                r"t[ầa]m|kho[ảa]ng|tri[ệe]u|tr|c[ủu]|"
                r"\d+(?:[.,]\d+)?\s*tri[ệe]u|"
                r"\d+(?:[.,]\d+)?\s*tr|"
                r"\d+(?:[.,]\d+)?\s*c[ủu]|"
                r"\d+(?:[.,]\d+)?\s*đ)\b.*$",
                "",
                tail,
            ).strip()
            tail = _clean_accessory_query(tail)
            mm2 = _MODEL_TAIL_RE.match(tail)
            if mm2:
                model_phrase = _title_model_phrase(
                    (mm2.group("model") + mm2.group("suffix")).strip()
                )
                res.model = f"{_brand_head(res)} {model_phrase}".strip()
            else:
                res.model = tail or None
    elif not res.brand:
        # No brand token, but the user may still have named a model
        # line ("Galaxy S26 Ultra", "AirPods Pro"). The line alone is
        # enough to identify the product, so it must not be lost —
        # otherwise a follow-up on that product is read as a
        # reference to whatever the conversation was pinned to.
        lm = _BRANDLESS_LINE_RE.search(norm)
        if lm:
            model_phrase = _model_line_phrase(lm.group("line").strip())
            res.model = model_phrase
            res.product = model_phrase

    for m in re.finditer(r"\b(\d{1,4})\s*(gb|tb|mb|kb)\b", norm, re.IGNORECASE):
        res.storage.append(f"{m.group(1)}{m.group(2).upper()}")

    return res


def canonical_brand(brand: Optional[str]) -> Optional[str]:
    """Return the canonical brand name for a possibly-aliased token.

    The lookup is case-insensitive and diacritics-insensitive so
    ``"HONOR"``, ``"honor"`` and ``"honour"`` all return
    ``"HONOR"`` when present in the alias table; otherwise the
    input is returned unchanged.
    """
    if not brand:
        return None
    norm = _strip_diacritics(brand.lower())
    for alias, canonical in _BRAND_ALIASES:
        if _strip_diacritics(alias.lower()) == norm:
            return canonical
    return brand


def product_line_key(name: Optional[str]) -> str:
    """Normalise a product name into a comparable product-line key.

    The key drops the brand, the capacities and the technical
    suffixes, so "Samsung Galaxy S26 Ultra 5G 12GB 256GB" and
    "Galaxy S26 Ultra" produce the same key. A turn that omits the
    brand must not look like a topic switch.
    """
    if not name:
        return ""
    text = _strip_diacritics(str(name).lower())
    text = re.sub(r"\b\d+\s*(gb|tb|mb|kb)\b", " ", text)
    text = re.sub(r"\b\d+[gG]\b", " ", text)
    text = re.sub(r"\b\d+\b", " ", text)
    for alias, _canonical in _BRAND_ALIASES:
        alias_norm = _strip_diacritics(alias.lower())
        # "iphone" and "ipad" are product lines, not brands: an
        # iPhone accessory keeps them in the name.
        if alias_norm in ("iphone", "ipad"):
            continue
        text = re.sub(rf"\b{re.escape(alias_norm)}\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


__all__ = [
    "Resolution",
    "resolve_query",
    "canonical_brand",
    "strip_dropped_topics",
    "product_line_key",
]
