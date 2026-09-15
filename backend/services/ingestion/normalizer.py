"""Text normalizer for ingestion (T1.2b).

Rules (kept conservative on purpose — never silently drop user content):
1. Strip UTF-8 BOM and zero-width characters.
2. ``\\r\\n`` and bare ``\\r`` → ``\\n``.
3. Strip trailing whitespace on each line; collapse runs of spaces to one.
4. Strip printable control characters except ``\\n`` and ``\\t``.
5. Replace ``\\.\\.\\.+`` with a single ellipsis glyph (saves tokens).
6. Final strip of leading/trailing whitespace.

The function is intentionally synchronous and pure so it can be unit
tested with no fixtures and called from ingestion paths that don't
otherwise need an async database connection.
"""
from __future__ import annotations

import re
import unicodedata

# Zero-width and bidirectional control chars seen pasted from PDFs / web.
_INVISIBLE_RE = re.compile(r"[\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF]")
# Lines containing printable control characters only.
_CTRL_RE = re.compile(r"[\x00-\x08\x0B-\x0C\x0E-\x1F\x7F]")
_RUN_OF_SPACES_RE = re.compile(r"[ \t]{2,}")
_TRAILING_WS_RE = re.compile(r"[ \t]+$", flags=re.MULTILINE)
_DOT_RUN_RE = re.compile(r"\.{3,}")


def normalize(text: str) -> str:
    """Return the normalizer-normalised version of ``text``.

    Empty / None input returns an empty string. The normalizer never
    raises on binary garbage; instead it strips control chars and keeps
    whatever printable bytes remain.
    """
    if not text:
        return ""
    out = unicodedata.normalize("NFC", text)
    out = _INVISIBLE_RE.sub("", out)
    # Normalize line endings.
    out = out.replace("\r\n", "\n").replace("\r", "\n")
    out = _CTRL_RE.sub("", out)
    # Tab is fine but collapse spaces+tabs.
    out = _RUN_OF_SPACES_RE.sub(" ", out)
    out = _TRAILING_WS_RE.sub("", out)
    out = _DOT_RUN_RE.sub("…", out)
    return out.strip()
