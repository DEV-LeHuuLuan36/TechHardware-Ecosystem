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


# ---------------------------------------------------------------------------
# Brand alias table
# ---------------------------------------------------------------------------
# Each entry: a list of (alias, canonical_brand). Aliases are matched
# against the diacritics-stripped, lowercased query. The canonical name
# is what the DB and the R-block both use. The alias table is the
# single source of truth for "sam sung" / "ap ple" / "honor" etc.

_BRAND_ALIASES: list[tuple[str, str]] = [
    # Vietnamese typos for Samsung
    ("sam sung", "Samsung"),
    ("samsung", "Samsung"),
    ("sam sung galaxy", "Samsung"),
    # Apple
    ("ap ple", "Apple"),
    ("apple", "Apple"),
    # iPhone is a product line, but Vietnamese users use it as a
    # brand shorthand ("ốp iphone 18 pro", "có iphone nào dưới 8tr").
    # Map iPhone → Apple so the brand field is consistent.
    ("iphone", "Apple"),
    ("ipad", "Apple"),
    # HONOR — many VN users write "honor", "honour", "honor 600"
    ("honor", "HONOR"),
    ("honour", "HONOR"),
    # OPPO
    ("oppo", "OPPO"),
    # Xiaomi / Redmi / POCO
    ("xiaomi", "Xiaomi"),
    ("redmi", "Redmi"),
    ("poco", "POCO"),
    # vivo
    ("vivo", "vivo"),
    # Huawei
    ("huawei", "Huawei"),
    # Google Pixel
    ("pixel", "Google"),
    # realme
    ("realme", "realme"),
    # Garmin / Amazfit (watch brands)
    ("garmin", "Garmin"),
    ("amazfit", "Amazfit"),
]


