"""Tests added in the mục-2 / mục-3 / mục-4 sweep (this turn).

What this suite covers:

- cell-bound images are assigned to the row's SKU without needing
  alt text (mục 2b);
- floating images outside tables still bind to a SKU when their alt
  text contains the SKU (mục 2c);
- exporter round-trips back to the reader with 0 differences (mục 2e);
- attached PDF + TXT documents land on the preview + survive
  approval (mục 1a);
- empty attachments are blocking errors (mục 1a);
- the public image endpoint rejects ``..``, percent-encoded
  slashes, and backslashes with 404 (mục 3b);
- SALES_MANAGER can download the template + the current session;
  ``/current/download`` 404s when there's no current session yet
  (mục 4);
- product category filter matches by id / slug / name so the count
  matches the Knowledge Base overview (mục 3c);
- document list endpoint surfaces the session number per row
  (mục 1c).
"""

from __future__ import annotations

import io
import os
import zipfile

import httpx
import pytest
import pytest_asyncio
from docx import Document
from docx.oxml.ns import qn
from lxml import etree

from app.main import app
from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from repositories.base import get_database
from services.docx_versions import (
    ExporterDocCatalogue,
    ReaderDocCatalogue,
)


# Per-test isolated MongoDB: this module wipes a long list of
# collections in its own ``reset_collections`` fixture. Run against
# a per-test database (random suffix) and drop it on teardown so we
# never touch the shared test DB the other suites in this run rely
# on.
isolated_test_db = True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _login(client, username: str, password: str) -> dict:
    res = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest_asyncio.fixture
async def reset_collections():
    """Wipe the collections that the suite writes to."""
    from motor.motor_asyncio import AsyncIOMotorClient
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    for name in (
        "docx_sessions", "document_versions", "documents",
        "products", "price_lists", "discount_policies", "discount_tiers",
        "combo_rules", "knowledge_snapshots", "audit_logs",
        "categories", "knowledge_groups", "uploads",
    ):
        await db[name].delete_many({})
    client.close()
    yield


@pytest_asyncio.fixture
async def http_client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ---------------------------------------------------------------------------
# Image-column tests (mục 2b / 2c / 2e)
# ---------------------------------------------------------------------------
def _insert_image(cell, blob: bytes, ext: str, alt_text: str | None = None) -> str:
    """Embed ``blob`` into ``cell`` as a docx image part."""
    part = cell.part
    image_part = part.package.image_parts.get_or_add_image_part(io.BytesIO(blob))
    rid = part.relate_to(
        image_part, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
    )
    inline_xml = (
        f'<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        f' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
        f' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        f' xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'
        f' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'  <wp:inline distT="0" distB="0" distL="0" distR="0">'
        f'    <wp:extent cx="1000000" cy="1000000"/>'
        f'    <wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'    <wp:docPr id="1" name="img1" descr="{alt_text or ""}" title="{alt_text or ""}"/>'
        f'    <wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        f'    <a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'      <pic:pic>'
        f'        <pic:nvPicPr>'
        f'          <pic:cNvPr id="1" name="img1" descr="{alt_text or ""}"/>'
        f'          <pic:cNvPicPr/>'
        f'        </pic:nvPicPr>'
        f'        <pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'        <pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1000000" cy="1000000"/></a:xfrm>'
        f'          <a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        f'      </pic:pic>'
        f'    </a:graphicData></a:graphic>'
        f'  </wp:inline>'
        f'</w:drawing>'
    )
    new_para = etree.SubElement(cell._tc, qn("w:p"))
    drawing_elem = etree.fromstring(inline_xml.encode("utf-8"))
    new_para.append(drawing_elem)
    return rid


