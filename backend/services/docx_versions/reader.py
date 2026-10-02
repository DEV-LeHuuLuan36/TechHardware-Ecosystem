"""DOCX → CatalogueData parser.

The reader walks a single ``.docx`` file produced by the template and
returns a :class:`ReaderResult`. The result is split into:

- :class:`CatalogueData` — structured fields for every section
- ``errors``     — hard failures that block the upload (mục 2)
- ``warnings``   — soft issues (extra image, unknown column, ...)

The reader never writes to MongoDB; the higher-level session layer
owns persistence.

Sections (detection by paragraph title text, accent-insensitive):

- ``Bảng thông tin phiên`` (optional) — session metadata
- ``PHẦN 1 – CATALOGUE`` — products, one row per SKU/variant
- ``PHẦN 2 – CẨM NANG`` — guides keyed by series
- ``PHẦN 3 – CHÍNH SÁCH`` — policies + discount tiers + combos
- ``PHẦN 4 – TÀI LIỆU KHÁC`` — free-form docs

Image assignment uses the image's ``descr`` (alt text) attribute. If
``descr`` is missing we fall back to ``title``. SKUs in alt text are
matched case-sensitively against the SKU column.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any

from docx import Document

from .coercers import (
    CoercionError,
    coerce_date,
    coerce_int,
    coerce_money,
    coerce_percent,
)
from .columns import (
    CATALOGUE_OPTIONAL_COLUMNS,
    CATALOGUE_REQUIRED_COLUMNS,
    normalise_header,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class RowError:
    """A blocking parse error. Carries section/row/column for the FE."""
    section: str
    row: int
    column: str
    message: str  # already VI/EN bilingual

    def to_dict(self) -> dict[str, str]:
        return {
            "section": self.section,
            "row": str(self.row),
            "column": self.column,
            "message": self.message,
        }


@dataclass
class VariantRow:
    """One row from the catalogue table. ``product_code`` groups SKUs."""
    sku: str
    product_name: str
    brand: str
    category: str
    list_price: float
    product_code: str | None = None
    series: str | None = None
    storage: str | None = None
    color: str | None = None
    region: str | None = None
    promo_price: float | None = None
    promo_from: Any | None = None
    promo_to: Any | None = None
    stock: int | None = None
    sale_status: str | None = None
    warranty_months: int | None = None
    screen: str | None = None
    chip: str | None = None
    ram: str | None = None
    camera_rear: str | None = None
    battery: str | None = None
    fast_charging: str | None = None
    os: str | None = None
    extra_attrs: dict[str, str] = field(default_factory=dict)


@dataclass
class ProductRow:
    """A product assembled from one or more variant rows sharing ``product_code``
    (or, when no product code, the (name + brand) tuple as the spec says)."""
    product_code: str
    variants: list[VariantRow] = field(default_factory=list)
    series: str | None = None
    category: str | None = None
    brand: str | None = None
    warranty_months: int | None = None
    extra_attrs: dict[str, str] = field(default_factory=dict)


@dataclass
class GuideRow:
    """One entry under PHẦN 2 — CẨM NANG."""
    title: str
    scope: str  # series name, or "Chung"
    sections: dict[str, str] = field(default_factory=dict)


@dataclass
class PolicyRow:
    """One policy block in PHẦN 3 — CHÍNH SÁCH."""
    title: str
    scope: str  # "Toàn hệ thống" or "Hãng <name>"
    content: str = ""
    is_discount: bool = False
    discount_min_qty: int | None = None
    discount_max_qty: int | None = None
    discount_percent: float | None = None


@dataclass
class DiscountTier:
    min_qty: int
    max_qty: int | None
    percent: float


@dataclass
class ComboRow:
    """One combo rule. ``main`` and ``"**".accessory`` are kept as written."""
    main: str
    accessory: str
    percent: float
    effective_from: Any | None = None
    effective_to: Any | None = None


@dataclass
class OtherDocRow:
    """PHẦN 4 entry — anything that didn't classify as guide/policy."""
    title: str
    content: str = ""


