"""Parse price-list and discount-policy rows from Excel/CSV.

Mirrors ``services/ingestion/excel_importer.py`` but with columns
relevant to the Policy Manager page (admin-web). Both ``kind``
("price_list" or "discount_policy") share the same parsing code
because the file layout is identical at the spreadsheet level — the
distinction is the meaning of the columns.

Required columns (lower-case after aliasing):
  * title           — string
  * product_id      — string (price_list) OR ; -separated product_ids (discount_policy)
  * category_id     — ; -separated category_ids (discount_policy, optional)
  * list_price      — number, Vietnamese-friendly ("30.000.000", "30tr" rejected)
  * effective_from  — date (dd/mm/yyyy) or Excel date cell
  * effective_to    — date (optional)
  * tiers           — JSON string OR empty for price_list;
                      ; -separated ``min_qty-max_qty:percent`` triples
                      for discount_policy, e.g.
                      ``1-9:0;10-19:5;20-49:9;50-:13``

Column header aliases are matched case-insensitively and tolerate
VI/EN variations.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Tuple

logger = logging.getLogger(__name__)


PRICE_LIST_REQUIRED = {"title", "product_id", "list_price", "effective_from"}
DISCOUNT_REQUIRED = {"title", "tiers", "effective_from"}
ALIASES = {
    "tiêu đề": "title",
    "tieu de": "title",
    "title": "title",
    "product id": "product_id",
    "product_id": "product_id",
    "product ids": "product_id",
    "product_ids": "product_id",
    "category id": "category_id",
    "category_id": "category_id",
    "category ids": "category_id",
    "category_ids": "category_id",
    "list price": "list_price",
    "list_price": "list_price",
    "price": "list_price",
    "giá niêm yết": "list_price",
    "gia niem yet": "list_price",
    "effective from": "effective_from",
    "effective_from": "effective_from",
    "from": "effective_from",
    "từ ngày": "effective_from",
    "tu ngay": "effective_from",
    "hiệu lực từ": "effective_from",
    "hieu luc tu": "effective_from",
    "effective to": "effective_to",
    "effective_to": "effective_to",
    "to": "effective_to",
    "đến ngày": "effective_to",
    "den ngay": "effective_to",
    "hiệu lực đến": "effective_to",
    "hieu luc den": "effective_to",
    "tiers": "tiers",
    "bậc": "tiers",
    "bac": "tiers",
    "discount tiers": "tiers",
    "discount_tiers": "tiers",
    # Per-tier columns — when these columns appear the file uses the
    # "one tier per row" layout described in MASTER_CONTEXT_admin_portal_v2
    # §5 P.6. The parser groups rows by (title, product_id, effective_from)
    # and stitches the per-row tiers into one DiscountPolicyRow.
    "tier min qty": "tier_min_qty",
    "tier_min_qty": "tier_min_qty",
    "số lượng từ": "tier_min_qty",
    "so luong tu": "tier_min_qty",
    "min qty": "tier_min_qty",
    "min_qty": "tier_min_qty",
    "tier max qty": "tier_max_qty",
    "tier_max_qty": "tier_max_qty",
    "số lượng đến": "tier_max_qty",
    "so luong den": "tier_max_qty",
    "max qty": "tier_max_qty",
    "max_qty": "tier_max_qty",
    "tier percent": "tier_percent",
    "tier_percent": "tier_percent",
    "chiết khấu": "tier_percent",
    "chiet khau": "tier_percent",
    "percent": "tier_percent",
    "%": "tier_percent",
}


class PolicyParseError(ValueError):
    """Raised on unreadable file or header mismatch."""


@dataclass
class RowError:
    row: int
    column: str
    message: str

    def to_dict(self) -> Dict[str, str]:
        return {"row": str(self.row), "column": self.column, "message": self.message}


@dataclass
class PriceListRow:
    title: str
    product_id: str
    list_price: float
    effective_from: str
    effective_to: Optional[str] = None
    notes: Optional[str] = None


@dataclass
class DiscountPolicyRow:
    title: str
    product_ids: List[str]
    category_ids: List[str]
    tiers: List[Dict[str, Any]]
    effective_from: str
    effective_to: Optional[str] = None


@dataclass
class PolicyParseResult:
    kind: str
    rows: List[Any]  # list of PriceListRow or DiscountPolicyRow
    row_errors: List[RowError] = field(default_factory=list)
    detected_columns: List[str] = field(default_factory=list)
    row_count: int = 0

    @property
    def is_clean(self) -> bool:
        return not self.row_errors


def _normalise_header(s: str) -> str:
    s = (s or "").strip().lower()
    # Strip accents so "Tiêu đề" -> "tieu de".
    import unicodedata

    nfkd = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return ALIASES.get(s, s)


def _coerce_price(raw: Any) -> float:
    if raw is None or raw == "":
        raise ValueError("value is required")
    text = str(raw).strip().lower()
    text = text.replace("đ", "").replace("vnd", "").replace("vnđ", "")
    text = text.replace(" ", "")
    # Reject "30tr" / "30k" / "30m" abbreviations (spec P.4).
    if re.search(r"\d+[km]$", text):
        raise ValueError(
            f"price uses a forbidden abbreviation ({raw!r}); "
            "write the full number, e.g. 30000000"
        )
    # Strip thousands separators (".", ",") but keep decimals.
    has_dot = "." in text
    has_comma = "," in text
    if has_dot and has_comma:
        # Assume the rightmost separator is the decimal point.
        if text.rfind(".") > text.rfind(","):
            text = text.replace(",", "")
        else:
            text = text.replace(".", "").replace(",", ".")
    elif has_dot:
        # All dots -> thousands separators.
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
        raise ValueError(
            f"list_price is not a valid number ({raw!r}); "
            "use digits, e.g. 30000000 or 30.000.000"
        ) from exc
    if val <= 0:
        raise ValueError(f"price must be > 0 (got {val})")
    return val


def _coerce_percent(raw: Any) -> float:
    if raw is None or raw == "":
        raise ValueError("value is required")
    text = str(raw).strip().rstrip("%").strip()
    val = float(text)
    if val < 0 or val > 100:
        raise ValueError(f"percent must be 0..100 (got {val})")
    return val


def _coerce_int(raw: Any) -> int:
    if raw is None or raw == "":
        raise ValueError("value is required")
    text = str(raw).strip()
    return int(float(text))


def _coerce_list(raw: Any) -> List[str]:
    if raw is None or raw == "":
        return []
    return [item.strip() for item in re.split(r"[;,]", str(raw)) if item.strip()]


def _coerce_date(raw: Any) -> str:
    """Normalise dates to ISO yyyy-mm-dd."""
    if raw is None or raw == "":
        raise ValueError("value is required")
    text = str(raw).strip()
    # Excel serial date? pandas/openpyxl already parses those if we use
    # the parser; for the raw bytes path we'll just attempt ISO.
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"):
        try:
            from datetime import datetime
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # Datetime objects pass through unchanged.
    if hasattr(raw, "isoformat"):
        return raw.isoformat()[:10]
    raise ValueError(f"unrecognised date format: {raw!r}")


def _coerce_tiers(raw: Any) -> List[Dict[str, Any]]:
    if raw is None or raw == "":
        raise ValueError("value is required")
    text = str(raw).strip()
    if text.startswith("["):
        # JSON array of objects.
        try:
            arr = json.loads(text)
            if not isinstance(arr, list):
                raise ValueError("expected JSON array")
        except Exception as exc:
            raise ValueError(f"invalid tiers JSON: {exc}") from exc
    else:
        # ; -separated ``min-max:percent`` or ``min-:percent``.
        arr = []
        for triple in re.split(r"[;\n]", text):
            triple = triple.strip()
            if not triple:
                continue
            if ":" not in triple:
                raise ValueError(f"tier missing ':' separator: {triple!r}")
            rng, pct = triple.split(":", 1)
            rng = rng.strip()
            pct = pct.strip()
            mn_s, _, mx_s = rng.partition("-")
            mn = int(mn_s)
            mx: Optional[int] = int(mx_s) if mx_s.strip() else None
            percent = float(pct)
            arr.append({"min_qty": mn, "max_qty": mx, "percent": percent})
    out: List[Dict[str, Any]] = []
    for t in arr:
        try:
            mn = _coerce_int(t.get("min_qty"))
            mx_raw = t.get("max_qty")
            mx = _coerce_int(mx_raw) if mx_raw not in (None, "") else None
            pct = _coerce_percent(t.get("percent"))
        except Exception as exc:
            raise ValueError(f"invalid tier {t!r}: {exc}") from exc
        if mx is not None and mx < mn:
            raise ValueError(f"tier max_qty ({mx}) < min_qty ({mn})")
        out.append({"min_qty": mn, "max_qty": mx, "percent": pct})
    if not out:
        raise ValueError("at least one tier is required")
    # Detect overlap (same validation as the manual form).
    sorted_t = sorted(out, key=lambda x: x["min_qty"])
    for i in range(len(sorted_t) - 1):
        a, b = sorted_t[i], sorted_t[i + 1]
        if a["max_qty"] is not None and a["max_qty"] >= b["min_qty"]:
            raise ValueError(
                f"overlapping tiers [{a['min_qty']}..{a['max_qty']}] "
                f"and [{b['min_qty']}..]"
            )
    return out


def _read_dataframe(path_or_bytes):
    import pandas as pd

    if isinstance(path_or_bytes, (str, os.PathLike)):
        s = str(path_or_bytes)
        if s.lower().endswith((".xlsx", ".xls")):
            return pd.read_excel(s, keep_default_na=False, dtype=str)
        if s.lower().endswith(".csv"):
            return pd.read_csv(s, keep_default_na=False, dtype=str, encoding="utf-8-sig")
        raise PolicyParseError(
            f"Unsupported file extension. Allowed: .xlsx .xls .csv (got {s!r})"
        )
    if path_or_bytes[:2] == b"PK":
        return pd.read_excel(io.BytesIO(path_or_bytes), keep_default_na=False, dtype=str)
    try:
        text = path_or_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = path_or_bytes.decode("latin1", errors="ignore")
    return pd.read_csv(io.StringIO(text), keep_default_na=False, dtype=str)


def parse_policy_file(
    source, *, kind: str
) -> PolicyParseResult:
    """Parse ``source`` (path or bytes) as a price list or discount file.

    ``kind`` is "price_list" or "discount_policy" and chooses the
    required-column set + row dataclass.
    """
    if kind not in ("price_list", "discount_policy"):
        raise ValueError(f"Unknown kind {kind!r}")
    required = PRICE_LIST_REQUIRED if kind == "price_list" else DISCOUNT_REQUIRED

    try:
        df = _read_dataframe(source)
    except Exception as exc:
        logger.warning("policy_importer: parse failed (%s)", exc)
        raise PolicyParseError(f"Could not parse file: {exc}") from exc

    if df is None or df.empty:
        raise PolicyParseError("File is empty (no header row)")

    # Map aliases.
    rename = {col: _normalise_header(col) for col in df.columns}
    df = df.rename(columns=rename)

    per_tier_mode = (
        kind == "discount_policy"
        and {"tier_min_qty", "tier_percent"}.issubset(set(df.columns))
    )
    if not per_tier_mode:
        missing = required - set(df.columns)
        if missing:
            raise PolicyParseError(
                "Missing required columns: " + ", ".join(sorted(missing))
            )

    rows: List[Any] = []
    errors: List[RowError] = []

    # Per-tier mode for discount_policy: when the file declares
    # tier_min_qty / tier_max_qty / tier_percent columns we group rows
    # by (title, product_id, effective_from) and stitch tiers into a
    # single DiscountPolicyRow. The old "tiers" cell layout keeps
    # working because the parser falls back to _coerce_tiers when no
    # per-tier columns are present.
    if per_tier_mode:
        from collections import OrderedDict

        def _key(raw: Dict[str, Any]) -> Tuple[str, str, str]:
            return (
                (raw.get("title") or "").strip(),
                (raw.get("product_id") or "").strip(),
                (raw.get("effective_from") or "").strip(),
            )

        groups: "OrderedDict[Tuple[str, str, str], List[Dict[str, Any]]]" = OrderedDict()
        for _, series in df.iterrows():
            groups.setdefault(_key(series.to_dict()), []).append(series.to_dict())

        for group_key, group_rows in groups.items():
            title, product_id, _ = group_key
            if not title:
                errors.append(RowError(2, "title", "value is required (group missing title)"))
                continue
            tiers: List[Dict[str, Any]] = []
            for raw in group_rows:
                try:
                    mn = _coerce_int(raw.get("tier_min_qty"))
                    mx_raw = raw.get("tier_max_qty")
                    mx = _coerce_int(mx_raw) if mx_raw not in (None, "") else None
                    pct = _coerce_percent(raw.get("tier_percent"))
                except Exception as exc:
                    errors.append(RowError(0, "tier", str(exc)))
                    continue
                if mx is not None and mx < mn:
                    errors.append(RowError(0, "tier", f"max_qty ({mx}) < min_qty ({mn})"))
                    continue
                tiers.append({"min_qty": mn, "max_qty": mx, "percent": pct})
            if not tiers:
                errors.append(RowError(0, "tier", f"{title}: no valid tiers"))
                continue
            # Validate no overlap using the same rule as the cell layout.
            sorted_t = sorted(tiers, key=lambda x: x["min_qty"])
            overlap = False
            for i in range(len(sorted_t) - 1):
                a, b = sorted_t[i], sorted_t[i + 1]
                if a["max_qty"] is not None and a["max_qty"] >= b["min_qty"]:
                    errors.append(
                        RowError(
                            0,
                            "tier",
                            f"{title}: overlapping tiers [{a['min_qty']}..{a['max_qty']}] and [{b['min_qty']}..]",
                        )
                    )
                    overlap = True
                    break
            if overlap:
                continue
            first_raw = group_rows[0]
            eff_from = _coerce_date(first_raw.get("effective_from"))
            eff_to_raw = first_raw.get("effective_to")
            eff_to = _coerce_date(eff_to_raw) if eff_to_raw not in (None, "") else None
            rows.append(DiscountPolicyRow(
                title=title,
                product_ids=_coerce_list(first_raw.get("product_id")),
                category_ids=_coerce_list(first_raw.get("category_id")),
                tiers=tiers,
                effective_from=eff_from,
                effective_to=eff_to,
            ))
        return PolicyParseResult(
            kind=kind,
            rows=rows,
            row_errors=errors,
            detected_columns=list(df.columns),
            row_count=len(groups),
        )

    for i, (_, series) in enumerate(df.iterrows(), start=2):
        raw = series.to_dict()
        row_errors: List[RowError] = []
        try:
            if kind == "price_list":
                title = (raw.get("title") or "").strip()
                product_id = (raw.get("product_id") or "").strip()
                list_price = _coerce_price(raw.get("list_price"))
                effective_from = _coerce_date(raw.get("effective_from"))
                effective_to_raw = raw.get("effective_to")
                effective_to = (
                    _coerce_date(effective_to_raw)
                    if effective_to_raw not in (None, "")
                    else None
                )
                notes_raw = raw.get("notes") or raw.get("note")
                notes = (str(notes_raw).strip() or None) if notes_raw else None
                if not title:
                    row_errors.append(RowError(i, "title", "value is required"))
                if not product_id:
                    row_errors.append(RowError(i, "product_id", "value is required"))
                if row_errors:
                    errors.extend(row_errors)
                    continue
                rows.append(PriceListRow(
                    title=title,
                    product_id=product_id,
                    list_price=list_price,
                    effective_from=effective_from,
                    effective_to=effective_to,
                    notes=notes,
                ))
            else:
                title = (raw.get("title") or "").strip()
                product_ids = _coerce_list(raw.get("product_id"))
                category_ids = _coerce_list(raw.get("category_id"))
                tiers = _coerce_tiers(raw.get("tiers"))
                effective_from = _coerce_date(raw.get("effective_from"))
                effective_to_raw = raw.get("effective_to")
                effective_to = (
                    _coerce_date(effective_to_raw)
                    if effective_to_raw not in (None, "")
                    else None
                )
                if not title:
                    row_errors.append(RowError(i, "title", "value is required"))
                if row_errors:
                    errors.extend(row_errors)
                    continue
                rows.append(DiscountPolicyRow(
                    title=title,
                    product_ids=product_ids,
                    category_ids=category_ids,
                    tiers=tiers,
                    effective_from=effective_from,
                    effective_to=effective_to,
                ))
        except PolicyParseError:
            raise
        except Exception as exc:
            errors.append(RowError(i, "(row)", str(exc)))

    return PolicyParseResult(
        kind=kind,
        rows=rows,
        row_errors=errors,
        detected_columns=list(df.columns),
        row_count=len(df),
    )


def parse_policy_word_rows(file_path: str, *, kind: str) -> PolicyParseResult:
    """Parse a .docx file whose first table is the data table.

    Word files don't have stable "headers" the way Excel does — we
    read the first table and treat the first row as headers, applying
    the same alias normalisation + per-row validation.

    Per-tier mode is honoured: when the table declares
    ``tier_min_qty`` + ``tier_percent`` columns we group rows by
    (title, product_id, effective_from) and stitch tiers into one
    DiscountPolicyRow, mirroring the Excel parser. The "tiers" cell
    layout still works as a fallback for backward compatibility.
    """
    try:
        from docx import Document
    except Exception as exc:
        raise PolicyParseError(f"python-docx unavailable: {exc}") from exc

    doc = Document(file_path)
    if not doc.tables:
        raise PolicyParseError("Document contains no tables")

    table = doc.tables[0]
    header_row = next(iter(table.rows), None)
    if header_row is None:
        raise PolicyParseError("Document table is empty")
    headers = [cell.text.strip() for cell in header_row.cells]
    renamed = [_normalise_header(h) for h in headers]

    required = PRICE_LIST_REQUIRED if kind == "price_list" else DISCOUNT_REQUIRED

    per_tier_mode = (
        kind == "discount_policy"
        and {"tier_min_qty", "tier_percent"}.issubset(set(renamed))
    )
    if not per_tier_mode:
        missing = required - set(renamed)
        if missing:
            raise PolicyParseError(
                "Missing required columns: " + ", ".join(sorted(missing))
            )

    rows: List[Any] = []
    errors: List[RowError] = []
    data_rows = list(table.rows)[1:]

    if per_tier_mode:
        from collections import OrderedDict

        def _key(raw: Dict[str, Any]) -> Tuple[str, str, str]:
            return (
                (raw.get("title") or "").strip(),
                (raw.get("product_id") or "").strip(),
                (raw.get("effective_from") or "").strip(),
            )

        groups: "OrderedDict[Tuple[str, str, str], List[Dict[str, Any]]]" = OrderedDict()
        for row in data_rows:
            raw = {renamed[c]: cell.text.strip() for c, cell in enumerate(row.cells)}
            groups.setdefault(_key(raw), []).append(raw)

        for group_key, group_rows in groups.items():
            title, _, _ = group_key
            if not title:
                errors.append(RowError(2, "title", "value is required (group missing title)"))
                continue
            tiers: List[Dict[str, Any]] = []
            for raw in group_rows:
                try:
                    mn = _coerce_int(raw.get("tier_min_qty"))
                    mx_raw = raw.get("tier_max_qty")
                    mx = _coerce_int(mx_raw) if mx_raw not in (None, "") else None
                    pct = _coerce_percent(raw.get("tier_percent"))
                except Exception as exc:
                    errors.append(RowError(0, "tier", str(exc)))
                    continue
                if mx is not None and mx < mn:
                    errors.append(RowError(0, "tier", f"max_qty ({mx}) < min_qty ({mn})"))
                    continue
                tiers.append({"min_qty": mn, "max_qty": mx, "percent": pct})
            if not tiers:
                errors.append(RowError(0, "tier", f"{title}: no valid tiers"))
                continue
            sorted_t = sorted(tiers, key=lambda x: x["min_qty"])
            overlap = False
            for i in range(len(sorted_t) - 1):
                a, b = sorted_t[i], sorted_t[i + 1]
                if a["max_qty"] is not None and a["max_qty"] >= b["min_qty"]:
                    errors.append(
                        RowError(
                            0,
                            "tier",
                            f"{title}: overlapping tiers [{a['min_qty']}..{a['max_qty']}] and [{b['min_qty']}..]",
                        )
                    )
                    overlap = True
                    break
            if overlap:
                continue
            first_raw = group_rows[0]
            eff_from = _coerce_date(first_raw.get("effective_from"))
            eff_to_raw = first_raw.get("effective_to")
            eff_to = _coerce_date(eff_to_raw) if eff_to_raw not in (None, "") else None
            rows.append(DiscountPolicyRow(
                title=title,
                product_ids=_coerce_list(first_raw.get("product_id")),
                category_ids=_coerce_list(first_raw.get("category_id")),
                tiers=tiers,
                effective_from=eff_from,
                effective_to=eff_to,
            ))
        return PolicyParseResult(
            kind=kind,
            rows=rows,
            row_errors=errors,
            detected_columns=renamed,
            row_count=len(groups),
        )

    for ridx, row in enumerate(data_rows, start=2):
        raw = {renamed[c]: cell.text.strip() for c, cell in enumerate(row.cells)}
        try:
            if kind == "price_list":
                rows.append(PriceListRow(
                    title=(raw.get("title") or "").strip(),
                    product_id=(raw.get("product_id") or "").strip(),
                    list_price=_coerce_price(raw.get("list_price")),
                    effective_from=_coerce_date(raw.get("effective_from")),
                    effective_to=(
                        _coerce_date(raw.get("effective_to"))
                        if raw.get("effective_to") else None
                    ),
                    notes=raw.get("notes") or None,
                ))
            else:
                rows.append(DiscountPolicyRow(
                    title=(raw.get("title") or "").strip(),
                    product_ids=_coerce_list(raw.get("product_id")),
                    category_ids=_coerce_list(raw.get("category_id")),
                    tiers=_coerce_tiers(raw.get("tiers")),
                    effective_from=_coerce_date(raw.get("effective_from")),
                    effective_to=(
                        _coerce_date(raw.get("effective_to"))
                        if raw.get("effective_to") else None
                    ),
                ))
        except Exception as exc:
            errors.append(RowError(ridx, "(row)", str(exc)))

    return PolicyParseResult(
        kind=kind,
        rows=rows,
        row_errors=errors,
        detected_columns=renamed,
        row_count=len(data_rows),
    )


def parse_policy_pdf_rows(file_path: str, *, kind: str) -> PolicyParseResult:
    """Parse a .pdf file by extracting tables.

    Falls back to plain text if table extraction yields nothing, in
    which case each non-empty line is treated as a price-list row.
    Per-tier columns (``tier_min_qty`` / ``tier_percent``) are
    honoured and rows are grouped per policy key, mirroring the
    Excel and Word parsers.
    """
    try:
        import pdfplumber
    except Exception:
        pdfplumber = None  # type: ignore
    try:
        from pypdf import PdfReader
    except Exception:
        PdfReader = None  # type: ignore

    headers_required = (
        PRICE_LIST_REQUIRED if kind == "price_list" else DISCOUNT_REQUIRED
    )

    tables_found = 0
    errors: List[RowError] = []
    detected_columns: List[str] = []
    per_tier_grouped: "Dict[Tuple[str, str, str], List[Dict[str, Any]]]" = {}
    per_tier_detected = False
    flat_rows: List[Any] = []

    if pdfplumber is not None:
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages:
                try:
                    page_tables = page.extract_tables() or []
                except Exception as exc:
                    logger.warning("pdfplumber.extract_tables failed: %s", exc)
                    page_tables = []
                for tbl in page_tables:
                    if not tbl or not tbl[0]:
                        continue
                    tables_found += 1
                    headers = [(_normalise_header(c or "")) for c in tbl[0]]
                    if not detected_columns:
                        detected_columns = headers
                    is_per_tier = (
                        kind == "discount_policy"
                        and {"tier_min_qty", "tier_percent"}.issubset(set(headers))
                    )
                    if is_per_tier:
                        per_tier_detected = True
                    for ridx, raw_row in enumerate(tbl[1:], start=2):
                        raw = {
                            headers[c]: (raw_row[c] or "")
                            for c in range(min(len(headers), len(raw_row)))
                        }
                        if is_per_tier:
                            key = (
                                (raw.get("title") or "").strip(),
                                (raw.get("product_id") or "").strip(),
                                (raw.get("effective_from") or "").strip(),
                            )
                            per_tier_grouped.setdefault(key, []).append(raw)
                            continue
                        try:
                            _row, err = _build_row_from_raw(raw, kind)
                            if err:
                                errors.append(RowError(ridx, "(row)", err))
                                continue
                            flat_rows.append(_row)
                        except Exception as exc:
                            errors.append(RowError(ridx, "(row)", str(exc)))

    if tables_found == 0:
        # Image-only PDF without an OCR layer is out of scope per spec.
        raise PolicyParseError(
            "PDF does not contain an extractable table. "
            "Image-only PDFs are not supported (spec P.2)."
        )

    missing = headers_required - set(detected_columns)
    if missing:
        raise PolicyParseError(
            "Missing required columns: " + ", ".join(sorted(missing))
        )

    if per_tier_detected:
        rows: List[Any] = []
        for group_key, group_rows in per_tier_grouped.items():
            title, _, _ = group_key
            if not title:
                errors.append(RowError(2, "title", "value is required (group missing title)"))
                continue
            tiers: List[Dict[str, Any]] = []
            for raw in group_rows:
                try:
                    mn = _coerce_int(raw.get("tier_min_qty"))
                    mx_raw = raw.get("tier_max_qty")
                    mx = _coerce_int(mx_raw) if mx_raw not in (None, "") else None
                    pct = _coerce_percent(raw.get("tier_percent"))
                except Exception as exc:
                    errors.append(RowError(0, "tier", str(exc)))
                    continue
                if mx is not None and mx < mn:
                    errors.append(RowError(0, "tier", f"max_qty ({mx}) < min_qty ({mn})"))
                    continue
                tiers.append({"min_qty": mn, "max_qty": mx, "percent": pct})
            if not tiers:
                errors.append(RowError(0, "tier", f"{title}: no valid tiers"))
                continue
            sorted_t = sorted(tiers, key=lambda x: x["min_qty"])
            overlap = False
            for i in range(len(sorted_t) - 1):
                a, b = sorted_t[i], sorted_t[i + 1]
                if a["max_qty"] is not None and a["max_qty"] >= b["min_qty"]:
                    errors.append(
                        RowError(
                            0,
                            "tier",
                            f"{title}: overlapping tiers [{a['min_qty']}..{a['max_qty']}] and [{b['min_qty']}..]",
                        )
                    )
                    overlap = True
                    break
            if overlap:
                continue
            first_raw = group_rows[0]
            eff_from = _coerce_date(first_raw.get("effective_from"))
            eff_to_raw = first_raw.get("effective_to")
            eff_to = _coerce_date(eff_to_raw) if eff_to_raw not in (None, "") else None
            rows.append(DiscountPolicyRow(
                title=title,
                product_ids=_coerce_list(first_raw.get("product_id")),
                category_ids=_coerce_list(first_raw.get("category_id")),
                tiers=tiers,
                effective_from=eff_from,
                effective_to=eff_to,
            ))
        return PolicyParseResult(
            kind=kind,
            rows=rows,
            row_errors=errors,
            detected_columns=detected_columns,
            row_count=len(per_tier_grouped),
        )

    return PolicyParseResult(
        kind=kind,
        rows=flat_rows,
        row_errors=errors,
        detected_columns=detected_columns,
        row_count=len(flat_rows) + len(errors),
    )


def _build_row_from_raw(raw: Dict[str, Any], kind: str) -> Tuple[Optional[Any], Optional[str]]:
    try:
        if kind == "price_list":
            return PriceListRow(
                title=(raw.get("title") or "").strip(),
                product_id=(raw.get("product_id") or "").strip(),
                list_price=_coerce_price(raw.get("list_price")),
                effective_from=_coerce_date(raw.get("effective_from")),
                effective_to=(
                    _coerce_date(raw.get("effective_to"))
                    if raw.get("effective_to") else None
                ),
                notes=raw.get("notes") or None,
            ), None
        else:
            return DiscountPolicyRow(
                title=(raw.get("title") or "").strip(),
                product_ids=_coerce_list(raw.get("product_id")),
                category_ids=_coerce_list(raw.get("category_id")),
                tiers=_coerce_tiers(raw.get("tiers")),
                effective_from=_coerce_date(raw.get("effective_from")),
                effective_to=(
                    _coerce_date(raw.get("effective_to"))
                    if raw.get("effective_to") else None
                ),
            ), None
    except Exception as exc:
        return None, str(exc)


# ---------------------------------------------------------------------------
# Template generators (used by /ingestion/policy/template).
# ---------------------------------------------------------------------------

PRICE_LIST_TEMPLATE_HEADERS = [
    "title", "product_id", "list_price",
    "effective_from", "effective_to", "notes",
]
# Per-tier layout: each discount tier is one row, grouped by
# (title, product_id, effective_from) when the file is parsed.
DISCOUNT_TEMPLATE_HEADERS = [
    "title", "product_id", "category_id",
    "tier_min_qty", "tier_max_qty", "tier_percent",
    "effective_from", "effective_to",
]


def build_price_list_template_excel() -> bytes:
    """Return an .xlsx byte stream with 2 example rows + headers."""
    import pandas as pd

    df = pd.DataFrame([
        {
            "title": "Sample PL Q4",
            "product_id": "<product_id>",
            "list_price": "30000000",
            "effective_from": "01/01/2026",
            "effective_to": "31/12/2026",
            "notes": "optional",
        },
        {
            "title": "Sample PL Q4",
            "product_id": "<product_id_2>",
            "list_price": "12000000",
            "effective_from": "01/01/2026",
            "effective_to": "",
            "notes": "",
        },
    ], columns=PRICE_LIST_TEMPLATE_HEADERS)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="price_list")
    return buf.getvalue()


def build_discount_template_excel() -> bytes:
    """Return an .xlsx byte stream with 2 example discount-policy rows.

    Uses the per-tier layout (each row is one tier). The parser will
    group rows by (title, product_id, effective_from) when importing.
    """
    import pandas as pd

    df = pd.DataFrame([
        {
            "title": "Sample discount iPhone",
            "product_id": "<product_id>",
            "category_id": "",
            "tier_min_qty": 1,
            "tier_max_qty": 9,
            "tier_percent": 0,
            "effective_from": "01/01/2026",
            "effective_to": "31/12/2026",
        },
        {
            "title": "Sample discount iPhone",
            "product_id": "<product_id>",
            "category_id": "",
            "tier_min_qty": 10,
            "tier_max_qty": 19,
            "tier_percent": 5,
            "effective_from": "01/01/2026",
            "effective_to": "31/12/2026",
        },
    ], columns=DISCOUNT_TEMPLATE_HEADERS)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="discount_policy")
    return buf.getvalue()


def build_price_list_template_docx() -> bytes:
    """Return a .docx byte stream with the price-list table layout."""
    try:
        from docx import Document
    except Exception as exc:
        raise PolicyParseError(f"python-docx unavailable: {exc}") from exc
    doc = Document()
    table = doc.add_table(rows=1, cols=len(PRICE_LIST_TEMPLATE_HEADERS))
    table.style = "Table Grid"
    for i, name in enumerate(PRICE_LIST_TEMPLATE_HEADERS):
        table.rows[0].cells[i].text = name
    sample = [
        "Sample PL Q4", "<product_id>", "30000000",
        "01/01/2026", "31/12/2026", "optional",
    ]
    row = table.add_row()
    for i, val in enumerate(sample):
        row.cells[i].text = val
    sample2 = [
        "Sample PL Q4", "<product_id_2>", "12000000",
        "01/01/2026", "", "",
    ]
    row = table.add_row()
    for i, val in enumerate(sample2):
        row.cells[i].text = val
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_discount_template_docx() -> bytes:
    """Return a .docx byte stream with the per-tier discount table."""
    try:
        from docx import Document
    except Exception as exc:
        raise PolicyParseError(f"python-docx unavailable: {exc}") from exc
    doc = Document()
    table = doc.add_table(rows=1, cols=len(DISCOUNT_TEMPLATE_HEADERS))
    table.style = "Table Grid"
    for i, name in enumerate(DISCOUNT_TEMPLATE_HEADERS):
        table.rows[0].cells[i].text = name
    sample = [
        "Sample discount iPhone", "<product_id>", "",
        "1", "9", "0", "01/01/2026", "31/12/2026",
    ]
    row = table.add_row()
    for i, val in enumerate(sample):
        row.cells[i].text = val
    sample2 = [
        "Sample discount iPhone", "<product_id>", "",
        "10", "19", "5", "01/01/2026", "31/12/2026",
    ]
    row = table.add_row()
    for i, val in enumerate(sample2):
        row.cells[i].text = val
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()