"""Colloquial Vietnamese normalisation for sales queries.

Real customers type "ip18 pro 256gb den gia bn", "3 cay iphone", "tai
chinh 15tr quay dau" or "cho xem danh sach brand dt". None of those
spellings match the catalogue, the entity extractors or the intent
tables, so the turn falls through to a generic answer.

This module rewrites everyday Vietnamese into the canonical wording the
rest of the pipeline already understands. It is a pure function: no I/O,
no state, safe to call from every entry point.

Design notes:
  * Rewrites are token-bounded so "ip" inside "chip" is never touched.
  * Money is normalised into "triệu"/"nghìn" because every budget
    regex in the codebase speaks those units.
  * Brand and category words are canonicalised ("brand" → "hãng",
    "đt" → "điện thoại") so the intent tables can match them.
  * The output keeps the customer's own wording where possible — the
    normalised text is used for ENTITY extraction and INTENT routing,
    while the raw query is still what the customer sees.
"""
from __future__ import annotations

import re
from typing import List, Tuple

__all__ = [
    "normalize_colloquial",
    "has_colloquial_markers",
    "COLLOQUIAL_MARKERS",
]


#: Phrases that betray a colloquial turn. The deterministic router uses
#: them to decide whether a short query needs the slang rewrite before
#: it can be classified.
COLLOQUIAL_MARKERS: Tuple[str, ...] = (
    "cay", "củ", "ip18", "ip 18", "dt", "đt", "bn", "bh", "ko",
    "giá nhiêu", "gia nhieu", "giá sao", "quay đầu", "xịn", "rẻ bèo",
    "múc", "thương hiệu", "brand", "xách tay", "sam sung",
)


# --- Unit counters -------------------------------------------------------
# "3 cay" / "20 con" are unit counters in a sales sentence but the
# quantity regexes only know "chiếc / bộ / cái / máy".
_UNIT_COUNTERS: Tuple[Tuple[str, str], ...] = (
    (r"(?<=\d)\s*c[âa]y\b", " chiếc"),
    (r"(?<=\d)\s*c[oô]n\b", " chiếc"),
    (r"(?<=\d)\s*c[áa]i\b", " chiếc"),
)

# --- Money slang ---------------------------------------------------------
# "củ" = triệu đồng, "k" = nghìn đồng. Applied BEFORE the budget
# regexes so "tầm 10 củ" and "20 đến 30 củ" parse as millions.
_CU_RE = re.compile(r"(?<![\w])(\d+(?:[.,]\d+)?)\s*c[uủ]\b", re.IGNORECASE)
_K_RE = re.compile(r"(?<![\w])(\d+(?:[.,]\d+)?)\s*k\b", re.IGNORECASE)

# --- Abbreviations -------------------------------------------------------
# Each entry is (pattern, replacement). Patterns are token-bounded.
_ABBREVIATIONS: Tuple[Tuple[str, str], ...] = (
    # iPhone shorthands: "ip18", "ip 18", "ip 18 pro"
    (r"\bip\s*(?=\d)", "iphone "),
    (r"\bip\b", "iphone"),
    (r"\bss\b", "samsung"),
    (r"\bsm\b", "samsung"),
    (r"\bđt\b", "điện thoại"),
    (r"\bdt\b", "điện thoại"),
    (r"\bbh\b", "bảo hành"),
    (r"\bkm\b", "khuyến mãi"),
    (r"\bbn\b", "bao nhiêu"),
    (r"\bko\b", "không"),
    (r"\bkh\b", "không"),
    (r"\bđc\b", "được"),
    (r"\bdc\b", "được"),
)

# --- Question shapes -----------------------------------------------------
# "giá nhiêu" / "giá sao" / "giá bn" all ask for money.
_PRICE_ASK_RE = re.compile(
    r"\bgi[aá]\s+(?:nhi[eê]u|sao|bn)\b", re.IGNORECASE
)

# --- Category / brand vocabulary ----------------------------------------
# "brand" and "thương hiệu" are the borrowed/phrased forms of "hãng".
_BRAND_WORD_RE = re.compile(
    r"\b(?:thương\s*hiệu|thuong\s+hieu|brands|brand)\b", re.IGNORECASE
)

