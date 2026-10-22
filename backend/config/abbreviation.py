"""Abbreviations and fillers for sales-portal text lookup.

Two layers:

  1. ``ABBREVIATIONS`` — Vietnamese / English shorthand that the FE
     and BE both need to normalise. Each key is the canonical
     expansion; the value is a list of accepted surface forms. Match
     is case-insensitive and whole-token.

     Editing these entries is the only place you need to touch to add
     new shorthand (see tests/test_abbreviation_lookup.py).

  2. ``FILLER_WORDS`` — Vietnamese connective words that pollute
     typing. Stripped before the rest of the pipeline runs.
"""

from __future__ import annotations

from typing import Dict, List


# ---------------------------------------------------------------------------
# Brand / family shortcuts
# ---------------------------------------------------------------------------

ABBREVIATIONS: Dict[str, List[str]] = {
    # Brand: iPhone
    "iphone": ["iphone", "iph", "ip", "ifone"],
    "ipad": ["ipad", "ipd"],
    # Brand: Samsung
    "samsung": ["samsung", "sam", "ss", "samsum", "galaxy"],
    # Apple laptops / desktops
    "macbook air": ["macbook air", "mba"],
    "macbook pro": ["macbook pro", "mbp"],
    "imac": ["imac"],
    # Model family suffixes. "ultra" must NOT live under "pro max":
    # the expansion emits BOTH tokens and the AND-matcher then demands
    # the literal words "pro max" in the catalogue name, so every
    # "Galaxy S25 Ultra" search returned nothing.
    "pro max": ["pro max", "promax", "pm"],
    "pro": ["pro", "professional"],
    "plus": ["plus", "pl"],
    "ultra": ["ultra"],
    "fe": ["fe", "fan edition"],
    # Apple Watch family
    "apple watch": ["apple watch", "aw"],
    # Sony
    "sony": ["sony"],
    # Dell / Lenovo
    "dell": ["dell"],
    "lenovo": ["lenovo"],
    "thinkpad": ["thinkpad"],
    "ideapad": ["ideapad"],
}


# ---------------------------------------------------------------------------
# Storage capacity tokens
# ---------------------------------------------------------------------------

STORAGE_TOKENS: Dict[str, List[str]] = {
    "128GB": ["128gb", "128g", "128"],
    "256GB": ["256gb", "256g", "256"],
    "512GB": ["512gb", "512g", "512"],
    "1TB": ["1tb", "1t", "1024gb"],
    "2TB": ["2tb", "2t", "2048gb"],
}


# ---------------------------------------------------------------------------
# Colour tokens (VI / EN)
# ---------------------------------------------------------------------------

COLOR_TOKENS: Dict[str, List[str]] = {
    "den": ["den", "black", "bk"],
    "trang": ["trang", "white", "wt"],
    "xanh": ["xanh", "blue", "navy"],
    "bac": ["bac", "silver", "sl"],
    "vang": ["vang", "gold", "gd"],
    "tim": ["tim", "purple"],
    "hong": ["hong", "pink"],
    "titan": ["titan", "titanium", "ti"],
    "xam": ["xam", "grey", "gray", "graphite"],
    "do": ["do", "red"],
}


# ---------------------------------------------------------------------------
# Filler / polite words — stripped before the rest of the pipeline
# ---------------------------------------------------------------------------

FILLER_WORDS: List[str] = [
    "con", "con hang", "hang", "con hang khong",
    "khong", "gia", "bao nhieu", "nhieu", "mau",
    "co", "cho", "em", "anh", "chi", "shop", "cua hang",
    "mua", "ban", "o", "dau", "nao", "vay", "nhe", "a", "oi",
    "khach", "dat", "moi", "cu", "xin",
    "trong kho", "trong", "kho", "them",
    # Content-brief words. A marketing request ("Viết bài ngắn quảng
    # bá iPhone 18 Pro") is a sentence with a product name inside it,
    # not a product name itself — these verbs / nouns must not become
    # search tokens or the product never matches.
    "viet", "bai", "viet bai", "bai viet",
    "ngan", "gon", "ngan gon",
    "quang", "ba", "quang ba", "quang cao",
    "post", "facebook", "zalo", "tiktok", "kenh",
    "mo ta", "mota", "cap nhat",
]


__all__ = [
    "ABBREVIATIONS",
    "STORAGE_TOKENS",
    "COLOR_TOKENS",
    "FILLER_WORDS",
]