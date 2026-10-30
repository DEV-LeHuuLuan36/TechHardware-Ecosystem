


from __future__ import annotations

import re
import unicodedata

_INVISIBLE_RE = re.compile(r"[\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0B-\x0C\x0E-\x1F\x7F]")
_RUN_OF_SPACES_RE = re.compile(r"[ \t]{2,}")
_TRAILING_WS_RE = re.compile(r"[ \t]+$", flags=re.MULTILINE)
_DOT_RUN_RE = re.compile(r"\.{3,}")


def normalize(text: str) -> str:
    """Return the normalised version of the input text."""

    if not text:
        return ""
    out = unicodedata.normalize("NFC", text)
    out = _INVISIBLE_RE.sub("", out)
    out = out.replace("\r\n", "\n").replace("\r", "\n")
    out = _CTRL_RE.sub("", out)
    out = _RUN_OF_SPACES_RE.sub(" ", out)
    out = _TRAILING_WS_RE.sub("", out)
    out = _DOT_RUN_RE.sub("…", out)
    return out.strip()
