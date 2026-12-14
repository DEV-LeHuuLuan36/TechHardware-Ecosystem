"""Generate the three operator-facing DOCX files for mục 2.

Outputs (all under ``TEST_DATA_DIR``, outside the repo by default):

  ``mau_trong.docx``                  - empty template per mục 7
  ``phien_hien_tai_dev.docx``         - export from dev DB (read-only)
  ``phien_moi_them_30_dien_thoai.docx`` - dev + 30 TEST-* phones
                                       (one new guide, one new combo)

This is a one-shot operator script. It does NOT touch the repo or
the dev DB.
"""

from __future__ import annotations

import asyncio
import io
import os
import sys

# Standalone runner: allow importing the docx_versions module from
# the backend root regardless of CWD.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))            # project root
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "backend"))  # backend root

# The dev DB lives at mongodb://127.0.0.1:27017 / tech_hardware_db.
# Don't override env — we want this script to talk to the LIVE DB.
from services.docx_versions.exporter import (
    ExporterDocCatalogue,
)
from services.docx_versions.from_db import CatalogueFromDB
from services.docx_versions.reader import (
    CatalogueData,
    ComboRow,
    GuideRow,
)

TEST_DATA_DIR = os.environ.get(
    "TEST_DATA_DIR",
    os.path.join(os.path.dirname(_HERE), "test-data"),
)
PHONES_30_DOCX = os.path.join(TEST_DATA_DIR, "Danh_muc_dien_thoai_30_san_pham.docx")
IMAGES_DIR = os.path.join(TEST_DATA_DIR, "Anh_san_pham_TEST_50")


# ---------------------------------------------------------------------------
# Empty template (mục 7 — "File mẫu trống")
# ---------------------------------------------------------------------------

def build_empty_template() -> bytes:
    """Return a DOCX containing the 4 sections, column headers and
    one example row per table. The ``ExporterDocCatalogue`` would
    produce a near-identical file from empty data, but we hand-build
    it so the example rows and the introductory paragraph survive
    when the template is downloaded.
    """
    from docx import Document

    doc = Document()

    # Introductory note (mục 7: "đoạn hướng dẫn ngắn ở đầu file").
    p = doc.add_paragraph()
    run = p.add_run(
        "File mẫu trống — Phiên nạp dữ liệu tài liệu (DOCX). "
        "Giữ nguyên tiêu đề cột và định dạng bảng. "
        "Sao chép thêm dòng cho sản phẩm mới; xoá dòng ví dụ trước khi tải lên."
    )
    run.italic = True

    # Section 1 — CATALOGUE (with required + optional columns)
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    headers = [
        "SKU", "Mã sản phẩm", "Tên sản phẩm", "Hãng", "Danh mục",
        "Series", "Dung lượng", "Màu", "Thị trường",
        "Giá niêm yết (VND)", "Giá khuyến mãi (VND)",
        "KM từ ngày", "KM đến ngày", "Tồn kho",
        "Trạng thái bán", "Bảo hành (tháng)",
        "Màn hình", "Chip", "RAM", "Camera sau", "Pin", "Sạc nhanh", "Hệ điều hành",
    ]
    table = doc.add_table(rows=2, cols=len(headers))
    table.style = "Table Grid"
    for i, h in enumerate(headers):
        table.rows[0].cells[i].text = h
    example = [
        "SKU-VD-001", "PROD-VD-001", "Tên sản phẩm ví dụ", "Hãng VD", "phone",
        "Series VD", "128GB", "Đen", "VN", "15.000.000", "",
        "", "", "100", "Đang bán", "12",
        "6.1 inch", "Chip XYZ", "8GB", "48MP", "4000mAh", "20W", "Android",
    ]
    for i, val in enumerate(example):
        table.rows[1].cells[i].text = val
    doc.add_paragraph("")

    # Section 2 — CẨM NANG
    doc.add_heading("PHẦN 2 – CẨM NANG", level=1)
    doc.add_paragraph("Cẩm nang: Series ví dụ")
    doc.add_paragraph("Tổng quan: Mô tả ngắn về sản phẩm.")
    doc.add_paragraph("")

    # Section 3 — CHÍNH SÁCH (plain policy, discount tiers, combo)
    doc.add_heading("PHẦN 3 – CHÍNH SÁCH", level=1)
    doc.add_paragraph("Chính sách: Bảo hành | Phạm vi: Toàn hệ thống")
    doc.add_paragraph("Bảo hành 12 tháng cho điện thoại chính hãng.")
    doc.add_paragraph("")
    doc.add_paragraph("Chiết khấu theo số lượng | Phạm vi: Toàn hệ thống")
    disc = doc.add_table(rows=5, cols=3)
    disc.style = "Table Grid"
    for i, h in enumerate(["Từ (SL)", "Đến (SL)", "Chiết khấu (%)"]):
        disc.rows[0].cells[i].text = h
    examples = [("1", "9", "0"), ("10", "19", "5"), ("20", "49", "9"), ("50", "", "13")]
    for i, row in enumerate(examples, start=1):
        for j, val in enumerate(row):
            disc.rows[i].cells[j].text = val
    doc.add_paragraph("")
    doc.add_paragraph("Chiết khấu combo")
    combo = doc.add_table(rows=2, cols=5)
    combo.style = "Table Grid"
    for i, h in enumerate([
        "Sản phẩm chính (Hãng/Series/SKU)",
        "Sản phẩm mua kèm (SKU hoặc Danh mục)",
        "Giảm cho sản phẩm mua kèm (%)",
        "Hiệu lực từ",
        "Hiệu lực đến",
    ]):
        combo.rows[0].cells[i].text = h
    combo_row = [
        ("Apple", "earphone", "10", "", ""),
    ]
    for i, row in enumerate(combo_row, start=1):
        for j, val in enumerate(row):
            combo.rows[i].cells[j].text = val
    doc.add_paragraph("")

    # Section 4 — TÀI LIỆU KHÁC
    doc.add_heading("PHẦN 4 – TÀI LIỆU KHÁC", level=1)
    doc.add_paragraph("Tài liệu: Tài liệu ví dụ")
    doc.add_paragraph("Nội dung tài liệu không xếp được vào cẩm nang / chính sách.")
    doc.add_paragraph("")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Export current dev DB → DOCX
