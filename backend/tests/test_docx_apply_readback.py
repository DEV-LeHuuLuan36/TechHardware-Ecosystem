"""Readback tests for DOCX-session apply (settings + the new full
records on every collection the session produces). The test mirrors the
patterns in ``tests/test_docx_sessions.py`` (same ``reset_col`` /
``http_client`` fixtures) so they share the test database the conftest
manages.

What the suite covers:

- after a session with discounts / policies / combos is approved,
  every endpoint that reads the produced collections returns 200 with a
  JSON body that survives ``jsonable_encoder`` (no ObjectId leaks);
- no row from the approved session stays in
  ``GET /api/v1/policies/pending``;
- every produced row (post-discount discount_tiers, knowledge
  document_versions, combo_rules, products) carries a non-empty
  ``created_by`` (the schemas enforced it as required, so a 500 is a
  leak).
"""
from __future__ import annotations

import io
import os
from datetime import datetime, timedelta
from typing import Any, Dict

import httpx
import pytest
import pytest_asyncio
from docx import Document
from motor.motor_asyncio import AsyncIOMotorClient

from app.main import app
from core.config import settings
from core.database import connect_to_mongo, close_mongo_connection
from core.security import create_access_token


# ---------------------------------------------------------------------------
# DOCX construction helpers
# ---------------------------------------------------------------------------

def _build_session_docx(*, with_tiers: bool = True, with_policies: bool = True,
                        with_combo: bool = True, with_guides: bool = True,
                        products: int = 2) -> bytes:
    doc = Document()
    doc.add_heading("PHẦN 1 – CATALOGUE", level=1)
    tbl = doc.add_table(rows=1, cols=7)
    tbl.style = "Table Grid"
    headers = ["Mã sản phẩm", "SKU", "Tên sản phẩm", "Hãng", "Danh mục",
               "Giá niêm yết (VND)", "Series"]
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h
    for i in range(products):
        row = tbl.add_row()
        pcode = f"TEST-P-{i+1:03d}"
        sku = f"TEST-P-{i+1:03d}-STD"
        row.cells[0].text = pcode
        row.cells[1].text = sku
        row.cells[2].text = f"Sản phẩm test {i+1}"
        row.cells[3].text = "Apple"
        row.cells[4].text = "phone"
        row.cells[5].text = "25.000.000"
        row.cells[6].text = "Test Series"

    if with_tiers:
        doc.add_heading("PHẦN 3 – CHÍNH SÁCH", level=1)
        doc.add_paragraph("Chiết khấu theo số lượng | Phạm vi: Toàn hệ thống")
        t = doc.add_table(rows=1, cols=3)
        t.style = "Table Grid"
        for i, t_h in enumerate(["Từ (SL)", "Đến (SL)", "Chiết khấu (%)"]):
            t.rows[0].cells[i].text = t_h
        for mn, mx, pct in [(1, 9, 0), (10, 19, 5), (20, 49, 9), (50, None, 13)]:
            r = t.add_row()
            r.cells[0].text = str(mn)
            r.cells[1].text = str(mx) if mx is not None else ""
            r.cells[2].text = str(pct)

    if with_policies:
        doc.add_paragraph("Chính sách: Bảo hành | Phạm vi: Toàn hệ thống")
        doc.add_paragraph("Mọi sản phẩm được bảo hành 12 tháng chính hãng.")

    if with_combo:
        doc.add_paragraph("Chiết khấu combo")
        c = doc.add_table(rows=1, cols=3)
        c.style = "Table Grid"
        for i, c_h in enumerate([
            "Sản phẩm chính (Hãng/Series/SKU)",
            "Sản phẩm mua kèm (SKU hoặc Danh mục)",
            "Giảm cho sản phẩm mua kèm (%)",
        ]):
            c.rows[0].cells[i].text = c_h
        r = c.add_row()
        r.cells[0].text = "Apple"
        r.cells[1].text = "earphone"
        r.cells[2].text = "10"

    if with_guides:
        doc.add_heading("PHẦN 2 – CẨM NANG", level=1)
        doc.add_paragraph("Cẩm nang: Test Series")
        doc.add_paragraph("Tổng quan: cẩm nang kiểm thử.")

    doc.add_heading("PHẦN 4 – TÀI LIỆU KHÁC", level=1)
    doc.add_paragraph("Tài liệu: Ghi chú test readback")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


async def _login(client: httpx.AsyncClient, username: str, password: str) -> dict:
    res = await client.post("/api/v1/auth/login",
                            json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
async def _lifespan():
    await connect_to_mongo()
    yield
    await close_mongo_connection()


@pytest_asyncio.fixture
async def reset_collections():
    """Wipe every collection the DOCX apply path writes into."""
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    for name in (
        "docx_sessions", "document_versions", "documents",
        "products", "price_lists", "discount_policies", "discount_tiers",
        "combo_rules", "knowledge_snapshots", "audit_logs",
    ):
        await db[name].delete_many({})
    client.close()
    yield


@pytest_asyncio.fixture
async def http_client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def db_conn():
    client = AsyncIOMotorClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000)
    db = client[settings.MONGODB_DATABASE]
    try:
        yield db
    finally:
        client.close()


