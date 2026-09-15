"""Excel / CSV importer for T1.2b product ingestion.

The Excel file is the import format. Required and optional columns:

+-----------------+----------+-----------------------------------------+
| Column          | Required | Notes                                   |
+=================+==========+=========================================+
| sku             | yes      | BR-04 unique SKU at the *model* level   |
| name            | yes      | display name                            |
| model_family    | yes      | "iPhone 18 Pro", "Galaxy S26" ...       |
| category_slug   | yes      | must already exist in ``categories``    |
| brand           | yes      |                                         |
| variant_sku     | no       | STORAGE-COLOR-REGION; absent = no variant |
| price           | no       | float VND                               |
| stock_qty       | no       | int                                     |
| accessory_fits  | no       | semicolon-separated model_family list   |
| warranty_months | no       | default 12                              |
| warranty_type   | no       | ChinhHang (default) / NhapKhau          |
| status          | no       | Active (default) / Discontinued (BR-05) |
| short_desc      | no       |                                         |
| description     | no       |                                         |
+-----------------+----------+-----------------------------------------+

Rows with the same ``sku`` are *merged* into a single product record:
same ``variant_sku`` ⇒ update price/stock; new ``variant_sku`` ⇒ append
variant. This is the T1.2b "Import lại cùng file → cập nhật, không
nhân đôi (khớp theo sku)" requirement. Category validation against
``categories`` is *not* performed at parse time — only at preview/commit
time when MongoDB is reachable — so the importer stays pure and can be
unit-tested without DB.
"""

from __future__ import annotations

import io
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = {"sku", "name", "model_family", "category_slug", "brand"}
KNOWN_COLUMNS = REQUIRED_COLUMNS | {
    "variant_sku", "price", "stock_qty",
    "accessory_fits",
    "warranty_months", "warranty_type",
    "status", "short_desc", "description",
}

WARRANTY_TYPES = {"ChinhHang", "NhapKhau"}
STATUSES = {"Active", "Discontinued"}


class ExcelParseError(ValueError):
    """Raised on file-format / encoding errors that the operator must
    fix in their spreadsheet before re-uploading."""


@dataclass
class RowError:
    """A single row-level error — never raised, only collected."""
    row: int            # 1-indexed, header is row 1
    column: str
    message: str

    def to_dict(self) -> Dict[str, str]:
        return {"row": str(self.row), "column": self.column,
                "message": self.message}


@dataclass
class ProductRow:
    """One parsed product, possibly with one variant attached."""
    sku: str
    name: str
    model_family: str
    category_slug: str
    brand: str
    variant_sku: Optional[str] = None
    price: Optional[float] = None
    stock_qty: Optional[int] = None
    accessory_fits: List[str] = field(default_factory=list)
    warranty_months: Optional[int] = None
    warranty_type: Optional[str] = None
    status: str = "Active"
    short_desc: Optional[str] = None
    description: Optional[str] = None


@dataclass
class ExcelParseResult:
    """Output of :func:`parse_excel`. Schema-stable."""
    products: List[ProductRow]
    row_errors: List[RowError]
    detected_columns: List[str]
    row_count: int  # data rows excluding header

    @property
    def is_clean(self) -> bool:
        return not self.row_errors


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _read_dataframe(path_or_bytes):
    """Load an .xlsx/.csv file into a DataFrame.

    Always uses ``keep_default_na=False`` so strings like ``"NA"`` aren't
    silently dropped. ``dtype=str`` ensures leading zeros in variant_sku
    survive. ``.xlsx`` uses ``openpyxl`` (already in requirements); .csv
    uses the standard ``utf-8-sig`` decoder to handle BOMs from Excel.
    """
    import pandas as pd  # type: ignore - heavy dep, lazy-load
    is_path_str = isinstance(path_or_bytes, (str, bytes))
    has_fspath = isinstance(path_or_bytes, str) or (
        isinstance(path_or_bytes, bytes) and False  # bytes never has __fspath__
    )
    # Treat bytes-or-str path as path; everything else as raw payload.
    is_path_like = isinstance(path_or_bytes, (str, os.PathLike))
    if is_path_like and not (isinstance(path_or_bytes, bytes) and len(path_or_bytes) > 256):
        # Heuristic: short bytes are unlikely paths; long strings are paths.
        if isinstance(path_or_bytes, str) and len(path_or_bytes) < 4096:
            path_str = path_or_bytes
            lower = path_str.lower()
            if lower.endswith((".xlsx", ".xls")):
                return pd.read_excel(path_str, keep_default_na=False, dtype=str)
            if lower.endswith(".csv"):
                return pd.read_csv(path_str, keep_default_na=False, dtype=str,
                                   encoding="utf-8-sig")
            raise ExcelParseError(
                f"Unsupported file extension. Allowed: .xlsx .xls .csv "
                f"(got {lower!r})"
            )

    # Bytes payload — sniff Excel first via openpyxl, then CSV.
    if path_or_bytes[:2] == b"PK":
        return pd.read_excel(
            io.BytesIO(path_or_bytes),
            keep_default_na=False,
            dtype=str,
        )
    # Treat anything else as CSV (utf-8-sig).
    try:
        text = path_or_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = path_or_bytes.decode("latin1", errors="ignore")
    return pd.read_csv(
        io.StringIO(text),
        keep_default_na=False,
        dtype=str,
    )


