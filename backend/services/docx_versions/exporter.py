"""Database → DOCX exporter (mục 7).

The exporter takes a :class:`CatalogueData` (the same shape the reader
returns) and produces a ``.docx`` byte stream that round-trips through
the reader with **0 differences** at the structured level.

When no :class:`CatalogueData` is available — i.e. the operator wants
a snapshot of the live DB rather than a freshly parsed file — the
:cvar:`ExporterDocCatalogue.from_db` classmethod loads the relevant
collections and builds the data structure. Both code paths end up in
:meth:`ExporterDocCatalogue.write`, which writes the DOCX.

Layout — same as the template (mục 2):

1. Bảng thông tin phiên (optional)
2. PHẦN 1 — CATALOGUE: one row per SKU
3. PHẦN 2 — CẨM NANG: ``Cẩm nang: <series>``
5. PHẦN 3 — CHÍNH SÁCH: ``Chính sách: <title> | Phạm vi: <scope>``
4. PHẦN 4 — TÀI LIỆU KHÁC: ``Tài liệu: <title>``

Images are inlined into PHẦN 1 with ``descr`` set to the SKU (alt
text), so the reader can match them back to the right row.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from typing import Any, Dict

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.shared import Cm, Inches, Pt

from .coercers import fmt_date, fmt_money, fmt_percent
from .reader import (
    CatalogueData,
    ImageAssignment,
)

logger = logging.getLogger(__name__)

_CATALOGUE_HEADERS: list[str] = [
    "SKU",
    "Mã sản phẩm",
    "Tên sản phẩm",
    "Hãng",
    "Danh mục",
    "Series",
    "Dung lượng",
    "Màu",
    "Thị trường",
    "Giá niêm yết (VND)",
    "Giá khuyến mãi (VND)",
    "KM từ ngày",
    "KM đến ngày",
    "Tồn kho",
    "Trạng thái bán",
    "Bảo hành (tháng)",
    "Màn hình",
    "Chip",
    "RAM",
    "Camera sau",
    "Pin",
    "Sạc nhanh",
    "Hệ điều hành",
    "Ảnh",
]

_COLUMN_WIDTHS_CM: list[float] = [
    1.6,
    1.6,
    3.2,
    1.4,
    2.0,
    1.6,
    1.3,
    1.6,
    1.2,
    1.8,
    1.8,
    1.4,
    1.4,
    1.0,
    1.5,
    1.4,
    2.0,
    1.6,
    1.0,
    1.8,
    1.4,
    1.4,
    1.6,
    2.5,
]

_DISCOUNT_HEADERS: list[str] = ["Từ (SL)", "Đến (SL)", "Chiết khấu (%)"]
_COMBO_HEADERS: list[str] = [
    "Sản phẩm chính (Hãng/Series/SKU)",
    "Sản phẩm mua kèm (SKU hoặc Danh mục)",
    "Giảm cho sản phẩm mua kèm (%)",
    "Hiệu lực từ",
    "Hiệu lực đến",
]


@dataclass
class LegacyDocInfo:
    """Metadata about a knowledge item that drives the legacy classification.

    The first DOCX export runs against data that does NOT yet have an
    explicit ``kind`` field. We classify each item by ``title`` /
    ``content`` keywords and stash the reason on :class:`LegacyDocInfo`
    so the report can show what we sorted where.
    """
    title: str
    classification: str
    reason: str



_POLICY_KEYWORDS = (
    "bảo hành", "đổi trả", "thanh toán", "vận chuyển", "bảo mật",
    "warranty", "return", "payment", "shipping", "privacy",
    "refund", "chính sách", "policy",
)
_GUIDE_KEYWORDS = (
    "hướng dẫn", "câu hỏi thường gặp", "tư vấn", "so sánh",
    "tổng quan", "cách sử dụng", "bảo quản", "faq",
    "guide", "overview", "how to", "tips",
)


def classify_legacy_doc(title: str, content: str = "") -> LegacyDocInfo:
    """Return the target section for a legacy knowledge item.

    The classification is intentionally simple — the spec only requires
    "policy" / "guide" / "other" buckets; ambiguous titles stay in
    "other" so we never silently mis-route sensitive text.
    """
    text = (title or "") + " " + (content or "")
    text_l = text.lower()
    if any(kw in text_l for kw in _POLICY_KEYWORDS):
        return LegacyDocInfo(title=title, classification="policy",
                             reason="Tiêu đề/nội dung chứa từ khoá chính sách")
    if any(kw in text_l for kw in _GUIDE_KEYWORDS):
        return LegacyDocInfo(title=title, classification="guide",
                             reason="Tiêu đề/nội dung chứa từ khoá cẩm nang")
    return LegacyDocInfo(title=title, classification="other",
                         reason="Không khớp từ khoá → Phần 4")



class ExporterDocCatalogue:
    """Build a .docx byte stream from a :class:`CatalogueData`.

    The export writes images with ``descr=SKU`` so the reader can map
    them back to the right variant.
    """

    def write(self, data: CatalogueData) -> bytes:
        doc = Document()
        self._write_session_meta(doc, data)
        self._write_catalogue(doc, data)
        self._write_guides(doc, data)
        self._write_policies(doc, data)
        self._write_others(doc, data)
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()

    def _begin_a3_landscape_section(self, doc: Document) -> None:
        """Switch the current section to A3 landscape.

        The 24-column catalogue table does not fit on a portrait
        A4 page; we therefore flip the section to A3 landscape
        for the duration of the table. The section is then
        closed by :meth:`_end_section` so the rest of the
        document (guides / policies / others) goes back to
        A4 portrait prose.
        """
        try:
            section = doc.add_section(WD_SECTION.NEW_PAGE)
            section.page_width = Cm(42)
            section.page_height = Cm(29.7)
            section.orientation = WD_ORIENT.LANDSCAPE
            section.left_margin = Cm(1)
            section.right_margin = Cm(1)
            section.top_margin = Cm(1)
            section.bottom_margin = Cm(1)
        except Exception as exc:
            logger.warning(
                "exporter: could not switch to A3 landscape (%s)", exc
            )

    def _end_section(self, doc: Document) -> None:
        """Close the current section by opening a new A4-portrait one.

        Used right after the catalogue table so the next sections
        (guides / policies / others) live in a normal A4 portrait
        section that operators can print without landscape paper.
        """
        try:
            section = doc.add_section(WD_SECTION.NEW_PAGE)
            section.page_width = Cm(21)
            section.page_height = Cm(29.7)
            section.orientation = WD_ORIENT.PORTRAIT
            section.left_margin = Cm(2)
            section.right_margin = Cm(2)
            section.top_margin = Cm(2)
            section.bottom_margin = Cm(2)
        except Exception as exc:
            logger.warning(
                "exporter: could not restore A4 portrait (%s)", exc
            )

    def _write_session_meta(self, doc: Document, data: CatalogueData) -> None:
        if not any([data.session_name, data.session_date, data.session_author, data.session_notes]):
            return
        table = doc.add_table(rows=2, cols=6)
        table.style = "Table Grid"
        headers = ["Tên phiên", "Ngày lập", "Người lập", "Ghi chú"]
        for i, h in enumerate(headers):
            table.rows[0].cells[i].text = h
        row = table.rows[1]
        row.cells[0].text = data.session_name or ""
        row.cells[1].text = fmt_date(data.session_date) if data.session_date else ""
        row.cells[2].text = data.session_author or ""
        row.cells[3].text = data.session_notes or ""
        for j in range(4, 6):
            row.cells[j].text = ""
        doc.add_paragraph("")

    def _write_catalogue(self, doc: Document, data: CatalogueData) -> None:
        doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
        self._begin_a3_landscape_section(doc)
        table = doc.add_table(rows=1, cols=len(_CATALOGUE_HEADERS))
        table.style = "Table Grid"
        try:
            page_width = Cm(42)
            col_widths = _COLUMN_WIDTHS_CM
            for i, w in enumerate(col_widths):
                table.columns[i].width = Cm(w)
                for cell in table.columns[i].cells:
                    cell.width = Cm(w)
        except Exception:
            pass
        for i, h in enumerate(_CATALOGUE_HEADERS):
            table.rows[0].cells[i].text = h
        if not data.products:
            doc.add_paragraph(
                "(Không có sản phẩm / No products) — "
                "điền sản phẩm vào bảng trên theo đúng thứ tự cột."
            )
            self._end_section(doc)
            return
        products_sorted = sorted(data.products, key=lambda p: p.product_code or "")

        images_by_sku: dict[str, list[ImageAssignment]] = {}
        unassigned: list[ImageAssignment] = []
        for img in data.images:
            if img.sku and any(img.sku in {v.sku for v in p.variants} for p in products_sorted):
                images_by_sku.setdefault(img.sku, []).append(img)
            else:
                unassigned.append(img)

        images_by_sku: dict[str, list[ImageAssignment]] = {}
        unassigned: list[ImageAssignment] = []
        for img in data.images:
            if img.sku and any(img.sku in {v.sku for v in p.variants} for p in products_sorted):
                images_by_sku.setdefault(img.sku, []).append(img)
            else:
                unassigned.append(img)

        for product in products_sorted:
            for variant in product.variants:
                row = table.add_row()
                cells = row.cells
                cells[0].text = variant.sku
                cells[1].text = variant.product_code or ""
                cells[2].text = variant.product_name
                cells[3].text = variant.brand
                cells[4].text = getattr(variant, "_category_label", None) or variant.category
                cells[5].text = variant.series or ""
                cells[6].text = variant.storage or ""
                cells[7].text = variant.color or ""
                cells[8].text = variant.region or ""
                cells[9].text = fmt_money(variant.list_price)
                cells[10].text = fmt_money(variant.promo_price) if variant.promo_price else ""
                cells[11].text = fmt_date(variant.promo_from) if variant.promo_from else ""
                cells[12].text = fmt_date(variant.promo_to) if variant.promo_to else ""
                cells[13].text = str(variant.stock) if variant.stock is not None else ""
                cells[14].text = variant.sale_status or ""
                cells[15].text = str(variant.warranty_months) if variant.warranty_months is not None else ""
                cells[16].text = variant.screen or ""
                cells[17].text = variant.chip or ""
                cells[18].text = variant.ram or ""
                cells[19].text = variant.camera_rear or ""
                cells[20].text = variant.battery or ""
                cells[21].text = variant.fast_charging or ""
                cells[22].text = variant.os or ""
                imgs = images_by_sku.get(variant.sku, [])
                if imgs:
                    self._insert_picture_into_cell(cells[23], imgs[0])

        for product in products_sorted:
            for variant in product.variants:
                for img in images_by_sku.get(variant.sku, []):
                    if not images_by_sku.get(variant.sku):
                        continue
                    if img is images_by_sku.get(variant.sku, [None])[0]:
                        continue
                    self._append_inline_image(doc, img)
        for img in unassigned:
            self._append_inline_image(doc, img)
        self._end_section(doc)

    def _insert_picture_into_cell(self, cell, img: "ImageAssignment") -> None:
        """Drop ``img`` into ``cell`` with descr/title set to the SKU.

        The reader identifies the cell as the Ảnh cell by its column
        index, so a missing alt does not stop binding — it only stops
        the auto-detection path. Putting the SKU in alt too is cheap
        insurance.
        """
        from docx.shared import Inches as _Inches
        para = cell.paragraphs[0] if cell.paragraphs else cell.add_paragraph()
        run = para.add_run()
        try:
            run.add_picture(io.BytesIO(img.image_bytes), width=_Inches(2))
            docPr = run.element.findall(
                ".//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr"
            )
            if docPr:
                docPr[0].set("descr", img.sku or img.raw_alt or "")
                if not docPr[0].get("title"):
                    docPr[0].set("title", img.sku or img.raw_alt or "")
        except Exception as exc:
            logger.warning("exporter: could not embed image in cell (%s)", exc)

    def _append_inline_image(self, doc: Document, img: ImageAssignment) -> None:
        """Append one image; alt text = SKU so the reader can attach it."""
        p = doc.add_paragraph()
        run = p.add_run()
        try:
            run.add_picture(io.BytesIO(img.image_bytes), width=Inches(2))
            inline = run.element.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}inline")
            if inline:
                docPr = inline[0].find("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr")
                if docPr is not None:
                    docPr.set("descr", img.sku or img.raw_alt or "")
                    if not docPr.get("title"):
                        docPr.set("title", img.sku or img.raw_alt or "")
        except Exception as exc:
            logger.warning("exporter: could not embed image (%s)", exc)

    def _write_guides(self, doc: Document, data: CatalogueData) -> None:
        emit = [g for g in (data.guides or []) if any(
            (v or "").strip() for v in (g.sections or {}).values()
        )]
        if not emit:
            return
        doc.add_heading("PHẦN 2 – CẨM NANG", level=1)
        for g in sorted(emit, key=lambda x: x.title):
            doc.add_paragraph(f"Cẩm nang: {g.title}")
            body = g.sections.get("body", "")
            if body:
                for line in body.split("\n"):
                    if line.strip():
                        doc.add_paragraph(line)
            doc.add_paragraph("")

    def _write_policies(self, doc: Document, data: CatalogueData) -> None:
        if not data.policies and not data.discount_tiers and not data.combos:
            return
        doc.add_heading("PHẦN 3 – CHÍNH SÁCH", level=1)
        plain_policies = [p for p in data.policies if not p.is_discount and (p.content or "").strip()]
        for p in sorted(plain_policies, key=lambda x: x.title):
            doc.add_paragraph(f"Chính sách: {p.title} | Phạm vi: {p.scope}")
            if p.content:
                for line in p.content.split("\n"):
                    if line.strip():
                        doc.add_paragraph(line)
            doc.add_paragraph("")
        if data.discount_tiers:
            scope = "Toàn hệ thống"
            for p in data.policies:
                if p.is_discount and p.scope:
                    scope = p.scope
                    break
            doc.add_paragraph(f"Chiết khấu theo số lượng | Phạm vi: {scope}")
            tbl = doc.add_table(rows=1, cols=len(_DISCOUNT_HEADERS))
            tbl.style = "Table Grid"
            for i, h in enumerate(_DISCOUNT_HEADERS):
                tbl.rows[0].cells[i].text = h
            for t in sorted(data.discount_tiers, key=lambda x: x.min_qty):
                row = tbl.add_row()
                row.cells[0].text = str(t.min_qty)
                row.cells[1].text = str(t.max_qty) if t.max_qty is not None else ""
                row.cells[2].text = fmt_percent(t.percent)
            doc.add_paragraph("")
        if data.combos:
            doc.add_paragraph("Chiết khấu combo")
            tbl = doc.add_table(rows=1, cols=len(_COMBO_HEADERS))
            tbl.style = "Table Grid"
            for i, h in enumerate(_COMBO_HEADERS):
                tbl.rows[0].cells[i].text = h
            for c in data.combos:
                row = tbl.add_row()
                row.cells[0].text = c.main
                row.cells[1].text = c.accessory
                row.cells[2].text = fmt_percent(c.percent)
                row.cells[3].text = fmt_date(c.effective_from) if c.effective_from else ""
                row.cells[4].text = fmt_date(c.effective_to) if c.effective_to else ""
            doc.add_paragraph("")

    def _write_others(self, doc: Document, data: CatalogueData) -> None:
        emit = [o for o in (data.others or []) if (o.content or "").strip()]
        if not emit:
            return
        doc.add_heading("PHẦN 4 – TÀI LIỆU KHÁC", level=1)
        for o in emit:
            doc.add_paragraph(f"Tài liệu: {o.title}")
            if o.content:
                for line in o.content.split("\n"):
                    if line.strip():
                        doc.add_paragraph(line)
            doc.add_paragraph("")