# ---------------------------------------------------------------------------

async def export_current_dev() -> bytes:
    """Connect to MongoDB, build the snapshot, return DOCX bytes."""
    from core.database import close_mongo_connection, connect_to_mongo
    await connect_to_mongo()
    try:
        snap = CatalogueFromDB()
        data = await snap.load()
    finally:
        await close_mongo_connection()
    return ExporterDocCatalogue().write(data)


# ---------------------------------------------------------------------------
# Build "phien_moi" by loading the dev snapshot, then layering the 30
# TEST-* phones on top (plus the sample guide + combo).
# ---------------------------------------------------------------------------

def _read_30_phones() -> CatalogueData:
    """Read the 30-product template (it's already in catalogue-table form)."""
    from services.docx_versions.reader import ReaderDocCatalogue
    r = ReaderDocCatalogue().read(PHONES_30_DOCX)
    if r.errors:
        # Don't crash on warnings, only on blocking errors.
        raise SystemExit(f"Lỗi đọc 30 sản phẩm: {r.errors[:3]}")
    return r.data


def _infer_series(name: str) -> str:
    """Pull a sensible series from the product name.

    Rules (applied in order, case-insensitive):
    1. Leading "iPhone <digits/word>" → "iPhone <digits/word>" (e.g. iPhone 16 Pro).
    2. Leading "Galaxy <word>" → "Galaxy <word>".
    3. Leading "Xiaomi <word>" → "Xiaomi <word>".
    4. Else first two tokens.
    """

    tokens = name.strip().split()
    if not tokens:
        return "Chung"
    head = tokens[0].lower()
    if head == "iphone" and len(tokens) >= 2:
        series_tokens = ["iPhone", tokens[1]]
        # Optional "Pro" / "Pro Max" / "Plus" / "Air" suffix that should stay in the Series bucket.
        if len(tokens) >= 3 and tokens[2].lower() in ("pro", "plus", "air"):
            series_tokens.append(tokens[2])
            if len(tokens) >= 4 and tokens[3].lower() == "max":
                series_tokens.append(tokens[3])
        return " ".join(series_tokens)
    if head == "galaxy" and len(tokens) >= 2:
        return "Galaxy " + tokens[1]
    if head == "xiaomi" and len(tokens) >= 2:
        return "Xiaomi " + tokens[1]
    if head == "oppo" and len(tokens) >= 2:
        return "OPPO " + tokens[1]
    return " ".join(tokens[:2])