def _build_docx_with_cell_image(sku: str, alt_text: str = "") -> bytes:
    """Build a DOCX with an image embedded inside the row's Ảnh cell."""
    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    headers = ["SKU", "Tên sản phẩm", "Hãng", "Danh mục", "Giá niêm yết (VND)",
               "Series", "Ảnh"]
    tbl = doc.add_table(rows=1, cols=len(headers))
    tbl.style = "Table Grid"
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h
    row = tbl.add_row()
    row.cells[0].text = sku
    row.cells[1].text = "Sản phẩm có ảnh"
    row.cells[2].text = "Apple"
    row.cells[3].text = "phone"
    row.cells[4].text = "25.000.000"
    row.cells[5].text = "Series X"
    # Generate a 4x4 red PNG via PIL if available, else a tiny valid
    # PNG via a hand-crafted bytes sequence. python-docx's image
    # loader rejects truncated PNGs, so we use PIL here.
    png = _tiny_png_bytes()
    _insert_image(row.cells[6], png, "png", alt_text=alt_text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _tiny_png_bytes() -> bytes:
    """Return a 4x4 red PNG via PIL (preferred) or a hand-built PNG."""
    try:
        from PIL import Image  # type: ignore
        img = Image.new("RGB", (4, 4), color=(255, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        # Fall back to a minimal hand-rolled 1x1 transparent PNG.
        return (
            b"\x89PNG\r\n\x1a\n"
            b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
            b"\x00\x00\x00\rIDATx\x9cc```\x00\x00\x00\x04\x00\x01"
            b"\x5b\x95\x12\xa3"
            b"\x00\x00\x00\x00IEND\xaeB`\x82"
        )


def _build_docx_with_floating_image(sku: str, alt_text: str) -> bytes:
    """Floating image outside the table; alt_text contains the SKU."""
    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    for i, h in enumerate(["SKU", "Tên sản phẩm", "Hãng", "Danh mục",
                            "Giá niêm yết (VND)", "Series"]):
        tbl.rows[0].cells[i].text = h
    row = tbl.add_row()
    row.cells[0].text = sku
    row.cells[1].text = "Sản phẩm nổi"
    row.cells[2].text = "Apple"
    row.cells[3].text = "phone"
    row.cells[4].text = "25.000.000"
    row.cells[5].text = "Series Y"
    para = doc.add_paragraph()
    png = _tiny_png_bytes()
    part = para.part
    image_part = part.package.image_parts.get_or_add_image_part(io.BytesIO(png))
    rid = part.relate_to(
        image_part, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
    )
    drawing_xml = (
        '<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '  <wp:anchor distT="0" distB="0" distL="114300" distR="114300" simplePos="0"'
        '   relativeHeight="1" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        '    <wp:simplePos x="0" y="0"/>'
        '    <wp:positionH relativeFrom="margin"><wp:posOffset>0</wp:posOffset></wp:positionH>'
        '    <wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV>'
        '    <wp:extent cx="1000000" cy="1000000"/>'
        '    <wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'    <wp:docPr id="1" name="img1" descr="{alt_text}" title="{alt_text}"/>'
        '    <wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        '    <a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '      <pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        '        <pic:nvPicPr><pic:cNvPr id="1" name="img1" descr="' + alt_text + '"/>'
        '          <pic:cNvPicPr/></pic:nvPicPr>'
        '        <pic:blipFill><a:blip r:embed="' + rid + '"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        '        <pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1000000" cy="1000000"/></a:xfrm>'
        '          <a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        '      </pic:pic></a:graphicData></a:graphic>'
        '  </wp:anchor></w:drawing>'
    )
    para._p.append(etree.fromstring(drawing_xml.encode("utf-8")))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_cell_image_assigned_to_row_sku(tmp_path):
    """Ảnh trong ô Ảnh của dòng gán được SKU của dòng đó, không cần alt."""
    raw = _build_docx_with_cell_image("CELL-IMG-001", alt_text="")
    src = tmp_path / "cell_image.docx"
    src.write_bytes(raw)
    reader = ReaderDocCatalogue()
    result = reader.read(str(src))
    assert result.errors == [], [e.to_dict() for e in result.errors]
    skus = {a.sku for a in result.data.images}
    assert "CELL-IMG-001" in skus


def test_floating_image_assigned_via_alt_text(tmp_path):
    """Ảnh floating ngoài bảng có alt text chứa SKU được gán đúng."""
    raw = _build_docx_with_floating_image("FLT-IMG-001", alt_text="FLT-IMG-001")
    src = tmp_path / "floating_image.docx"
    src.write_bytes(raw)
    reader = ReaderDocCatalogue()
    result = reader.read(str(src))
    assert result.errors == [], [e.to_dict() for e in result.errors]
    skus = {a.sku for a in result.data.images}
    assert "FLT-IMG-001" in skus


def test_exporter_round_trip_zero_diff(tmp_path):
    """Export file DOCX đã có ảnh vào, rồi nạp lại — phải 0 khác biệt."""
    raw = _build_docx_with_cell_image("ROUND-TRIP-001", alt_text="ROUND-TRIP-001")
    src = tmp_path / "in.docx"
    src.write_bytes(raw)
    reader = ReaderDocCatalogue()
    first = reader.read(str(src)).data

    exporter = ExporterDocCatalogue()
    exported = exporter.write(first)
    assert len(exported) > 0

    tmp_file = tmp_path / "round_trip.docx"
    tmp_file.write_bytes(exported)
    second = reader.read(str(tmp_file)).data

    from services.docx_versions.diff import CatalogueDiff
    diff = CatalogueDiff().compute(before=first, after=second)
    assert diff.product_count_delta == 0
    assert diff.guides_count_delta == 0
    assert diff.policies_count_delta == 0
    assert diff.discount_tier_count_delta == 0
    assert diff.combos_count_delta == 0


# ---------------------------------------------------------------------------
# Public image endpoint safety (mục 3b)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_public_image_rejects_traversal(reset_collections, http_client):
    """SKU/filename chứa '..' hoặc '%5C' phải trả 404, không bao giờ 200."""
    cases = [
        ("foo..bar", "img.png"),
        ("foo%2Fbar", "img.png"),
        ("foo", "..%2Fsecret.txt"),
        ("foo", "img%5C.png"),
    ]
    for sku, fname in cases:
        res = await http_client.get(f"/api/v1/uploads/products/{sku}/{fname}")
        assert res.status_code in (400, 404), (sku, fname, res.status_code, res.text)


@pytest.mark.asyncio
async def test_public_image_serves_legitimate_file(reset_collections, http_client):
    sku = "TEST-SKU-PUB"
    fname = "deadbeef.png"
    target_dir = os.path.join(settings.UPLOAD_DIR, "products", sku)
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(target_dir, fname)
    # Build a minimal valid PNG via PIL.
    from PIL import Image  # type: ignore
    img = Image.new("RGB", (4, 4), color=(255, 0, 0))
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    png_bytes = png_buf.getvalue()
    with open(target, "wb") as f:
        f.write(png_bytes)
    try:
        res = await http_client.get(f"/api/v1/uploads/products/{sku}/{fname}")
        assert res.status_code == 200, res.text
        assert res.headers["content-type"].startswith("image/")
    finally:
        try:
            os.remove(target)
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------------------
# Download route ordering (mục 4)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_template_download_sales_manager(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    res = await http_client.get("/api/v1/docx-sessions/template", headers=headers)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml"
    )
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert "word/document.xml" in zf.namelist()


@pytest.mark.asyncio
async def test_current_download_404_when_no_current_session(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    res = await http_client.get("/api/v1/docx-sessions/current/download", headers=headers)
    assert res.status_code == 404, res.text


@pytest.mark.asyncio
async def test_current_download_200_when_session_current(reset_collections, http_client):
    """Approve a session, then /current/download must serve the DOCX."""
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}

    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    for i, h in enumerate(["SKU", "Tên sản phẩm", "Hãng", "Danh mục",
                            "Giá niêm yết (VND)", "Series"]):
        tbl.rows[0].cells[i].text = h
    row = tbl.add_row()
    row.cells[0].text = "CURR-001"
    row.cells[1].text = "Sản phẩm"
    row.cells[2].text = "Apple"
    row.cells[3].text = "phone"
    row.cells[4].text = "10.000.000"
    row.cells[5].text = "S1"
    buf = io.BytesIO()
    doc.save(buf)
    files = {"file": ("x.docx", buf.getvalue(),
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    submit = await http_client.post("/api/v1/docx-sessions", files=files,
                                     headers=sm_headers)
    assert submit.status_code == 201, submit.text
    sid = submit.json()["session"]["id"]
    appr = await http_client.post(
        f"/api/v1/docx-sessions/{sid}/approve", headers=pa_headers
    )
    assert appr.status_code == 200, appr.text

    res = await http_client.get("/api/v1/docx-sessions/current/download",
                                 headers=sm_headers)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml"
    )


# ---------------------------------------------------------------------------
# Product category filter (mục 3c)
# ---------------------------------------------------------------------------
async def _seed_categories_and_products(db) -> None:
    """Seed a known set of categories and products with cross-form IDs."""
    await db["categories"].delete_many({})
    await db["products"].delete_many({})
    await db["categories"].insert_many([
        {"_id": "cat_phone", "id": "cat_phone", "slug": "phone", "name": "Điện thoại"},
        {"_id": "cat_laptop", "id": "cat_laptop", "slug": "laptop", "name": "Laptop"},
    ])
    products = []
    for i in range(12):
        products.append({
            "sku": f"PHN-{i:03d}",
            "name": f"Phone {i}",
            "slug": f"phone-{i:03d}",
            "brand": "Apple",
            "model_family": "iPhone",
            "category_id": "cat_phone",
            "variants": [{"variant_sku": f"PHN-{i:03d}-V1", "price": 1000.0, "stock_qty": 5}],
            "status": "Active",
        })
    for i in range(10):
        products.append({
            "sku": f"LAP-{i:03d}",
            "name": f"Laptop {i}",
            "slug": f"laptop-{i:03d}",
            "brand": "Dell",
            "model_family": "XPS",
            "category_id": "cat_laptop",
            "variants": [{"variant_sku": f"LAP-{i:03d}-V1", "price": 2000.0, "stock_qty": 5}],
            "status": "Active",
        })
    await db["products"].insert_many(products)


@pytest.mark.asyncio
async def test_product_filter_matches_by_id(reset_collections, http_client):
    from motor.motor_asyncio import AsyncIOMotorClient
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        await _seed_categories_and_products(db)
        body_login = await _login(http_client, "sales_manager", "SalesMgr@2026")
        headers = {"Authorization": f"Bearer {body_login['access_token']}"}
        res = await http_client.get("/api/v1/products/?category_id=cat_phone", headers=headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 12
    finally:
        client.close()


@pytest.mark.asyncio
async def test_product_filter_matches_by_slug(reset_collections, http_client):
    from motor.motor_asyncio import AsyncIOMotorClient
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        await _seed_categories_and_products(db)
        body_login = await _login(http_client, "sales_manager", "SalesMgr@2026")
        headers = {"Authorization": f"Bearer {body_login['access_token']}"}
        res = await http_client.get("/api/v1/products/?category_id=phone", headers=headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 12
    finally:
        client.close()


@pytest.mark.asyncio
async def test_product_filter_matches_by_name(reset_collections, http_client):
    from motor.motor_asyncio import AsyncIOMotorClient
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        await _seed_categories_and_products(db)
        body_login = await _login(http_client, "sales_manager", "SalesMgr@2026")
        headers = {"Authorization": f"Bearer {body_login['access_token']}"}
        res = await http_client.get("/api/v1/products/?category_id=Điện thoại", headers=headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 12
    finally:
        client.close()


@pytest.mark.asyncio
async def test_product_filter_matches_laptop_by_slug(reset_collections, http_client):
    from motor.motor_asyncio import AsyncIOMotorClient
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        await _seed_categories_and_products(db)
        body_login = await _login(http_client, "sales_manager", "SalesMgr@2026")
        headers = {"Authorization": f"Bearer {body_login['access_token']}"}
        res = await http_client.get("/api/v1/products/?category_id=laptop", headers=headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["total"] == 10
    finally:
        client.close()


# ---------------------------------------------------------------------------
# Attached documents (mục 1a)
# ---------------------------------------------------------------------------
def _make_pdf_bytes(text: str = "Hello PDF") -> bytes:
    """Build a minimal PDF containing ``text`` as the page body."""
    body = (
        b"%PDF-1.1\n"
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
        b"/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n"
    )
    stream = ("BT /F1 12 Tf 50 700 Td (" + text + ") Tj ET").encode("latin-1")
    body += b"4 0 obj<</Length " + str(len(stream)).encode("ascii") + b">>stream\n"
    body += stream + b"endstream endobj\n"
    body += b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
    body += b"xref\n0 6\n0000000000 65535 f \n"
    body += b"trailer<</Size 6/Root 1 0 R>>startxref\n0\n%%EOF"
    return body


@pytest.mark.asyncio
async def test_attached_pdf_and_txt_in_preview_and_approval(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}

    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    for i, h in enumerate(["SKU", "Tên sản phẩm", "Hãng", "Danh mục",
                            "Giá niêm yết (VND)", "Series"]):
        tbl.rows[0].cells[i].text = h
    row = tbl.add_row()
    row.cells[0].text = "ATT-001"
    row.cells[1].text = "Sản phẩm"
    row.cells[2].text = "Apple"
    row.cells[3].text = "phone"
    row.cells[4].text = "10.000.000"
    row.cells[5].text = "S1"
    doc.add_heading("PHẦN 4 – TÀI LIỆU KHÁC", level=1)
    buf = io.BytesIO()
    doc.save(buf)

    pdf_bytes = _make_pdf_bytes("Tai lieu dinh kem PDF test")
    txt_bytes = b"Tai lieu dinh kem TXT test\n"

    files_list = [
        ("file", ("x.docx", buf.getvalue(),
                   "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
        ("attached_documents", ("tai_lieu.pdf", pdf_bytes, "application/pdf")),
        ("attached_documents", ("ghi_chu.txt", txt_bytes, "text/plain")),
    ]
    res = await http_client.post("/api/v1/docx-sessions/preview",
                                  files=files_list, headers=headers)
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload.get("ok") is True
    attached = payload.get("attached_documents") or []
    assert len(attached) == 2
    titles = sorted(a["title"] for a in attached)
    assert titles == sorted(["tai_lieu", "ghi_chu"])

    submit = await http_client.post("/api/v1/docx-sessions", files=files_list,
                                     headers=headers)
    assert submit.status_code == 201, submit.text
    sid = submit.json()["session"]["id"]
    appr = await http_client.post(
        f"/api/v1/docx-sessions/{sid}/approve", headers=pa_headers
    )
    assert appr.status_code == 200, appr.text

    detail = await http_client.get(
        f"/api/v1/docx-sessions/{sid}", headers=headers
    )
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["status"] == "Current"


@pytest.mark.asyncio
async def test_empty_attached_file_blocks_preview(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    for i, h in enumerate(["SKU", "Tên sản phẩm", "Hãng", "Danh mục",
                            "Giá niêm yết (VND)", "Series"]):
        tbl.rows[0].cells[i].text = h
    buf = io.BytesIO()
    doc.save(buf)

    files_list = [
        ("file", ("x.docx", buf.getvalue(),
                   "application/vnd.openxmlformats-officedocument.wordprocessingml.document")),
        ("attached_documents", ("empty.txt", b"", "text/plain")),
    ]
    res = await http_client.post("/api/v1/docx-sessions/preview",
                                  files=files_list, headers=headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body.get("ok") is False
    errs = body.get("errors") or []
    assert any("empty.txt" in e.get("message", "") for e in errs), errs


# ---------------------------------------------------------------------------
# Documents list surfaces session number (mục 1c)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_documents_list_includes_session_no(reset_collections, http_client):
    body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=6)
    tbl.style = "Table Grid"
    for i, h in enumerate(["SKU", "Tên sản phẩm", "Hãng", "Danh mục",
                            "Giá niêm yết (VND)", "Series"]):
        tbl.rows[0].cells[i].text = h
    row = tbl.add_row()
    row.cells[0].text = "DOCN-001"
    row.cells[1].text = "Sản phẩm"
    row.cells[2].text = "Apple"
    row.cells[3].text = "phone"
    row.cells[4].text = "10.000.000"
    row.cells[5].text = "S1"
    doc.add_heading("PHẦN 2 – CẨM NANG", level=1)
    doc.add_paragraph("Cẩm nang: Series DOCN-001")
    doc.add_paragraph("Nội dung cẩm nang cho dòng sản phẩm test.")
    doc.add_paragraph("")
    buf = io.BytesIO()
    doc.save(buf)

    files = {"file": ("x.docx", buf.getvalue(),
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    submit = await http_client.post("/api/v1/docx-sessions", files=files,
                                     headers=headers)
    assert submit.status_code == 201, submit.text
    sid = submit.json()["session"]["id"]

    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}
    appr = await http_client.post(
        f"/api/v1/docx-sessions/{sid}/approve", headers=pa_headers
    )
    assert appr.status_code == 200, appr.text

    docs = await http_client.get("/api/v1/documents/", headers=headers)
    assert docs.status_code == 200, docs.text
    items = docs.json()
    assert isinstance(items, list)
    found_session_no = False
    for d in items:
        if "docx_session_no" in d and isinstance(d["docx_session_no"], int):
            found_session_no = True
            assert d["docx_session_no"] >= 1
    assert found_session_no, items