"""Vietnamese text normalisation helpers.

The pipeline matches customer wording against canonical catalogue text,
so every stage has to fold "iPhone 16 Đen" into "iphone 16 den" before
comparing. That folding was implemented four times over the codebase,
each with a slightly different diacritic table — which meant the same
word folded differently depending on which module touched it first.

This module is the single source of truth. ``strip_diacritics`` uses a
pre-built ``str.translate`` table so the fold runs at C speed instead of
a Python-level per-character dict lookup.
"""

from __future__ import annotations

__all__ = [
    "DIACRITICS_MAP",
    "strip_diacritics",
    "fold",
]

#: Vietnamese diacritic character → its base latin letter.
DIACRITICS_MAP: dict = {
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

#: Pre-built table for ``str.translate`` — one C-level pass per string.
_TABLE = str.maketrans(DIACRITICS_MAP)


def strip_diacritics(s: str) -> str:
    """Return ``s`` with every Vietnamese diacritic removed.

    Characters outside :data:`DIACRITICS_MAP` pass through unchanged.
    """
    if not s:
        return ""
    return s.translate(_TABLE)


def fold(s: str) -> str:
    """Lower-case, strip diacritics and collapse whitespace.

    The canonical comparison form used across the retrieval stages.
    """
    if not s:
        return ""
    return " ".join(strip_diacritics(s).lower().split())