def _strip_diacritics(s: str) -> str:
    if not s:
        return ""
    out = []
    for ch in s:
        out.append({
            # a-variants
            "ạ": "a", "ấ": "a", "ầ": "a", "ậ": "a", "ẵ": "a", "ẳ": "a",
            "ằ": "a", "ắ": "a", "ă": "a", "â": "a", "á": "a", "à": "a",
            "ả": "a", "ã": "a",
            # e
            "ẹ": "e", "ế": "e", "ề": "e", "ệ": "e", "ê": "e", "é": "e",
            "è": "e", "ẻ": "e", "ẽ": "e",
            # i
            "ị": "i", "í": "i", "ì": "i", "ỉ": "i", "ĩ": "i",
            # o
            "ọ": "o", "ố": "o", "ồ": "o", "ộ": "o", "ổ": "o", "ỗ": "o",
            "ơ": "o", "ờ": "o", "ớ": "o", "ở": "o", "ỡ": "o", "ợ": "o",
            "ô": "o", "ó": "o", "ò": "o", "ỏ": "o", "õ": "o",
            # u
            "ụ": "u", "ứ": "u", "ừ": "u", "ự": "u", "ử": "u", "ữ": "u",
            "ư": "u", "ú": "u", "ù": "u", "ủ": "u", "ũ": "u",
            # y
            "ỵ": "y", "ý": "y", "ỳ": "y", "ỷ": "y", "ỹ": "y",
            # d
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
        # Tolerate single-space glitches like "sams ung" by
        # collapsing any whitespace to \s+ in the regex.
        tokens = [re.escape(t) for t in alias_norm.split()]
        parts.append(r"\s+".join(tokens))
    return re.compile(r"(?<!\w)(" + "|".join(parts) + r")(?!\w)", re.IGNORECASE)


_BRAND_RE = _brand_alias_regex()


# ---------------------------------------------------------------------------
# Product model pattern
# ---------------------------------------------------------------------------
# Real catalog product names follow a few shapes:
#   * "<Brand> <Model> <variant>"  →  "HONOR 600 256GB"
#   * "<Brand> <Line> <Number> <variant>"  →  "iPhone 18 Pro 256GB"
#   * "<Brand> <Word> <Word> <variant>"  →  "OPPO Find X9 Ultra 512GB"
#   * "<Brand> <Number>d <variant>"  →  "HONOR X9d 256GB"
# A regex covering those shapes, with the brand already alias-resolved,
# is the most reliable way to land a SINGLE clean product keyword
# instead of a fragment list like ["honor", "600"].
#
# The pattern below is anchored on a resolved BRAND capture so the
# whole match reads "HONOR 600" / "iPhone 18 Pro Max" etc.

#: Model tail that follows the brand. Captures the canonical model
#: string up to the storage/colour token.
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


#: Suffix-only lines that also identify a product (no leading number):
#: "Magic V5" (HONOR), "Find X9" (OPPO), "Galaxy S26", "AirPods Pro".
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

#: A Galaxy phone line carries its model number ("Galaxy S25 Ultra").
#: The generic suffix-only pattern stops at "Galaxy S", so the product
#: phrase lost the number and the catalogue lookup could not find the
#: row — "Samsung Galaxy S25 Ultra bảo hành?" then answered about a
#: sibling model instead.
_GALAXY_MODEL_RE = re.compile(
    r"(?P<line>Galaxy\s+(?:S|A|Z)\d{1,2}"
    r"(?:\s+(?:Ultra|Plus|FE|Fe))?)",
    re.IGNORECASE,
)


#: Phone-line aliases — used to detect "Apple là hãng máy nào" or
#: "Samsung có những loại máy nào". When the user names a BRAND and
#: then a plural question word (những loại / nào / hãng), we
#: treat the brand alone as the active product and let the
#: deterministic code path enumerate the models.

_QUESTION_TAIL_RE = re.compile(
    r"(nhung\s+loai|"
    r"nhung\s+mau|"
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
    # "có X nào" generic — "Có OPPO nào tầm 5 triệu?",
    # "Có iPhone nào dưới 8tr?", "có phụ kiện nào cho iPhone".
    r"co\s+[^?\n.]{0,30}?\s+nao|"
    r"\S+\s+nao\s*\??$|"
    # "có laoi nào" (typo for "có loại nào")
    r"co\s+laoi\s+nao|"
    r"co\s+loai\s+nao)",
    re.IGNORECASE,
)


#: Generic product-class nouns — kept narrow on purpose. We only
#: emit these as a "category hint" for the R-block filter; the
#: canonical product name still comes from the BRAND + MODEL match.
_PRODUCT_CLASS_NOUNS = re.compile(
    r"\b(iphone|ipad|macbook|laptop|watch|tai\s*nghe|"
    r"ốp|c[áa]p|s[ạa]c|d[âa]y\s*đeo|m[áa]y\s*t[íi]nh|"
    r"đi[ệe]n\s*tho[ạa]i|m[áa]y\s*t[íi]nh\s*b[ảa]ng|"
    r"airpods|buds|adapter|c[ủu]\s*s[ạa]c|"
    r"đ[ồo]ng\s*h[ồo])\b",
    re.IGNORECASE,
)


@dataclass
class Resolution:
    """Result of :func:`resolve_query`."""
    brand: Optional[str] = None          # canonical brand name
    product: Optional[str] = None        # canonical product phrase
    model: Optional[str] = None          # just the model portion
    storage: List[str] = None            # canonical storage tokens
    is_listing: bool = False             # user asked "hãng nào / loại nào"
    is_brand_question: bool = False      # "Apple là hãng máy nào"
    raw_brand_token: Optional[str] = None  # the alias text the user wrote
    original_query: str = ""

    def __post_init__(self) -> None:
        if self.storage is None:
            self.storage = []


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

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
    norm = _strip_diacritics(q.lower())

    # 1) Brand alias → canonical.
    bm = _BRAND_RE.search(norm)
    if bm:
        alias_text = bm.group(0).strip().lower()
        # A query can name two brands: "Nếu OPPO không có thì tìm
        # Xiaomi dưới 8 triệu". The first match is the one being
        # *discarded*, so it must not win — the brand attached to the
        # actual search instruction is the subject of the question.
        all_aliases = [m.group(0).strip().lower() for m in _BRAND_RE.finditer(norm)]
        if len(all_aliases) > 1:
            verb = re.search(
                r"\b(?:tim|gia|chon)\s+(?P<brand>\S+)", norm
            )
            if verb and _strip_diacritics(verb.group("brand")) in (
                _strip_diacritics(a) for a in all_aliases
            ):
                alias_text = verb.group("brand").lower()
        # Map the matched alias to its canonical brand by looking
        # it up in the alias table.
        canonical = None
        for a, c in _BRAND_ALIASES:
            if a == alias_text or _strip_diacritics(a.lower()) == alias_text:
                canonical = c
                break
        if canonical is None:
            # Fall back to the alias text itself (preserves the
            # canonical brand written by the user, e.g. "oppo" → "OPPO").
            canonical = alias_text.title()
        res.brand = canonical
        res.raw_brand_token = alias_text

    # 2) Detect "listing" / "brand question" intents BEFORE the model
    # matcher. A query that ends with a plural question word like
    # "có những loại nào" or "là hãng máy nào" must NOT pick a
    # specific model. All patterns are diacritics-stripped because
    # ``norm`` has already been stripped above.
    if _QUESTION_TAIL_RE.search(norm):
        # Distinguish: "Apple là hãng máy nào" → brand question
        #              "Samsung có những loại máy nào" → listing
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

    # 3) Try to match a specific product model AFTER the brand.
    if res.brand:
        # Accessory queries ("ốp iPhone 18 Pro", "dán iPhone 18 Pro",
        # "sạc iPhone", "cáp iPhone", "phụ kiện cho iPhone") do NOT
        # set the phone line as the active product. The product_resolver
        # still records the brand so the collector can filter the
        # R-block to that brand, but ``product`` stays None — the
        # active object is the accessory, not the phone.
        is_accessory = bool(re.search(
            r"\b(op|dan|cap|sac|adapter|"
            r"tai\s*nghe|airpods|buds|bao\s*da|"
            r"day\s*deo|cu\s*sac|"
            r"dong\s*ho|phu\s*kien)\b",
            norm,
        ))
        # Locate the alias match in the original (lowercased) query
        # so we can walk forward from there.
        bm2 = _BRAND_RE.search(norm)
        if bm2 and not is_accessory:
            tail_start = bm2.end()
            tail_text = norm[tail_start:].strip()
            tail_text = re.sub(r"^\s+", "", tail_text)
            # Suffix-only line first: "Magic V5" / "Find X9" / "Galaxy S26"
            sm = _SUFFIX_ONLY_RE.search(tail_text)
            gm = _GALAXY_MODEL_RE.search(tail_text)
            mm = _MODEL_TAIL_RE.match(tail_text)
            if gm and (not sm or gm.group("line").lower() != sm.group("line").lower()):
                # "Galaxy S25 Ultra" — the model number is part of the
                # line name, so it must survive into the product phrase.
                model_phrase = gm.group("line").strip()
                res.model = model_phrase
                res.product = f"{res.brand} {model_phrase}".strip()
            elif sm:
                # Trim the matched line so trailing storage / colour
                # tokens do not get attached to the product name.
                model_phrase = sm.group("line").strip()
                res.model = model_phrase
                res.product = f"{res.brand} {model_phrase}".strip()
            elif mm:
                model_phrase = (mm.group("model") + mm.group("suffix")).strip()
                res.model = model_phrase
                res.product = f"{res.brand} {model_phrase}".strip()
            else:
                # No specific model — the user mentioned only the brand.
                res.product = res.brand
                res.model = None

        # For accessory queries we still need the model phrase so
        # the deterministic path can search for an exact
        # "iPhone 18 Pro" ốp / sạc / cáp. The brand is already
        # known; extract the tail of the original query that
        # follows the brand alias (minus the accessory keyword)
        # and store it on ``res.model``. We do NOT set
        # ``res.product`` because the user's active object is
        # the accessory, not the phone.
        if is_accessory and res.brand and not res.model:
            # Reuse the tail scan: the accessory keyword is
            # somewhere before the brand OR after the brand. Strip
            # the leading accessory keyword and any trailing
            # budget / qualifier words.
            accessory_kw = re.search(
                r"\b(op|dan|cap|sac|adapter|tai\s*nghe|airpods|"
                r"buds|bao\s*da|day\s*deo|cu\s*sac|dong\s*ho|"
                r"phu\s*kien)\b",
                norm,
            )
            bm3 = _BRAND_RE.search(norm)
            tail = norm[bm3.end():] if bm3 else norm
            tail = tail.strip()
            # Strip the leading accessory keyword from the tail
            # (the case where accessory comes BEFORE the brand).
            if accessory_kw and accessory_kw.start() < (bm3.start() if bm3 else 0):
                tail = (norm[:accessory_kw.start()] + norm[accessory_kw.end():]).strip()
            # Remove Vietnamese price words so the model string
            # is clean ("iPhone 18 Pro", not "iPhone 18 Pro duoi 2 trieu").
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
            # The tail may now contain only the model phrase.
            mm2 = _MODEL_TAIL_RE.match(tail)
            if mm2:
                res.model = (mm2.group("model") + mm2.group("suffix")).strip()
            else:
                # Fall back to the verbatim tail.
                res.model = tail or None

    # 4) Storage tokens.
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


__all__ = ["Resolution", "resolve_query", "canonical_brand"]