def _coerce_float(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        return float(str(raw).replace(",", ""))
    except (TypeError, ValueError):
        raise ValueError(f"not a number: {raw!r}")


def _coerce_int(raw: Any) -> Optional[int]:
    if raw is None or raw == "":
        return None
    try:
        return int(float(str(raw).replace(",", "")))
    except (TypeError, ValueError):
        raise ValueError(f"not an integer: {raw!r}")


def _coerce_str(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = str(raw).strip()
    return s if s else None


def _coerce_list(raw: Any) -> List[str]:
    if raw is None or raw == "":
        return []
    return [item.strip() for item in str(raw).split(";") if item.strip()]


_SKU_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_VARIANT_SKU_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


def _validate_row(
    row_idx: int, raw: Dict[str, Any]
) -> Tuple[Optional[ProductRow], List[RowError]]:
    """Validate a single raw row → ProductRow (or None on hard failure)
    + per-column warnings."""
    errors: List[RowError] = []

    sku = _coerce_str(raw.get("sku"))
    name = _coerce_str(raw.get("name"))
    model_family = _coerce_str(raw.get("model_family"))
    category_slug = _coerce_str(raw.get("category_slug"))
    brand = _coerce_str(raw.get("brand"))

    # Required-column check — if the column header itself is missing
    # from the upload, the upstream _read_dataframe already produced a
    # KeyError caught by parse_excel(). Here we only flag missing values.
    for col, val in (
        ("sku", sku), ("name", name),
        ("model_family", model_family),
        ("category_slug", category_slug),
        ("brand", brand),
    ):
        if not val:
            errors.append(RowError(row_idx, col, "value is required"))

    if sku and not _SKU_RE.match(sku):
        errors.append(RowError(row_idx, "sku",
                               "must match ^[A-Za-z0-9_.-]{1,64}$"))

    variant_sku = _coerce_str(raw.get("variant_sku"))
    if variant_sku and not _VARIANT_SKU_RE.match(variant_sku):
        errors.append(RowError(row_idx, "variant_sku",
                               "must match ^[A-Za-z0-9_.\\-]{1,64}$"))

    price: Optional[float] = None
    stock_qty: Optional[int] = None
    try:
        price = _coerce_float(raw.get("price"))
    except ValueError as exc:
        errors.append(RowError(row_idx, "price", str(exc)))
    try:
        stock_qty = _coerce_int(raw.get("stock_qty"))
    except ValueError as exc:
        errors.append(RowError(row_idx, "stock_qty", str(exc)))

    # Variant consistency:
    # - variant_sku present ⇒ require price AND stock_qty
    # - neither present ⇒ no variant on this row (product may have
    #   variants on other rows, or may have none at all)
    # - variant_sku missing but price/stock_qty given ⇒ soft error
    #   (we'll save the row without a variant — flagged for review)
    if (variant_sku is None) and (price is not None or stock_qty is not None):
        errors.append(RowError(
            row_idx, "variant_sku",
            "price/stock_qty supplied without variant_sku — row has no variant",
        ))
    if variant_sku is not None and (price is None or stock_qty is None):
        errors.append(RowError(
            row_idx, "variant_sku",
            "variant_sku supplied without price/stock_qty",
        ))

    warranty_months: Optional[int] = None
    try:
        warranty_months = _coerce_int(raw.get("warranty_months"))
    except ValueError as exc:
        errors.append(RowError(row_idx, "warranty_months", str(exc)))

    warranty_type = _coerce_str(raw.get("warranty_type"))
    if warranty_type and warranty_type not in WARRANTY_TYPES:
        errors.append(RowError(
            row_idx, "warranty_type",
            f"must be one of {sorted(WARRANTY_TYPES)}",
        ))

    status = (_coerce_str(raw.get("status")) or "Active")
    if status not in STATUSES:
        errors.append(RowError(
            row_idx, "status",
            f"must be one of {sorted(STATUSES)}",
        ))

    # Treat *required* failures as a hard reject: skip building a
    # ProductRow for those, but still report the errors so the operator
    # sees exactly what's wrong. Soft failures (bad optional values) let
    # the row through with defaults.
    has_required_failure = any(
        e.column in REQUIRED_COLUMNS for e in errors
    )
    if has_required_failure:
        return None, errors

    return ProductRow(
        sku=sku,
        name=name,
        model_family=model_family,
        category_slug=category_slug,
        brand=brand,
        variant_sku=variant_sku,
        price=price,
        stock_qty=stock_qty,
        accessory_fits=_coerce_list(raw.get("accessory_fits")),
        warranty_months=warranty_months,
        warranty_type=warranty_type or "ChinhHang",
        status=status,
        short_desc=_coerce_str(raw.get("short_desc")),
        description=_coerce_str(raw.get("description")),
    ), errors


def parse_excel(source) -> ExcelParseResult:
    """Parse ``source`` (file path or bytes) into a :class:`ExcelParseResult`.

    ``source`` may be either a ``str``/``os.PathLike`` filename or raw
    ``bytes`` of an .xlsx/.csv file. The function never writes to the
    database — that's :mod:`commit`'s job.
    """
    try:
        df = _read_dataframe(source)
    except Exception as exc:
        # An unreadable Excel is operator-visible, not a 500.
        logger.warning("excel_importer: parse failed (%s)", exc)
        raise ExcelParseError(f"Could not parse file: {exc}") from exc

    if df is None or df.empty:
        raise ExcelParseError("File is empty (no header row)")

    detected = list(df.columns)
    missing_required = REQUIRED_COLUMNS - set(detected)
    if missing_required:
        raise ExcelParseError(
            "Missing required columns: "
            + ", ".join(sorted(missing_required))
        )

    unknown = [c for c in detected if c not in KNOWN_COLUMNS]
    # Unknown columns are *warnings*, not errors — the importer silently
    # ignores extras. Tests check this.

    products: List[ProductRow] = []
    row_errors: List[RowError] = []

    for i, (_, series) in enumerate(df.iterrows(), start=2):  # row 2 = first data row
        raw = series.to_dict()
        row, errors = _validate_row(i, raw)
        if row is not None:
            products.append(row)
        row_errors.extend(errors)

    # Detect intra-file duplicate SKUs (separate from DB-level dedup).
    sku_first_row: Dict[str, int] = {}
    for idx, p in enumerate(products, start=2):
        if p.sku in sku_first_row:
            row_errors.append(RowError(
                idx,
                "sku",
                f"duplicate sku within file (first seen at row {sku_first_row[p.sku]})",
            ))
        else:
            sku_first_row[p.sku] = idx
    _detect_duplicate_variants(products, row_errors, base_row=2)

    return ExcelParseResult(
        products=products,
        row_errors=row_errors,
        detected_columns=detected,
        row_count=len(df),
    )


def _detect_duplicate_variants(
    products: List[ProductRow], errors: List[RowError], *, base_row: int
) -> None:
    by_sku: Dict[str, Dict[str, int]] = {}
    for idx, p in enumerate(products, start=base_row):
        if not p.variant_sku:
            continue
        bucket = by_sku.setdefault(p.sku, {})
        if p.variant_sku in bucket:
            errors.append(RowError(
                idx,
                "variant_sku",
                f"duplicate variant_sku {p.variant_sku!r} for sku "
                f"{p.sku!r} — last occurrence overwrites the earlier",
            ))
        else:
            bucket[p.variant_sku] = idx
