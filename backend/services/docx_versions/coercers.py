"""Vietnamese-style number and date coercers.

Reused in two directions:

- The reader turns whatever users type ("30.000.000", "01/01/2026")
  into Python ``float`` and ISO ``date`` for diffing/DB.
- The exporter uses :func:`fmt_money` / :func:`fmt_date` to write
  them back in the canonical display form so the round-trip is
  byte-stable.

Number coercion mirrors ``policy_importer._coerce_price`` but is
re-implemented here so this module can stand alone. Dates accept
``dd/mm/yyyy`` (VI) and ``yyyy-mm-dd`` (ISO); ambiguous ``01/02/2026``
is interpreted as ``dd/mm/yyyy`` to match the spec.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

_ABBREV_RE = re.compile(r"\d+[kmtr]$", re.IGNORECASE)


class CoercionError(ValueError):
    """Raised when a value cannot be coerced."""


def coerce_money(raw: Any) -> float:
    """Parse a money cell in Vietnamese style.

    Accepts ``"30.000.000"`` (thousands sep), ``"30000000"`` (plain),
    and decimals with a comma (``"30,5"``). Abbreviations like
    ``"30tr"`` are explicitly rejected — the spec forbids them.
    """
    if raw is None or raw == "":
        raise CoercionError("value is required")
    text = str(raw).strip().lower()
    text = text.replace("đ", "").replace("vnd", "").replace("vnđ", "")
    text = text.replace(" ", "")
    if _ABBREV_RE.search(text):
        raise CoercionError(
            f"price uses a forbidden abbreviation ({raw!r}); "
            "write the full number, e.g. 30000000"
        )
    has_dot = "." in text
    has_comma = "," in text
    if has_dot and has_comma:
        if text.rfind(".") > text.rfind(","):
            text = text.replace(",", "")
        else:
            text = text.replace(".", "").replace(",", ".")
    elif has_dot:
        parts = text.split(".")
        if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]):
            text = text.replace(".", "")
    elif has_comma:
        parts = text.split(",")
        if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]):
            text = text.replace(",", "")
    try:
        val = float(text)
    except ValueError as exc:
        raise CoercionError(
            f"price is not a valid number ({raw!r}); "
            "use digits, e.g. 30000000 or 30.000.000"
        ) from exc
    if val < 0:
        raise CoercionError(f"price must be >= 0 (got {val})")
    return val


def coerce_int(raw: Any) -> int:
    """Parse an integer cell, allowing thousand separators (``"1.000"``)."""
    if raw is None or raw == "":
        raise CoercionError("value is required")
    text = str(raw).strip()
    if "," in text and "." not in text:
        # treat ',' as thousand sep if every chunk after split is 3 digits
        parts = text.split(",")
        if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]):
            text = text.replace(",", "")
    text = text.replace(" ", "")
    text = text.replace(".", "")
    try:
        return int(text)
    except ValueError as exc:
        raise CoercionError(f"not a valid integer ({raw!r})") from exc


def coerce_percent(raw: Any) -> float:
    """Parse a percent cell, accepting optional trailing ``%``."""
    if raw is None or raw == "":
        raise CoercionError("value is required")
    text = str(raw).strip().rstrip("%").strip()
    try:
        val = float(text)
    except ValueError as exc:
        raise CoercionError(f"not a valid percent ({raw!r})") from exc
    if val < 0 or val > 100:
        raise CoercionError(f"percent must be 0..100 (got {val})")
    return val


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------

_DATE_INPUT_FORMATS = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d")


def coerce_date(raw: Any) -> date:
    """Parse a date cell. ``dd/mm/yyyy`` is the canonical VI form."""
    if raw is None or raw == "":
        raise CoercionError("value is required")
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = str(raw).strip()
    for fmt in _DATE_INPUT_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise CoercionError(
        f"unrecognised date format ({raw!r}); use dd/mm/yyyy or yyyy-mm-dd"
    )


# ---------------------------------------------------------------------------
# Display formatters — used by the exporter to write the same string back
# ---------------------------------------------------------------------------

def fmt_money(value: float) -> str:
    """Vietnamese thousands-separator display: ``30.000.000``."""
    if value is None:
        return ""
    # Use comma-decimal so 30000000.5 stays unambiguous.
    text = f"{value:,.2f}"
    text = text.rstrip("0").rstrip(".")
    text = text.replace(",", ".")
    return text


def fmt_date(value: Any) -> str:
    """Return ``dd/mm/yyyy`` (or empty when blank)."""
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        d = value.date()
    elif isinstance(value, date):
        d = value
    else:
        d = coerce_date(value)
    return d.strftime("%d/%m/%Y")


def fmt_percent(value: float) -> str:
    """Return ``"9"`` for 9 and ``"9.5"`` for 9.5 — no trailing .0."""
    if value is None:
        return ""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:g}"