# --- Intent slang --------------------------------------------------------
# "quay đầu" = at most; "múc" = pick; "xịn nhất" = best.
_CEILING_RE = re.compile(
    r"(?P<num>\d+(?:[.,]\d+)?)\s*(?P<unit>triệu|trieu|tr|c[uủ])\s*"
    r"quay\s*đầu|quay\s*dau",
    re.IGNORECASE,
)
_BEST_RE = re.compile(r"\bx[ịi]n\s*nhất\b", re.IGNORECASE)
_PICK_RE = re.compile(r"\bm[uú]c\b", re.IGNORECASE)
_GOOD_RE = re.compile(r"\bngon\s+nhất\b", re.IGNORECASE)

# --- Filler words --------------------------------------------------------
# "shop" is a vocative ("giá bao nhiêu shop"), not a product word.
_SHOP_RE = re.compile(r"\bshop\b", re.IGNORECASE)

# --- SKU protection ------------------------------------------------------
# A SKU like "IP18P-256-DEN-VN" starts with the "ip" shorthand, so the
# rewrite would corrupt it. SKU-shaped tokens are masked before the
# rewrite and restored afterwards.
_SKU_TOKEN_RE = re.compile(
    r"\b(?=[A-Z0-9\-]{5,})(?:[A-Z0-9]+\-)+[A-Z0-9]+\b"
    r"|\bSKU-[A-Z0-9][A-Z0-9_\-]{2,}\b",
    re.IGNORECASE,
)


def _protect_skus(text: str) -> tuple[str, List[str]]:
    """Mask SKU-shaped tokens so the slang rewrite cannot touch them."""
    saved: List[str] = []

    def _mask(m: "re.Match") -> str:
        saved.append(m.group(0))
        return f"\x00SKU{len(saved) - 1}\x00"

    return _SKU_TOKEN_RE.sub(_mask, text), saved


def _restore_skus(text: str, saved: List[str]) -> str:
    for idx, original in enumerate(saved):
        text = text.replace(f"\x00SKU{idx}\x00", original)
    return text


def _apply_units(text: str) -> str:
    for pattern, repl in _UNIT_COUNTERS:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE)
    return text


def _apply_money(text: str) -> str:
    """Rewrite "10 củ" / "500k" into "triệu" / "nghìn" wording."""
    text = _CU_RE.sub(lambda m: f"{m.group(1)} triệu", text)
    text = _K_RE.sub(lambda m: f"{m.group(1)} nghìn", text)
    return text


def _apply_abbreviations(text: str) -> str:
    for pattern, repl in _ABBREVIATIONS:
        text = re.sub(pattern, repl, text, flags=re.IGNORECASE)
    return text


def _apply_intent_slang(text: str) -> str:
    """Rewrite budget ceilings and superlatives into canonical phrases."""
    text = _CEILING_RE.sub(
        lambda m: f"tối đa {m.group('num')} {m.group('unit')}", text,
    )
    text = _BEST_RE.sub("tốt nhất", text)
    text = _GOOD_RE.sub("tốt nhất", text)
    text = _PICK_RE.sub("chọn", text)
    return text


def normalize_colloquial(text: str) -> str:
    """Return ``text`` with everyday Vietnamese rewritten to canonical form.

    The rewrite is conservative: a phrase that already matches the
    canonical wording is left untouched, so the canonical inputs of the
    existing test suites keep their exact behaviour.
    """
    if not text or not text.strip():
        return text or ""

    masked, saved = _protect_skus(text)
    out = masked.strip()
    out = _apply_units(out)
    out = _apply_money(out)
    out = _apply_abbreviations(out)
    out = _PRICE_ASK_RE.sub("giá bao nhiêu", out)
    out = _BRAND_WORD_RE.sub("hãng", out)
    out = _apply_intent_slang(out)
    out = _SHOP_RE.sub(" ", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    return _restore_skus(out, saved)


def has_colloquial_markers(text: str) -> bool:
    """True when ``text`` contains a slang token the normaliser rewrites."""
    if not text:
        return False
    low = text.lower()
    return any(marker in low for marker in COLLOQUIAL_MARKERS)


def colloquial_tokens(text: str) -> List[str]:
    """Return the slang tokens present in ``text`` (lowercase)."""
    if not text:
        return []
    low = text.lower()
    return [marker for marker in COLLOQUIAL_MARKERS if marker in low]