def _reassign_series(catalogue: CatalogueData) -> CatalogueData:
    """Infer and stamp the series for every phone variant.

    The 30-products template doesn't have a Series column, so we
    derive it from the product name. Accessories and tablets keep an
    empty series to avoid polluting the guide scope.
    """
    for product in catalogue.products:
        for v in product.variants:
            if not v.series:
                if (v.category or "").lower() == "điện thoại":
                    v.series = _infer_series(v.product_name)
                    product.series = v.series
                else:
                    v.series = None
        # If the product got a series from one variant, copy it to others.
        if product.series:
            for v in product.variants:
                if not v.series:
                    v.series = product.series
    return catalogue


def _add_sample_guide_and_combo(catalogue: CatalogueData) -> CatalogueData:
    """One new guide for an unseen series + one combo rule.

    The combo follows mục 2: "mua kèm tai nghe với điện thoại Apple,
    tai nghe giảm 10%". The guide targets one new series from the 30
    test phones that isn't already covered in dev.
    """
    # Find an Apple-only series the new file introduces — the 30 test
    # phones include several "iPhone 16*" entries which aren't in the
    # dev seed (dev has iPhone 17/18). iPhone 16 is a safe pick.
    target_series = None
    for product in catalogue.products:
        for v in product.variants:
            if v.series and v.series.lower().startswith("iphone 16") and v.brand == "Apple":
                target_series = v.series
                break
        if target_series:
            break
    if target_series is None:
        target_series = "iPhone 16"
    catalogue.guides.append(GuideRow(
        title=target_series,
        scope=target_series,
        sections={
            "body": (
                f"Cẩm nang mẫu cho {target_series}.\n"
                "Tổng quan: Sản phẩm mới trong phiên này.\n"
                "Hướng dẫn sử dụng: Tham khảo tài liệu Apple chính thức."
            ),
        },
    ))
    catalogue.combos.append(ComboRow(
        main="Apple",
        accessory="earphone",
        percent=10.0,
        effective_from=None,
        effective_to=None,
    ))
    return catalogue


async def main() -> None:
    os.makedirs(TEST_DATA_DIR, exist_ok=True)

    # 1) Empty template
    empty_bytes = build_empty_template()
    empty_path = os.path.join(TEST_DATA_DIR, "mau_trong.docx")
    with open(empty_path, "wb") as f:  # noqa: ASYNC230 — sync IO is fine in this one-shot script
        f.write(empty_bytes)
    print(f"[wrote] {empty_path} ({len(empty_bytes)} bytes)")

    # 2) Current dev state — connect, load, write.
    from core.database import close_mongo_connection, connect_to_mongo
    await connect_to_mongo()
    try:
        base = await CatalogueFromDB().load()
        dev_products = len(base.products)
    finally:
        await close_mongo_connection()
    current_bytes = ExporterDocCatalogue().write(base)
    current_path = os.path.join(TEST_DATA_DIR, "phien_hien_tai_dev.docx")
    with open(current_path, "wb") as f:  # noqa: ASYNC230
        f.write(current_bytes)
    print(f"[wrote] {current_path} ({len(current_bytes)} bytes)")

    # 3) New session: dev + 30 phones + sample guide + combo.
    # Reconnect so the second snapshot has the same state.
    await connect_to_mongo()
    try:
        base = await CatalogueFromDB().load()
    finally:
        await close_mongo_connection()
    extras = _reassign_series(_read_30_phones())
    extras = _add_sample_guide_and_combo(extras)
    base.products.extend(extras.products)
    base.guides.extend(extras.guides)
    base.combos.extend(extras.combos)
    base.images.extend(extras.images)
    new_bytes = ExporterDocCatalogue().write(base)
    new_path = os.path.join(TEST_DATA_DIR, "phien_moi_them_30_dien_thoai.docx")
    with open(new_path, "wb") as f:  # noqa: ASYNC230
        f.write(new_bytes)
    print(f"[wrote] {new_path} ({len(new_bytes)} bytes)")

    print(
        f"[summary] dev_products={dev_products} "
        f"new_products={len(base.products)} "
        f"new_guides={len(extras.guides)} "
        f"new_combos={len(extras.combos)} "
        f"new_images={len(extras.images)}"
    )


if __name__ == "__main__":
    asyncio.run(main())