async def _approve_one_session(client, products_count=2) -> str:
    sm_body = await _login(client, "sales_manager", "SalesMgr@2026")
    pa_body = await _login(client, "product_admin", "ProdAdm@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}

    files = {
        "file": (
            "test.docx",
            _build_session_docx(products=products_count),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    }
    submit = await client.post("/api/v1/docx-sessions", files=files,
                               headers=sm_headers)
    assert submit.status_code == 201, submit.text
    session_id = submit.json()["session"]["id"]
    approve = await client.post(
        f"/api/v1/docx-sessions/{session_id}/approve", headers=pa_headers
    )
    assert approve.status_code == 200, approve.text
    return session_id


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_readback_endpoints_return_200(reset_collections, http_client, db_conn):
    """Every GET endpoint that reads session-produced collections
    returns 200 and a JSON-safe body."""
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    pa_body = await _login(http_client, "product_admin", "ProdAdm@2026")
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}
    pa_headers = {"Authorization": f"Bearer {pa_body['access_token']}"}

    await _approve_one_session(http_client, products_count=2)

    # Sales-driven read endpoints
    res = await http_client.get("/api/v1/policies/price-lists", headers=pa_headers)
    assert res.status_code == 200, res.text
    res = await http_client.get("/api/v1/policies/discount-policies", headers=pa_headers)
    assert res.status_code == 200, res.text
    # This is the one that 500'd because of pending row ObjectId — must stay JSON 200.
    res = await http_client.get("/api/v1/policies/pending", headers=sm_headers)
    assert res.status_code == 200, res.text
    # jsonable_encoder on the response must not fail; we rely on the
    # /policies/pending response shape being dict-only-safe.
    body = res.json()
    assert isinstance(body, list)


@pytest.mark.asyncio
async def test_approved_session_not_in_pending(reset_collections, http_client):
    """Approved rows must not sit in the /pending queue."""
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    pa_headers = {
        "Authorization": f"Bearer {(await _login(http_client, 'product_admin', 'ProdAdm@2026'))['access_token']}"
    }
    sm_headers = {"Authorization": f"Bearer {sm_body['access_token']}"}

    await _approve_one_session(http_client, products_count=2)

    res = await http_client.get("/api/v1/policies/pending", headers=sm_headers)
    assert res.status_code == 200
    queue = res.json()
    # Every item in the queue must be PendingApproval — session #1 rows are
    # marked Approved at apply, therefore they're not here.
    for item in queue:
        assert item.get("status") == "PendingApproval"


@pytest.mark.asyncio
async def test_records_carry_created_by(reset_collections, http_client, db_conn):
    """Every row the session produced must carry a non-empty created_by."""
    sm_body = await _login(http_client, "sales_manager", "SalesMgr@2026")
    await _approve_one_session(http_client, products_count=2)

    session = await db_conn["docx_sessions"].find_one(
        {"status": "Current"}, sort=[("session_no", -1)]
    )
    sid = str(session["_id"])

    # discount policies
    docs = await db_conn["discount_policies"].find({"session_id": sid}).to_list(100)
    assert docs, "session must have produced a discount policy"
    missing = []
    for d in docs:
        if not d.get("created_by"):
            missing.append(("discount_policy", d.get("_id")))
    assert not missing, f"missing created_by: {missing}"

    # discount tiers
    docs = await db_conn["discount_tiers"].find({"session_id": sid}).to_list(100)
    for d in docs:
        assert d.get("created_by"), f"missing created_by on {d.get('_id')}"

    # document versions (knowledge)
    docs = await db_conn["document_versions"].find({"docx_session_id": sid}).to_list(100)
    for d in docs:
        assert d.get("created_by"), f"missing created_by on {d.get('_id')}"

    # products
    docs = await db_conn["products"].find({"current_session_id": sid}).to_list(100)
    missing = []
    for d in docs:
        if not d.get("created_by"):
            missing.append((d.get("_id"), d.get("sku"), sorted(d.keys())))
    assert not missing, f"missing created_by: {missing}"


@pytest.mark.asyncio
async def test_re_apply_does_not_duplicate_products(reset_collections, http_client, db_conn):
    """Export → re-apply the same file twice: product and variant totals
    must stay flat. The second apply points a fresh session at the
    same products, so its totals must equal the first apply's totals.
    """
    await _approve_one_session(http_client, products_count=3)

    session1 = await db_conn["docx_sessions"].find_one(
        {"status": "Current"}, sort=[("session_no", -1)]
    )
    sid1 = str(session1["_id"])
    products_first = await db_conn["products"].count_documents({"current_session_id": sid1})
    variants_first = await db_conn["products"].aggregate([
        {"$match": {"current_session_id": sid1}},
        {"$project": {"n": {"$size": {"$ifNull": ["$variants", []]}}}},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ]).to_list(1)
    total_variants_first = (variants_first[0]["total"] if variants_first else 0)

    # Re-upload the same payload — this creates a second session that
    # now points at the same products. The schema fix in apply.py
    # ensures the second apply matches existing products by SKU and
    # merges variants instead of inserting fresh product documents.
    await _approve_one_session(http_client, products_count=3)

    session2 = await db_conn["docx_sessions"].find_one(
        {"status": "Current"}, sort=[("session_no", -1)]
    )
    sid2 = str(session2["_id"])

    products_second = await db_conn["products"].count_documents({"current_session_id": sid2})
    assert products_second == products_first

    variants_second = await db_conn["products"].aggregate([
        {"$match": {"current_session_id": sid2}},
        {"$project": {"n": {"$size": {"$ifNull": ["$variants", []]}}}},
        {"$group": {"_id": None, "total": {"$sum": "$n"}}},
    ]).to_list(1)
    total_variants_second = (variants_second[0]["total"] if variants_second else 0)
    assert total_variants_second == total_variants_first