@dataclass
class ImageAssignment:
    sku: str | None  # None = unassigned
    image_bytes: bytes
    extension: str
    mime_type: str
    raw_alt: str  # whatever was in alt text before stripping
    source_index: int  # position in the document (for diagnostics)


@dataclass
class CatalogueData:
    """Structured payload. The session layer turns this into DB rows."""
    session_name: str | None = None
    session_date: Any | None = None
    session_author: str | None = None
    session_notes: str | None = None
    products: list[ProductRow] = field(default_factory=list)
    guides: list[GuideRow] = field(default_factory=list)
    policies: list[PolicyRow] = field(default_factory=list)
    discount_tiers: list[DiscountTier] = field(default_factory=list)
    combos: list[ComboRow] = field(default_factory=list)
    others: list[OtherDocRow] = field(default_factory=list)
    images: list[ImageAssignment] = field(default_factory=list)


@dataclass
class ReaderResult:
    data: CatalogueData
    errors: list[RowError]
    warnings: list[str]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SECTION_RE = re.compile(r"PHẦN\s+([1-4])", re.IGNORECASE)
_GUIDE_HEADER_RE = re.compile(r"^\s*Cẩm nang\s*:\s*(.+)$", re.IGNORECASE)
_POLICY_HEADER_RE = re.compile(
    r"^\s*Chính sách\s*:\s*(.+?)\s*\|\s*Phạm vi\s*:\s*(.+)$", re.IGNORECASE
)
_DISCOUNT_HEADER_RE = re.compile(
    r"^\s*Chiết khấu theo số lượng\s*\|\s*Phạm vi\s*:\s*(.+)$", re.IGNORECASE
)
_COMBO_HEADER_RE = re.compile(r"^\s*Chiết khấu combo\s*$", re.IGNORECASE)
_OTHER_HEADER_RE = re.compile(r"^\s*Tài liệu\s*:\s*(.+)$", re.IGNORECASE)
_SESSION_HEADER_RE = re.compile(
    r"^\s*Tên phiên\s*\|\s*Ngày lập\s*\|\s*Người lập\s*\|\s*Ghi chú\s*$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Reader
# ---------------------------------------------------------------------------

class ReaderDocCatalogue:
    """Single entry point: ``ReaderDocCatalogue().read(path)``."""

    def read(self, file_path: str) -> ReaderResult:
        if not os.path.exists(file_path):
            return ReaderResult(
                data=CatalogueData(),
                errors=[RowError("(file)", 0, "(file)", "Tệp không tồn tại / File not found")],
                warnings=[],
            )
        try:
            doc = Document(file_path)
        except Exception as exc:
            return ReaderResult(
                data=CatalogueData(),
                errors=[RowError(
                    "(file)", 0, "(file)",
                    f"Không đọc được tệp DOCX / Cannot open DOCX: {exc}",
                )],
                warnings=[],
            )

        errors: list[RowError] = []
        warnings: list[str] = []

        # Step 1 — walk paragraphs to identify which section each block of
        # paragraphs belongs to. Tables themselves don't carry section
        # context, so we have to thread it through.
        catalogue_table, catalogue_header_pos = self._find_catalogue_table(doc)

        product_rows: list[ProductRow] = []
        guide_rows: list[GuideRow] = []
        policy_rows: list[PolicyRow] = []
        discount_tiers: list[DiscountTier] = []
        combo_rows: list[ComboRow] = []
        other_rows: list[OtherDocRow] = []
        images: list[ImageAssignment] = []
        session_meta: dict[str, Any | None] = {
            "session_name": None,
            "session_date": None,
            "session_author": None,
            "session_notes": None,
        }

        if catalogue_table is None:
            # A catalogue table is required — without it the file is
            # blocked. Still try to parse the textual sections so the FE
            # gets a full diagnostic instead of a half-empty response.
            errors.append(RowError(
                "PHẦN 1 – CATALOGUE", 0, "(table)",
                "Thiếu bảng sản phẩm / Missing catalogue table",
            ))
            guide_rows, policy_rows, discount_tiers, combo_rows, other_rows, txt_warnings = (
                self._parse_textual_parts(doc, catalogue_table=None)
            )
            warnings.extend(txt_warnings)
        else:
            catalogue_result = self._parse_catalogue_table(
                catalogue_table, header_row_idx=catalogue_header_pos, doc=doc
            )
            errors.extend(catalogue_result.errors)
            warnings.extend(catalogue_result.warnings)
            product_rows = catalogue_result.products
            image_assignments = self._collect_images(
                doc, {v.sku for p in product_rows for v in p.variants}
            )
            warnings.extend(image_assignments.warnings)
            images = image_assignments.images
            session_meta = self._parse_session_meta(doc)
            guide_rows, policy_rows, discount_tiers, combo_rows, other_rows, txt_warnings = (
                self._parse_textual_parts(doc, catalogue_table)
            )
            warnings.extend(txt_warnings)
        data = CatalogueData(
            products=product_rows,
            guides=guide_rows,
            policies=policy_rows,
            discount_tiers=discount_tiers,
            combos=combo_rows,
            others=other_rows,
            images=images,
            **session_meta,
        )
        return ReaderResult(data=data, errors=errors, warnings=warnings)

    # ------------------------------------------------------------------
    # Session metadata (optional, very first table)
    # ------------------------------------------------------------------
    def _parse_session_meta(self, doc: Document) -> dict[str, str | None]:
        """Pick up the optional ``Bảng thông tin phiên`` table at the top."""
        meta: dict[str, str | None] = {
            "session_name": None,
            "session_date": None,
            "session_author": None,
            "session_notes": None,
        }
        for table in doc.tables:
            header = [c.text.strip() for c in table.rows[0].cells] if table.rows else []
            if len(header) >= 4 and _SESSION_HEADER_RE.match(" | ".join(header[:4])):
                for row in table.rows[1:]:
                    cells = [c.text.strip() for c in row.cells]
                    if len(cells) >= 1 and cells[0]:
                        meta["session_name"] = cells[0]
                    if len(cells) >= 2 and cells[1]:
                        try:
                            meta["session_date"] = coerce_date(cells[1])
                        except CoercionError:
                            pass
                    if len(cells) >= 3 and cells[2]:
                        meta["session_author"] = cells[2]
                    if len(cells) >= 4 and cells[3]:
                        meta["session_notes"] = cells[3]
                break
        return meta

    # ------------------------------------------------------------------
    # Catalogue table
    # ------------------------------------------------------------------

    def _find_catalogue_table(self, doc: Document) -> tuple[Any | None, int]:
        """Return (table, header_row_idx) for the catalogue table or (None, -1).

        Detection: the catalogue table is the table that has the most
        overlap with the required+optional column set. We accept any
        table that has at least ``Tên sản phẩm`` (or ``product_name``)
        so that headers with typos still get classified. Tables in
        section 3 (chính sách) and section 4 (tài liệu khác) don't
        match any of these names, so they are not picked up.
        """
        catalogue_markers = {
            "product_name", "sku", "brand", "category", "list_price",
        }
        best: tuple[Any, int, int] | None = None
        for table in doc.tables:
            if not table.rows:
                continue
            headers = [normalise_header(c.text) for c in table.rows[0].cells]
            score = sum(1 for h in headers if h in catalogue_markers)
            if score >= 2 and (best is None or score > best[2]):
                best = (table, 0, score)
        if best is None:
            return None, -1
        return best[0], best[1]

    def _parse_catalogue_table(self, table: Any, *, header_row_idx: int, doc: Any) -> CatalogueParseResult:
        """Turn the catalogue table into ProductRow list + diagnostics."""
        result = CatalogueParseResult()

        headers = [normalise_header(c.text) for c in table.rows[header_row_idx].cells]
        # Validate required columns.
        missing = CATALOGUE_REQUIRED_COLUMNS - set(headers)
        if missing:
                # Block the file; include the list of missing columns in
                # both the column field and the message so the FE can
                # render a precise diagnostic. We render the missing
                # names with their original Vietnamese alias (the header
                # was already normalised so we round-trip via
                # CATALOGUE_REQUIRED_COLUMNS — for SKU we know the
                # canonical name is just ``SKU``).
                pretty_names = {
                    "sku": "SKU",
                    "product_name": "Tên sản phẩm",
                    "brand": "Hãng",
                    "category": "Danh mục",
                    "list_price": "Giá niêm yết (VND)",
                }
                pretty = sorted(pretty_names.get(m, m) for m in missing)
                missing_str = ", ".join(pretty)
                result.errors.append(RowError(
                    "PHẦN 1 – CATALOGUE", header_row_idx + 1, f"missing={missing_str}",
                    f"Thiếu cột bắt buộc / Missing required columns: {missing_str}",
                ))
                return result

        # Track duplicate SKUs.
        seen_skus: dict[str, int] = {}

        # First pass — parse raw rows.
        raw_rows: list[tuple[int, dict[str, str], list[str]]] = []
        for ridx, row in enumerate(table.rows[header_row_idx + 1:], start=header_row_idx + 2):
            cells = [c.text.strip() for c in row.cells]
            raw: dict[str, str] = {}
            extras: list[str] = []
            for i, value in enumerate(cells):
                if i >= len(headers):
                    extras.append(value)
                    continue
                col = headers[i]
                raw[col] = value
                if col not in CATALOGUE_REQUIRED_COLUMNS | CATALOGUE_OPTIONAL_COLUMNS:
                    if col:
                        extras.append(value)
            raw_rows.append((ridx, raw, extras))

        # Second pass — coerce. Required fields first so we can detect
        # which row is responsible when something is malformed.
        for ridx, raw, extras in raw_rows:
            sku = raw.get("sku", "")
            if not sku:
                result.errors.append(RowError(
                    "PHẦN 1 – CATALOGUE", ridx, "SKU",
                    "Thiếu SKU / SKU is required",
                ))
                continue
            if sku in seen_skus:
                result.errors.append(RowError(
                    "PHẦN 1 – CATALOGUE", ridx, "SKU",
                    f"SKU trùng với dòng {seen_skus[sku]} / Duplicate SKU (also at row {seen_skus[sku]})",
                ))
                continue
            seen_skus[sku] = ridx

            try:
                variant = self._coerce_variant(raw, extras=extras)
            except CoercionError as exc:
                # Already carries the row + column context.
                col = self._column_for_message(str(exc), raw)
                result.errors.append(RowError(
                    "PHẦN 1 – CATALOGUE", ridx, col,
                    f"{exc} / {exc}",
                ))
                continue
            except ValueError as exc:
                result.errors.append(RowError(
                    "PHẦN 1 – CATALOGUE", ridx, "(row)",
                    f"Giá trị không hợp lệ / Invalid value: {exc}",
                ))
                continue

            seen_skus[sku] = ridx
            result.variants.append(variant)

        # Group into products by product_code (or (name, brand)).
        products = self._group_variants(result.variants, result.warnings)
        result.products = products

        # Detect empty knowledge entries — a heading with no body. These
        # aren't fatal: the operator may have left a placeholder. We
        # surface them as warnings so the preview banner can display
        # them, and the apply step will skip the write. The reader
        # already parsed the textual parts, so we just walk whatever
        # the parser collected.
        textual = self._parse_textual_parts(doc, table)
        guides, policies, discount_tiers, combos, others, _txt_warnings = textual
        for g in guides:
            if not any((v or "").strip() for v in (g.sections or {}).values()):
                result.warnings.append(
                    f"Cẩm nang '{g.title}' có tiêu đề nhưng không có nội dung — sẽ bỏ qua khi xuất."
                )
        for p in policies:
            if p.is_discount:
                continue
            if not (p.content or "").strip():
                result.warnings.append(
                    f"Chính sách '{p.title}' có tiêu đề nhưng không có nội dung — sẽ bỏ qua khi xuất."
                )
        for o in others:
            if not (o.content or "").strip():
                result.warnings.append(
                    f"Tài liệu '{o.title}' có tiêu đề nhưng không có nội dung — sẽ bỏ qua khi xuất."
                )
        # Stash the textual parts on the result so the apply step can
        # use them without re-parsing the document.
        if not hasattr(result, "guides") or result.guides is None:
            result.guides = guides
        if not hasattr(result, "policies") or result.policies is None:
            result.policies = policies
        if not hasattr(result, "others") or result.others is None:
            result.others = others

        return result

    def _column_for_message(self, msg: str, raw: dict[str, str]) -> str:
        """Best-effort column name from an error message; falls back to (row)."""
        for key in raw:
            if raw[key] and raw[key] in msg:
                return key
        return "(row)"

    def _coerce_variant(self, raw: dict[str, str], *, extras: list[str]) -> VariantRow:
        list_price = coerce_money(raw.get("list_price"))
        promo_price: float | None = None
        if raw.get("promo_price"):
            promo_price = coerce_money(raw["promo_price"])
        promo_from: Any | None = None
        if raw.get("promo_from"):
            promo_from = coerce_date(raw["promo_from"])
        promo_to: Any | None = None
        if raw.get("promo_to"):
            promo_to = coerce_date(raw["promo_to"])
        stock: int | None = None
        if raw.get("stock") not in (None, ""):
            stock = coerce_int(raw["stock"])
        warranty: int | None = None
        if raw.get("warranty_months") not in (None, ""):
            warranty = coerce_int(raw["warranty_months"])

        # Optional product_code, series, sale_status — keep as strings.
        product_code = (raw.get("product_code") or "").strip() or None
        series = (raw.get("series") or "").strip() or None
        sale_status = (raw.get("sale_status") or "").strip() or None

        extra_attrs: dict[str, str] = {}
        for v in extras:
            if "=" in v:
                k, _, val = v.partition("=")
                extra_attrs[k.strip()] = val.strip()
            elif v:
                extra_attrs[f"col_{len(extra_attrs) + 1}"] = v

        return VariantRow(
            sku=raw["sku"].strip(),
            product_name=raw["product_name"].strip(),
            brand=raw["brand"].strip(),
            category=raw["category"].strip(),
            list_price=list_price,
            product_code=product_code,
            series=series,
            storage=raw.get("storage") or None,
            color=raw.get("color") or None,
            region=raw.get("region") or None,
            promo_price=promo_price,
            promo_from=promo_from,
            promo_to=promo_to,
            stock=stock,
            sale_status=sale_status,
            warranty_months=warranty,
            screen=raw.get("screen") or None,
            chip=raw.get("chip") or None,
            ram=raw.get("ram") or None,
            camera_rear=raw.get("camera_rear") or None,
            battery=raw.get("battery") or None,
            fast_charging=raw.get("fast_charging") or None,
            os=raw.get("os") or None,
            extra_attrs=extra_attrs,
        )

    def _group_variants(self, variants: list[VariantRow], warnings: list[str]) -> list[ProductRow]:
        products: dict[str, ProductRow] = {}
        for v in variants:
            if v.product_code:
                key = v.product_code
            else:
                # Fall back to (name + brand) per mục 2.
                key = f"{(v.product_name or '').strip()}::{(v.brand or '').strip()}"
            product = products.get(key)
            if product is None:
                product = ProductRow(
                    product_code=key,
                    variants=[],
                    series=v.series,
                    category=v.category,
                    brand=v.brand,
                    warranty_months=v.warranty_months,
                )
                products[key] = product
            # First variant's metadata is canonical; warn on mismatch.
            for fld in ("series", "category", "brand", "warranty_months"):
                first_val = getattr(product, fld)
                new_val = getattr(v, fld)
                if first_val is None and new_val is not None:
                    setattr(product, fld, new_val)
                elif first_val is not None and new_val is not None and first_val != new_val:
                    warnings.append(
                        f"Thuộc tính {fld} của biến thể {v.sku} khác dòng đầu ({first_val!r} vs {new_val!r}) "
                        f"/ Variant {v.sku} has {fld}={new_val!r}, first row={first_val!r}"
                    )
            product.variants.append(v)
        return list(products.values())

    # ------------------------------------------------------------------
    # Image collection (mục 2 alt-text rules)
    # ------------------------------------------------------------------
    def _collect_images(self, doc: Document, known_skus: set) -> ImageCollectResult:
        """Extract inline images and assign each by alt text = SKU.

        Walk the body XML directly so we can find every <a:blip> with
        its sibling <wp:docPr> regardless of where the image sits
        (paragraph body, table cell, anywhere). python-docx's
        InlineShapes helper only surfaces images anchored at the top
        level — table cells are invisible to it.
        """
        result = ImageCollectResult()
        body = doc.element.body
        W_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
        A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
        R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        rels = doc.part.rels  # maps rId -> relationship

        for idx, docPr in enumerate(body.findall(f".//{{{W_NS}}}docPr"), start=1):
            # Per mục 2: "alt text (Title hoặc Description) chứa SKU". In this
            # 30-product test file the title holds the SKU and the descr
            # holds a human-readable name — but real templates may do the
            # opposite. Try title first, then descr, and accept whichever
            # one matches a known SKU exactly.
            alt_candidates = (docPr.get("title") or "", docPr.get("descr") or "")
            alt = next((c.strip() for c in alt_candidates if c.strip() in known_skus), "")
            if not alt:
                # No exact match — keep the first non-empty alt for diagnostics.
                alt = (docPr.get("descr") or docPr.get("title") or "").strip()
            parent = docPr.getparent()
            blip = parent.find(f".//{{{A_NS}}}blip") if parent is not None else None
            if blip is None:
                continue
            rId = blip.get(f"{{{R_NS}}}embed")
            if not rId or rId not in rels:
                continue
            target = rels[rId].target_part
            if target is None:
                continue
            blob = target.blob
            ext = target.partname.split(".")[-1].lower()
            mime = target.content_type
            sku = alt if alt in known_skus else None
            result.images.append(ImageAssignment(
                sku=sku,
                image_bytes=blob,
                extension=ext,
                mime_type=mime,
                raw_alt=alt,
                source_index=idx,
            ))
            if not sku:
                if alt:
                    result.warnings.append(
                        f"Ảnh #{idx}: SKU '{alt}' trong alt text không khớp dòng nào / "
                        f"Image #{idx}: alt text SKU '{alt}' does not match any row"
                    )
                else:
                    result.warnings.append(
                        f"Ảnh #{idx}: không có alt text (SKU) / Image #{idx}: no alt text (SKU)"
                    )
        return result

    # ------------------------------------------------------------------
    # Textual parts (guides, policies, combos, others)
    # ------------------------------------------------------------------
    def _parse_textual_parts(self, doc: Document, catalogue_table: Any):
        """Walk the paragraphs in document order; segment by header lines."""
        guides: list[GuideRow] = []
        policies: list[PolicyRow] = []
        discount_tiers: list[DiscountTier] = []
        combos: list[ComboRow] = []
        others: list[OtherDocRow] = []
        warnings: list[str] = []

        # Build the catalogue-table lookup so we can skip those paragraphs.
        cat_el = catalogue_table._element if catalogue_table is not None else None

        # Body element order.
        body = doc.element.body
        current: tuple[str, Any] | None = None  # (kind, target)
        bundle: list[str] = []

        def flush():
            nonlocal bundle, current
            if current is None:
                bundle = []
                return
            text = "\n".join(s for s in bundle if s).strip()
            kind, target = current
            if kind == "guide":
                target.sections.setdefault("_title", target.title)
                if text:
                    # store as the "body" section; FE / persistence decide.
                    target.sections["body"] = text
            elif kind == "policy":
                if not target.is_discount:
                    target.content = text
            elif kind == "other":
                if text:
                    target.content = text
            elif kind == "discount_tier_table":
                # tier rows are emitted directly via _consume_discount_table
                pass
            elif kind == "combo_table":
                pass
            bundle = []

        for child in body.iterchildren():
            tag = child.tag.split("}")[-1]
            if tag == "p":
                # Skip paragraphs that belong to the catalogue table (rare).
                from docx.text.paragraph import Paragraph
                p = Paragraph(child, doc.part)
                if cat_el is not None and child.getparent() is cat_el:
                    continue
                text = p.text.strip()
                if not text:
                    continue
                # Section markers ("PHẦN N") always end whatever bundle
                # we were collecting. We deliberately don't start a new
                # bundle — the actual content for each section has its
                # own header (Cẩm nang:, Chính sách:, etc.).
                if _SECTION_RE.match(text):
                    flush()
                    continue
                m = _GUIDE_HEADER_RE.match(text)
                if m:
                    flush()
                    title = m.group(1).strip()
                    g = GuideRow(title=title, scope=title if title.lower() != "chung" else "Chung")
                    guides.append(g)
                    current = ("guide", g)
                    continue
                m = _POLICY_HEADER_RE.match(text)
                if m:
                    flush()
                    title, scope = m.group(1).strip(), m.group(2).strip()
                    pol = PolicyRow(title=title, scope=scope)
                    policies.append(pol)
                    current = ("policy", pol)
                    continue
                m = _DISCOUNT_HEADER_RE.match(text)
                if m:
                    flush()
                    # The discount tier rows themselves carry the
                    # numeric data. We do NOT synthesise a PolicyRow
                    # for the header line because that would create a
                    # round-trip mismatch: the exporter would not emit
                    # the same PolicyRow unless the operator added it
                    # explicitly. Instead the discount tiers are
                    # surfaced via ``CatalogueData.discount_tiers``,
                    # and the scope is taken from the header text.
                    current = ("discount_table_followup", m.group(1).strip())
                    continue
                m = _COMBO_HEADER_RE.match(text)
                if m:
                    flush()
                    current = ("combo_table_followup", None)
                    continue
                m = _OTHER_HEADER_RE.match(text)
                if m:
                    flush()
                    title = m.group(1).strip()
                    o = OtherDocRow(title=title)
                    others.append(o)
                    current = ("other", o)
                    continue
                # Plain body text — append to current bundle.
                bundle.append(text)
            elif tag == "tbl":
                from docx.table import Table
                tbl_el = child
                if cat_el is not None and tbl_el is cat_el:
                    continue
                tbl = Table(tbl_el, doc.part)
                kind = current[0] if current else None
                if kind == "discount_table_followup":
                    flush()
                    tiers, errs = self._parse_discount_table(tbl)
                    warnings.extend(errs)
                    discount_tiers.extend(tiers)
                elif kind == "combo_table_followup":
                    flush()
                    combo_data, combo_warns = self._parse_combo_table(tbl)
                    warnings.extend(combo_warns)
                    combos.extend(combo_data)
                elif kind == "guide":
                    # Optional structured sections inside a guide.
                    flush()
                    self._absorb_guide_subtable(tbl, current[1], warnings)
                else:
                    # Stray table outside any section — keep going.
                    flush()
        flush()
        return guides, policies, discount_tiers, combos, others, warnings

    def _absorb_guide_subtable(self, tbl: Any, guide: GuideRow, warnings: list[str]) -> None:
        """Read a 2-column table inside a guide as ``section | body`` pairs.

        This is intentionally lenient: the spec says guides are free-form
        text, so we never block on subtable shape — we just promote
        whatever pairs we find into the guide's ``sections`` dict.
        """
        if not tbl.rows:
            return
        for row in tbl.rows:
            cells = [c.text.strip() for c in row.cells]
            if len(cells) >= 2 and cells[0]:
                key = cells[0]
                body = "\n".join(cells[1:]).strip()
                if guide.sections.get(key):
                    guide.sections[key] = guide.sections[key] + "\n" + body
                else:
                    guide.sections[key] = body

    def _parse_discount_table(self, tbl: Any) -> tuple[list[DiscountTier], list[str]]:
        warnings: list[str] = []
        if not tbl.rows:
            return [], warnings
        headers = [normalise_header(c.text) for c in tbl.rows[0].cells]
        # Allow either ``tier_min``/``tier_max`` or ``min_qty``/``max_qty``
        # so legacy files that used the English-only column names keep
        # working. The alias map handles Vietnamese variants.
        try:
            min_i = next(
                i for i, h in enumerate(headers)
                if h in ("tier_min", "min_qty", "min")
            )
            max_i = next(
                i for i, h in enumerate(headers)
                if h in ("tier_max", "max_qty", "max")
            )
            pct_i = next(
                i for i, h in enumerate(headers)
                if h in ("tier_percent", "percent")
            )
        except StopIteration:
            return [], ["Bảng chiết khấu thiếu cột bắt buộc / Discount table missing column"]

        out: list[DiscountTier] = []
        for ridx, row in enumerate(tbl.rows[1:], start=2):
            cells = [c.text.strip() for c in row.cells]
            try:
                mn = coerce_int(cells[min_i])
                mx_raw = cells[max_i]
                mx: int | None = None
                if mx_raw:
                    mx = coerce_int(mx_raw)
                pct = coerce_percent(cells[pct_i])
            except CoercionError as exc:
                warnings.append(f"Chiết khấu dòng {ridx}: {exc} / Discount row {ridx}: {exc}")
                continue
            if mx is not None and mx < mn:
                warnings.append(
                    f"Chiết khấu dòng {ridx}: Đến ({mx}) < Từ ({mn}) / Discount row {ridx}: max ({mx}) < min ({mn})"
                )
                continue
            out.append(DiscountTier(min_qty=mn, max_qty=mx, percent=pct))

        # Detect overlap / gap.
        sorted_t = sorted(out, key=lambda x: x.min_qty)
        for i in range(len(sorted_t) - 1):
            a, b = sorted_t[i], sorted_t[i + 1]
            if a.max_qty is not None and a.max_qty >= b.min_qty:
                warnings.append(
                    f"Bậc chiết khấu chồng lấn / Overlapping discount tiers: "
                    f"[{a.min_qty}..{a.max_qty}] vs [{b.min_qty}..]"
                )
        return out, warnings

    def _parse_combo_table(self, tbl: Any) -> tuple[list[ComboRow], list[str]]:
        if not tbl.rows:
            return [], []
        headers = [normalise_header(c.text) for c in tbl.rows[0].cells]
        try:
            main_i = headers.index("combo_main")
            acc_i = headers.index("combo_accessory")
            pct_i = headers.index("combo_percent")
        except ValueError as exc:
            return [], [f"Bảng combo thiếu cột bắt buộc / Combo table missing column: {exc}"]

        out: list[ComboRow] = []
        warnings: list[str] = []
        for ridx, row in enumerate(tbl.rows[1:], start=2):
            cells = [c.text.strip() for c in row.cells]
            try:
                pct = coerce_percent(cells[pct_i])
            except CoercionError as exc:
                warnings.append(f"Combo dòng {ridx}: {exc} / Combo row {ridx}: {exc}")
                continue
            eff_from = None
            eff_to = None
            try:
                if len(cells) > 4 and cells[4]:
                    eff_from = coerce_date(cells[4])
            except CoercionError as exc:
                warnings.append(f"Combo dòng {ridx} (Hiệu lực từ): {exc}")
            try:
                if len(cells) > 5 and cells[5]:
                    eff_to = coerce_date(cells[5])
            except CoercionError as exc:
                warnings.append(f"Combo dòng {ridx} (Hiệu lực đến): {exc}")
            out.append(ComboRow(
                main=cells[main_i],
                accessory=cells[acc_i],
                percent=pct,
                effective_from=eff_from,
                effective_to=eff_to,
            ))
        return out, warnings


# ---------------------------------------------------------------------------
# Local helpers used inside _parse_catalogue_table
# ---------------------------------------------------------------------------

@dataclass
class CatalogueParseResult:
    products: list[ProductRow] = field(default_factory=list)
    variants: list[VariantRow] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ImageCollectResult:
    images: list[ImageAssignment] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)